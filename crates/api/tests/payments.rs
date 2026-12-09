//! K-30: paying another bank, through a settlement account and a simulated rail. Everything runs
//! against real Postgres nodes, never a mock. Start them with `make up` (or
//! `scripts/local_nodes.sh start`), then `cargo test -p api --test payments -- --ignored`.

use std::sync::Arc;
use std::time::Duration;

use axum::Router;
use axum::body::Body;
use axum::http::{Request, StatusCode};
use control_plane::{GuardConfig, InMemoryControlPlane, LeaseGuard, NodeId, SystemClock};
use http_body_util::BodyExt;
use ledger_api::auth::StaticTokens;
use ledger_api::rail::Simulator;
use ledger_api::{AppState, router, sync_payment};
use ledger_core::{PaymentId, TenantId};
use ledger_store::migrate;
use ledger_store::payments::{self, NewPayment, Return, State};
use serde_json::{Value, json};
use tokio_postgres::{Client, NoTls};
use tower::ServiceExt;

const PORT: u16 = 5431;
const ACME: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const ZED: &str = "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz";

async fn connect() -> Client {
    let (client, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(PORT)
        .user("ledger")
        .dbname("postgres")
        .connect_timeout(Duration::from_secs(5))
        .connect(NoTls)
        .await
        .unwrap_or_else(|e| panic!("port {PORT}: {e}"));
    tokio::spawn(conn);
    client
}

const SORT: &str = "20-45-67";
const SORT_PLAIN: &str = "204567";
const NUMBER: &str = "13572468";

struct Cell {
    app: Router,
    state: AppState<InMemoryControlPlane>,
    rail: Arc<Simulator>,
    db: Client,
    schema: String,
}

impl Cell {
    async fn start(name: &str) -> Cell {
        Self::start_mode(name, false).await
    }

    /// `simulator` starts the cell in simulator mode, as `LEDGER_PAYMENT_SIMULATOR=on` does.
    async fn start_mode(name: &str, simulator: bool) -> Cell {
        let schema = format!("pay_{name}");
        let mut db = connect().await;
        db.batch_execute(&format!("drop schema if exists {schema} cascade"))
            .await
            .unwrap();
        migrate(&mut db, &schema).await.unwrap();
        let node: NodeId = "cell-a".parse().unwrap();
        let clock = Arc::new(SystemClock::new());
        let cp = Arc::new(InMemoryControlPlane::new(
            Duration::from_secs(30),
            clock.clone(),
        ));
        let guard = LeaseGuard::new(
            node.clone(),
            GuardConfig::for_ttl(Duration::from_secs(30)),
            clock,
        )
        .unwrap();
        let tokens = StaticTokens::new()
            .with(ACME, "ten_acme".parse().unwrap(), "usr_ada")
            .unwrap()
            .with(ZED, "ten_zed".parse().unwrap(), "usr_zed")
            .unwrap();
        let rail = Arc::new(Simulator::new());
        let state = AppState::new(node, &schema, connect().await, cp, guard, Arc::new(tokens));
        let state = if simulator {
            state.with_simulator(rail.clone())
        } else {
            state.with_rail(rail.clone())
        };
        Cell {
            app: router(state.clone()),
            state,
            rail,
            db,
            schema,
        }
    }

    async fn send(
        &self,
        method: &str,
        uri: &str,
        token: &str,
        key: Option<&str>,
        body: Option<Value>,
    ) -> (StatusCode, axum::http::HeaderMap, Value) {
        let mut req = Request::builder()
            .method(method)
            .uri(uri)
            .header("authorization", format!("Bearer {token}"));
        if let Some(k) = key {
            req = req.header("idempotency-key", k);
        }
        let body = body
            .map(|b| Body::from(b.to_string()))
            .unwrap_or_else(Body::empty);
        let response = self
            .app
            .clone()
            .oneshot(req.body(body).unwrap())
            .await
            .unwrap();
        let status = response.status();
        let headers = response.headers().clone();
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        (
            status,
            headers,
            serde_json::from_slice(&bytes).unwrap_or(Value::Null),
        )
    }

    /// Opens an account with an overdraft allowance, which is how a test gives it spending power.
    async fn open(&self, token: &str, key: &str, overdraft: i64) -> String {
        let (status, _, body) = self
            .send(
                "POST",
                "/v1/accounts",
                token,
                Some(key),
                Some(json!({"currency": "GBP", "overdraft_limit": {"minor": overdraft, "currency": "GBP"}})),
            )
            .await;
        assert_eq!(status, StatusCode::CREATED, "{body}");
        body["account_id"].as_str().unwrap().to_owned()
    }

    async fn pay(
        &self,
        key: &str,
        payer: &str,
        minor: i64,
    ) -> (StatusCode, axum::http::HeaderMap, Value) {
        self.send(
            "POST",
            "/v1/payments",
            ACME,
            Some(key),
            Some(json!({
                "payer_account_id": payer,
                "amount": {"minor": minor, "currency": "GBP"},
                "payee": {"sort_code": SORT, "account_number": NUMBER},
            })),
        )
        .await
    }

    async fn count(&self, table: &str) -> i64 {
        self.db
            .query_one(
                &format!("select count(*) from {}.{table}", self.schema),
                &[],
            )
            .await
            .unwrap()
            .get(0)
    }

    async fn balance(&self, account: &str) -> i64 {
        self.db
            .query_one(
                &format!("select balance from {}.account where id = $1", self.schema),
                &[&account],
            )
            .await
            .unwrap()
            .get(0)
    }

    /// Every row of every table in the schema, as text.
    async fn everything(&self) -> String {
        let tables = self
            .db
            .query(
                "select table_name::text from information_schema.tables where table_schema = $1 and table_type = 'BASE TABLE'",
                &[&self.schema],
            )
            .await
            .unwrap();
        let mut all = String::new();
        for t in tables {
            let t: String = t.get(0);
            for row in self
                .db
                .query(&format!("select x::text from {}.{t} x", self.schema), &[])
                .await
                .unwrap()
            {
                all.push_str(&row.get::<_, String>(0));
                all.push('\n');
            }
        }
        all
    }

    /// The entries as text, in a fixed order, so a test can see that none changed.
    async fn entries(&self) -> Vec<String> {
        self.db
            .query(
                &format!("select e::text from {}.entry e order by id", self.schema),
                &[],
            )
            .await
            .unwrap()
            .iter()
            .map(|r| r.get(0))
            .collect()
    }

    async fn drop_schema(&self) {
        self.db
            .batch_execute(&format!("drop schema if exists {} cascade", self.schema))
            .await
            .unwrap();
    }
}

fn problem(headers: &axum::http::HeaderMap, body: &Value, status: StatusCode, code: &str) {
    assert_eq!(headers["content-type"], "application/problem+json");
    assert_eq!(body["status"], status.as_u16());
    assert_eq!(body["code"], code, "{body}");
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_payment_moves_value_to_the_settlement_account_in_one_journal() {
    let c = Cell::start("send").await;
    let payer = c.open(ACME, "open-0001", 100_000).await;
    let (status, headers, body) = c.pay("pay-0001", &payer, 2_500).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert!(headers.get("idempotent-replayed").is_none());
    let id = body["payment_id"].as_str().unwrap().to_owned();
    assert!(id.parse::<PaymentId>().is_ok() && id.starts_with("pay_"));
    assert_eq!(body["state"], "sent");
    assert_eq!(body["replayed"], false);

    // One journal of its own type, two entries, and the settlement account holds the value.
    let journal = body["journal_id"].as_str().unwrap();
    let row =
        c.db.query_one(
            &format!("select type, state from {}.journal where id = $1", c.schema),
            &[&journal],
        )
        .await
        .unwrap();
    assert_eq!(
        (row.get::<_, String>(0), row.get::<_, String>(1)),
        ("payment.send".to_owned(), "posted".to_owned())
    );
    let legs: i64 =
        c.db.query_one(
            &format!(
                "select count(*) from {}.entry where journal_id = $1",
                c.schema
            ),
            &[&journal],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(legs, 2);
    let row =
        c.db.query_one(
            &format!(
                "select id::text, balance, kind from {}.account where kind = 'settlement'",
                c.schema
            ),
            &[],
        )
        .await
        .unwrap();
    assert_eq!(
        (row.get::<_, i64>(1), row.get::<_, String>(2)),
        (2_500, "settlement".to_owned())
    );
    assert_eq!(c.balance(&payer).await, -2_500);
    assert_eq!(c.count("payment").await, 1);

    // The rail has it, with the payee's details.
    let reference: PaymentId = id.parse().unwrap();
    let got = c.rail.received(&reference).expect("the rail was sent it");
    assert_eq!(got.payee.sort_code(), SORT_PLAIN);
    assert_eq!(got.payee.account_number(), NUMBER);
    assert_eq!(got.amount.minor(), 2_500);

    // A repeat with the same key and body is the same payment and writes nothing.
    let entries = c.entries().await;
    let (status, headers, again) = c.pay("pay-0001", &payer, 2_500).await;
    assert_eq!(status, StatusCode::CREATED, "{again}");
    assert_eq!(headers["idempotent-replayed"], "true");
    assert_eq!(again["payment_id"], id);
    assert_eq!(again["replayed"], true);
    assert_eq!(c.entries().await, entries);
    assert_eq!(c.count("payment").await, 1);

    // The same key for another amount, or another payee, is a conflict.
    let (status, headers, body) = c.pay("pay-0001", &payer, 2_600).await;
    assert_eq!(status, StatusCode::CONFLICT);
    problem(
        &headers,
        &body,
        StatusCode::CONFLICT,
        "idempotency_conflict",
    );
    let (status, headers, body) = c
        .send(
            "POST",
            "/v1/payments",
            ACME,
            Some("pay-0001"),
            Some(json!({
                "payer_account_id": payer,
                "amount": {"minor": 2_500, "currency": "GBP"},
                "payee": {"sort_code": SORT, "account_number": "99999999"},
            })),
        )
        .await;
    assert_eq!(status, StatusCode::CONFLICT, "{body}");
    problem(
        &headers,
        &body,
        StatusCode::CONFLICT,
        "idempotency_conflict",
    );
    assert_eq!(c.entries().await, entries);

    // Another tenant cannot pay from this account, and its key space is its own.
    let (status, _, _) = c
        .send(
            "POST",
            "/v1/payments",
            ZED,
            Some("pay-0001"),
            Some(json!({
                "payer_account_id": payer,
                "amount": {"minor": 100, "currency": "GBP"},
                "payee": {"sort_code": SORT, "account_number": NUMBER},
            })),
        )
        .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    c.drop_schema().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn paying_with_too_little_available_balance_is_refused_and_writes_nothing() {
    let c = Cell::start("short").await;
    let payer = c.open(ACME, "open-0001", 1_000).await;
    let before = c.everything().await;
    let (status, headers, body) = c.pay("pay-0001", &payer, 5_000).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{body}");
    problem(
        &headers,
        &body,
        StatusCode::UNPROCESSABLE_ENTITY,
        "insufficient_funds",
    );
    assert_eq!(body["title"], "Available balance is too low");
    assert_eq!(c.count("entry").await, 0);
    assert_eq!(c.count("payment").await, 0);
    assert_eq!(c.count("journal").await, 0);
    assert_eq!(c.balance(&payer).await, 0);
    assert!(c.rail.received(&"pay_none1".parse().unwrap()).is_none());
    // Not a row anywhere changed, not even the settlement account.
    assert_eq!(before, c.everything().await);

    // The key was given back, so it can be used for a payment that fits.
    let (status, _, body) = c.pay("pay-0001", &payer, 500).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    c.drop_schema().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_returned_payment_adds_a_reversing_journal_and_changes_no_entry() {
    let c = Cell::start("return").await;
    let payer = c.open(ACME, "open-0001", 100_000).await;
    let (_, _, body) = c.pay("pay-0001", &payer, 2_500).await;
    let id: PaymentId = body["payment_id"].as_str().unwrap().parse().unwrap();
    let tenant: TenantId = "ten_acme".parse().unwrap();
    let before = c.entries().await;
    assert_eq!(before.len(), 2);

    c.rail.return_payment(&id).unwrap();
    let state = sync_payment(&c.state, &tenant, "usr_ada", &id)
        .await
        .unwrap();
    assert_eq!(state, "returned");

    // The first two entries are exactly as they were, and two new ones were added.
    let after = c.entries().await;
    assert_eq!(after.len(), 4);
    for e in &before {
        assert!(after.contains(e), "an entry changed or went: {e}");
    }
    let journals: Vec<(String, String)> =
        c.db.query(
            &format!("select type, state from {}.journal order by type", c.schema),
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect();
    assert_eq!(
        journals,
        vec![
            ("payment.return".to_owned(), "posted".to_owned()),
            ("payment.send".to_owned(), "posted".to_owned())
        ]
    );
    assert_eq!(c.balance(&payer).await, 0);
    let settlement: i64 =
        c.db.query_one(
            &format!(
                "select balance from {}.account where kind = 'settlement'",
                c.schema
            ),
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(settlement, 0);
    let record = payments::get(&connect().await, &c.schema, &tenant, &id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(record.state.as_str(), "returned");
    assert!(record.return_journal.is_some());

    // Syncing again, or asking the rail again, writes nothing more.
    assert_eq!(
        sync_payment(&c.state, &tenant, "usr_ada", &id)
            .await
            .unwrap(),
        "returned"
    );
    assert_eq!(c.entries().await.len(), 4);

    // A repeat of the original request shows it as returned, and sends nothing.
    let (status, _, again) = c.pay("pay-0001", &payer, 2_500).await;
    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(again["state"], "returned");
    assert_eq!(c.entries().await.len(), 4);
    c.drop_schema().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_settled_payment_cannot_come_back_and_a_refused_one_goes_straight_back() {
    let c = Cell::start("states").await;
    let payer = c.open(ACME, "open-0001", 100_000).await;
    let tenant: TenantId = "ten_acme".parse().unwrap();
    let (_, _, body) = c.pay("pay-0001", &payer, 1_000).await;
    let id: PaymentId = body["payment_id"].as_str().unwrap().parse().unwrap();
    c.rail.settle(&id).unwrap();
    assert_eq!(
        sync_payment(&c.state, &tenant, "usr_ada", &id)
            .await
            .unwrap(),
        "settled"
    );
    assert!(c.rail.return_payment(&id).is_err());
    let db = connect().await;
    let err = payments::return_payment(
        &db,
        &c.schema,
        &Return {
            tenant: tenant.clone(),
            payment: id.clone(),
            journal: "jr_forced1".parse().unwrap(),
            actor: "usr_ada".to_owned(),
            cell: "cell-a".to_owned(),
            payer_epoch: 1,
            settlement_epoch: 1,
        },
    )
    .await
    .unwrap_err();
    assert!(err.to_string().contains("settled"), "{err}");
    assert_eq!(c.entries().await.len(), 2);

    // A payment the rail refuses is returned at once, by a reversing journal.
    c.rail.refuse_sends(true);
    let (status, _, body) = c.pay("pay-0002", &payer, 700).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(body["state"], "returned");
    assert!(
        body["return_journal_id"]
            .as_str()
            .unwrap()
            .starts_with("jr_")
    );
    assert_eq!(c.balance(&payer).await, -1_000);
    assert_eq!(c.entries().await.len(), 6);
    c.drop_schema().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn bad_details_are_refused_in_words_that_repeat_nothing() {
    let c = Cell::start("bad").await;
    let payer = c.open(ACME, "open-0001", 100_000).await;
    let bodies = [
        json!({"payer_account_id": payer, "amount": {"minor": 100, "currency": "GBP"},
               "payee": {"sort_code": "20-45", "account_number": NUMBER}}),
        json!({"payer_account_id": payer, "amount": {"minor": 100, "currency": "GBP"},
               "payee": {"sort_code": SORT, "account_number": "1357246"}}),
        // The wrong type: a parser's own message would repeat the number.
        json!({"payer_account_id": payer, "amount": {"minor": 100, "currency": "GBP"},
               "payee": {"sort_code": SORT, "account_number": 13572468}}),
        json!({"payer_account_id": payer, "amount": {"minor": 100, "currency": "GBP"},
               "payee": {"sort_code": SORT, "account_number": NUMBER, "name": "A Payee"}}),
    ];
    for (n, b) in bodies.into_iter().enumerate() {
        let (status, headers, body) = c
            .send(
                "POST",
                "/v1/payments",
                ACME,
                Some(&format!("pay-bad{n}")),
                Some(b),
            )
            .await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "{body}");
        problem(&headers, &body, StatusCode::BAD_REQUEST, "invalid_payload");
        let text = body.to_string();
        for secret in [SORT, SORT_PLAIN, NUMBER, "A Payee", "20-45", "1357246"] {
            assert!(!text.contains(secret), "{secret} in {text}");
        }
    }
    assert_eq!(c.count("entry").await, 0);
    c.drop_schema().await;
}

/// The payee's details are searched for in the ledger, the payment record, an error and the
/// service's log. The log is the stderr of a copy of this test run as a child process, because a
/// test cannot otherwise read what the service printed.
async fn scenario_with_every_kind_of_outcome(name: &str) -> (String, Vec<String>) {
    let c = Cell::start(name).await;
    let payer = c.open(ACME, "open-0001", 10_000).await;
    let mut errors = Vec::new();
    for (key, minor) in [("pay-0001", 1_000), ("pay-0002", 20_000), ("pay-0003", 300)] {
        let (_, _, body) = c.pay(key, &payer, minor).await;
        errors.push(body.to_string());
    }
    // A payment the rail refuses.
    c.rail.refuse_sends(true);
    let (_, _, body) = c.pay("pay-0004", &payer, 400).await;
    errors.push(body.to_string());
    c.rail.refuse_sends(false);
    // A repeat, and a conflicting repeat.
    let (_, _, body) = c.pay("pay-0001", &payer, 1_000).await;
    errors.push(body.to_string());
    let (_, _, body) = c.pay("pay-0001", &payer, 1_001).await;
    errors.push(body.to_string());
    // A database failure while a payment is in flight, which the service logs.
    c.db.batch_execute(&format!(
        "alter table {}.payment rename to payment_gone",
        c.schema
    ))
    .await
    .unwrap();
    let (status, _, body) = c.pay("pay-0005", &payer, 100).await;
    assert_eq!(status, StatusCode::INTERNAL_SERVER_ERROR, "{body}");
    errors.push(body.to_string());
    c.db.batch_execute(&format!(
        "alter table {}.payment_gone rename to payment",
        c.schema
    ))
    .await
    .unwrap();
    let everything = c.everything().await;
    c.drop_schema().await;
    (everything, errors)
}

fn assert_without_details(what: &str, text: &str) {
    for secret in [SORT, SORT_PLAIN, NUMBER] {
        assert!(!text.contains(secret), "{secret} found in {what}");
    }
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn the_payees_details_reach_the_rail_and_are_in_no_ledger_record_error_or_log() {
    if std::env::var("PAYMENTS_LOG_CHILD").is_ok() {
        let (everything, errors) = scenario_with_every_kind_of_outcome("log_child").await;
        assert_without_details("the ledger", &everything);
        for e in &errors {
            assert_without_details("an error", e);
        }
        return;
    }
    let (everything, errors) = scenario_with_every_kind_of_outcome("details").await;
    assert_without_details("the ledger and the payment record", &everything);
    for e in &errors {
        assert_without_details("an error", e);
    }
    assert!(
        everything.contains("payment.send"),
        "the search ran over real rows"
    );

    let output = std::process::Command::new(std::env::current_exe().unwrap())
        .args([
            "the_payees_details_reach_the_rail_and_are_in_no_ledger_record_error_or_log",
            "--exact",
            "--ignored",
            "--nocapture",
            "--test-threads=1",
        ])
        .env("PAYMENTS_LOG_CHILD", "1")
        .output()
        .unwrap();
    let log = format!(
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.status.success(), "the child failed");
    assert!(
        log.contains("ledger-api: store error"),
        "the child logged the failure it was given"
    );
    assert_without_details("the log", &log);
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn the_payment_schema_applies_on_all_three_nodes() {
    for port in [5431u16, 5432, 5433] {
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
        let mut client = client;
        let schema = "pay_three";
        client
            .batch_execute(&format!("drop schema if exists {schema} cascade"))
            .await
            .unwrap();
        migrate(&mut client, schema).await.unwrap();
        migrate(&mut client, schema).await.unwrap();
        let n: i64 = client
            .query_one(
                "select count(*) from information_schema.tables where table_schema = $1 and table_name = 'payment'",
                &[&schema],
            )
            .await
            .unwrap()
            .get(0);
        assert_eq!(n, 1, "port {port}");
        client
            .batch_execute(&format!("drop schema {schema} cascade"))
            .await
            .unwrap();
    }
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_payment_is_read_by_reference_and_listed_in_pages_without_the_payees_details() {
    let c = Cell::start("reads").await;
    let payer = c.open(ACME, "open-0001", 100_000).await;
    let mut ids = Vec::new();
    for n in 1..=3 {
        let (status, _, body) = c.pay(&format!("pay-000{n}"), &payer, 100 * n).await;
        assert_eq!(status, StatusCode::CREATED, "{body}");
        ids.push(body["payment_id"].as_str().unwrap().to_owned());
    }
    let (status, headers, one) = c
        .send("GET", &format!("/v1/payments/{}", ids[1]), ACME, None, None)
        .await;
    assert_eq!(status, StatusCode::OK, "{one}");
    assert_eq!(one["payment_id"], ids[1]);
    assert_eq!(one["state"], "sent");
    assert_eq!(one["payer_account_id"], payer);
    assert_eq!(one["amount"], json!({"minor": 200, "currency": "GBP"}));
    assert!(one["journal_id"].as_str().unwrap().starts_with("jr_"));
    assert!(one.get("return_journal_id").is_none());
    assert!(
        headers["ledger-watermark"]
            .to_str()
            .unwrap()
            .starts_with("cell-a;1;")
    );
    assert!(headers["ledger-as-of"].to_str().unwrap().ends_with('Z'));
    assert_without_details("a payment read", &one.to_string());

    // Another tenant, and a name that is not a payment, find nothing.
    let (status, _, _) = c
        .send("GET", &format!("/v1/payments/{}", ids[1]), ZED, None, None)
        .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    let (status, _, _) = c.send("GET", "/v1/payments/nope", ACME, None, None).await;
    assert_eq!(status, StatusCode::NOT_FOUND);

    // A list, in pages, oldest first, and each payment once.
    let (status, headers, page1) = c
        .send("GET", "/v1/payments?limit=2", ACME, None, None)
        .await;
    assert_eq!(status, StatusCode::OK, "{page1}");
    assert!(headers.get("ledger-as-of").is_some());
    let got: Vec<_> = page1["payments"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["payment_id"].clone())
        .collect();
    assert_eq!(got, vec![json!(ids[0]), json!(ids[1])]);
    let cursor = page1["next_cursor"].as_str().unwrap();
    let (_, _, page2) = c
        .send(
            "GET",
            &format!("/v1/payments?limit=2&cursor={cursor}"),
            ACME,
            None,
            None,
        )
        .await;
    let got: Vec<_> = page2["payments"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["payment_id"].clone())
        .collect();
    assert_eq!(got, vec![json!(ids[2])]);
    assert!(page2.get("next_cursor").is_none());
    assert_without_details("a payment list", &format!("{page1}{page2}"));
    let (_, _, other) = c.send("GET", "/v1/payments", ZED, None, None).await;
    assert_eq!(other["payments"], json!([]));
    for bad in [
        "limit=0",
        "limit=201",
        "cursor=zz",
        "limit=1&limit=2",
        "after=1",
    ] {
        let (status, headers, body) = c
            .send("GET", &format!("/v1/payments?{bad}"), ACME, None, None)
            .await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "{bad}");
        problem(&headers, &body, StatusCode::BAD_REQUEST, "invalid_payload");
    }
    c.drop_schema().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn in_simulator_mode_a_payment_can_be_settled_or_returned_and_otherwise_the_controls_refuse()
{
    let c = Cell::start_mode("sim_on", true).await;
    let payer = c.open(ACME, "open-0001", 100_000).await;
    let (_, _, a) = c.pay("pay-0001", &payer, 1_000).await;
    let (_, _, b) = c.pay("pay-0002", &payer, 700).await;
    let (a, b) = (
        a["payment_id"].as_str().unwrap(),
        b["payment_id"].as_str().unwrap(),
    );
    let control = |id: &str| format!("/v1/payments/{id}/simulate");

    let (status, _, got) = c
        .send(
            "POST",
            &control(a),
            ACME,
            Some("sim-0001"),
            Some(json!({"outcome": "settle"})),
        )
        .await;
    assert_eq!(status, StatusCode::OK, "{got}");
    assert_eq!(got["state"], "settled");
    // Settled cannot come back, and asking to settle again is no change.
    let (status, headers, body) = c
        .send(
            "POST",
            &control(a),
            ACME,
            Some("sim-0001"),
            Some(json!({"outcome": "return"})),
        )
        .await;
    assert_eq!(status, StatusCode::CONFLICT, "{body}");
    problem(&headers, &body, StatusCode::CONFLICT, "payment_state");
    let (status, _, again) = c
        .send(
            "POST",
            &control(a),
            ACME,
            Some("sim-0001"),
            Some(json!({"outcome": "settle"})),
        )
        .await;
    assert_eq!(
        (status, again["state"].clone()),
        (StatusCode::OK, json!("settled"))
    );

    let (status, _, got) = c
        .send(
            "POST",
            &control(b),
            ACME,
            Some("sim-0001"),
            Some(json!({"outcome": "return"})),
        )
        .await;
    assert_eq!(status, StatusCode::OK, "{got}");
    assert_eq!(got["state"], "returned");
    assert!(
        got["return_journal_id"]
            .as_str()
            .unwrap()
            .starts_with("jr_")
    );
    let (status, _, _) = c
        .send(
            "POST",
            &control(b),
            ACME,
            Some("sim-0001"),
            Some(json!({"outcome": "settle"})),
        )
        .await;
    assert_eq!(status, StatusCode::CONFLICT);
    assert_eq!(c.balance(&payer).await, -1_000);
    // A read now shows the new state.
    let (_, _, read) = c
        .send("GET", &format!("/v1/payments/{b}"), ACME, None, None)
        .await;
    assert_eq!(read["state"], "returned");

    // A write carries a key, even this one.
    let (status, headers, body) = c
        .send(
            "POST",
            &control(a),
            ACME,
            None,
            Some(json!({"outcome": "settle"})),
        )
        .await;
    assert_eq!(status, StatusCode::BAD_REQUEST, "{body}");
    problem(&headers, &body, StatusCode::BAD_REQUEST, "invalid_payload");

    // Bad outcome, odd body, another tenant's payment, unknown payment.
    for body in [
        json!({"outcome": "explode"}),
        json!({"outcome": "settle", "x": 1}),
        json!({}),
    ] {
        let (status, _, _) = c
            .send("POST", &control(a), ACME, Some("sim-0001"), Some(body))
            .await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
    }
    let (status, _, _) = c
        .send(
            "POST",
            &control(a),
            ZED,
            Some("sim-0001"),
            Some(json!({"outcome": "settle"})),
        )
        .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    c.drop_schema().await;

    // A cell that was not started in the mode refuses, and says why.
    let off = Cell::start("sim_off").await;
    let payer = off.open(ACME, "open-0001", 100_000).await;
    let (_, _, p) = off.pay("pay-0001", &payer, 1_000).await;
    let id = p["payment_id"].as_str().unwrap();
    let (status, headers, body) = off
        .send(
            "POST",
            &control(id),
            ACME,
            Some("sim-0001"),
            Some(json!({"outcome": "settle"})),
        )
        .await;
    assert_eq!(status, StatusCode::FORBIDDEN, "{body}");
    problem(&headers, &body, StatusCode::FORBIDDEN, "simulator_off");
    assert!(body["detail"].as_str().unwrap().contains("simulator mode"));
    let (_, _, read) = off
        .send("GET", &format!("/v1/payments/{id}"), ACME, None, None)
        .await;
    assert_eq!(read["state"], "sent");
    off.drop_schema().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_payment_moves_held_then_sent_then_settled_or_returned_and_every_other_move_is_refused() {
    let c = Cell::start("pairs").await;
    let payer = c.open(ACME, "open-0001", 1_000_000).await;
    let db = connect().await;
    let tenant: TenantId = "ten_acme".parse().unwrap();
    let states = [State::Held, State::Sent, State::Settled, State::Returned];
    // Moves that are allowed: held to sent, sent to settled, and either to returned. A payment the
    // rail refuses returns while still held. Asking for the state it is in is no move.
    let allowed = |from: State, to: State| {
        from == to
            || matches!(
                (from, to),
                (State::Held, State::Sent)
                    | (State::Sent, State::Settled)
                    | (State::Sent, State::Returned)
                    | (State::Held, State::Returned)
            )
    };
    let mut n = 0;
    for from in states {
        for to in states {
            n += 1;
            let payment: PaymentId = format!("pay_pair{n}").parse().unwrap();
            let journal = format!("jr_pair{n}").parse().unwrap();
            payments::post(
                &db,
                &c.schema,
                &NewPayment {
                    tenant: tenant.clone(),
                    payment: payment.clone(),
                    journal,
                    actor: "usr_ada".to_owned(),
                    payer: payer.parse().unwrap(),
                    settlement: "acc_pairsettlement".parse().unwrap(),
                    amount: ledger_core::Money::new(100, "GBP".parse().unwrap()),
                    cell: "cell-a".to_owned(),
                    payer_epoch: 1,
                    settlement_epoch: 1,
                },
            )
            .await
            .unwrap();
            // Bring it to `from`, by the moves that are allowed.
            match from {
                State::Held => {}
                State::Sent => {
                    payments::advance(&db, &c.schema, &tenant, &payment, State::Sent)
                        .await
                        .unwrap();
                }
                State::Settled => {
                    payments::advance(&db, &c.schema, &tenant, &payment, State::Sent)
                        .await
                        .unwrap();
                    payments::advance(&db, &c.schema, &tenant, &payment, State::Settled)
                        .await
                        .unwrap();
                }
                State::Returned => {
                    let r = Return {
                        tenant: tenant.clone(),
                        payment: payment.clone(),
                        journal: format!("jr_pairback{n}").parse().unwrap(),
                        actor: "usr_ada".to_owned(),
                        cell: "cell-a".to_owned(),
                        payer_epoch: 1,
                        settlement_epoch: 1,
                    };
                    payments::return_payment(&db, &c.schema, &r).await.unwrap();
                }
            }
            let entries = c.entries().await;
            let tried = match to {
                State::Returned => {
                    let r = Return {
                        tenant: tenant.clone(),
                        payment: payment.clone(),
                        journal: format!("jr_pairback{n}").parse().unwrap(),
                        actor: "usr_ada".to_owned(),
                        cell: "cell-a".to_owned(),
                        payer_epoch: 1,
                        settlement_epoch: 1,
                    };
                    payments::return_payment(&db, &c.schema, &r)
                        .await
                        .map(|_| ())
                }
                other => payments::advance(&db, &c.schema, &tenant, &payment, other)
                    .await
                    .map(|_| ()),
            };
            let now = payments::get(&db, &c.schema, &tenant, &payment)
                .await
                .unwrap()
                .unwrap()
                .state;
            if allowed(from, to) {
                tried.unwrap_or_else(|e| panic!("{from:?} to {to:?} was refused: {e}"));
                assert_eq!(now, to, "{from:?} to {to:?}");
            } else {
                let e = tried.expect_err(&format!("{from:?} to {to:?} was allowed"));
                assert!(e.to_string().contains("payment in the wrong state"), "{e}");
                // A refused move changes nothing: not the state, not an entry.
                assert_eq!(now, from, "{from:?} to {to:?}");
                assert_eq!(c.entries().await, entries, "{from:?} to {to:?}");
            }
        }
    }
    assert_eq!(n, 16);
    c.drop_schema().await;
}
