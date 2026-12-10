//! S-16f: with a Front Door id set, the public listener answers only requests that carry it.
//! No database needed: the routes here are stand-ins wrapped the way the binary wraps the real ones.

use axum::Router;
use axum::body::Body;
use axum::http::{Request, StatusCode};
use axum::routing::get;
use ledger_api::front_door::{FrontDoorId, require};
use tower::ServiceExt;

const ID: &str = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0";
const OTHER: &str = "ffffffff-4b5a-6978-8796-a5b4c3d2e1f0";

fn app() -> Router {
    let router = Router::new()
        .route("/healthz", get(|| async { "ok" }))
        .route("/v1/accounts", get(|| async { "accounts" }));
    require(router, FrontDoorId::parse(ID).unwrap())
}

async fn status(path: &str, headers: &[(&str, &str)]) -> (StatusCode, String) {
    let mut req = Request::builder().uri(path);
    for (k, v) in headers {
        req = req.header(*k, *v);
    }
    let response = app()
        .oneshot(req.body(Body::empty()).unwrap())
        .await
        .unwrap();
    let code = response.status();
    let body = axum::body::to_bytes(response.into_body(), 1024)
        .await
        .unwrap();
    (code, String::from_utf8_lossy(&body).into_owned())
}

#[tokio::test]
async fn a_request_with_the_right_id_is_answered() {
    let (code, body) = status("/v1/accounts", &[("x-azure-fdid", ID)]).await;
    assert_eq!((code, body.as_str()), (StatusCode::OK, "accounts"));
    // Health checks from Front Door carry it too.
    assert_eq!(
        status("/healthz", &[("X-Azure-FDID", ID)]).await.0,
        StatusCode::OK
    );
}

#[tokio::test]
async fn the_id_is_read_without_regard_to_case() {
    let upper = ID.to_ascii_uppercase();
    assert_eq!(
        status("/healthz", &[("x-azure-fdid", &upper)]).await.0,
        StatusCode::OK
    );
}

#[tokio::test]
async fn a_request_with_no_id_or_another_one_is_refused_everywhere_with_no_body() {
    for path in ["/healthz", "/v1/accounts", "/no/such/route"] {
        for headers in [
            vec![],
            vec![("x-azure-fdid", OTHER)],
            vec![("x-azure-fdid", "")],
            vec![("x-azure-fdid", &ID[..35])],
        ] {
            let (code, body) = status(path, &headers).await;
            assert_eq!(code, StatusCode::FORBIDDEN, "{path} {headers:?}");
            assert!(body.is_empty(), "no word about what was expected");
        }
    }
}

#[tokio::test]
async fn two_id_headers_are_refused_even_if_one_is_right() {
    let (code, _) = status("/healthz", &[("x-azure-fdid", ID), ("x-azure-fdid", OTHER)]).await;
    assert_eq!(code, StatusCode::FORBIDDEN);
}

#[test]
fn only_a_guid_is_an_id_and_the_error_and_debug_never_show_it() {
    assert!(FrontDoorId::parse(ID).is_ok());
    assert!(FrontDoorId::parse(&format!("  {ID}\n")).is_ok());
    for bad in [
        "",
        "not-an-id",
        &ID.replace('-', ""),
        &ID.replace('0', "g"),
        "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0-0",
    ] {
        let err = FrontDoorId::parse(bad).unwrap_err();
        assert!(!format!("{err} {err:?}").contains(bad) || bad.is_empty());
    }
    let shown = format!("{:?}", FrontDoorId::parse(ID).unwrap());
    assert!(!shown.contains("0f1e2d3c"));
}
