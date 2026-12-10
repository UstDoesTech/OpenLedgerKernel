//! The Front Door id check for the public listener (S-16f, D-36).
//!
//! Azure Front Door sends the id of its profile in `X-Azure-FDID`. The network rule that lets Front
//! Door reach the API uses a service tag that every Front Door customer shares, so on its own it would
//! let another customer's Front Door in. With `LEDGER_FRONT_DOOR_ID` set, a request on the public
//! listener must carry this cell's id, and any other is refused before it reaches a route, health
//! checks included. The expected and the received id are never printed or logged. The internal
//! listener is not covered: other cells do not come through Front Door.

use std::sync::Arc;

use axum::Router;
use axum::extract::{Request, State};
use axum::http::{StatusCode, header::HeaderName};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};

const HEADER: HeaderName = HeaderName::from_static("x-azure-fdid");

/// A Front Door profile id, which is a GUID.
#[derive(Clone)]
pub struct FrontDoorId(Vec<u8>);

impl std::fmt::Debug for FrontDoorId {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // It is an identifier and not a credential, but it is still not logged.
        f.write_str("FrontDoorId(..)")
    }
}

/// Why an id was refused. It says nothing about the text given.
#[derive(Debug, thiserror::Error)]
#[error("not a Front Door id")]
pub struct NotAnId;

impl FrontDoorId {
    /// Reads a GUID such as `01234567-89ab-cdef-0123-456789abcdef`, in either case.
    pub fn parse(text: &str) -> Result<Self, NotAnId> {
        let text = text.trim();
        let ok = text.len() == 36
            && text.bytes().enumerate().all(|(i, b)| match i {
                8 | 13 | 18 | 23 => b == b'-',
                _ => b.is_ascii_hexdigit(),
            });
        if ok {
            Ok(FrontDoorId(text.to_ascii_lowercase().into_bytes()))
        } else {
            Err(NotAnId)
        }
    }

    /// Reads `LEDGER_FRONT_DOOR_ID`. Not set means no check. Set to anything that is not an id stops
    /// the start rather than leaving the listener open.
    pub fn from_env() -> Result<Option<Self>, NotAnId> {
        match std::env::var("LEDGER_FRONT_DOOR_ID") {
            Ok(text) => Self::parse(&text).map(Some),
            Err(_) => Ok(None),
        }
    }

    fn matches(&self, given: &[u8]) -> bool {
        let given = given.to_ascii_lowercase();
        // The length of a GUID is public, so only the bytes are compared in constant time.
        if given.len() != self.0.len() {
            return false;
        }
        let mut diff = 0u8;
        for (a, b) in self.0.iter().zip(given.iter()) {
            diff |= a ^ b;
        }
        diff == 0
    }
}

/// Wraps every route, and the fallback, so nothing is answered without the id.
pub fn require(router: Router, id: FrontDoorId) -> Router {
    router.layer(middleware::from_fn_with_state(Arc::new(id), check))
}

async fn check(State(id): State<Arc<FrontDoorId>>, request: Request, next: Next) -> Response {
    let mut values = request.headers().get_all(&HEADER).iter();
    let allowed = match (values.next(), values.next()) {
        (Some(one), None) => id.matches(one.as_bytes()),
        _ => false, // none, or more than one
    };
    if allowed {
        next.run(request).await
    } else {
        // No body and no word about what was expected.
        StatusCode::FORBIDDEN.into_response()
    }
}
