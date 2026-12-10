//! The service: its state, the routes and what each does.

use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};

use axum::Json;
use axum::Router;
use axum::body::Bytes;
use axum::extract::{ConnectInfo, FromRequestParts, Path, RawQuery, State};
use axum::http::header::AUTHORIZATION;
use axum::http::request::Parts;
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use control_plane::{Admission, ControlError, ControlPlane, LeaseGuard, NodeId};
use ledger_core::{AccountId, Currency, JournalId, Money, TenantId};
use ledger_store::accounts::{self, AccountCursor, NewAccount};
use ledger_store::cross_cell::{self, Pair};
use ledger_store::entries::{self, EntryCursor};
use ledger_store::holds;
use ledger_store::requests::{self, Claim, Kind, Request};
use ledger_store::same_cell::{self, SameCell};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tokio_postgres::Client;

use crate::auth::{Authenticator, PeerAuthenticator, Principal};
use crate::client_addr::{self, TrustedProxies};
use crate::dbconn::Db;
use crate::error::ApiError;
use crate::login::{Login, Refusal};
use crate::peer::{PeerClient, PeerError};
use crate::rail::PaymentRail;
use crate::reload::Reloadable;

/// Everything a handler needs. Cheap to clone: it is one shared pointer.
pub struct AppState<C> {
    pub(crate) inner: Arc<Inner<C>>,
}

impl<C> Clone for AppState<C> {
    fn clone(&self) -> Self {
        AppState {
            inner: self.inner.clone(),
        }
    }
}

/// The clients for the other cells, by cell name.
pub type Peers = HashMap<String, Arc<PeerClient>>;

pub(crate) struct Inner<C> {
    /// The cell this service runs next to.
    pub(crate) node: NodeId,
    pub(crate) schema: String,
    pub(crate) db: Db,
    pub(crate) cp: Arc<C>,
    pub(crate) guard: LeaseGuard,
    pub(crate) auth: Arc<dyn Authenticator>,
    pub(crate) admission: Admission,
    /// How to call the other cells' services, for transfers that end there.
    pub(crate) peers: Reloadable<Peers>,
    /// Who may call this cell's internal endpoints. None means nobody may.
    pub(crate) peer_auth: Option<Arc<dyn PeerAuthenticator>>,
    /// Sign-in with a username and password. None means this cell only takes bearer tokens.
    pub(crate) login: Option<Arc<Login>>,
    /// The ranges whose forwarded client address is believed, for the limits on sign-in. None by
    /// default, so a caller cannot choose its own address.
    pub(crate) trusted_proxies: TrustedProxies,
    /// Whether a request for an account homed at another cell is sent on to that cell (D-30). Off
    /// by default, so a cell that is not told to forward answers as it always did.
    pub(crate) forwarding: bool,
    /// The pairs of cells already made ready for in-transit value, so each is done once.
    pub(crate) prepared: Mutex<HashSet<(String, String, String, String)>>,
    /// Where payments to other banks are sent. Until a real rail is set, the in-memory simulator.
    pub(crate) rail: Arc<dyn PaymentRail>,
    /// Set only in simulator mode: the simulator behind the rail, so a person can settle or return
    /// a payment. In any other cell there is nothing here and the controls refuse.
    pub(crate) simulator: Option<Arc<crate::rail::Simulator>>,
}

impl<C: ControlPlane> AppState<C> {
    /// A handle to the database connection, for whatever makes it again when it is lost.
    pub fn db_handle(&self) -> Db {
        self.inner.db.clone()
    }

    /// `db` is a connection to this cell's database, whose schema has been migrated. `cp` is shared
    /// so that whatever runs the service can keep a handle to it.
    pub fn new(
        node: NodeId,
        schema: &str,
        db: Client,
        cp: Arc<C>,
        guard: LeaseGuard,
        auth: Arc<dyn Authenticator>,
    ) -> Self {
        AppState {
            inner: Arc::new(Inner {
                node,
                schema: schema.to_owned(),
                db: Db::new(db),
                cp,
                guard,
                auth,
                admission: Admission::new(),
                peers: Reloadable::new(HashMap::new()),
                peer_auth: None,
                login: None,
                trusted_proxies: TrustedProxies::none(),
                forwarding: false,
                prepared: Mutex::new(HashSet::new()),
                rail: Arc::new(crate::rail::Simulator::new()),
                simulator: None,
            }),
        }
    }

    /// Sets the rail that payments to other banks go through. Without it a payment goes to a
    /// private in-memory simulator that nothing else can reach. Call it before the state is shared.
    #[must_use]
    pub fn with_rail(mut self, rail: Arc<dyn PaymentRail>) -> Self {
        Arc::get_mut(&mut self.inner)
            .expect("the rail is set before the state is shared")
            .rail = rail;
        self
    }

    /// Starts simulator mode: the simulator is the rail, and a person can ask it to settle or return
    /// a payment (`POST /v1/payments/{id}/simulate`). Without this call those controls refuse.
    /// Call it before the state is shared.
    #[must_use]
    pub fn with_simulator(mut self, simulator: Arc<crate::rail::Simulator>) -> Self {
        let inner =
            Arc::get_mut(&mut self.inner).expect("the simulator is set before the state is shared");
        inner.rail = simulator.clone();
        inner.simulator = Some(simulator);
        self
    }

    /// Adds how to call another cell's service, for transfers to accounts homed there. Call it
    /// before the state is shared.
    #[must_use]
    pub fn with_peer(self, cell: &str, client: PeerClient) -> Self {
        let mut peers = (*self.inner.peers.get()).clone();
        peers.insert(cell.to_owned(), Arc::new(client));
        self.inner.peers.set(Arc::new(peers));
        self
    }

    /// The handle that swaps the clients for the other cells, for whatever re-reads the list of
    /// cells while the service runs.
    pub fn peers_handle(&self) -> Reloadable<Peers> {
        self.inner.peers.clone()
    }

    /// Says who may call this cell's internal endpoints. Without it, none may be called.
    #[must_use]
    pub fn with_peer_auth(mut self, auth: Arc<dyn PeerAuthenticator>) -> Self {
        Arc::get_mut(&mut self.inner)
            .expect("peer credentials are set before the state is shared")
            .peer_auth = Some(auth);
        self
    }

    /// Lets a person sign in with a username and password, and accepts the tokens that gives.
    /// Call it before the state is shared.
    #[must_use]
    pub fn with_login(mut self, login: Arc<Login>) -> Self {
        Arc::get_mut(&mut self.inner)
            .expect("sign-in is set before the state is shared")
            .login = Some(login);
        self
    }

    /// Believes the forwarded client address when the connection comes from one of these ranges,
    /// such as the load balancer's subnets. Call it before the state is shared.
    #[must_use]
    pub fn with_trusted_proxies(mut self, trusted: TrustedProxies) -> Self {
        Arc::get_mut(&mut self.inner)
            .expect("trusted proxies are set before the state is shared")
            .trusted_proxies = trusted;
        self
    }

    /// Sends a command, or a read, for an account homed at another cell on to that cell, and gives
    /// back its reply, so a caller needs one address and never sees `wrong_home` (D-30, K-26). The
    /// cell it is sent to answers for its own tenant check, so another tenant's account is still
    /// a `404`. A request is sent on once and never again. Call it before the state is shared.
    #[must_use]
    pub fn with_forwarding(mut self) -> Self {
        Arc::get_mut(&mut self.inner)
            .expect("forwarding is set before the state is shared")
            .forwarding = true;
        self
    }

    /// What a healthy cell does on a timer: confirm the lease of every account homed here, which
    /// renews it. Returns how many were confirmed.
    pub async fn renew(&self) -> Result<usize, ControlError> {
        self.inner.guard.renew(&*self.inner.cp).await
    }

    /// Lets a drain stop new requests and wait for those in flight.
    pub fn admission(&self) -> &Admission {
        &self.inner.admission
    }
}

/// Every operation the service answers, as a method and a path in OpenAPI's form. A test holds
/// this list and `api/openapi.yaml` to each other.
pub const ROUTES: &[(&str, &str)] = &[
    ("get", "/healthz"),
    ("post", "/v1/accounts"),
    ("get", "/v1/accounts"),
    ("get", "/v1/accounts/{accountId}"),
    ("get", "/v1/accounts/{accountId}/balances"),
    ("get", "/v1/accounts/{accountId}/entries"),
    ("get", "/v1/journals/{journalId}"),
    ("post", "/v1/transfers"),
    ("post", "/v1/payments"),
    ("get", "/v1/payments"),
    ("get", "/v1/payments/{paymentId}"),
    ("post", "/v1/payments/{paymentId}/simulate"),
    ("post", "/v1/sessions"),
    ("post", "/v1/sessions:end"),
];

/// The routes.
pub fn router<C: ControlPlane + 'static>(state: AppState<C>) -> Router {
    Router::new()
        .route("/healthz", get(healthz::<C>))
        .route(
            "/v1/accounts",
            post(open_account::<C>).get(list_accounts::<C>),
        )
        .route("/v1/accounts/{account_id}", get(get_account::<C>))
        .route("/v1/accounts/{account_id}/balances", get(get_balances::<C>))
        .route("/v1/accounts/{account_id}/entries", get(get_entries::<C>))
        .route("/v1/journals/{journal_id}", get(get_journal::<C>))
        .route("/v1/transfers", post(post_transfer::<C>))
        .route(
            "/v1/payments",
            post(crate::payments::post_payment::<C>).get(crate::payments::list_payments::<C>),
        )
        .route(
            "/v1/payments/{payment_id}",
            get(crate::payments::get_payment::<C>),
        )
        .route(
            "/v1/payments/{payment_id}/simulate",
            post(crate::payments::simulate_payment::<C>),
        )
        .route("/v1/sessions", post(sign_in::<C>))
        .route("/v1/sessions:end", post(sign_out::<C>))
        .with_state(state)
        // Nothing the API says is for a cache to keep: a balance, an account or a token.
        .layer(axum::middleware::map_response(no_store))
        .merge(crate::ui::routes())
}

/// Adds `Cache-Control: no-store` to a response that has no cache rule of its own.
async fn no_store(mut response: Response) -> Response {
    response
        .headers_mut()
        .entry(header::CACHE_CONTROL)
        .or_insert(HeaderValue::from_static("no-store"));
    response
}

/// Set only inside this process, by the internal `forward` endpoint, once a peer cell's credential
/// has been checked. A client cannot send one: it is not a header.
#[derive(Clone)]
pub(crate) struct Forwarded(pub(crate) Principal);

/// Whether this request was sent on by another cell, so it is never sent on again.
struct WasForwarded(bool);

impl<C: ControlPlane + 'static> FromRequestParts<AppState<C>> for WasForwarded {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, _: &AppState<C>) -> Result<Self, ApiError> {
        Ok(WasForwarded(parts.extensions.get::<Forwarded>().is_some()))
    }
}

/// The caller, from the bearer token. A request without one never reaches a handler.
pub(crate) struct Caller(pub(crate) Principal);

impl<C: ControlPlane + 'static> FromRequestParts<AppState<C>> for Caller {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState<C>) -> Result<Self, ApiError> {
        if let Some(Forwarded(principal)) = parts.extensions.get::<Forwarded>() {
            return Ok(Caller(principal.clone()));
        }
        let token = parts
            .headers
            .get(AUTHORIZATION)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer "))
            .ok_or_else(ApiError::unauthenticated)?;
        state
            .inner
            .auth
            .authenticate(token)
            .or_else(|| {
                state
                    .inner
                    .login
                    .as_ref()
                    .and_then(|login| login.authenticate(token))
            })
            .map(Caller)
            .ok_or_else(ApiError::unauthenticated)
    }
}

pub(crate) fn idempotency_key(headers: &HeaderMap) -> Result<String, ApiError> {
    let key = headers
        .get("idempotency-key")
        .and_then(|v| v.to_str().ok())
        .ok_or_else(|| ApiError::invalid("an Idempotency-Key header is needed"))?;
    let ok = !key.is_empty()
        && key.len() <= 64
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-');
    if ok {
        Ok(key.to_owned())
    } else {
        Err(ApiError::invalid(
            "an Idempotency-Key is 1 to 64 letters, digits, hyphens or underscores",
        ))
    }
}

/// An id that depends only on what asked for it, so a retry after a crash finds the same one.
pub(crate) fn derived_id(prefix: &str, parts: &[&str]) -> String {
    let mut h = Sha256::new();
    for p in parts {
        h.update(p.as_bytes());
        h.update([0]);
    }
    let digest = h.finalize();
    let mut id = String::from(prefix);
    for b in &digest[..16] {
        id.push_str(&format!("{b:02x}"));
    }
    id
}

pub(crate) fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn money(minor: i64, currency: &str) -> Result<Money, ApiError> {
    let c: Currency = currency.parse().map_err(|_| ApiError::internal())?;
    Ok(Money::new(minor, c))
}

#[derive(Serialize)]
struct Home {
    cell: String,
    epoch: u64,
}

#[derive(Serialize)]
struct AccountView {
    account_id: String,
    product: &'static str,
    currency: String,
    status: &'static str,
    home: Home,
}

pub(crate) fn replayed(mut response: Response, repeat: bool) -> Response {
    if repeat {
        response
            .headers_mut()
            .insert("idempotent-replayed", HeaderValue::from_static("true"));
    }
    response
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OpenAccount {
    currency: Currency,
    /// How far below zero the account may go. Defaults to none.
    #[serde(default)]
    overdraft_limit: Option<Money>,
}

/// `POST /v1/accounts`: opens an account for the caller's tenant, homed at this cell.
async fn open_account<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Response, ApiError> {
    let key = idempotency_key(&headers)?;
    let request: OpenAccount =
        serde_json::from_slice(&body).map_err(|e| ApiError::invalid(e.to_string()))?;
    let overdraft = match request.overdraft_limit {
        None => 0,
        Some(m) if m.currency() == request.currency && m.minor() >= 0 => m.minor(),
        Some(_) => {
            return Err(ApiError::invalid(
                "overdraft_limit must be zero or more, in the account's currency",
            ));
        }
    };
    let _ticket = s
        .inner
        .admission
        .enter()
        .map_err(|_| ApiError::home_unavailable("this cell is draining"))?;

    let account_id = derived_id(
        "acc_",
        &["account.open", caller.tenant.as_str(), &caller.name, &key],
    );
    let account: AccountId = account_id.parse().map_err(|_| ApiError::internal())?;
    let hash = hex(&Sha256::digest(
        format!("account.open|{}|{overdraft}", request.currency).as_bytes(),
    ));
    let claim = requests::claim(
        &s.inner.db.get(),
        &s.inner.schema,
        &Request {
            tenant: &caller.tenant,
            principal: &caller.name,
            key: &key,
            kind: Kind::OpenAccount,
            hash: &hash,
            resource: &account_id,
        },
    )
    .await?;
    if claim == Claim::Conflict {
        return Err(ApiError::idempotency_conflict());
    }

    // The control plane says which cell is home and at which epoch. A new account is homed here.
    let epoch = match s.inner.cp.home(&account).await {
        Ok((home, epoch)) if home == s.inner.node => epoch,
        Ok((home, _)) => return Err(ApiError::wrong_home(home.as_str())),
        Err(ControlError::UnknownAccount(_)) => {
            match s.inner.cp.register(&account, &s.inner.node).await {
                Ok(()) | Err(ControlError::AlreadyRegistered(_)) => {}
                Err(e) => return Err(e.into()),
            }
            s.inner.cp.home(&account).await?.1
        }
        Err(e) => return Err(e.into()),
    };
    accounts::open(
        &s.inner.db.get(),
        &s.inner.schema,
        &NewAccount {
            tenant: caller.tenant.clone(),
            account: account.clone(),
            currency: request.currency,
            overdraft_limit: overdraft,
            home: s.inner.node.to_string(),
            epoch: epoch.0 as i64,
        },
    )
    .await?;

    let view = AccountView {
        account_id,
        product: "unassigned",
        currency: request.currency.to_string(),
        status: "open",
        home: Home {
            cell: s.inner.node.to_string(),
            epoch: epoch.0,
        },
    };
    Ok(replayed(
        (StatusCode::CREATED, Json(view)).into_response(),
        matches!(claim, Claim::Repeat { .. }),
    ))
}

/// Finds the caller's account at this cell and confirms this cell may serve it. Another tenant's
/// account, and one that does not exist, are the same answer.
async fn serve<C: ControlPlane + 'static>(
    s: &AppState<C>,
    tenant: &TenantId,
    raw: &str,
) -> Result<(AccountId, accounts::AccountRecord, u64), ApiError> {
    let account: AccountId = raw.parse().map_err(|_| ApiError::not_found())?;
    let record = accounts::get(&s.inner.db.get(), &s.inner.schema, tenant, &account)
        .await?
        .ok_or_else(ApiError::not_found)?;
    let epoch = s.inner.guard.check(&*s.inner.cp, &account).await?;
    Ok((account, record, epoch.0))
}

pub(crate) struct ListQuery {
    pub(crate) limit: Option<i64>,
    pub(crate) cursor: Option<String>,
}

/// Decodes the percent escapes in one query value (K-32), so `14%3A30%3A00Z` is read as `14:30:00Z`.
/// A `%` that is not followed by two hex digits, bytes that are not valid UTF-8 once decoded, and a
/// decoded control character are each refused. A `+` stays a plus: it is not a space here, and a time
/// zone offset is written `%2B`. A value with no `%` comes back as it was.
pub(crate) fn percent_decode(value: &str) -> Result<String, ApiError> {
    if !value.contains('%') {
        if value.chars().any(char::is_control) {
            return Err(ApiError::invalid("a query value holds a control character"));
        }
        return Ok(value.to_owned());
    }
    let bytes = value.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            let pair = bytes
                .get(i + 1..i + 3)
                .filter(|p| p.iter().all(u8::is_ascii_hexdigit));
            let Some(pair) = pair else {
                return Err(ApiError::invalid("a query value has a bad percent escape"));
            };
            // Two hex digits, so this cannot fail.
            let byte =
                u8::from_str_radix(std::str::from_utf8(pair).unwrap_or("00"), 16).unwrap_or(0);
            out.push(byte);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    let text = String::from_utf8(out)
        .map_err(|_| ApiError::invalid("a query value is not valid UTF-8 once decoded"))?;
    if text.chars().any(char::is_control) {
        return Err(ApiError::invalid("a query value holds a control character"));
    }
    Ok(text)
}

/// Reads `limit` and `cursor` from the query string. Values are percent-decoded first (K-32). Any
/// other name, or a name given twice, is refused.
pub(crate) fn parse_list_query(raw: Option<&str>) -> Result<ListQuery, ApiError> {
    let mut q = ListQuery {
        limit: None,
        cursor: None,
    };
    for pair in raw.unwrap_or("").split('&').filter(|p| !p.is_empty()) {
        let (name, value) = pair.split_once('=').unwrap_or((pair, ""));
        let decoded = percent_decode(value)?;
        let value = decoded.as_str();
        match name {
            "limit" if q.limit.is_none() => {
                q.limit = Some(
                    value
                        .parse()
                        .map_err(|_| ApiError::invalid("limit must be a whole number"))?,
                );
            }
            "cursor" if q.cursor.is_none() => q.cursor = Some(value.to_owned()),
            _ => {
                return Err(ApiError::invalid(
                    "the query may hold limit and cursor, once each",
                ));
            }
        }
    }
    Ok(q)
}

/// How far this cell's copy of an account has got: the highest entry it holds.
#[derive(Serialize)]
struct Position {
    epoch: i64,
    seq: i64,
}

#[derive(Serialize)]
struct ListedAccount {
    #[serde(flatten)]
    account: AccountView,
    /// Absent until the cell holds a first entry for the account.
    #[serde(skip_serializing_if = "Option::is_none")]
    position: Option<Position>,
}

#[derive(Serialize)]
struct AccountList {
    accounts: Vec<ListedAccount>,
    /// Pass this as `cursor` for the next page. Absent on the last page.
    #[serde(skip_serializing_if = "Option::is_none")]
    next_cursor: Option<String>,
}

pub(crate) const DEFAULT_PAGE: i64 = 50;
pub(crate) const MAX_PAGE: i64 = 200;

/// A cursor says where the last page ended. It is the creation time and the account id, in hex so
/// that a caller treats it as opaque.
fn encode_cursor(c: &AccountCursor) -> String {
    hex(format!("{}:{}", c.created_micros, c.account).as_bytes())
}

/// Hex back to text, for a cursor. `None` for anything that is not hex of reasonable length.
pub(crate) fn unhex(text: &str) -> Option<String> {
    if text.is_empty() || !text.len().is_multiple_of(2) || text.len() > 200 || !text.is_ascii() {
        return None;
    }
    let bytes: Option<Vec<u8>> = (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).ok())
        .collect();
    String::from_utf8(bytes?).ok()
}

fn decode_cursor(text: &str) -> Option<AccountCursor> {
    let decoded = unhex(text)?;
    let (micros, account) = decoded.split_once(':')?;
    let account: AccountId = account.parse().ok()?;
    Some(AccountCursor {
        created_micros: micros.parse().ok()?,
        account: account.to_string(),
    })
}

/// `GET /v1/accounts`: the caller's accounts that this cell holds, a page at a time. Each says
/// which cell is home and at which epoch, as the control plane has it now. The answer is as of
/// the time in `Ledger-As-Of`. Each account also says how far this cell's copy has got (`position`).
/// There is no `Ledger-Watermark` header, because that names one account's position and a list has
/// many, and the kernel has no position for a whole cell.
async fn list_accounts<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    RawQuery(raw): RawQuery,
) -> Result<Response, ApiError> {
    let query = parse_list_query(raw.as_deref())?;
    let limit = match query.limit {
        None => DEFAULT_PAGE,
        Some(n) if (1..=MAX_PAGE).contains(&n) => n,
        Some(_) => {
            return Err(ApiError::invalid(format!(
                "limit must be from 1 to {MAX_PAGE}"
            )));
        }
    };
    let after = match query.cursor.as_deref() {
        None => None,
        Some(text) => {
            Some(decode_cursor(text).ok_or_else(|| ApiError::invalid("the cursor is not valid"))?)
        }
    };
    let mut rows = accounts::list(
        &s.inner.db.get(),
        &s.inner.schema,
        &caller.tenant,
        after.as_ref(),
        limit + 1,
    )
    .await?;
    let more = rows.len() as i64 > limit;
    rows.truncate(limit as usize);
    let next_cursor = if more {
        rows.last().map(|r| {
            encode_cursor(&AccountCursor {
                created_micros: r.created_micros,
                account: r.account.clone(),
            })
        })
    } else {
        None
    };
    let mut accounts = Vec::with_capacity(rows.len());
    for row in rows {
        let id: AccountId = row.account.parse().map_err(|_| ApiError::internal())?;
        match s.inner.cp.home(&id).await {
            Ok((home, epoch)) => accounts.push(ListedAccount {
                account: AccountView {
                    account_id: row.account,
                    product: "unassigned",
                    currency: row.currency,
                    status: "open",
                    home: Home {
                        cell: home.to_string(),
                        epoch: epoch.0,
                    },
                },
                position: row.position.map(|(epoch, seq)| Position { epoch, seq }),
            }),
            // Held here but not known to the control plane: not an account anyone can use.
            Err(ControlError::UnknownAccount(_)) => {}
            Err(e) => return Err(e.into()),
        }
    }
    let mut response = Json(AccountList {
        accounts,
        next_cursor,
    })
    .into_response();
    if let Ok(now) = HeaderValue::from_str(&as_of_now()) {
        response.headers_mut().insert("ledger-as-of", now);
    }
    Ok(response)
}

/// The cursor of an entries page: the (epoch, sequence) the page ended at, in hex so a caller
/// treats it as opaque.
fn encode_entry_cursor(c: &EntryCursor) -> String {
    hex(format!("{}:{}", c.epoch, c.seq).as_bytes())
}

fn decode_entry_cursor(text: &str) -> Option<EntryCursor> {
    let decoded = unhex(text)?;
    let (epoch, seq) = decoded.split_once(':')?;
    let (epoch, seq): (i64, i64) = (epoch.parse().ok()?, seq.parse().ok()?);
    (epoch >= 1 && seq >= 1).then_some(EntryCursor { epoch, seq })
}

/// Only `YYYY-MM-DDTHH:MM:SS`, an optional fraction of up to six digits, and `Z`. Anything else is
/// refused, so a time that reaches the database always parses there.
fn valid_utc_time(t: &str) -> bool {
    let b = t.as_bytes();
    if !t.is_ascii() || b.len() < 20 || b.len() > 27 || b[b.len() - 1] != b'Z' {
        return false;
    }
    let separators = [
        (4usize, b'-'),
        (7, b'-'),
        (10, b'T'),
        (13, b':'),
        (16, b':'),
    ]
    .iter()
    .all(|(i, c)| b[*i] == *c);
    let digits = [0usize, 1, 2, 3, 5, 6, 8, 9, 11, 12, 14, 15, 17, 18]
        .iter()
        .all(|i| b[*i].is_ascii_digit());
    let tail = &t[19..t.len() - 1];
    let fraction = tail.is_empty()
        || (tail.starts_with('.')
            && (2..=7).contains(&tail.len())
            && tail[1..].bytes().all(|c| c.is_ascii_digit()));
    if !(separators && digits && fraction) {
        return false;
    }
    let num = |a: usize, z: usize| t[a..z].parse::<u32>().unwrap_or(99);
    (1..=12).contains(&num(5, 7))
        && (1..=31).contains(&num(8, 10))
        && num(11, 13) <= 23
        && num(14, 16) <= 59
        && num(17, 19) <= 59
}

struct EntriesQuery {
    pub(crate) limit: Option<i64>,
    pub(crate) cursor: Option<String>,
    posted_from: Option<String>,
    posted_to: Option<String>,
}

fn parse_entries_query(raw: Option<&str>) -> Result<EntriesQuery, ApiError> {
    let mut q = EntriesQuery {
        limit: None,
        cursor: None,
        posted_from: None,
        posted_to: None,
    };
    for pair in raw.unwrap_or("").split('&').filter(|p| !p.is_empty()) {
        let (name, value) = pair.split_once('=').unwrap_or((pair, ""));
        let decoded = percent_decode(value)?;
        let value = decoded.as_str();
        let slot = match name {
            "limit" if q.limit.is_none() => {
                q.limit = Some(
                    value
                        .parse()
                        .map_err(|_| ApiError::invalid("limit must be a whole number"))?,
                );
                continue;
            }
            "cursor" => &mut q.cursor,
            "posted_from" => &mut q.posted_from,
            "posted_to" => &mut q.posted_to,
            _ => {
                return Err(ApiError::invalid(
                    "the query may hold limit, cursor, posted_from and posted_to, once each",
                ));
            }
        };
        if name != "cursor" && !valid_utc_time(value) {
            return Err(ApiError::invalid(
                "posted_from and posted_to are times such as 2026-12-09T14:30:00Z",
            ));
        }
        if slot.replace(value.to_owned()).is_some() {
            return Err(ApiError::invalid(
                "the query may hold limit, cursor, posted_from and posted_to, once each",
            ));
        }
    }
    Ok(q)
}

#[derive(Serialize)]
struct EntryView {
    entry_id: String,
    journal_id: String,
    account_id: String,
    epoch: i64,
    seq: i64,
    side: String,
    amount: Money,
    posted_at: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    value_date: Option<String>,
}

#[derive(Serialize)]
struct EntryPageView {
    items: Vec<EntryView>,
    /// Pass this as `cursor` for the next page. Absent on the last page.
    #[serde(skip_serializing_if = "Option::is_none")]
    next_cursor: Option<String>,
}

/// `GET /v1/accounts/{id}/entries`: the account's entries in (epoch, sequence) order, a page at a
/// time, from the account's home. The cursor is a position, so a page never skips or repeats an
/// entry that survives a failover. An entry a fence voided is not shown. `Ledger-Watermark` is the
/// highest position the home holds for the account.
async fn get_entries<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    WasForwarded(was_forwarded): WasForwarded,
    Path(raw): Path<String>,
    RawQuery(raw_query): RawQuery,
) -> Result<Response, ApiError> {
    let query = parse_entries_query(raw_query.as_deref())?;
    let limit = match query.limit {
        None => DEFAULT_PAGE,
        Some(n) if (1..=MAX_PAGE).contains(&n) => n,
        Some(_) => {
            return Err(ApiError::invalid(format!(
                "limit must be from 1 to {MAX_PAGE}"
            )));
        }
    };
    let after = match query.cursor.as_deref() {
        None => None,
        Some(text) => Some(
            decode_entry_cursor(text)
                .ok_or_else(|| ApiError::invalid("the cursor is not valid"))?,
        ),
    };
    let mut path = format!("/v1/accounts/{raw}/entries");
    if let Some(q) = raw_query.as_deref().filter(|q| !q.is_empty()) {
        path.push('?');
        path.push_str(q);
    }
    if let Some(reply) =
        forward_if_elsewhere(&s, &caller, was_forwarded, &raw, "GET", &path, None, None).await?
    {
        return Ok(reply);
    }
    let (account, record, epoch) = serve(&s, &caller.tenant, &raw).await?;
    let mut page = entries::page(
        &s.inner.db.get(),
        &s.inner.schema,
        &caller.tenant,
        &account,
        entries::EntryFilter {
            after,
            posted_from: query.posted_from.as_deref(),
            posted_to: query.posted_to.as_deref(),
        },
        limit + 1,
    )
    .await?;
    let more = page.rows.len() as i64 > limit;
    page.rows.truncate(limit as usize);
    let next_cursor = if more {
        page.rows.last().map(|r| {
            encode_entry_cursor(&EntryCursor {
                epoch: r.epoch,
                seq: r.seq,
            })
        })
    } else {
        None
    };
    let mut items = Vec::with_capacity(page.rows.len());
    for r in page.rows {
        items.push(EntryView {
            entry_id: r.entry,
            journal_id: r.journal,
            account_id: r.account,
            epoch: r.epoch,
            seq: r.seq,
            side: r.side,
            amount: money(r.amount, &record.currency)?,
            posted_at: r.posted_at,
            value_date: r.value_date,
        });
    }
    let (w_epoch, w_seq) = page.high_water.unwrap_or((epoch as i64, 0));
    let mut response = Json(EntryPageView { items, next_cursor }).into_response();
    let h = response.headers_mut();
    if let Ok(v) = HeaderValue::from_str(&format!("{};{w_epoch};{w_seq}", s.inner.node)) {
        h.insert("ledger-watermark", v);
    }
    if let Ok(v) = HeaderValue::from_str(&as_of_now()) {
        h.insert("ledger-as-of", v);
    }
    Ok(response)
}

#[derive(Serialize)]
struct JournalLegView {
    account_id: String,
    side: String,
    amount: Money,
}

#[derive(Serialize)]
struct JournalView {
    journal_id: String,
    #[serde(rename = "type")]
    kind: String,
    state: String,
    value_date: String,
    posted_at: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    command_id: Option<String>,
    /// The cell that served this read. A journal across cells has the legs on its side here.
    held_at: String,
    entries: Vec<JournalLegView>,
}

/// `GET /v1/journals/{id}`: a journal and the legs the serving cell holds for it. No personal
/// data. A journal of another tenant is the same `404` as one that does not exist. It carries
/// `Ledger-As-Of` and no watermark, because its legs sit on different accounts.
async fn get_journal<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    Path(raw): Path<String>,
) -> Result<Response, ApiError> {
    let id: ledger_core::JournalId = raw.parse().map_err(|_| ApiError::not_found_of("journal"))?;
    let journal = entries::journal(&s.inner.db.get(), &s.inner.schema, &caller.tenant, &id)
        .await?
        .ok_or_else(|| ApiError::not_found_of("journal"))?;
    let mut legs = Vec::with_capacity(journal.legs.len());
    for l in journal.legs {
        legs.push(JournalLegView {
            account_id: l.account,
            side: l.side,
            amount: money(l.amount, &l.currency)?,
        });
    }
    let mut response = Json(JournalView {
        journal_id: journal.journal,
        kind: journal.kind,
        state: journal.state,
        value_date: journal.effective_date,
        posted_at: journal.posted_at,
        command_id: journal.command,
        held_at: s.inner.node.to_string(),
        entries: legs,
    })
    .into_response();
    if let Ok(v) = HeaderValue::from_str(&as_of_now()) {
        response.headers_mut().insert("ledger-as-of", v);
    }
    Ok(response)
}

/// The time now, as RFC 3339 in UTC to the second.
pub(crate) fn as_of_now() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs()) as i64;
    let (days, rem) = (secs.div_euclid(86_400), secs.rem_euclid(86_400));
    // Civil date from days since 1970-01-01 (Howard Hinnant's algorithm).
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z",
        rem / 3_600,
        rem % 3_600 / 60,
        rem % 60
    )
}

/// `GET /v1/accounts/{id}`.
async fn get_account<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    WasForwarded(was_forwarded): WasForwarded,
    Path(raw): Path<String>,
) -> Result<Response, ApiError> {
    let path = format!("/v1/accounts/{raw}");
    if let Some(reply) =
        forward_if_elsewhere(&s, &caller, was_forwarded, &raw, "GET", &path, None, None).await?
    {
        return Ok(reply);
    }
    let (account, record, epoch) = serve(&s, &caller.tenant, &raw).await?;
    Ok(Json(AccountView {
        account_id: account.to_string(),
        product: "unassigned",
        currency: record.currency,
        status: "open",
        home: Home {
            cell: s.inner.node.to_string(),
            epoch,
        },
    })
    .into_response())
}

#[derive(Serialize)]
struct Balances {
    account_id: String,
    posted: Money,
    held: Money,
    available: Money,
    arranged_overdraft: Money,
}

/// `GET /v1/accounts/{id}/balances`: posted, held and available, all at this cell now.
async fn get_balances<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    WasForwarded(was_forwarded): WasForwarded,
    Path(raw): Path<String>,
) -> Result<Response, ApiError> {
    let path = format!("/v1/accounts/{raw}/balances");
    if let Some(reply) =
        forward_if_elsewhere(&s, &caller, was_forwarded, &raw, "GET", &path, None, None).await?
    {
        return Ok(reply);
    }
    let (account, record, _) = serve(&s, &caller.tenant, &raw).await?;
    let available =
        holds::available(&s.inner.db.get(), &s.inner.schema, &caller.tenant, &account).await?;
    // Available is posted, less holds, plus the overdraft, so what is held is what is left over.
    let held = record.balance + record.overdraft_limit - available;
    Ok(Json(Balances {
        account_id: account.to_string(),
        posted: money(record.balance, &record.currency)?,
        held: money(held, &record.currency)?,
        available: money(available, &record.currency)?,
        arranged_overdraft: money(record.overdraft_limit, &record.currency)?,
    })
    .into_response())
}

#[derive(Serialize)]
struct Health {
    cell: String,
    status: &'static str,
    accounts_homed: usize,
    leases_held: usize,
    draining: bool,
}

/// `GET /healthz`: whether this cell holds the leases for the accounts homed here. Counts only.
/// Not an authenticated call, so it says nothing about any tenant.
async fn healthz<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
) -> (StatusCode, Json<Health>) {
    let draining = s.inner.admission.is_draining();
    let health = |status, homed, held| Health {
        cell: s.inner.node.to_string(),
        status,
        accounts_homed: homed,
        leases_held: held,
        draining,
    };
    let homed = match s.inner.cp.homed_at(&s.inner.node).await {
        Ok(a) => a,
        Err(_) => {
            return (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(health("control_plane_unavailable", 0, 0)),
            );
        }
    };
    let mut held = 0;
    for account in &homed {
        if s.inner.guard.check(&*s.inner.cp, account).await.is_ok() {
            held += 1;
        }
    }
    if held == homed.len() && !draining {
        (StatusCode::OK, Json(health("ok", homed.len(), held)))
    } else {
        (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(health(
                if draining {
                    "draining"
                } else {
                    "leases_missing"
                },
                homed.len(),
                held,
            )),
        )
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewTransfer {
    payer_account_id: String,
    payee_account_id: String,
    amount: Money,
}

#[derive(Serialize)]
struct Watermark {
    cell: String,
    watermark: i64,
}

#[derive(Serialize)]
struct TransferView {
    journal_id: String,
    status: &'static str,
    payer_account_id: String,
    payee_account_id: String,
    amount: Money,
    watermarks: Vec<Watermark>,
    /// True when the same request had been made before and nothing new was written.
    replayed: bool,
}

/// `POST /v1/transfers`: moves an amount between two of the caller's accounts. The payer's
/// account must be homed at this cell; the payee's may be homed anywhere.
async fn post_transfer<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    WasForwarded(was_forwarded): WasForwarded,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Response, ApiError> {
    let key = idempotency_key(&headers)?;
    let request: NewTransfer =
        serde_json::from_slice(&body).map_err(|e| ApiError::invalid(e.to_string()))?;
    // A payer homed at another cell: that cell takes the transfer, claims the key and posts it, so
    // the key is used once, at the cell that owns the payer.
    if let Some(reply) = forward_if_elsewhere(
        &s,
        &caller,
        was_forwarded,
        &request.payer_account_id,
        "POST",
        "/v1/transfers",
        Some(&key),
        serde_json::from_slice::<Value>(&body).ok().as_ref(),
    )
    .await?
    {
        return Ok(reply);
    }
    let payer: AccountId = request
        .payer_account_id
        .parse()
        .map_err(|_| ApiError::not_found())?;
    let payee: AccountId = request
        .payee_account_id
        .parse()
        .map_err(|_| ApiError::not_found())?;
    if request.amount.minor() <= 0 {
        return Err(ApiError::invalid("the amount must be positive"));
    }
    if payer == payee {
        return Err(ApiError::invalid("the payer and the payee must differ"));
    }
    let _ticket = s
        .inner
        .admission
        .enter()
        .map_err(|_| ApiError::home_unavailable("this cell is draining"))?;

    let journal_id = derived_id(
        "jr_",
        &["transfer", caller.tenant.as_str(), &caller.name, &key],
    );
    let journal: JournalId = journal_id.parse().map_err(|_| ApiError::internal())?;
    let hash = hex(&Sha256::digest(
        format!(
            "transfer|{payer}|{payee}|{}|{}",
            request.amount.minor(),
            request.amount.currency()
        )
        .as_bytes(),
    ));
    let claim_request = Request {
        tenant: &caller.tenant,
        principal: &caller.name,
        key: &key,
        kind: Kind::Transfer,
        hash: &hash,
        resource: &journal_id,
    };
    let claim = requests::claim(&s.inner.db.get(), &s.inner.schema, &claim_request).await?;
    if claim == Claim::Conflict {
        return Err(ApiError::idempotency_conflict());
    }

    let mut wrote = false;
    let result = run_transfer(
        &s,
        &caller,
        &journal,
        &payer,
        &payee,
        request.amount,
        &mut wrote,
    )
    .await;
    let watermarks = match result {
        Ok(w) => w,
        Err(e) => {
            // A decline before anything was written gives the key back. A failure after the first
            // half was written keeps it, so a retry finishes the transfer exactly once.
            if !wrote {
                let _ = requests::release(&s.inner.db.get(), &s.inner.schema, &claim_request).await;
            }
            return Err(e);
        }
    };
    let repeat = matches!(claim, Claim::Repeat { .. }) || watermarks.1;
    let view = TransferView {
        journal_id,
        status: "posted",
        payer_account_id: payer.to_string(),
        payee_account_id: payee.to_string(),
        amount: request.amount,
        watermarks: watermarks.0,
        replayed: repeat,
    };
    Ok(replayed(
        (StatusCode::CREATED, Json(view)).into_response(),
        repeat,
    ))
}

/// Does the posting. Returns the watermark at each cell touched, and whether every step had
/// already been done. `wrote` says whether anything reached a ledger before a failure.
async fn run_transfer<C: ControlPlane + 'static>(
    s: &AppState<C>,
    caller: &Principal,
    journal: &JournalId,
    payer: &AccountId,
    payee: &AccountId,
    amount: Money,
    wrote: &mut bool,
) -> Result<(Vec<Watermark>, bool), ApiError> {
    let i = &s.inner;
    let currency = amount.currency().to_string();
    let Some(payer_record) = accounts::get(&i.db.get(), &i.schema, &caller.tenant, payer).await?
    else {
        return Err(payer_elsewhere(s, &caller.tenant, payer).await);
    };
    if payer_record.currency != currency {
        return Err(ApiError::invalid(
            "the amount is not in the payer's currency",
        ));
    }
    let payer_epoch = i.guard.check(&*i.cp, payer).await?;

    let (payee_home, _) = match i.cp.home(payee).await {
        Ok(h) => h,
        Err(ControlError::UnknownAccount(_)) => return Err(ApiError::not_found()),
        Err(e) => return Err(e.into()),
    };

    if payee_home == i.node {
        let payee_record = accounts::get(&i.db.get(), &i.schema, &caller.tenant, payee)
            .await?
            .ok_or_else(ApiError::not_found)?;
        if payee_record.currency != currency {
            return Err(ApiError::invalid(
                "the payee's account is in another currency",
            ));
        }
        let payee_epoch = i.guard.check(&*i.cp, payee).await?;
        let step = same_cell::post(
            &i.db.get(),
            &i.schema,
            &SameCell {
                tenant: caller.tenant.clone(),
                journal: journal.clone(),
                actor: caller.name.clone(),
                payer: payer.clone(),
                payee: payee.clone(),
                amount,
                cell: i.node.to_string(),
                payer_epoch: payer_epoch.0 as i64,
                payee_epoch: payee_epoch.0 as i64,
            },
        )
        .await?;
        return Ok((
            vec![Watermark {
                cell: i.node.to_string(),
                watermark: step.watermark,
            }],
            step.replayed,
        ));
    }

    // The payee is homed at another cell. Ask that cell's service to check the payee first, so
    // nothing is written here unless the second half can be done.
    let peers = i.peers.get();
    let peer = peers
        .get(payee_home.as_str())
        .ok_or_else(|| ApiError::home_unavailable("this cell has no route to the payee's cell"))?;
    let pair = in_transit_pair(
        &caller.tenant,
        i.node.as_str(),
        payee_home.as_str(),
        &currency,
    )?;
    ensure_prepared(i, &pair, i.node.as_str()).await?;
    peer_call(
        peer,
        "POST",
        "/internal/v1/transfers/prepare",
        &caller.tenant,
        Some(json!({
            "journal_id": journal.to_string(),
            "payee_account_id": payee.to_string(),
            "amount": amount,
        })),
    )
    .await?;

    let t = cross_cell::Transfer {
        tenant: caller.tenant.clone(),
        journal: journal.clone(),
        actor: caller.name.clone(),
        payer: payer.clone(),
        payee: payee.clone(),
        sending: pair.sending.clone(),
        receiving: pair.receiving.clone(),
        amount,
        payer_cell: pair.from_cell.clone(),
        payee_cell: pair.to_cell.clone(),
        payer_epoch: payer_epoch.0 as i64,
        sending_epoch: 1,
        receiving_epoch: 1,
        payee_epoch: 0,
    };
    let sent = cross_cell::send(&i.db.get(), &i.schema, &t).await?;
    *wrote = true;
    let received = peer_call(
        peer,
        "POST",
        "/internal/v1/transfers/receive",
        &caller.tenant,
        Some(json!({
            "journal_id": journal.to_string(),
            "payer_account_id": payer.to_string(),
            "payee_account_id": payee.to_string(),
            "amount": amount,
        })),
    )
    .await?;
    cross_cell::settle(&i.db.get(), &i.schema, &caller.tenant, journal).await?;
    let their_watermark = received["watermark"]
        .as_i64()
        .ok_or_else(ApiError::internal)?;
    let their_replay = received["replayed"].as_bool().unwrap_or(false);
    Ok((
        vec![
            Watermark {
                cell: pair.from_cell,
                watermark: sent.watermark,
            },
            Watermark {
                cell: pair.to_cell,
                watermark: their_watermark,
            },
        ],
        sent.replayed && their_replay,
    ))
}

/// The in-transit accounts for an ordered pair of cells and a currency. Ids are derived, so both
/// cells name the same accounts without asking each other.
pub(crate) fn in_transit_pair(
    tenant: &TenantId,
    from: &str,
    to: &str,
    currency: &str,
) -> Result<Pair, ApiError> {
    let id = |side: &str| -> Result<AccountId, ApiError> {
        derived_id(
            "acc_",
            &["in-transit", side, tenant.as_str(), from, to, currency],
        )
        .parse()
        .map_err(|_| ApiError::internal())
    };
    Ok(Pair {
        tenant: tenant.clone(),
        from_cell: from.to_owned(),
        to_cell: to.to_owned(),
        currency: currency.to_owned(),
        sending: id("send")?,
        receiving: id("recv")?,
    })
}

/// Makes this cell ready to carry value for the pair, once per pair for the life of the process.
/// `here` is this cell. It only ever touches this cell's own database.
pub(crate) async fn ensure_prepared<C>(
    i: &Inner<C>,
    pair: &Pair,
    here: &str,
) -> Result<(), ApiError> {
    let marker = (
        pair.tenant.to_string(),
        pair.from_cell.clone(),
        pair.to_cell.clone(),
        pair.currency.clone(),
    );
    let known = i
        .prepared
        .lock()
        .map(|p| p.contains(&marker))
        .unwrap_or(false);
    if !known {
        cross_cell::prepare(&i.db.get(), &i.schema, pair, here).await?;
        if let Ok(mut p) = i.prepared.lock() {
            p.insert(marker);
        }
    }
    Ok(())
}

/// Calls a peer and turns what comes back into this cell's own errors. A peer that does not answer
/// is `home_unavailable`, which the caller may retry with the same key.
pub(crate) async fn peer_call(
    peer: &PeerClient,
    method: &str,
    path: &str,
    tenant: &TenantId,
    body: Option<Value>,
) -> Result<Value, ApiError> {
    let (status, answer) = match peer.call(method, path, tenant, body.as_ref()).await {
        Ok(r) => r,
        Err(PeerError::Unreachable(_)) => {
            return Err(ApiError::home_unavailable(
                "the payee's cell did not answer",
            ));
        }
    };
    if status.is_success() {
        return Ok(answer);
    }
    Err(match status {
        StatusCode::NOT_FOUND => ApiError::not_found(),
        StatusCode::BAD_REQUEST => ApiError::invalid(
            answer["detail"]
                .as_str()
                .unwrap_or("the payee's cell refused the transfer")
                .to_owned(),
        ),
        StatusCode::MISDIRECTED_REQUEST => match answer["home"].as_str() {
            Some(home) => ApiError::wrong_home(home),
            None => ApiError::home_unavailable("the payee's cell is not home for the payee"),
        },
        _ => ApiError::home_unavailable("the payee's cell could not complete the transfer"),
    })
}

/// D-30: the account is not at this cell but is homed at one this cell can call. Sends the request
/// there and returns that cell's reply as it came, with its status, its `Idempotent-Replayed` mark
/// and its `Retry-After`. None means this request is not to be sent on: forwarding is off, this
/// request was itself sent on, the account is here, its home is unknown or is this cell, or there
/// is no way to call the home. Those all go on as they did before, so nothing new is said about an
/// account that is not the caller's. If the home does not answer, the reply is `home_unavailable`,
/// which the caller may retry with the same key.
#[allow(clippy::too_many_arguments)]
async fn forward_if_elsewhere<C: ControlPlane + 'static>(
    s: &AppState<C>,
    caller: &Principal,
    was_forwarded: bool,
    raw_account: &str,
    method: &str,
    path: &str,
    key: Option<&str>,
    body: Option<&Value>,
) -> Result<Option<Response>, ApiError> {
    let i = &s.inner;
    if !i.forwarding || was_forwarded {
        return Ok(None);
    }
    let Ok(account) = raw_account.parse::<AccountId>() else {
        return Ok(None);
    };
    if accounts::get(&i.db.get(), &i.schema, &caller.tenant, &account)
        .await?
        .is_some()
    {
        return Ok(None);
    }
    let Ok((home, _)) = i.cp.home(&account).await else {
        return Ok(None);
    };
    let peers = i.peers.get();
    let Some(peer) = peers.get(home.as_str()).filter(|_| home != i.node) else {
        return Ok(None);
    };
    let _ticket = i
        .admission
        .enter()
        .map_err(|_| ApiError::home_unavailable("this cell is draining"))?;
    let reply = peer
        .forward(&caller.tenant, &caller.name, method, path, key, body)
        .await
        .map_err(|_| ApiError::home_unavailable("the account's home cell did not answer"))?;
    Ok(Some(reply.into_response()))
}

/// The payer is not at this cell. If it is the caller's own account, homed at a cell this one can
/// reach, say where to go; otherwise it is the same answer as an account that does not exist, so
/// another tenant's account is never confirmed.
pub(crate) async fn payer_elsewhere<C: ControlPlane + 'static>(
    s: &AppState<C>,
    tenant: &TenantId,
    payer: &AccountId,
) -> ApiError {
    let i = &s.inner;
    let peers = i.peers.get();
    if let Ok((home, _)) = i.cp.home(payer).await
        && home != i.node
        && let Some(peer) = peers.get(home.as_str())
        && let Ok(_) = peer_call(
            peer,
            "GET",
            &format!("/internal/v1/accounts/{payer}"),
            tenant,
            None,
        )
        .await
    {
        return ApiError::wrong_home(home.as_str());
    }
    ApiError::not_found()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SignIn {
    username: String,
    password: String,
}

/// `POST /v1/sessions`: a username and password for a token that lasts half an hour. It needs no
/// token. It says the same for an unknown user and a wrong password, and nothing it receives is
/// logged or sent back.
async fn sign_in<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    connection: Option<axum::Extension<ConnectInfo<client_addr::Peer>>>,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Response, ApiError> {
    let login = s
        .inner
        .login
        .as_ref()
        .ok_or_else(ApiError::sign_in_not_available)?;
    let request: SignIn = serde_json::from_slice(&body)
        .map_err(|_| ApiError::invalid("send a username and a password, and nothing else"))?;
    // The address is only counted. It is not logged, and it is not sent back.
    let peer = connection.map_or(client_addr::UNKNOWN, |c| c.0.0.0.ip());
    let forwarded: Vec<&str> = headers
        .get_all("x-forwarded-for")
        .iter()
        .filter_map(|v| v.to_str().ok())
        .collect();
    let client = s.inner.trusted_proxies.client(peer, &forwarded);
    let issued = login
        .sign_in(client, &request.username, &request.password)
        .await
        .map_err(|refusal| match refusal {
            Refusal::Refused => ApiError::invalid_credentials(),
            Refusal::Locked => ApiError::too_many_attempts(),
            Refusal::Unavailable => ApiError::home_unavailable("sign-in cannot be done just now"),
        })?;
    let mut response = (
        StatusCode::CREATED,
        Json(json!({
            "token": issued.token,
            "expires_in": issued.expires_in,
            "principal": issued.principal,
        })),
    )
        .into_response();
    response
        .headers_mut()
        .insert("cache-control", HeaderValue::from_static("no-store"));
    Ok(response)
}

/// `POST /v1/sessions:end`: ends the token that was sent. A token that was not made by a sign-in
/// is left as it is. It answers the same either way.
async fn sign_out<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(_): Caller,
    headers: HeaderMap,
) -> StatusCode {
    if let (Some(login), Some(token)) = (
        s.inner.login.as_ref(),
        headers
            .get(AUTHORIZATION)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer ")),
    ) {
        login.sign_out(token);
    }
    StatusCode::NO_CONTENT
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn percent_escapes_in_a_query_value_are_decoded() {
        let plain = "2026-12-09T14:30:00Z";
        assert_eq!(percent_decode(plain).unwrap(), plain);
        assert_eq!(percent_decode("2026-12-09T14%3A30%3A00Z").unwrap(), plain);
        assert_eq!(percent_decode("2026-12-09T14%3a30%3a00Z").unwrap(), plain);
        assert_eq!(percent_decode("%32").unwrap(), "2");
        assert_eq!(percent_decode("%2B01%3A00").unwrap(), "+01:00");
        // A plus is a plus, not a space, and a value with no escape is unchanged.
        assert_eq!(percent_decode("a+b").unwrap(), "a+b");
        assert_eq!(percent_decode("").unwrap(), "");
        // Multi-byte text decodes as UTF-8.
        assert_eq!(percent_decode("%C3%A9").unwrap(), "é");
    }

    #[test]
    fn a_bad_escape_bad_utf8_or_a_control_character_is_refused() {
        for bad in [
            "%",
            "%2",
            "%zz",
            "%2g",
            "a%",
            "a%4",
            "%%41",
            "%41%", // malformed escapes
            "%ff",
            "%C3",
            "%80%80",
            "%C3%28", // not UTF-8 once decoded
            "%00",
            "%0A",
            "%0d",
            "%1F",
            "%7F",
            "a%09b", // decoded control characters
            "a\u{7}b",
            "line\nbreak", // an undecoded control character
        ] {
            assert!(percent_decode(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn the_list_query_decodes_limit_and_cursor_and_still_refuses_what_it_did() {
        let q = parse_list_query(Some("limit=%35&cursor=%61b")).unwrap();
        assert_eq!((q.limit, q.cursor.as_deref()), (Some(5), Some("ab")));
        for bad in [
            "limit=%3",
            "limit=%zz",
            "cursor=%ff",
            "cursor=%00",
            "limit=%2D1x",
            "limit=1&limit=%32",
            "%6Ffset=1",
        ] {
            assert!(parse_list_query(Some(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn the_entries_query_reads_an_encoded_time_the_same_as_a_plain_one() {
        let plain = parse_entries_query(Some(
            "posted_from=2026-12-09T14:30:00Z&posted_to=2026-12-09T15:00:00.5Z",
        ))
        .unwrap();
        let coded = parse_entries_query(Some(
            "posted_from=2026-12-09T14%3A30%3A00Z&posted_to=2026-12-09T15%3A00%3A00.5Z",
        ))
        .unwrap();
        assert_eq!(plain.posted_from, coded.posted_from);
        assert_eq!(plain.posted_to, coded.posted_to);
        assert_eq!(coded.posted_from.as_deref(), Some("2026-12-09T14:30:00Z"));
        for bad in [
            "posted_from=2026-12-09T14%3A30", // decodes to something that is not a time
            "posted_from=2026-12-09T14:30:00%2B01:00", // an offset is not Z
            "posted_from=2026-12-09T14%3",    // a malformed escape
            "posted_from=2026-12-09T14%3A30%3A00%FF", // not UTF-8 once decoded
            "posted_to=2026-12-09T14%3A30%3A00Z%00", // a decoded control character
            "cursor=%0A",
            "limit=%31&limit=%32",
        ] {
            assert!(parse_entries_query(Some(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_cursor_round_trips_and_junk_is_refused() {
        let c = AccountCursor {
            created_micros: 1_765_000_000_123_456,
            account: "acc_0123456789abcdef".to_owned(),
        };
        assert_eq!(decode_cursor(&encode_cursor(&c)), Some(c));
        for bad in [
            "",
            "zz",
            "abc",
            "313a",
            &"61".repeat(150),
            // Valid hex and text, but the account part is not an account id.
            &hex(b"1:not-an-account"),
            &hex(b"x:acc_0123456789abcdef"),
        ] {
            assert_eq!(decode_cursor(bad), None, "{bad}");
        }
    }

    #[test]
    fn the_query_holds_limit_and_cursor_once_each() {
        let q = parse_list_query(Some("limit=5&cursor=ab")).unwrap();
        assert_eq!((q.limit, q.cursor.as_deref()), (Some(5), Some("ab")));
        let q = parse_list_query(None).unwrap();
        assert_eq!((q.limit, q.cursor), (None, None));
        for bad in ["limit=x", "limit=1&limit=2", "page=2", "cursor=a&cursor=b"] {
            assert!(parse_list_query(Some(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn an_entry_cursor_round_trips_and_junk_is_refused() {
        let c = EntryCursor { epoch: 3, seq: 41 };
        assert_eq!(decode_entry_cursor(&encode_entry_cursor(&c)), Some(c));
        for bad in [
            "",
            "zz",
            &hex(b"0:1"),
            &hex(b"1:0"),
            &hex(b"-1:5"),
            &hex(b"1"),
            &hex(b"a:b"),
        ] {
            assert_eq!(decode_entry_cursor(bad), None, "{bad}");
        }
    }

    #[test]
    fn only_utc_times_in_one_shape_are_taken() {
        for good in [
            "2026-12-09T14:30:00Z",
            "2026-12-09T14:30:00.5Z",
            "2026-12-09T14:30:00.123456Z",
        ] {
            assert!(valid_utc_time(good), "{good}");
        }
        for bad in [
            "",
            "2026-12-09",
            "2026-12-09T14:30:00",
            "2026-12-09T14:30:00+01:00",
            "2026-12-09 14:30:00Z",
            "2026-13-09T14:30:00Z",
            "2026-12-32T14:30:00Z",
            "2026-12-09T24:30:00Z",
            "2026-12-09T14:30:00.Z",
            "2026-12-09T14:30:00.1234567Z",
            "2026-12-09T14:30:00'; drop table entry;--Z",
        ] {
            assert!(!valid_utc_time(bad), "{bad}");
        }
    }

    #[test]
    fn the_entries_query_holds_four_names_once_each() {
        let q = parse_entries_query(Some(
            "limit=5&cursor=ab&posted_from=2026-12-09T14:30:00Z&posted_to=2026-12-10T00:00:00Z",
        ))
        .unwrap();
        assert_eq!(q.limit, Some(5));
        assert!(q.posted_from.is_some() && q.posted_to.is_some());
        for bad in [
            "offset=1",
            "posted_from=yesterday",
            "posted_from=2026-12-09T14:30:00Z&posted_from=2026-12-09T14:30:00Z",
            "cursor=a&cursor=b",
            "limit=1&limit=2",
        ] {
            assert!(parse_entries_query(Some(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn the_as_of_time_is_rfc_3339() {
        let t = as_of_now();
        assert_eq!(t.len(), 20, "{t}");
        assert!(
            t.starts_with("20") && t.ends_with('Z') && &t[10..11] == "T",
            "{t}"
        );
    }
}
