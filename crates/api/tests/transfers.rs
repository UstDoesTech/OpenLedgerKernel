//! K-12: transfers over HTTP, on one cell and across two. Everything runs against real Postgres
//! nodes on ports 5431 and 5432, never a mock. Start them with `make up` (or
//! `scripts/local_nodes.sh start`), then `cargo test -p api --test transfers -- --ignored`.

use std::sync::Arc;
use std::time::Duration;

use axum::Router;
use axum::body::Body;
use axum::http::{HeaderMap, Request, StatusCode};
use control_plane::{
    ControlPlane, GuardConfig, InMemoryControlPlane, LeaseGuard, NodeId, SystemClock,
};
use http_body_util::BodyExt;
use ledger_api::auth::{PeerTokens, StaticTokens};
use ledger_api::peer::PeerClient;
use ledger_api::{AppState, ROUTES, internal_router, router};
use ledger_check::{Options, check_cell};
use ledger_core::{AccountId, TenantId};
use ledger_store::cross_cell;
use ledger_store::migrate;
use serde_json::{Value, json};
use tokio_postgres::{Client, NoTls};
use tower::ServiceExt;

const ACME: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const ZED: &str = "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz";
const CELL_A: &str = "cccccccccccccccccccccccccccccccccccccccc";
const CELL_B: &str = "dddddddddddddddddddddddddddddddddddddddd";
const A: u16 = 5431;
const B: u16 = 5432;

async fn connect(port: u16) -> Client {
    let (client, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(port)
        .user("ledger")
        .dbname("postgres")
        .connect_timeout(Duration::from_secs(5))
        .connect(NoTls)
        .await
        .unwrap_or_else(|e| panic!("port {port}: {e}"));
    tokio::spawn(conn);
    client
}

/// Two cells sharing one control plane. The service at `a` can reach `b` as a peer.
struct Pair {
    state_a: AppState<InMemoryControlPlane>,
    a: Router,
    b: Router,
    /// Cell b's state and internal port, so a test can stop its internal listener and start it again.
    state_b: AppState<InMemoryControlPlane>,
    port_b: u16,
    server_a: tokio::task::JoinHandle<()>,
    server_b: std::sync::Mutex<tokio::task::JoinHandle<()>>,
    cp: Arc<InMemoryControlPlane>,
    db_a: Client,
    db_b: Client,
    schema: String,
}

impl Pair {
    async fn start(name: &str) -> Pair {
        Self::start_with(name, false).await
    }

    /// `forwarding` says whether a cell sends a request for an account homed at the other cell on
    /// to it (D-30).
    async fn start_with(name: &str, forwarding: bool) -> Pair {
        let schema = format!("xfer_{name}");
        let mut dbs = Vec::new();
        for port in [A, B] {
            let mut db = connect(port).await;
            db.batch_execute(&format!("drop schema if exists {schema} cascade"))
                .await
                .unwrap();
            migrate(&mut db, &schema).await.unwrap();
            dbs.push(db);
        }
        let db_b = dbs.pop().unwrap();
        let db_a = dbs.pop().unwrap();
        let clock = Arc::new(SystemClock::new());
        let cp = Arc::new(InMemoryControlPlane::new(
            Duration::from_secs(30),
            clock.clone(),
        ));
        let tokens = || {
            Arc::new(
                StaticTokens::new()
                    .with(ACME, "ten_acme".parse().unwrap(), "usr_ada")
                    .unwrap()
                    .with(ZED, "ten_zed".parse().unwrap(), "usr_zed")
                    .unwrap(),
            )
        };
        let peer_tokens = || {
            Arc::new(
                PeerTokens::new()
                    .with(
                        CELL_A,
                        "cell-a",
                        vec!["ten_acme".parse().unwrap(), "ten_zed".parse().unwrap()],
                    )
                    .unwrap()
                    .with(
                        CELL_B,
                        "cell-b",
                        vec!["ten_acme".parse().unwrap(), "ten_zed".parse().unwrap()],
                    )
                    .unwrap(),
            )
        };
        let listener_a = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let listener_b = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let (port_a, port_b) = (
            listener_a.local_addr().unwrap().port(),
            listener_b.local_addr().unwrap().port(),
        );
        // Each cell's service knows how to call the other one, and who may call it.
        let service = |node: &str, port: u16, other: &str, other_port: u16, token: &'static str| {
            let clock = clock.clone();
            let cp = cp.clone();
            let schema = schema.clone();
            let tokens = tokens();
            let node: NodeId = node.parse().unwrap();
            let other = other.to_owned();
            let peer_tokens = peer_tokens();
            async move {
                let guard = LeaseGuard::new(
                    node.clone(),
                    GuardConfig::for_ttl(Duration::from_secs(30)),
                    clock,
                )
                .unwrap();
                let state = AppState::new(node, &schema, connect(port).await, cp, guard, tokens)
                    .with_peer(
                        &other,
                        PeerClient::new(&format!("http://127.0.0.1:{other_port}"), token, None)
                            .unwrap(),
                    )
                    .with_peer_auth(peer_tokens);
                if forwarding {
                    state.with_forwarding()
                } else {
                    state
                }
            }
        };
        let state_a = service("cell-a", A, "cell-b", port_b, CELL_A).await;
        let state_b = service("cell-b", B, "cell-a", port_a, CELL_B).await;
        let server_a = tokio::spawn({
            let app = internal_router(state_a.clone());
            async move {
                let _ = axum::serve(listener_a, app).await;
            }
        });
        let server_b = tokio::spawn({
            let app = internal_router(state_b.clone());
            async move {
                let _ = axum::serve(listener_b, app).await;
            }
        });
        Pair {
            state_a: state_a.clone(),
            a: router(state_a),
            b: router(state_b.clone()),
            state_b,
            port_b,
            server_a,
            server_b: std::sync::Mutex::new(server_b),
            cp,
            db_a,
            db_b,
            schema,
        }
    }

    /// Stops cell b's internal listener, as if its service were down or unreachable.
    async fn stop_b(&self) {
        let old = {
            let mut handle = self.server_b.lock().unwrap();
            std::mem::replace(&mut *handle, tokio::spawn(async {}))
        };
        old.abort();
        let _ = old.await;
    }

    /// Starts it again on the same port.
    async fn start_b(&self) {
        let listener = tokio::net::TcpListener::bind(format!("127.0.0.1:{}", self.port_b))
            .await
            .unwrap();
        let app = internal_router(self.state_b.clone());
        *self.server_b.lock().unwrap() = tokio::spawn(async move {
            let _ = axum::serve(listener, app).await;
        });
    }

    async fn call(
        app: &Router,
        method: &str,
        uri: &str,
        token: Option<&str>,
        key: Option<&str>,
        body: Option<Value>,
    ) -> (StatusCode, HeaderMap, Value) {
        let mut req = Request::builder().method(method).uri(uri);
        if let Some(t) = token {
            req = req.header("authorization", format!("Bearer {t}"));
        }
        if let Some(k) = key {
            req = req.header("idempotency-key", k);
        }
        let body = body
            .map(|b| Body::from(b.to_string()))
            .unwrap_or_else(Body::empty);
        let r = app.clone().oneshot(req.body(body).unwrap()).await.unwrap();
        let (status, headers) = (r.status(), r.headers().clone());
        let bytes = r.into_body().collect().await.unwrap().to_bytes();
        (
            status,
            headers,
            serde_json::from_slice(&bytes).unwrap_or(Value::Null),
        )
    }

    /// Opens an account with an overdraft allowance, which is how a test gives it spending power.
    async fn open(&self, at_b: bool, key: &str, overdraft: i64) -> String {
        let app = if at_b { &self.b } else { &self.a };
        let (status, _, body) = Self::call(
            app,
            "POST",
            "/v1/accounts",
            Some(ACME),
            Some(key),
            Some(json!({"currency": "GBP", "overdraft_limit": {"minor": overdraft, "currency": "GBP"}})),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED, "{body}");
        body["account_id"].as_str().unwrap().to_owned()
    }

    async fn transfer(
        &self,
        key: &str,
        payer: &str,
        payee: &str,
        minor: i64,
    ) -> (StatusCode, HeaderMap, Value) {
        Self::call(
            &self.a,
            "POST",
            "/v1/transfers",
            Some(ACME),
            Some(key),
            Some(json!({"payer_account_id": payer, "payee_account_id": payee,
                        "amount": {"minor": minor, "currency": "GBP"}})),
        )
        .await
    }

    async fn balance(&self, at_b: bool, account: &str) -> i64 {
        let db = if at_b { &self.db_b } else { &self.db_a };
        db.query_one(
            &format!(
                "select balance from {}.account where tenant_id = 'ten_acme' and id = $1::text",
                self.schema
            ),
            &[&account],
        )
        .await
        .unwrap()
        .get(0)
    }

    async fn count(&self, db: &Client, table: &str) -> i64 {
        db.query_one(
            &format!("select count(*) from {}.{table}", self.schema),
            &[],
        )
        .await
        .unwrap()
        .get(0)
    }

    async fn invariants_hold(&self) {
        for (db, cell) in [(&self.db_a, "cell-a"), (&self.db_b, "cell-b")] {
            let v = check_cell(db, &self.schema, cell, &Options::default())
                .await
                .unwrap();
            assert!(
                v.is_empty(),
                "{cell}: {} violations: {:?}",
                v.len(),
                v.first()
            );
        }
    }

    async fn drop(&self) {
        self.server_a.abort();
        self.server_b.lock().unwrap().abort();
        for db in [&self.db_a, &self.db_b] {
            db.batch_execute(&format!("drop schema if exists {} cascade", self.schema))
                .await
                .unwrap();
        }
    }
}

fn code(body: &Value) -> &str {
    body["code"].as_str().unwrap_or("")
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_transfer_on_one_cell_posts_and_a_repeat_writes_nothing() {
    let p = Pair::start("same").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(false, "open-2", 0).await;

    let (status, headers, body) = p.transfer("pay-1", &payer, &payee, 250).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(body["status"], "posted");
    assert_eq!(body["amount"], json!({"minor": 250, "currency": "GBP"}));
    assert_eq!(body["replayed"], false);
    assert!(headers.get("idempotent-replayed").is_none());
    assert!(body["journal_id"].as_str().unwrap().starts_with("jr_"));
    assert_eq!(body["watermarks"].as_array().unwrap().len(), 1);
    assert_eq!(body["watermarks"][0]["cell"], "cell-a");
    assert_eq!(p.balance(false, &payer).await, -250);
    assert_eq!(p.balance(false, &payee).await, 250);
    let entries = p.count(&p.db_a, "entry").await;
    assert_eq!(entries, 2);

    // The same request again: the same journal, nothing new written.
    let (status, headers, again) = p.transfer("pay-1", &payer, &payee, 250).await;
    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(again["journal_id"], body["journal_id"]);
    assert_eq!(again["replayed"], true);
    assert_eq!(headers.get("idempotent-replayed").unwrap(), "true");
    // A repeat still says where the journal was recorded, so a page can show the receipt again.
    assert_eq!(again["watermarks"][0]["cell"], "cell-a");
    assert_eq!(again["watermarks"].as_array().unwrap().len(), 1);
    assert_eq!(p.count(&p.db_a, "entry").await, entries);
    assert_eq!(p.balance(false, &payer).await, -250);

    // The same key with another body is refused, and writes nothing.
    let (status, _, conflict) = p.transfer("pay-1", &payer, &payee, 251).await;
    assert_eq!(status, StatusCode::CONFLICT);
    assert_eq!(code(&conflict), "idempotency_conflict");
    assert_eq!(p.count(&p.db_a, "entry").await, entries);

    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_transfer_between_two_cells_moves_value_through_the_in_transit_accounts() {
    let p = Pair::start("cross").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;

    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 400).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    let cells: Vec<&str> = body["watermarks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|w| w["cell"].as_str().unwrap())
        .collect();
    assert_eq!(cells, ["cell-a", "cell-b"]);
    assert_eq!(p.balance(false, &payer).await, -400);
    assert_eq!(p.balance(true, &payee).await, 400);
    // Four entries in all: two at each cell, and the journal is settled.
    assert_eq!(p.count(&p.db_a, "entry").await, 2);
    assert_eq!(p.count(&p.db_b, "entry").await, 2);
    assert_eq!(p.count(&p.db_a, "settlement").await, 1);

    // A repeat writes nothing at either cell.
    let (status, headers, again) = p.transfer("pay-1", &payer, &payee, 400).await;
    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(again["replayed"], true);
    assert_eq!(headers.get("idempotent-replayed").unwrap(), "true");
    assert_eq!(p.count(&p.db_a, "entry").await, 2);
    assert_eq!(p.count(&p.db_b, "entry").await, 2);

    // And a second transfer reuses the same in-transit accounts.
    let (status, _, _) = p.transfer("pay-2", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(p.balance(true, &payee).await, 500);

    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_crash_between_the_legs_is_finished_exactly_once() {
    let p = Pair::start("crash").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;

    // The payee's cell refuses the second half, as if it had failed after the first was written.
    p.db_b
        .batch_execute(&format!(
            "create function {s}.refuse() returns trigger language plpgsql as $$ begin
               raise exception 'refused for the test'; end $$;
             create trigger refuse before insert on {s}.entry
               for each row when (new.account_id = '{payee}') execute function {s}.refuse();",
            s = p.schema
        ))
        .await
        .unwrap();
    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 300).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE, "{body}");
    assert_eq!(
        p.balance(false, &payer).await,
        -300,
        "the first half is written"
    );
    assert_eq!(p.balance(true, &payee).await, 0);
    assert_eq!(p.count(&p.db_a, "settlement").await, 0);

    // The cell comes back. Recovery finishes the journal from what the two cells hold.
    p.db_b
        .batch_execute(&format!("drop trigger refuse on {}.entry", p.schema))
        .await
        .unwrap();
    let tenant: TenantId = "ten_acme".parse().unwrap();
    let done = cross_cell::recover(&p.db_a, &p.db_b, &p.schema, &tenant)
        .await
        .unwrap();
    assert_eq!((done.found, done.settled.len()), (1, 1));
    assert_eq!(p.balance(true, &payee).await, 300);
    assert_eq!(p.count(&p.db_a, "settlement").await, 1);

    // The caller's retry, with the same key, then writes nothing more.
    let before = (
        p.count(&p.db_a, "entry").await,
        p.count(&p.db_b, "entry").await,
    );
    let (status, headers, again) = p.transfer("pay-1", &payer, &payee, 300).await;
    assert_eq!(status, StatusCode::CREATED, "{again}");
    assert_eq!(again["replayed"], true);
    assert_eq!(headers.get("idempotent-replayed").unwrap(), "true");
    assert_eq!(
        (
            p.count(&p.db_a, "entry").await,
            p.count(&p.db_b, "entry").await
        ),
        before
    );
    assert_eq!(p.balance(false, &payer).await, -300);
    assert_eq!(p.balance(true, &payee).await, 300);
    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_retry_after_a_crash_finishes_the_transfer_without_recovery() {
    let p = Pair::start("retry").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;
    p.db_b
        .batch_execute(&format!(
            "create function {s}.refuse() returns trigger language plpgsql as $$ begin
               raise exception 'refused for the test'; end $$;
             create trigger refuse before insert on {s}.entry
               for each row when (new.account_id = '{payee}') execute function {s}.refuse();",
            s = p.schema
        ))
        .await
        .unwrap();
    let (status, _, _) = p.transfer("pay-1", &payer, &payee, 300).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    p.db_b
        .batch_execute(&format!("drop trigger refuse on {}.entry", p.schema))
        .await
        .unwrap();

    let (status, headers, body) = p.transfer("pay-1", &payer, &payee, 300).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(headers.get("idempotent-replayed").unwrap(), "true");
    assert_eq!(p.balance(false, &payer).await, -300, "debited once");
    assert_eq!(p.balance(true, &payee).await, 300, "credited once");
    assert_eq!(p.count(&p.db_a, "settlement").await, 1);
    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_decline_writes_nothing_and_says_why() {
    let p = Pair::start("decline").await;
    let payer = p.open(false, "open-1", 100).await;
    let payee = p.open(false, "open-2", 0).await;
    let far = p.open(true, "open-3", 0).await;

    // Not enough funds: on one cell and across two.
    for (key, to) in [("big-1", &payee), ("big-2", &far)] {
        let (status, _, body) = p.transfer(key, &payer, to, 101).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{body}");
        assert_eq!(code(&body), "insufficient_funds");
        assert_eq!(body["type"], "urn:ledger:problem:insufficient_funds");
    }
    assert_eq!(
        (
            p.count(&p.db_a, "entry").await,
            p.count(&p.db_b, "entry").await
        ),
        (0, 0)
    );
    assert_eq!(
        p.count(&p.db_a, "journal").await,
        0,
        "no journal was left behind"
    );

    // The key was given back: the same key can be used once the payer can afford it.
    let (status, _, _) = p.transfer("big-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::CREATED);

    // An account that does not exist, one that is another tenant's, and a bad amount.
    let (status, _, body) = p.transfer("ghost", &payer, "acc_doesnotexist", 1).await;
    assert_eq!((status, code(&body)), (StatusCode::NOT_FOUND, "not_found"));
    let (status, _, body) = Pair::call(
        &p.a,
        "POST",
        "/v1/transfers",
        Some(ZED),
        Some("theirs"),
        Some(json!({"payer_account_id": payer, "payee_account_id": payee,
                    "amount": {"minor": 1, "currency": "GBP"}})),
    )
    .await;
    assert_eq!((status, code(&body)), (StatusCode::NOT_FOUND, "not_found"));
    for minor in [0, -5] {
        let (status, _, body) = p.transfer("bad", &payer, &payee, minor).await;
        assert_eq!(
            (status, code(&body)),
            (StatusCode::BAD_REQUEST, "invalid_payload")
        );
    }
    let (status, _, body) = p.transfer("same", &payer, &payer, 1).await;
    assert_eq!(
        (status, code(&body)),
        (StatusCode::BAD_REQUEST, "invalid_payload")
    );

    // A currency the payer's account is not in.
    let (status, _, body) = Pair::call(
        &p.a,
        "POST",
        "/v1/transfers",
        Some(ACME),
        Some("usd"),
        Some(json!({"payer_account_id": payer, "payee_account_id": payee,
                    "amount": {"minor": 1, "currency": "USD"}})),
    )
    .await;
    assert_eq!(
        (status, code(&body)),
        (StatusCode::BAD_REQUEST, "invalid_payload")
    );

    // A payer homed at another cell: this cell says where to go.
    let theirs = p.open(true, "open-4", 100).await;
    let (status, _, body) = p.transfer("elsewhere", &theirs, &payee, 1).await;
    assert_eq!(
        (status, code(&body)),
        (StatusCode::MISDIRECTED_REQUEST, "wrong_home")
    );
    assert_eq!(body["home"], "cell-b");

    // Another tenant's account at another cell is never confirmed: it answers as a missing one.
    let (status, _, body) = Pair::call(
        &p.a,
        "POST",
        "/v1/transfers",
        Some(ZED),
        Some("probe"),
        Some(
            json!({"payer_account_id": theirs, "payee_account_id": payee,
                    "amount": {"minor": 1, "currency": "GBP"}}),
        ),
    )
    .await;
    assert_eq!((status, code(&body)), (StatusCode::NOT_FOUND, "not_found"));

    // A payer whose home has been promoted away since: the same answer, and nothing written.
    let before = p.count(&p.db_a, "entry").await;
    let moved: AccountId = payer.parse().unwrap();
    p.cp.promote(
        &moved,
        &"cell-b".parse().unwrap(),
        control_plane::Epoch(1),
        0,
    )
    .await
    .unwrap();
    let (status, _, body) = p.transfer("stale", &payer, &payee, 1).await;
    assert_eq!(
        (status, code(&body)),
        (StatusCode::MISDIRECTED_REQUEST, "wrong_home")
    );
    assert_eq!(p.count(&p.db_a, "entry").await, before);

    // Nothing above shows the database.
    p.invariants_hold().await;
    p.drop().await;
}

async fn twenty_debits(cross: bool, name: &str) {
    let p = Pair::start(name).await;
    let payer = p.open(false, "open-1", 100).await;
    let payee = p.open(cross, "open-2", 0).await;
    let mut tasks = Vec::new();
    for i in 0..20 {
        let app = p.a.clone();
        let (payer, payee) = (payer.clone(), payee.clone());
        tasks.push(tokio::spawn(async move {
            Pair::call(
                &app,
                "POST",
                "/v1/transfers",
                Some(ACME),
                Some(&format!("debit-{i}")),
                Some(json!({"payer_account_id": payer, "payee_account_id": payee,
                            "amount": {"minor": 10, "currency": "GBP"}})),
            )
            .await
        }));
    }
    let (mut ok, mut declined) = (0, 0);
    for t in tasks {
        let (status, _, body) = t.await.unwrap();
        match status {
            StatusCode::CREATED => ok += 1,
            StatusCode::UNPROCESSABLE_ENTITY => {
                assert_eq!(code(&body), "insufficient_funds");
                declined += 1;
            }
            other => panic!("unexpected {other}: {body}"),
        }
    }
    assert_eq!((ok, declined), (10, 10));
    assert_eq!(p.balance(false, &payer).await, -100);
    assert_eq!(p.balance(cross, &payee).await, 100);
    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn twenty_concurrent_debits_of_10_against_100_yield_exactly_10_on_one_cell() {
    twenty_debits(false, "twenty_one").await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn twenty_concurrent_debits_of_10_against_100_yield_exactly_10_across_two_cells() {
    twenty_debits(true, "twenty_two").await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn nothing_can_update_or_delete_an_entry_over_http() {
    let p = Pair::start("nowrite").await;
    let payer = p.open(false, "open-1", 100).await;
    let payee = p.open(false, "open-2", 0).await;
    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 10).await;
    assert_eq!(status, StatusCode::CREATED);
    let journal = body["journal_id"].as_str().unwrap();
    for method in ["PUT", "PATCH", "DELETE"] {
        for uri in [
            "/v1/transfers".to_owned(),
            format!("/v1/transfers/{journal}"),
            format!("/v1/journals/{journal}"),
            format!("/v1/accounts/{payer}/entries"),
        ] {
            let (status, _, _) = Pair::call(&p.a, method, &uri, Some(ACME), Some("k"), None).await;
            assert!(
                status == StatusCode::NOT_FOUND || status == StatusCode::METHOD_NOT_ALLOWED,
                "{method} {uri} gave {status}"
            );
        }
    }
    assert_eq!(p.count(&p.db_a, "entry").await, 2);
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn every_route_in_the_list_is_served_and_wants_a_token() {
    let p = Pair::start("routes").await;
    // Signing in and out are the only routes that take no token before they
    // are called: signing in is how a person gets one. They are named here so
    // the exemption cannot grow, and `sign_in.rs` tests what they do.
    const OPEN_BY_DESIGN: [&str; 3] = ["/healthz", "/v1/sessions", "/v1/sessions:end"];
    for (method, path) in ROUTES {
        if OPEN_BY_DESIGN.contains(path) {
            continue;
        }
        let uri = path.replace("{accountId}", "acc_x");
        let (status, _, body) =
            Pair::call(&p.a, &method.to_uppercase(), &uri, None, Some("k"), None).await;
        assert_eq!(status, StatusCode::UNAUTHORIZED, "{method} {path}: {body}");
    }
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn the_list_leaves_out_the_cells_own_in_transit_accounts() {
    let p = Pair::start("list_internal").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;
    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    // The transfer made in-transit accounts at both cells. Neither is a customer's account.
    let (status, _, list) = Pair::call(&p.a, "GET", "/v1/accounts", Some(ACME), None, None).await;
    assert_eq!(status, StatusCode::OK, "{list}");
    let ids: Vec<&str> = list["accounts"]
        .as_array()
        .unwrap()
        .iter()
        .map(|a| a["account_id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, [payer.as_str()]);
    // The payer has entries now, so the list says how far this cell's copy has got.
    let position = &list["accounts"][0]["position"];
    assert!(position["epoch"].as_i64().unwrap() >= 1, "{position}");
    assert!(position["seq"].as_i64().unwrap() >= 1, "{position}");
    p.drop().await;
}

async fn get(p: &Pair, token: Option<&str>, uri: &str) -> (StatusCode, HeaderMap, Value) {
    Pair::call(&p.a, "GET", uri, token, None, None).await
}

fn keys(v: &Value) -> Vec<&str> {
    let mut k: Vec<&str> = v.as_object().unwrap().keys().map(String::as_str).collect();
    k.sort_unstable();
    k
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn the_entries_and_the_journal_of_a_transfer_are_readable_and_hold_no_personal_data() {
    let p = Pair::start("read_entries").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;
    let (status, _, sent) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::CREATED, "{sent}");
    let journal = sent["journal_id"].as_str().unwrap().to_owned();

    let (status, headers, page) =
        get(&p, Some(ACME), &format!("/v1/accounts/{payer}/entries")).await;
    assert_eq!(status, StatusCode::OK, "{page}");
    let items = page["items"].as_array().unwrap();
    assert_eq!(items.len(), 1, "{page}");
    let e = &items[0];
    assert_eq!(e["journal_id"], journal.as_str());
    assert_eq!(e["account_id"], payer.as_str());
    assert_eq!(
        (e["side"].as_str(), e["amount"]["minor"].as_i64()),
        (Some("debit"), Some(100))
    );
    assert_eq!(e["amount"]["currency"], "GBP");
    assert_eq!((e["epoch"].as_i64(), e["seq"].as_i64()), (Some(1), Some(1)));
    assert!(e["posted_at"].as_str().unwrap().ends_with('Z'));
    // Only these fields: nothing that names a person, an actor or a command.
    let allowed = [
        "account_id",
        "amount",
        "entry_id",
        "epoch",
        "journal_id",
        "posted_at",
        "seq",
        "side",
        "value_date",
    ];
    assert!(keys(e).iter().all(|k| allowed.contains(k)), "{e}");
    assert!(keys(e).len() >= 8, "{e}");
    assert!(page.get("next_cursor").is_none());
    assert_eq!(headers["ledger-watermark"], "cell-a;1;1");
    assert!(headers["ledger-as-of"].to_str().unwrap().ends_with('Z'));

    let (status, headers, j) = get(&p, Some(ACME), &format!("/v1/journals/{journal}")).await;
    assert_eq!(status, StatusCode::OK, "{j}");
    assert_eq!(j["journal_id"], journal.as_str());
    assert_eq!(j["held_at"], "cell-a");
    assert_eq!(j["state"], "posted");
    assert!(j["entries"].as_array().unwrap().iter().any(|l| {
        l["account_id"] == payer.as_str() && l["side"] == "debit" && l["amount"]["minor"] == 100
    }));
    assert!(headers["ledger-as-of"].to_str().unwrap().ends_with('Z'));
    assert!(headers.get("ledger-watermark").is_none());
    let allowed = [
        "command_id",
        "entries",
        "held_at",
        "journal_id",
        "posted_at",
        "state",
        "type",
        "value_date",
    ];
    assert!(keys(&j).iter().all(|k| allowed.contains(k)), "{j}");
    for l in j["entries"].as_array().unwrap() {
        assert_eq!(keys(l), ["account_id", "amount", "side"]);
    }
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn entries_page_by_cursor_and_filter_by_posting_time() {
    let p = Pair::start("page_entries").await;
    let payer = p.open(false, "open-1", 10_000).await;
    let payee = p.open(false, "open-2", 0).await;
    for n in 1..=5 {
        let (status, _, b) = p
            .transfer(&format!("pay-{n:04}"), &payer, &payee, n * 10)
            .await;
        assert_eq!(status, StatusCode::CREATED, "{b}");
    }
    let uri = format!("/v1/accounts/{payer}/entries");
    let (_, _, all) = get(&p, Some(ACME), &uri).await;
    let seqs = |v: &Value| -> Vec<i64> {
        v["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["seq"].as_i64().unwrap())
            .collect()
    };
    assert_eq!(seqs(&all), [1, 2, 3, 4, 5]);

    // Two at a time, following the cursor: every entry once, in order.
    let (mut walked, mut cursor) = (Vec::new(), None::<String>);
    loop {
        let q = cursor
            .as_ref()
            .map_or(String::new(), |c| format!("&cursor={c}"));
        let (status, _, page) = get(&p, Some(ACME), &format!("{uri}?limit=2{q}")).await;
        assert_eq!(status, StatusCode::OK, "{page}");
        walked.extend(seqs(&page));
        cursor = page["next_cursor"].as_str().map(str::to_owned);
        if cursor.is_none() {
            break;
        }
    }
    assert_eq!(walked, [1, 2, 3, 4, 5]);

    // Posting time: before everything, after everything, and a window that holds all of it.
    let none = |from: Option<&str>, to: Option<&str>| {
        let mut q = Vec::new();
        if let Some(f) = from {
            q.push(format!("posted_from={f}"));
        }
        if let Some(t) = to {
            q.push(format!("posted_to={t}"));
        }
        format!("{uri}?{}", q.join("&"))
    };
    let (_, _, future) = get(&p, Some(ACME), &none(Some("2999-01-01T00:00:00Z"), None)).await;
    assert!(seqs(&future).is_empty());
    let (_, _, past) = get(&p, Some(ACME), &none(None, Some("2000-01-01T00:00:00Z"))).await;
    assert!(seqs(&past).is_empty());
    let (_, _, window) = get(
        &p,
        Some(ACME),
        &none(Some("2000-01-01T00:00:00Z"), Some("2999-01-01T00:00:00Z")),
    )
    .await;
    assert_eq!(seqs(&window), [1, 2, 3, 4, 5]);
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn another_tenant_gets_the_answer_for_something_that_does_not_exist() {
    let p = Pair::start("read_isolation").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(false, "open-2", 0).await;
    let (_, _, sent) = p.transfer("pay-1", &payer, &payee, 100).await;
    let journal = sent["journal_id"].as_str().unwrap().to_owned();

    let (status, _, theirs) = get(&p, Some(ZED), &format!("/v1/journals/{journal}")).await;
    let (status_none, _, nothing) = get(&p, Some(ZED), "/v1/journals/jr_nosuchjournal").await;
    assert_eq!(
        (status, status_none),
        (StatusCode::NOT_FOUND, StatusCode::NOT_FOUND)
    );
    assert_eq!(
        theirs, nothing,
        "another tenant's journal looks like no journal"
    );

    let (status, _, theirs) = get(&p, Some(ZED), &format!("/v1/accounts/{payer}/entries")).await;
    let (status_none, _, nothing) =
        get(&p, Some(ZED), "/v1/accounts/acc_nosuchaccount/entries").await;
    assert_eq!(
        (status, status_none),
        (StatusCode::NOT_FOUND, StatusCode::NOT_FOUND)
    );
    assert_eq!(
        theirs, nothing,
        "another tenant's account looks like no account"
    );

    // The owner still sees both, and a missing token sees neither.
    assert_eq!(
        get(&p, Some(ACME), &format!("/v1/journals/{journal}"))
            .await
            .0,
        StatusCode::OK
    );
    assert_eq!(
        get(&p, None, &format!("/v1/journals/{journal}")).await.0,
        StatusCode::UNAUTHORIZED
    );
    assert_eq!(
        get(&p, None, &format!("/v1/accounts/{payer}/entries"))
            .await
            .0,
        StatusCode::UNAUTHORIZED
    );
    p.drop().await;
}

/// Every byte as `%XX`: a valid way to write any text in a query value (K-32).
fn escape_all(text: &str) -> String {
    text.bytes().map(|b| format!("%{b:02X}")).collect()
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn the_entries_read_reads_encoded_times_page_sizes_and_cursors_like_plain_ones() {
    let p = Pair::start("read_encoded").await;
    let payer = p.open(false, "open-1", 10_000).await;
    let payee = p.open(false, "open-2", 0).await;
    for n in 1..=3 {
        let (status, _, b) = p
            .transfer(&format!("pay-{n:04}"), &payer, &payee, n * 10)
            .await;
        assert_eq!(status, StatusCode::CREATED, "{b}");
    }
    let uri = format!("/v1/accounts/{payer}/entries");
    let (from, to) = ("2000-01-01T00:00:00Z", "2999-01-01T00:00:00Z");
    // The colons written as %3A, and then every byte escaped, read the same as the plain times.
    let colons = |t: &str| t.replace(':', "%3A");
    let plain = get(
        &p,
        Some(ACME),
        &format!("{uri}?posted_from={from}&posted_to={to}"),
    )
    .await;
    let some = get(
        &p,
        Some(ACME),
        &format!(
            "{uri}?posted_from={}&posted_to={}",
            colons(from),
            colons(to)
        ),
    )
    .await;
    let all = get(
        &p,
        Some(ACME),
        &format!(
            "{uri}?posted_from={}&posted_to={}",
            escape_all(from),
            escape_all(to)
        ),
    )
    .await;
    assert_eq!(plain.0, StatusCode::OK, "{}", plain.2);
    assert_eq!(plain.2["items"].as_array().unwrap().len(), 3);
    assert_eq!((some.0, &some.2), (StatusCode::OK, &plain.2));
    assert_eq!((all.0, &all.2), (StatusCode::OK, &plain.2));
    // A window in the future is empty when it is encoded too.
    let future = colons("2999-01-01T00:00:00Z");
    let (status, _, none) = get(&p, Some(ACME), &format!("{uri}?posted_from={future}")).await;
    assert_eq!(status, StatusCode::OK, "{none}");
    assert!(none["items"].as_array().unwrap().is_empty());
    // An encoded page size and cursor are the same page as the plain ones.
    let (_, _, first) = get(&p, Some(ACME), &format!("{uri}?limit=1")).await;
    let cursor = first["next_cursor"].as_str().unwrap().to_owned();
    let plain = get(&p, Some(ACME), &format!("{uri}?limit=1&cursor={cursor}")).await;
    let encoded = get(
        &p,
        Some(ACME),
        &format!(
            "{uri}?limit={}&cursor={}",
            escape_all("1"),
            escape_all(&cursor)
        ),
    )
    .await;
    assert_eq!(plain.0, StatusCode::OK, "{}", plain.2);
    assert_eq!((encoded.0, &encoded.2), (StatusCode::OK, &plain.2));
    // The cursor is still opaque: an altered one is refused, written plain or encoded.
    let mut altered = cursor.into_bytes();
    altered[0] = if altered[0] == b'a' { b'b' } else { b'a' };
    let altered = String::from_utf8(altered).unwrap();
    for q in [altered.clone(), escape_all(&altered)] {
        let (status, _, body) = get(&p, Some(ACME), &format!("{uri}?cursor={q}")).await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "{body}");
    }
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn the_entries_read_refuses_a_bad_page_size_cursor_time_or_name() {
    let p = Pair::start("read_bad").await;
    let payer = p.open(false, "open-1", 1_000).await;
    for q in [
        "limit=0",
        "limit=201",
        "limit=x",
        "cursor=nonsense",
        "cursor=",
        "posted_from=yesterday",
        "posted_to=2026-12-09",
        "posted_from=2026-12-09T14:30:00%2B01:00",
        // K-32: a malformed escape, bytes that are not UTF-8 once decoded, and a decoded control character.
        "posted_from=2026-12-09T14%3",
        "posted_from=2026-12-09T14%3A30%3A00%FF",
        "posted_to=2026-12-09T14%3A30%3A00Z%00",
        "limit=%zz",
        "cursor=%0A",
        "offset=1",
        "limit=1&limit=2",
    ] {
        let (status, _, body) =
            get(&p, Some(ACME), &format!("/v1/accounts/{payer}/entries?{q}")).await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "{q}: {body}");
    }
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_payee_cell_that_is_down_stops_the_transfer_before_anything_is_written() {
    let p = Pair::start("down").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;
    p.stop_b().await;

    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE, "{body}");
    assert_eq!(code(&body), "home_unavailable");
    assert_eq!(p.count(&p.db_a, "entry").await, 0);
    assert_eq!(p.count(&p.db_a, "journal").await, 0);
    assert_eq!(p.balance(false, &payer).await, 0);

    // It comes back. The same key now works, because the decline gave it back.
    p.start_b().await;
    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(p.balance(true, &payee).await, 100);
    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_payee_cell_that_goes_down_between_the_halves_is_finished_when_it_returns() {
    let p = Pair::start("between").await;
    let payer = p.open(false, "open-1", 1_000).await;
    let payee = p.open(true, "open-2", 0).await;
    // Refuse the second half at cell b's database, so the first half is written and then it stops.
    p.db_b
        .batch_execute(&format!(
            "create function {s}.refuse() returns trigger language plpgsql as $$ begin
               raise exception 'refused for the test'; end $$;
             create trigger refuse before insert on {s}.entry
               for each row when (new.account_id = '{payee}') execute function {s}.refuse();",
            s = p.schema
        ))
        .await
        .unwrap();
    let (status, _, _) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(p.balance(false, &payer).await, -100);
    p.stop_b().await;
    p.db_b
        .batch_execute(&format!("drop trigger refuse on {}.entry", p.schema))
        .await
        .unwrap();
    // While it is down the retry cannot finish, and writes nothing more.
    let (status, _, _) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(p.balance(false, &payer).await, -100);
    p.start_b().await;
    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 100).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(
        (
            p.balance(false, &payer).await,
            p.balance(true, &payee).await
        ),
        (-100, 100)
    );
    p.invariants_hold().await;
    p.drop().await;
}

// ---- K-26 (D-30): a request for an account homed at another cell is sent on to its home ----

fn problem(body: &Value) -> (&str, &str) {
    (code(body), body["home"].as_str().unwrap_or(""))
}

/// A call to a cell's internal listener as the other cell, in process.
async fn internal(
    state: &AppState<InMemoryControlPlane>,
    token: &str,
    tenant: &str,
    envelope: Value,
) -> (StatusCode, Value) {
    let req = Request::builder()
        .method("POST")
        .uri("/internal/v1/forward")
        .header("authorization", format!("Bearer {token}"))
        .header("x-ledger-tenant", tenant)
        .header("content-type", "application/json")
        .body(Body::from(envelope.to_string()))
        .unwrap();
    let r = internal_router(state.clone()).oneshot(req).await.unwrap();
    let status = r.status();
    let bytes = r.into_body().collect().await.unwrap().to_bytes();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or(Value::Null),
    )
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_transfer_for_a_payer_homed_elsewhere_is_sent_to_its_home_and_posted_there_once() {
    let p = Pair::start_with("fwd_transfer", true).await;
    let payer = p.open(true, "open-b", 1_000).await; // homed at cell b
    let payee = p.open(false, "open-a", 0).await; // homed at cell a
    let (status, _, body) = p.transfer("pay-1", &payer, &payee, 250).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(body["status"], "posted");
    // The payer's own cell posted it. Cell a, which took the request, wrote no entry of its own.
    assert_eq!(p.balance(true, &payer).await, -250);
    assert_eq!(p.balance(false, &payee).await, 250);
    let entries_a = p.count(&p.db_a, "entry").await;
    let entries_b = p.count(&p.db_b, "entry").await;

    // The same key at cell a again, and at cell b, is the same transfer: nothing new is written.
    let (status, headers, again) = p.transfer("pay-1", &payer, &payee, 250).await;
    assert_eq!(status, StatusCode::CREATED, "{again}");
    assert_eq!(headers.get("idempotent-replayed").unwrap(), "true");
    let (status, _, at_home) = Pair::call(
        &p.b,
        "POST",
        "/v1/transfers",
        Some(ACME),
        Some("pay-1"),
        Some(json!({"payer_account_id": payer, "payee_account_id": payee,
                    "amount": {"minor": 250, "currency": "GBP"}})),
    )
    .await;
    assert_eq!(status, StatusCode::CREATED, "{at_home}");
    assert_eq!(at_home["journal_id"], body["journal_id"]);
    assert_eq!(p.count(&p.db_a, "entry").await, entries_a);
    assert_eq!(p.count(&p.db_b, "entry").await, entries_b);
    assert_eq!(p.balance(true, &payer).await, -250);

    // A changed body under the same key is refused, as at any cell.
    let (status, _, changed) = p.transfer("pay-1", &payer, &payee, 251).await;
    assert_eq!(
        (status, code(&changed)),
        (StatusCode::CONFLICT, "idempotency_conflict")
    );

    // A decline at the home comes back as it was made.
    let (status, _, body) = p.transfer("pay-2", &payer, &payee, 5_000).await;
    assert_ne!(status, StatusCode::CREATED, "{body}");
    assert_ne!(code(&body), "wrong_home");
    p.invariants_hold().await;
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_read_for_an_account_homed_elsewhere_is_answered_by_its_home_for_its_own_tenant_only() {
    let p = Pair::start_with("fwd_read", true).await;
    let theirs = p.open(true, "open-b", 100).await;
    let (status, _, body) = Pair::call(
        &p.a,
        "GET",
        &format!("/v1/accounts/{theirs}"),
        Some(ACME),
        None,
        None,
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{body}");
    assert_eq!(body["home"]["cell"], "cell-b");
    let (status, _, body) = Pair::call(
        &p.a,
        "GET",
        &format!("/v1/accounts/{theirs}/balances"),
        Some(ACME),
        None,
        None,
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{body}");
    assert_eq!(body["available"]["minor"], 100);
    // Another tenant's account is never confirmed, forwarded or not.
    for uri in [
        format!("/v1/accounts/{theirs}"),
        format!("/v1/accounts/{theirs}/balances"),
    ] {
        let (status, _, body) = Pair::call(&p.a, "GET", &uri, Some(ZED), None, None).await;
        assert_eq!((status, code(&body)), (StatusCode::NOT_FOUND, "not_found"));
    }
    // An account that exists nowhere is the same missing answer.
    let (status, _, body) = Pair::call(
        &p.a,
        "GET",
        "/v1/accounts/acc_0000000000000000000000000000000f",
        Some(ACME),
        None,
        None,
    )
    .await;
    assert_eq!((status, code(&body)), (StatusCode::NOT_FOUND, "not_found"));
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn without_forwarding_a_read_for_another_cells_account_is_answered_as_before() {
    let p = Pair::start_with("fwd_off", false).await;
    let theirs = p.open(true, "open-b", 100).await;
    let (status, _, body) = Pair::call(
        &p.a,
        "GET",
        &format!("/v1/accounts/{theirs}"),
        Some(ACME),
        None,
        None,
    )
    .await;
    assert_eq!((status, code(&body)), (StatusCode::NOT_FOUND, "not_found"));
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_request_that_was_sent_on_is_never_sent_on_again_and_only_a_few_requests_may_be() {
    let p = Pair::start_with("fwd_once", true).await;
    let theirs = p.open(true, "open-b", 100).await;
    // Cell b's listener is down. If cell a sent this request on again, it would find no answer and
    // say so. It answers from what it has: the account is not here.
    p.stop_b().await;
    let (status, answer) = internal(
        &p.state_a,
        CELL_B,
        "ten_acme",
        json!({"method": "GET", "path": format!("/v1/accounts/{theirs}"), "principal": "usr_ada"}),
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{answer}");
    assert_eq!(answer["status"], 404, "{answer}");
    // Other operations are not sent on, and a bad name is refused.
    for envelope in [
        json!({"method": "POST", "path": "/v1/sessions", "principal": "usr_ada"}),
        json!({"method": "POST", "path": "/v1/accounts", "principal": "usr_ada"}),
        json!({"method": "GET", "path": "/healthz", "principal": "usr_ada"}),
        json!({"method": "GET", "path": "/v1/accounts/../x", "principal": "usr_ada"}),
        json!({"method": "GET", "path": format!("/v1/accounts/{theirs}"), "principal": "usr ada"}),
    ] {
        let (status, _) = internal(&p.state_a, CELL_B, "ten_acme", envelope).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
    }
    // A credential covers only its tenants, and a tenant token is not a cell's credential.
    let (status, _) = internal(
        &p.state_a,
        CELL_B,
        "ten_other",
        json!({"method": "GET", "path": format!("/v1/accounts/{theirs}"), "principal": "usr_ada"}),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    let (status, _) = internal(
        &p.state_a,
        ACME,
        "ten_acme",
        json!({"method": "GET", "path": format!("/v1/accounts/{theirs}"), "principal": "usr_ada"}),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    // The public listener has no such route.
    let (status, _, _) = Pair::call(
        &p.a,
        "POST",
        "/internal/v1/forward",
        Some(ACME),
        None,
        Some(json!({"method": "GET", "path": "/healthz", "principal": "usr_ada"})),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    p.drop().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432"]
async fn a_home_that_does_not_answer_is_home_unavailable_and_a_cell_still_serves_its_own() {
    let p = Pair::start_with("fwd_down", true).await;
    let theirs = p.open(true, "open-b", 1_000).await;
    let mine = p.open(false, "open-a", 0).await;
    p.stop_b().await;
    let before = (
        p.count(&p.db_a, "entry").await,
        p.count(&p.db_b, "entry").await,
    );
    let (status, headers, body) = p.transfer("down-1", &theirs, &mine, 10).await;
    assert_eq!(
        (status, code(&body)),
        (StatusCode::SERVICE_UNAVAILABLE, "home_unavailable")
    );
    assert!(headers.get("retry-after").is_some());
    let (status, _, body) = Pair::call(
        &p.a,
        "GET",
        &format!("/v1/accounts/{theirs}"),
        Some(ACME),
        None,
        None,
    )
    .await;
    assert_eq!(
        (status, code(&body)),
        (StatusCode::SERVICE_UNAVAILABLE, "home_unavailable")
    );
    // Cell a checks the token and answers for its own account by itself.
    let (status, _, body) = Pair::call(
        &p.a,
        "GET",
        &format!("/v1/accounts/{mine}"),
        Some(ACME),
        None,
        None,
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{body}");
    assert_eq!(
        before,
        (
            p.count(&p.db_a, "entry").await,
            p.count(&p.db_b, "entry").await
        )
    );
    // When the home returns, the same key goes through, once.
    p.start_b().await;
    let (status, _, body) = p.transfer("down-1", &theirs, &mine, 10).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    p.invariants_hold().await;
    let _ = problem(&body);
    p.drop().await;
}
