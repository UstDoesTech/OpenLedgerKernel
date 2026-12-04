//! K-24bk: a connection that ends (its token's life is over, the compute failed over, or the
//! connection reached its maximum age) is made again with a fresh token, and a request that was
//! on it is never repeated by the service. Real connection losses, on each of the three Postgres
//! nodes of the harness (ports 5431 to 5433, user `ledger`, trust sign-in, so the token is only
//! checked for being asked for). `cargo test -p api --test connection_recovery -- --ignored
//! --test-threads=1`.

use std::sync::Arc;
use std::time::Duration;

use ledger_api::dbauth::{SimulatedTokens, TokenSource};
use ledger_api::dbconn::{Db, Identity, connect, keep_connected};

const PORTS: [u16; 3] = [5431, 5432, 5433];

fn conn(port: u16) -> String {
    format!("host=127.0.0.1 port={port} user=ledger dbname=postgres")
}

/// Ends every other connection this application has, as a failover or a maximum age would.
async fn cut(port: u16, application: &str) {
    let admin = connect(&conn(port), false, None).await.unwrap();
    admin
        .execute(
            "select pg_terminate_backend(pid) from pg_stat_activity where application_name = $1",
            &[&application],
        )
        .await
        .unwrap();
}

async fn wait_until_open(db: &Db) {
    for _ in 0..80 {
        let c = db.get();
        if !c.is_closed() && c.query_one("select 1", &[]).await.is_ok() {
            return;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    panic!("the service did not make its connection again");
}

fn named(port: u16, application: &str) -> String {
    format!("{} application_name={application}", conn(port))
}

#[tokio::test]
#[ignore = "needs the three local Postgres nodes"]
async fn on_each_node_a_lost_connection_is_made_again_with_a_fresh_token_each_time() {
    for port in PORTS {
        let application = format!("recovery-{port}-{}", std::process::id());
        let source = Arc::new(SimulatedTokens::new("t"));
        let identity = Arc::new(
            Identity::with_source(&named(port, &application), false, None, source.clone()).unwrap(),
        );
        let db = Db::new(identity.connect().await.unwrap());
        let stopped = Arc::new(std::sync::Mutex::new(None::<String>));
        let flag = stopped.clone();
        let _keeper = keep_connected(db.clone(), identity, Duration::from_secs(20), move |why| {
            *flag.lock().unwrap() = Some(why);
        });
        assert_eq!(source.issued(), 1);
        for round in 2..=4u64 {
            cut(port, &application).await;
            wait_until_open(&db).await;
            assert_eq!(
                source.issued(),
                round,
                "one new token for each new connection (port {port})"
            );
        }
        assert!(stopped.lock().unwrap().is_none());
    }
}

#[tokio::test]
#[ignore = "needs the three local Postgres nodes"]
async fn a_request_on_a_lost_connection_fails_and_is_not_repeated_unless_the_caller_repeats_it_by_its_key()
 {
    let port = PORTS[0];
    let application = format!("replay-{}", std::process::id());
    let admin = connect(&conn(port), false, None).await.unwrap();
    let table = format!("recovery_{}", std::process::id());
    admin
        .batch_execute(&format!(
            "drop table if exists {table}; create table {table} (key text primary key, n int not null default 1)"
        ))
        .await
        .unwrap();

    let source = Arc::new(SimulatedTokens::new("t"));
    let identity = Arc::new(
        Identity::with_source(&named(port, &application), false, None, source.clone()).unwrap(),
    );
    let db = Db::new(identity.connect().await.unwrap());
    let _keeper = keep_connected(db.clone(), identity, Duration::from_secs(20), |_| {});

    // The connection is lost with the request about to go on it. The request fails, once.
    let lost = db.get();
    cut(port, &application).await;
    let insert = format!("insert into {table} (key) values ($1) on conflict (key) do nothing");
    let failed = lost.execute(&insert, &[&"k1"]).await;
    assert!(
        failed.is_err(),
        "a request on a lost connection must fail, not wait or be replayed"
    );

    // Recovering does not run it. Nothing was written, and no token was used for it.
    wait_until_open(&db).await;
    let count = |key: &'static str| {
        let admin = &admin;
        let table = &table;
        async move {
            admin
                .query_one(
                    &format!("select count(*) from {table} where key = $1"),
                    &[&key],
                )
                .await
                .unwrap()
                .get::<_, i64>(0)
        }
    };
    assert_eq!(
        count("k1").await,
        0,
        "the service must not repeat the request itself"
    );

    // The caller repeats it with the same key, as the API's contract allows, and it is applied once,
    // however many times it is sent.
    for _ in 0..3 {
        db.get().execute(&insert, &[&"k1"]).await.unwrap();
    }
    assert_eq!(count("k1").await, 1);
    admin
        .batch_execute(&format!("drop table {table}"))
        .await
        .unwrap();
}

#[tokio::test]
async fn the_identity_keeps_no_token_so_none_can_outlive_its_expiry() {
    // No database: each attempt asks the source before it tries the connection, and the tokens are
    // all different, so a token that was given once is never given to a later connection.
    let closed = {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        l.local_addr().unwrap().port()
    };
    let source = Arc::new(SimulatedTokens::new("t"));
    let identity = Identity::with_source(&conn(closed), false, None, source.clone()).unwrap();
    for n in 1..=3u64 {
        let err = identity.connect().await.unwrap_err();
        assert!(err.contains("nothing answered"), "{err}");
        assert_eq!(
            source.issued(),
            n,
            "a new token for every attempt, none kept"
        );
    }
    let _ = source.token().await;
}
