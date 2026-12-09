//! Calling another cell's service. A cross-cell transfer is made by the payer's service asking the
//! payee's service to do the second half, never by reaching into the payee cell's database, so each
//! service keeps the one database secret that is its own.
//!
//! Each call opens its own connection. Calls between cells are few and small, and one connection
//! per call keeps a half-dead connection from ever being reused.

use std::sync::Arc;
use std::time::Duration;

use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use http_body_util::{BodyExt, Full};
use hyper::body::Bytes;
use hyper_util::rt::TokioIo;
use ledger_core::TenantId;
use rustls::ClientConfig;
use rustls_pki_types::ServerName;
use serde_json::Value;
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;

/// Why a call to a peer cell did not give an answer.
#[derive(Debug, thiserror::Error)]
pub enum PeerError {
    /// It could not be reached, or it stopped answering. Nothing is known about what it did.
    #[error("the peer cell did not answer: {0}")]
    Unreachable(String),
}

/// How to call one other cell.
pub struct PeerClient {
    host: String,
    port: u16,
    tls: Option<(TlsConnector, ServerName<'static>)>,
    token: String,
}

impl std::fmt::Debug for PeerClient {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // The credential is never shown.
        write!(f, "PeerClient({}:{})", self.host, self.port)
    }
}

/// The reply of the home cell to a request that was sent on to it (D-30), ready to give back to
/// the caller as it came.
#[derive(Debug)]
pub struct ForwardReply {
    status: StatusCode,
    content_type: Option<String>,
    replayed: bool,
    retry_after: Option<String>,
    body: Value,
}

impl ForwardReply {
    pub fn into_response(self) -> Response {
        let mut response = (self.status, axum::Json(self.body)).into_response();
        let headers = response.headers_mut();
        if let Some(kind) = self
            .content_type
            .and_then(|c| HeaderValue::from_str(&c).ok())
        {
            headers.insert(header::CONTENT_TYPE, kind);
        }
        if self.replayed {
            headers.insert("idempotent-replayed", HeaderValue::from_static("true"));
        }
        if let Some(after) = self
            .retry_after
            .and_then(|a| HeaderValue::from_str(&a).ok())
        {
            headers.insert(header::RETRY_AFTER, after);
        }
        response
    }
}

impl PeerClient {
    /// Sends a request of one tenant's principal on to this cell, which is the account's home, and
    /// returns its reply whatever the status. `method` and `path` are the public API's own.
    pub async fn forward(
        &self,
        tenant: &TenantId,
        principal: &str,
        method: &str,
        path: &str,
        key: Option<&str>,
        body: Option<&Value>,
    ) -> Result<ForwardReply, PeerError> {
        let envelope = serde_json::json!({
            "method": method,
            "path": path,
            "principal": principal,
            "key": key,
            "body": body,
        });
        let (status, answer) = self
            .call("POST", "/internal/v1/forward", tenant, Some(&envelope))
            .await?;
        let unusable = || PeerError::Unreachable("the reply could not be used".to_owned());
        if status != StatusCode::OK {
            return Err(unusable());
        }
        let code = answer["status"].as_u64().ok_or_else(unusable)?;
        Ok(ForwardReply {
            status: u16::try_from(code)
                .ok()
                .and_then(|c| StatusCode::from_u16(c).ok())
                .ok_or_else(unusable)?,
            content_type: answer["content_type"].as_str().map(str::to_owned),
            replayed: answer["replayed"].as_bool().unwrap_or(false),
            retry_after: answer["retry_after"].as_str().map(str::to_owned),
            body: answer["body"].clone(),
        })
    }

    /// `url` is `https://host:port`. Plain `http://` is accepted for a loopback host only, for tests
    /// and a single machine. `tls` is needed for `https`.
    pub fn new(url: &str, token: &str, tls: Option<Arc<ClientConfig>>) -> Result<Self, String> {
        let (secure, rest) = if let Some(r) = url.strip_prefix("https://") {
            (true, r)
        } else if let Some(r) = url.strip_prefix("http://") {
            (false, r)
        } else {
            return Err("a peer url starts with https://".to_owned());
        };
        let rest = rest.trim_end_matches('/');
        let (host, port) = rest
            .rsplit_once(':')
            .and_then(|(h, p)| Some((h, p.parse::<u16>().ok()?)))
            .ok_or_else(|| "a peer url has a host and a port".to_owned())?;
        let host = host.trim_start_matches('[').trim_end_matches(']');
        if token.len() < 32 {
            return Err("a peer credential is at least 32 characters".to_owned());
        }
        let tls = if secure {
            let config = tls.ok_or_else(|| "an https peer needs TLS set up".to_owned())?;
            let name = ServerName::try_from(host.to_owned())
                .map_err(|_| "the peer's host is not a valid name".to_owned())?;
            Some((TlsConnector::from(config), name))
        } else {
            if !matches!(host, "127.0.0.1" | "localhost" | "::1") {
                return Err("a peer that is not on loopback must be https".to_owned());
            }
            None
        };
        Ok(PeerClient {
            host: host.to_owned(),
            port,
            tls,
            token: token.to_owned(),
        })
    }

    /// Makes one call for a tenant and returns the status and the JSON body, whatever the status.
    pub async fn call(
        &self,
        method: &str,
        path: &str,
        tenant: &TenantId,
        body: Option<&Value>,
    ) -> Result<(StatusCode, Value), PeerError> {
        let unreachable = |e: &dyn std::fmt::Display| PeerError::Unreachable(e.to_string());
        let work = async {
            let tcp = TcpStream::connect((self.host.as_str(), self.port))
                .await
                .map_err(|e| unreachable(&e))?;
            match &self.tls {
                Some((connector, name)) => {
                    let stream = connector
                        .connect(name.clone(), tcp)
                        .await
                        .map_err(|e| unreachable(&e))?;
                    self.send(TokioIo::new(stream), method, path, tenant, body)
                        .await
                }
                None => {
                    self.send(TokioIo::new(tcp), method, path, tenant, body)
                        .await
                }
            }
        };
        tokio::time::timeout(Duration::from_secs(10), work)
            .await
            .map_err(|_| PeerError::Unreachable("timed out".to_owned()))?
    }

    async fn send<T>(
        &self,
        io: TokioIo<T>,
        method: &str,
        path: &str,
        tenant: &TenantId,
        body: Option<&Value>,
    ) -> Result<(StatusCode, Value), PeerError>
    where
        T: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
    {
        let unreachable = |e: &dyn std::fmt::Display| PeerError::Unreachable(e.to_string());
        let (mut sender, connection) = hyper::client::conn::http1::handshake(io)
            .await
            .map_err(|e| unreachable(&e))?;
        tokio::spawn(connection);
        let bytes = body.map(|b| b.to_string()).unwrap_or_default();
        let request = hyper::Request::builder()
            .method(method)
            .uri(path)
            .header("host", &self.host)
            .header("authorization", format!("Bearer {}", self.token))
            .header("x-ledger-tenant", tenant.as_str())
            .header("content-type", "application/json")
            .body(Full::new(Bytes::from(bytes)))
            .map_err(|e| unreachable(&e))?;
        let response = sender
            .send_request(request)
            .await
            .map_err(|e| unreachable(&e))?;
        let status = response.status();
        let collected = response
            .into_body()
            .collect()
            .await
            .map_err(|e| unreachable(&e))?
            .to_bytes();
        Ok((
            status,
            serde_json::from_slice(&collected).unwrap_or(Value::Null),
        ))
    }
}
