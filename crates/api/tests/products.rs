//! UI-11: the account types the Products screen lists are the ones the API accepts. The test reads
//! the page's own list, opens one account of each kind it offers, with the values the page's Open
//! button starts the form with, and then shows that the kind the page says the cell makes itself
//! (the settlement account) appears after a payment. Real Postgres, never a mock. Start the nodes
//! with `make up` (or `scripts/local_nodes.sh start`), then
//! `cargo test -p api --test products -- --ignored`.

use std::sync::Arc;
use std::time::Duration;

use axum::Router;
use axum::body::Body;
use axum::http::{Request, StatusCode};
use control_plane::{GuardConfig, InMemoryControlPlane, LeaseGuard, NodeId, SystemClock};
use http_body_util::BodyExt;
use ledger_api::auth::StaticTokens;
use ledger_api::{AppState, router};
use ledger_store::migrate;
use serde_json::{Value, json};
use tokio_postgres::{Client, NoTls};
use tower::ServiceExt;

const PAGE: &str = include_str!("../../../ui/index.html");
const ACME: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

/// One kind of account the page offers to open.
struct Offered {
    product: String,
    currency: String,
    overdraft: i64,
}

/// The kinds the Products screen offers, read from its buttons.
fn offered() -> Vec<Offered> {
    let screen = &PAGE
        [PAGE.find("id=\"screen-products\"").unwrap()..PAGE.find("id=\"screen-payees\"").unwrap()];
    let attr = |tag: &str, name: &str| -> String {
        let marker = format!("{name}=\"");
        let from = tag.find(&marker).unwrap() + marker.len();
        tag[from..].split('"').next().unwrap().to_owned()
    };
    screen
        .split("<button ")
        .skip(1)
        .map(|piece| {
            let tag = piece.split('>').next().unwrap();
            Offered {
                product: attr(tag, "data-product"),
                currency: attr(tag, "data-currency"),
                overdraft: attr(tag, "data-overdraft").parse().unwrap(),
            }
        })
        .collect()
}

async fn connect() -> Client {
    let (client, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(5431)
        .user("ledger")
        .dbname("postgres")
        .connect_timeout(Duration::from_secs(5))
        .connect(NoTls)
        .await
        .unwrap_or_else(|e| panic!("port 5431: {e}"));
    tokio::spawn(conn);
    client
}

async fn send(
    app: &Router,
    method: &str,
    uri: &str,
    key: Option<&str>,
    body: Option<Value>,
) -> (StatusCode, Value) {
    let mut req = Request::builder()
        .method(method)
        .uri(uri)
        .header("authorization", format!("Bearer {ACME}"));
    if let Some(k) = key {
        req = req.header("idempotency-key", k);
    }
    let body = body
        .map(|b| Body::from(b.to_string()))
        .unwrap_or_else(Body::empty);
    let response = app.clone().oneshot(req.body(body).unwrap()).await.unwrap();
    let status = response.status();
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or(Value::Null),
    )
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn the_cell_accepts_every_kind_of_account_the_products_screen_offers() {
    let schema = "api_products";
    let mut db = connect().await;
    db.batch_execute(&format!("drop schema if exists {schema} cascade"))
        .await
        .unwrap();
    migrate(&mut db, schema).await.unwrap();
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
        .unwrap();
    let state = AppState::new(node, schema, connect().await, cp, guard, Arc::new(tokens));
    let app = router(state);

    // Three kinds can be opened from the page, and they differ from each other.
    let kinds = offered();
    assert_eq!(
        kinds.iter().map(|k| k.product.as_str()).collect::<Vec<_>>(),
        ["plain", "overdraft", "currency"]
    );
    assert!(kinds[0].overdraft == 0 && kinds[0].currency == "GBP");
    assert!(kinds[1].overdraft > 0);
    assert!(kinds[2].currency != "GBP");

    let mut opened = Vec::new();
    for kind in &kinds {
        let (status, body) = send(
            &app,
            "POST",
            "/v1/accounts",
            Some(&format!("open-{}", kind.product)),
            Some(json!({
                "currency": kind.currency,
                "overdraft_limit": {"minor": kind.overdraft, "currency": kind.currency},
            })),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED, "{}: {body}", kind.product);
        assert_eq!(body["currency"], kind.currency.as_str());
        let id = body["account_id"].as_str().unwrap().to_owned();
        // The account is as the page describes it: its overdraft is the one the button starts with.
        let (status, balances) = send(
            &app,
            "GET",
            &format!("/v1/accounts/{id}/balances"),
            None,
            None,
        )
        .await;
        assert_eq!(status, StatusCode::OK, "{balances}");
        assert_eq!(balances["arranged_overdraft"]["minor"], kind.overdraft);
        assert_eq!(balances["posted"]["minor"], 0);
        opened.push(id);
    }
    assert_eq!(opened.len(), 3);
    let kinds_in_db: Vec<String> = db
        .query(
            &format!("select distinct kind from {schema}.account order by 1"),
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(
        kinds_in_db,
        ["customer"],
        "opening makes customer accounts and no other kind"
    );

    // The fourth kind is made by the cell, the first time a payment goes to another bank, and
    // never by opening.
    let (status, paid) = send(
        &app,
        "POST",
        "/v1/payments",
        Some("pay-0001"),
        Some(json!({
            "payer_account_id": opened[1],
            "amount": {"minor": 1000, "currency": "GBP"},
            "payee": {"sort_code": "20-45-67", "account_number": "13572468"},
        })),
    )
    .await;
    assert_eq!(status, StatusCode::CREATED, "{paid}");
    let settlement: i64 = db
        .query_one(
            &format!("select count(*) from {schema}.account where kind = 'settlement'"),
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(settlement, 1);
    // It is not among the accounts a person can list, read or pay from.
    let (_, listed) = send(&app, "GET", "/v1/accounts", None, None).await;
    assert_eq!(listed["accounts"].as_array().unwrap().len(), 3);

    db.batch_execute(&format!("drop schema if exists {schema} cascade"))
        .await
        .unwrap();
}
