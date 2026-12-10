//! K-11: the service starts next to a cell, reads the cell's database and etcd, and answers.
//! This runs the real `ledger-api` binary. Needs Postgres on port 5431 and etcd on 2379
//! (`make up`): `cargo test -p api --test binary -- --ignored`.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::time::{Duration, Instant};

use ledger_store::migrate;
use tokio_postgres::NoTls;

const TOKEN: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

struct Running(Child);

impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn http(addr: &str, request: &str) -> Option<(u16, String)> {
    let mut s = TcpStream::connect(addr).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(5))).ok()?;
    s.write_all(request.as_bytes()).ok()?;
    let mut out = String::new();
    s.read_to_string(&mut out).ok()?;
    let status = out.split_whitespace().nth(1)?.parse().ok()?;
    let body = out.split("\r\n\r\n").nth(1).unwrap_or("").to_owned();
    Some((status, body))
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431 and etcd on 2379"]
async fn the_service_starts_reads_the_cell_and_answers() {
    let schema = "api_binary";
    let (mut db, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(5431)
        .user("ledger")
        .dbname("postgres")
        .connect(NoTls)
        .await
        .expect("Postgres is on port 5431");
    tokio::spawn(conn);
    db.batch_execute(&format!("drop schema if exists {schema} cascade"))
        .await
        .unwrap();
    migrate(&mut db, schema).await.unwrap();

    let dir = std::env::temp_dir().join(format!("ledger-api-test-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let db_file = dir.join("db");
    std::fs::write(
        &db_file,
        "host=127.0.0.1 port=5431 user=ledger dbname=postgres",
    )
    .unwrap();
    let tokens = dir.join("tokens.json");
    std::fs::write(
        &tokens,
        format!(r#"[{{"token":"{TOKEN}","tenant":"ten_acme","principal":"usr_ada"}}]"#),
    )
    .unwrap();
    let port = std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port();
    let addr = format!("127.0.0.1:{port}");
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let etcd = std::env::var("LEDGER_ETCD").unwrap_or_else(|_| "http://127.0.0.1:2379".into());

    let _service = Running(
        Command::new(env!("CARGO_BIN_EXE_ledger-api"))
            .env("LEDGER_NODE", "cell-a")
            .env("LEDGER_DB_FILE", &db_file)
            .env("LEDGER_DB_TLS", "off")
            .env("LEDGER_SCHEMA", schema)
            .env("LEDGER_LISTEN", &addr)
            .env("LEDGER_TOKENS_FILE", &tokens)
            .env("LEDGER_ETCD_ENDPOINTS", etcd)
            .env("LEDGER_ETCD_PREFIX", format!("/api-binary-test/{nanos}"))
            .stderr(Stdio::null())
            .spawn()
            .unwrap(),
    );

    let started = Instant::now();
    let health = loop {
        if let Some(r) = http(
            &addr,
            "GET /healthz HTTP/1.1\r\nhost: x\r\nconnection: close\r\n\r\n",
        ) {
            break r;
        }
        assert!(
            started.elapsed() < Duration::from_secs(20),
            "the service did not start"
        );
        std::thread::sleep(Duration::from_millis(200));
    };
    assert_eq!(health.0, 200, "{}", health.1);
    assert!(health.1.contains(r#""status":"ok""#) && health.1.contains(r#""cell":"cell-a""#));

    // It opens an account through the real control plane and the real cell.
    let body = r#"{"currency":"GBP"}"#;
    let request = format!(
        "POST /v1/accounts HTTP/1.1\r\nhost: x\r\nconnection: close\r\nauthorization: Bearer {TOKEN}\r\nidempotency-key: bin-0001\r\ncontent-type: application/json\r\ncontent-length: {}\r\n\r\n{body}",
        body.len()
    );
    let (status, opened) = http(&addr, &request).unwrap();
    assert_eq!(status, 201, "{opened}");
    assert!(opened.contains(r#""cell":"cell-a""#) && opened.contains(r#""epoch":1"#));
    let (status, health) = http(
        &addr,
        "GET /healthz HTTP/1.1\r\nhost: x\r\nconnection: close\r\n\r\n",
    )
    .unwrap();
    assert!(
        status == 200 && health.contains(r#""accounts_homed":1"#),
        "{health}"
    );

    // Without a token it refuses.
    let (status, refused) = http(
        &addr,
        "GET /v1/accounts/acc_x HTTP/1.1\r\nhost: x\r\nconnection: close\r\n\r\n",
    )
    .unwrap();
    assert!(status == 401 && refused.contains("unauthenticated"));

    db.batch_execute(&format!("drop schema if exists {schema} cascade"))
        .await
        .unwrap();
    let _ = std::fs::remove_dir_all(dir);
}

#[test]
fn it_refuses_to_start_without_its_configuration() {
    let out = Command::new(env!("CARGO_BIN_EXE_ledger-api"))
        .env_clear()
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(2));
    let said = String::from_utf8_lossy(&out.stderr);
    assert!(said.contains("LEDGER_NODE is not set"), "{said}");
}

/// Runs the binary with a complete, valid configuration plus the given extras, and returns what it
/// said. None of these reach the database: the checks come first.
fn refused(extra: &[(&str, &str)]) -> (Option<i32>, String) {
    ran(&[], extra)
}

/// The same, with command-line words (`migrate`) and what the run said on its standard output.
fn ran(args: &[&str], extra: &[(&str, &str)]) -> (Option<i32>, String) {
    let (code, said, _) = ran_both(args, extra);
    (code, said)
}

fn ran_both(args: &[&str], extra: &[(&str, &str)]) -> (Option<i32>, String, String) {
    static N: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
    let dir = std::env::temp_dir().join(format!(
        "ledger-api-refuse-{}-{}",
        std::process::id(),
        N.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let tokens = dir.join("tokens.json");
    std::fs::write(
        &tokens,
        format!(r#"[{{"token":"{TOKEN}","tenant":"ten_acme","principal":"usr_ada"}}]"#),
    )
    .unwrap();
    let db = dir.join("db");
    std::fs::write(&db, "host=127.0.0.1 port=1 user=x dbname=x").unwrap();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_ledger-api"));
    cmd.args(args)
        .env_clear()
        .env("LEDGER_NODE", "cell-a")
        .env("LEDGER_DB_FILE", &db)
        .env("LEDGER_DB_TLS", "off")
        .env("LEDGER_TOKENS_FILE", &tokens)
        .env("LEDGER_ETCD_ENDPOINTS", "http://127.0.0.1:1");
    for (k, v) in extra {
        cmd.env(k, v);
    }
    let out = cmd.output().unwrap();
    let _ = std::fs::remove_dir_all(dir);
    (
        out.status.code(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
        String::from_utf8_lossy(&out.stdout).into_owned(),
    )
}

/// K-19a: a start that cannot reach its database says which of four things was wrong, in one
/// line, and nothing from the connection string.
#[test]
fn a_start_that_cannot_reach_its_database_says_so_in_one_line_without_the_connection_string() {
    let (code, said) = refused(&[("LEDGER_DB_TLS", "on")]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: cannot connect to the cell's database: nothing answered at the address in db.conn"
    );
    assert_eq!(said.lines().count(), 1, "{said}");
    for leaked in ["127.0.0.1", "user", "port=1"] {
        assert!(
            !said.contains(leaked),
            "the line must not carry the connection string"
        );
    }
}

#[test]
fn a_database_authority_file_that_is_not_a_certificate_stops_the_start_without_its_text() {
    let dir = std::env::temp_dir().join(format!("ledger-api-dbca-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let ca = dir.join("db-ca.crt");
    std::fs::write(&ca, "text-that-must-not-be-echoed").unwrap();
    let (code, said) = refused(&[
        ("LEDGER_DB_TLS", "on"),
        ("LEDGER_DB_CA_FILE", ca.to_str().unwrap()),
    ]);
    let _ = std::fs::remove_dir_all(dir);
    assert_eq!(code, Some(2));
    assert_eq!(said.trim_end(), "ledger-api: db-ca.crt: not a certificate");
    assert!(!said.contains("must-not-be-echoed"));
}

/// S-16f: a Front Door id that is not an id stops the start, before the database, and is not echoed.
#[test]
fn a_front_door_id_that_is_not_an_id_stops_the_start_without_its_text() {
    let (code, said) = refused(&[("LEDGER_FRONT_DOOR_ID", "text-that-must-not-be-echoed")]);
    assert_eq!(code, Some(2), "{said}");
    assert_eq!(
        said.trim_end(),
        "ledger-api: LEDGER_FRONT_DOOR_ID: not an id"
    );
    assert!(!said.contains("must-not-be-echoed"));
    // A good one lets the start go on to the database, which is the next thing to fail here.
    let (_, said) = refused(&[
        (
            "LEDGER_FRONT_DOOR_ID",
            "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",
        ),
        ("LEDGER_DB_TLS", "on"),
    ]);
    assert!(
        said.contains("cannot connect to the cell's database"),
        "{said}"
    );
}

/// S-16d: the public listener's own certificate is two files or none, and neither is echoed.
#[test]
fn one_public_certificate_file_without_the_other_stops_the_start() {
    let (code, said) = refused(&[("LEDGER_PUBLIC_TLS_CERT_FILE", "/nonexistent/public.crt")]);
    assert_eq!(code, Some(2));
    assert!(
        said.contains("LEDGER_PUBLIC_TLS_CERT_FILE and LEDGER_PUBLIC_TLS_KEY_FILE are both needed"),
        "{said}"
    );
    let (code, said) = refused(&[("LEDGER_PUBLIC_TLS_KEY_FILE", "/nonexistent/public.key")]);
    assert_eq!(code, Some(2));
    assert!(said.contains("both needed"), "{said}");
}

#[test]
fn a_public_certificate_that_is_not_one_stops_the_start_without_its_text() {
    let dir = std::env::temp_dir().join(format!("ledger-api-public-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let (crt, key) = (dir.join("public.crt"), dir.join("public.key"));
    std::fs::write(&crt, "text-that-must-not-be-echoed").unwrap();
    std::fs::write(&key, "key-text-that-must-not-be-echoed").unwrap();
    let (code, said) = refused(&[
        ("LEDGER_PUBLIC_TLS_CERT_FILE", crt.to_str().unwrap()),
        ("LEDGER_PUBLIC_TLS_KEY_FILE", key.to_str().unwrap()),
    ]);
    let _ = std::fs::remove_dir_all(dir);
    assert_eq!(code, Some(2), "{said}");
    assert!(!said.contains("must-not-be-echoed"), "{said}");
}

/// With a good public pair and no cell pair, a listener off loopback may bind: the start goes on to
/// the database, which is the next thing to fail here.
#[test]
fn a_public_pair_alone_is_enough_to_bind_off_loopback() {
    let dir = std::env::temp_dir().join(format!("ledger-api-public-ok-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let key = rcgen::KeyPair::generate().unwrap();
    let cert = rcgen::CertificateParams::new(vec!["localhost".to_owned()])
        .unwrap()
        .self_signed(&key)
        .unwrap();
    let (crt, key_file) = (dir.join("public.crt"), dir.join("public.key"));
    std::fs::write(&crt, cert.pem()).unwrap();
    std::fs::write(&key_file, key.serialize_pem()).unwrap();
    let (_, said) = refused(&[
        ("LEDGER_LISTEN", "0.0.0.0:8443"),
        ("LEDGER_DB_TLS", "on"),
        ("LEDGER_PUBLIC_TLS_CERT_FILE", crt.to_str().unwrap()),
        ("LEDGER_PUBLIC_TLS_KEY_FILE", key_file.to_str().unwrap()),
    ]);
    let _ = std::fs::remove_dir_all(dir);
    assert!(
        said.contains("cannot connect to the cell's database"),
        "{said}"
    );
    assert!(!said.contains("TLS"), "{said}");
}

/// K-24a: the way the service signs in to its database is a setting with five words. Anything else
/// stops the start, and the stop does not quote what was given.
#[test]
fn it_refuses_a_database_sign_in_setting_that_is_not_one_of_the_five_words() {
    let (code, said) = refused(&[("LEDGER_DB_SIGN_IN", "maybe-a-password")]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: LEDGER_DB_SIGN_IN: must be password, aws_iam, azure_entra, gcp_iam or lakebase_oauth"
    );
    assert!(!said.contains("maybe-a-password"));
}

#[test]
fn it_refuses_a_password_in_db_conn_when_the_role_belongs_to_an_identity() {
    let dir = std::env::temp_dir().join(format!("ledger-api-idpw-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let file = dir.join("db");
    // Written at run time, so no password is in the source.
    std::fs::write(
        &file,
        format!("host=h user=x dbname=x {}=not-echoed", "password"),
    )
    .unwrap();
    for how in ["aws_iam", "azure_entra", "gcp_iam", "lakebase_oauth"] {
        let (code, said) = refused(&[
            ("LEDGER_DB_SIGN_IN", how),
            ("LEDGER_DB_FILE", file.to_str().unwrap()),
        ]);
        assert_eq!(code, Some(2), "{how}");
        assert_eq!(
            said.trim_end(),
            "ledger-api: LEDGER_DB_FILE: holds a password, but LEDGER_DB_SIGN_IN says the role belongs to an identity"
        );
        assert!(!said.contains("not-echoed"));
    }
    let _ = std::fs::remove_dir_all(dir);
}

#[test]
fn it_refuses_an_identity_sign_in_that_lacks_what_its_source_needs() {
    // The default db.conn names 127.0.0.1, which carries no AWS region.
    let (code, said) = refused(&[("LEDGER_DB_SIGN_IN", "aws_iam")]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: aws_iam: set LEDGER_DB_REGION, because the host does not carry a region"
    );
    let (code, said) = refused(&[("LEDGER_DB_SIGN_IN", "lakebase_oauth")]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: lakebase_oauth: set LEDGER_DB_OAUTH_FILE"
    );
}

/// K-24e: the word can come from the secret's `db-sign-in` file, which rotate-credentials writes.
#[test]
fn it_reads_how_to_sign_in_from_the_file_when_the_variable_is_not_set() {
    let dir = std::env::temp_dir().join(format!("ledger-api-signin-file-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let word = dir.join("db-sign-in");
    let conn = dir.join("db");
    std::fs::write(
        &conn,
        format!("host=h user=x dbname=x {}=not-echoed", "password"),
    )
    .unwrap();

    // A known word in the file is used: with an identity word, a password in db.conn is refused.
    std::fs::write(&word, "aws_iam\n").unwrap();
    let (code, said) = refused(&[
        ("LEDGER_DB_SIGN_IN_FILE", word.to_str().unwrap()),
        ("LEDGER_DB_FILE", conn.to_str().unwrap()),
    ]);
    assert_eq!(code, Some(2));
    assert!(
        said.contains("holds a password, but LEDGER_DB_SIGN_IN says"),
        "{said}"
    );
    assert!(!said.contains("not-echoed"));

    // A word the service does not know is refused, never read as a password, and not quoted.
    std::fs::write(&word, "maybe-a-password").unwrap();
    let (code, said) = refused(&[("LEDGER_DB_SIGN_IN_FILE", word.to_str().unwrap())]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: LEDGER_DB_SIGN_IN: must be password, aws_iam, azure_entra, gcp_iam or lakebase_oauth"
    );
    assert!(!said.contains("maybe-a-password"));

    // The variable wins over the file.
    std::fs::write(&word, "maybe-a-password").unwrap();
    let (_, said) = refused(&[
        ("LEDGER_DB_SIGN_IN", "password"),
        ("LEDGER_DB_SIGN_IN_FILE", word.to_str().unwrap()),
    ]);
    assert!(!said.contains("must be password"), "{said}");

    // A file that is missing or empty means the password, as with neither setting: the start gets
    // as far as the database, which is not there.
    let missing = dir.join("nothing-here");
    std::fs::write(&word, " \n").unwrap();
    for file in [&missing, &word] {
        let (code, said) = refused(&[
            ("LEDGER_DB_SIGN_IN_FILE", file.to_str().unwrap()),
            ("LEDGER_DB_TLS", "on"),
        ]);
        assert_eq!(code, Some(2));
        assert!(
            said.contains("cannot connect to the cell's database"),
            "{said}"
        );
    }
    let _ = std::fs::remove_dir_all(dir);
}

/// K-24cc: the role step refuses to run unless the cell signs in as aws_iam and the administrator's
/// file is there, and it never prints the host, the user or the password it was given.
#[test]
fn managed_role_refuses_without_an_aws_cell_or_the_administrators_file_and_prints_no_secret() {
    let dir = std::env::temp_dir().join(format!("ledger-api-role-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let admin = dir.join("admin.conn");
    // Written at run time, so no password is in the source.
    std::fs::write(
        &admin,
        format!(
            "host=db-marker.internal port=1 user=marker_admin {}=marker-secret dbname=postgres",
            "password"
        ),
    )
    .unwrap();

    // Not an aws_iam cell: refused before it reads or connects to anything.
    let (code, said) = ran(
        &["managed-role"],
        &[("LEDGER_ADMIN_DB_FILE", admin.to_str().unwrap())],
    );
    assert_eq!(code, Some(2));
    assert!(
        said.contains("only a cell that signs in as aws_iam"),
        "{said}"
    );

    // An aws_iam cell with no administrator's file.
    let (code, said) = ran(&["managed-role"], &[("LEDGER_DB_SIGN_IN", "aws_iam")]);
    assert_eq!(code, Some(2));
    assert!(said.contains("LEDGER_ADMIN_DB_FILE is not set"), "{said}");

    // A role name that is refused is refused with no connection made.
    let (code, said) = ran(
        &["managed-role"],
        &[
            ("LEDGER_DB_SIGN_IN", "aws_iam"),
            ("LEDGER_ADMIN_DB_FILE", admin.to_str().unwrap()),
            ("LEDGER_APPLICATION_ROLE", "ledger_admin"),
        ],
    );
    assert_eq!(code, Some(2));
    assert!(said.contains("cannot be the administrator"), "{said}");

    // A sign-in that fails says so and why, in a fixed phrase, and names nothing.
    let (code, said) = ran(
        &["managed-role"],
        &[
            ("LEDGER_DB_SIGN_IN", "aws_iam"),
            ("LEDGER_ADMIN_DB_FILE", admin.to_str().unwrap()),
            ("LEDGER_DB_TLS", "off"),
        ],
    );
    assert_eq!(code, Some(2));
    assert!(
        said.trim_end().starts_with(
            "ledger-api: managed-role: the administrator could not sign in to the database: "
        ),
        "{said}"
    );
    for private in ["marker-secret", "db-marker", "marker_admin"] {
        assert!(!said.contains(private), "{said}");
    }
    let _ = std::fs::remove_dir_all(dir);
}

/// K-24bj: the role step for a Lakebase cell needs the service principal's application id as the
/// role, the administrator's own sign-in file (never the API's), and it names nothing it was given.
#[test]
fn managed_role_for_lakebase_refuses_what_is_not_safe_and_prints_no_secret() {
    let dir = std::env::temp_dir().join(format!("ledger-api-lakebase-role-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let admin = dir.join("admin.conn");
    std::fs::write(
        &admin,
        "host=db-marker.internal port=1 user=marker_admin dbname=databricks_postgres",
    )
    .unwrap();
    // Written at run time, so no secret is in the source.
    let oauth = dir.join("admin-oauth.json");
    std::fs::write(
        &oauth,
        format!(
            r#"{{"workspace":"http://127.0.0.1:1","client_id":"marker-id","client_{}":"marker-secret","endpoint":"marker-endpoint"}}"#,
            "secret"
        ),
    )
    .unwrap();
    let app = "8c01cfb1-62c9-4a09-88a8-e195f4b01b08";
    let base = |extra: &[(&'static str, String)]| {
        let mut env: Vec<(&str, String)> = vec![
            ("LEDGER_DB_SIGN_IN", "lakebase_oauth".to_owned()),
            ("LEDGER_ADMIN_DB_FILE", admin.to_str().unwrap().to_owned()),
            ("LEDGER_DB_TLS", "off".to_owned()),
        ];
        env.extend(extra.iter().cloned());
        let pairs: Vec<(&str, &str)> = env.iter().map(|(k, v)| (*k, v.as_str())).collect();
        ran(&["managed-role"], &pairs)
    };

    // No role named: a Lakebase role has no default, because it is an application id.
    let (code, said) = base(&[]);
    assert_eq!(code, Some(2));
    assert!(said.contains("set LEDGER_APPLICATION_ROLE"), "{said}");

    // A name that is not an application id, with no connection made.
    let (code, said) = base(&[("LEDGER_APPLICATION_ROLE", "ledger_app".to_owned())]);
    assert_eq!(code, Some(2));
    assert!(said.contains("application id"), "{said}");

    // No administrator's sign-in file of its own.
    let (code, said) = base(&[("LEDGER_APPLICATION_ROLE", app.to_owned())]);
    assert_eq!(code, Some(2));
    assert!(
        said.contains("LEDGER_ADMIN_OAUTH_FILE is not set"),
        "{said}"
    );

    // The administrator's file is the API's own: refused, so the administrator's credential can never
    // be the one the API reads.
    let (code, said) = base(&[
        ("LEDGER_APPLICATION_ROLE", app.to_owned()),
        (
            "LEDGER_ADMIN_OAUTH_FILE",
            oauth.to_str().unwrap().to_owned(),
        ),
        ("LEDGER_DB_OAUTH_FILE", oauth.to_str().unwrap().to_owned()),
    ]);
    assert_eq!(code, Some(2));
    assert!(said.contains("must not be the API's own"), "{said}");

    // A sign-in that fails says so, in a fixed phrase, and names nothing.
    let (code, said) = base(&[
        ("LEDGER_APPLICATION_ROLE", app.to_owned()),
        (
            "LEDGER_ADMIN_OAUTH_FILE",
            oauth.to_str().unwrap().to_owned(),
        ),
    ]);
    assert_eq!(code, Some(2));
    assert!(
        said.trim_end().starts_with(
            "ledger-api: managed-role: the administrator could not sign in to the database: "
        ),
        "{said}"
    );
    for private in [
        "marker-secret",
        "marker-id",
        "marker-endpoint",
        "db-marker",
        "marker_admin",
        app,
        "127.0.0.1",
    ] {
        assert!(!said.contains(private), "{said}");
    }
    let _ = std::fs::remove_dir_all(dir);
}

#[test]
fn it_refuses_a_public_listener_off_loopback_without_tls() {
    let (code, said) = refused(&[("LEDGER_LISTEN", "0.0.0.0:8080")]);
    assert_eq!(code, Some(2));
    assert!(said.contains("not loopback"), "{said}");
}

#[test]
fn it_refuses_an_internal_listener_off_loopback_without_mutual_tls() {
    let (code, said) = refused(&[("LEDGER_INTERNAL_LISTEN", "10.1.2.3:9090")]);
    assert_eq!(code, Some(2));
    assert!(
        said.contains("LEDGER_INTERNAL_LISTEN") && said.contains("not loopback"),
        "{said}"
    );
}

#[test]
fn it_refuses_the_retired_peer_database_setting() {
    let (code, said) = refused(&[("LEDGER_PEERS_FILE", "/nonexistent")]);
    assert_eq!(code, Some(2));
    assert!(said.contains("LEDGER_PEERS_FILE is retired"), "{said}");
}

#[test]
fn it_refuses_an_https_etcd_endpoint_without_client_files() {
    let (code, said) = refused(&[("LEDGER_ETCD_ENDPOINTS", "https://10.0.0.1:2379")]);
    assert_eq!(code, Some(2));
    assert!(
        said.contains("https") && said.contains("LEDGER_ETCD_CA_FILE"),
        "{said}"
    );
}

#[test]
fn it_refuses_some_but_not_all_of_the_etcd_files() {
    let (code, said) = refused(&[
        ("LEDGER_ETCD_ENDPOINTS", "https://10.0.0.1:2379"),
        ("LEDGER_ETCD_CA_FILE", "/nonexistent/ca.crt"),
    ]);
    assert_eq!(code, Some(2));
    assert!(said.contains("all three or none"), "{said}");
}

#[test]
fn it_refuses_etcd_files_with_a_plain_http_endpoint_off_loopback() {
    let (code, said) = refused(&[
        ("LEDGER_ETCD_ENDPOINTS", "http://10.0.0.1:2379"),
        ("LEDGER_ETCD_CA_FILE", "/nonexistent/ca.crt"),
        ("LEDGER_ETCD_CERT_FILE", "/nonexistent/client.crt"),
        ("LEDGER_ETCD_KEY_FILE", "/nonexistent/client.key"),
    ]);
    assert_eq!(code, Some(2));
    assert!(said.contains("plain http"), "{said}");
}

/// One request to a TLS listener, checking its certificate against `ca`.
async fn https(port: u16, ca_pem: &str, request: &str) -> Option<(u16, String)> {
    use ledger_api::tls::provider as default_provider;
    use rustls_pki_types::{CertificateDer, ServerName, pem::PemObject};
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let mut roots = rustls::RootCertStore::empty();
    for c in CertificateDer::pem_slice_iter(ca_pem.as_bytes()) {
        roots.add(c.ok()?).ok()?;
    }
    let config = rustls::ClientConfig::builder_with_provider(Arc::new(default_provider()))
        .with_safe_default_protocol_versions()
        .ok()?
        .with_root_certificates(roots)
        .with_no_client_auth();
    let tcp = tokio::net::TcpStream::connect(("127.0.0.1", port))
        .await
        .ok()?;
    let mut tls = tokio_rustls::TlsConnector::from(Arc::new(config))
        .connect(ServerName::try_from("localhost").ok()?, tcp)
        .await
        .ok()?;
    tls.write_all(request.as_bytes()).await.ok()?;
    let mut out = Vec::new();
    let _ = tokio::time::timeout(Duration::from_secs(5), tls.read_to_end(&mut out)).await;
    let out = String::from_utf8_lossy(&out).into_owned();
    let status = out.split_whitespace().nth(1)?.parse().ok()?;
    Some((
        status,
        out.split("\r\n\r\n").nth(1).unwrap_or("").to_owned(),
    ))
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

fn post_request(path: &str, key: &str, body: &str) -> String {
    format!(
        "POST {path} HTTP/1.1\r\nhost: localhost\r\nconnection: close\r\nauthorization: Bearer {TOKEN}\r\nidempotency-key: {key}\r\ncontent-type: application/json\r\ncontent-length: {}\r\n\r\n{body}",
        body.len()
    )
}

fn field(json: &str, name: &str) -> String {
    let v: serde_json::Value = serde_json::from_str(json).unwrap();
    v[name].as_str().unwrap().to_owned()
}

/// Two real services, two real cells and real etcd, calling each other over mutual TLS.
#[tokio::test]
#[ignore = "needs Postgres on ports 5431 and 5432 and etcd on 2379"]
async fn two_cells_move_value_through_the_real_binaries_over_mutual_tls() {
    use rcgen::{
        BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, KeyPair,
        KeyUsagePurpose,
    };
    let schema = "api_two_cells";
    for port in [5431u16, 5432] {
        let (mut db, conn) = tokio_postgres::Config::new()
            .host("127.0.0.1")
            .port(port)
            .user("ledger")
            .dbname("postgres")
            .connect(NoTls)
            .await
            .expect("Postgres is up");
        tokio::spawn(conn);
        db.batch_execute(&format!("drop schema if exists {schema} cascade"))
            .await
            .unwrap();
        migrate(&mut db, schema).await.unwrap();
    }

    let dir = std::env::temp_dir().join(format!("ledger-api-two-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    // One authority, and one certificate that both cells use as server and client.
    let ca_key = KeyPair::generate().unwrap();
    let mut ca_params = CertificateParams::new(vec![]).unwrap();
    ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    ca_params.key_usages = vec![KeyUsagePurpose::KeyCertSign];
    let ca = ca_params.self_signed(&ca_key).unwrap();
    let key = KeyPair::generate().unwrap();
    let mut params = CertificateParams::new(vec!["localhost".to_owned()]).unwrap();
    params.extended_key_usages = vec![
        ExtendedKeyUsagePurpose::ServerAuth,
        ExtendedKeyUsagePurpose::ClientAuth,
    ];
    let ca_issuer = rcgen::Issuer::new(ca_params, ca_key);
    let cert = params.signed_by(&key, &ca_issuer).unwrap();
    let write = |name: &str, text: String| {
        let p = dir.join(name);
        std::fs::write(&p, text).unwrap();
        p
    };
    let (crt, key_file, ca_file) = (
        write("crt", cert.pem()),
        write("key", key.serialize_pem()),
        write("ca", ca.pem()),
    );
    let tokens = write(
        "tokens.json",
        format!(r#"[{{"token":"{TOKEN}","tenant":"ten_acme","principal":"usr_ada"}}]"#),
    );
    let cell_a = "c".repeat(40);
    let cell_b = "d".repeat(40);
    let auth = write(
        "auth.json",
        format!(
            r#"[{{"token":"{cell_a}","cell":"cell-a","tenants":["ten_acme"]}},{{"token":"{cell_b}","cell":"cell-b","tenants":["ten_acme"]}}]"#
        ),
    );
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let etcd = std::env::var("LEDGER_ETCD").unwrap_or_else(|_| "http://127.0.0.1:2379".into());

    let mut services = Vec::new();
    let mut ports = Vec::new();
    for (name, db_port) in [("cell-a", 5431u16), ("cell-b", 5432)] {
        let (public, internal) = (free_port(), free_port());
        ports.push((public, internal));
        services.push((name, db_port, public, internal));
    }
    let mut running = Vec::new();
    for (i, (name, db_port, public, internal)) in services.iter().enumerate() {
        let other = ports[1 - i].1;
        let (other_name, my_token_for_other) = if i == 0 {
            ("cell-b", &cell_a)
        } else {
            ("cell-a", &cell_b)
        };
        let db_file = write(
            &format!("db-{name}"),
            format!("host=127.0.0.1 port={db_port} user=ledger dbname=postgres"),
        );
        let cells = write(
            &format!("cells-{name}.json"),
            format!(
                r#"{{"{other_name}":{{"url":"https://localhost:{other}","token":"{my_token_for_other}"}}}}"#
            ),
        );
        running.push(Running(
            Command::new(env!("CARGO_BIN_EXE_ledger-api"))
                .env("LEDGER_NODE", name)
                .env("LEDGER_DB_FILE", db_file)
                .env("LEDGER_DB_TLS", "off")
                .env("LEDGER_SCHEMA", schema)
                .env("LEDGER_LISTEN", format!("127.0.0.1:{public}"))
                .env("LEDGER_INTERNAL_LISTEN", format!("127.0.0.1:{internal}"))
                .env("LEDGER_INTERNAL_AUTH_FILE", &auth)
                .env("LEDGER_CELLS_FILE", cells)
                .env("LEDGER_TLS_CERT_FILE", &crt)
                .env("LEDGER_TLS_KEY_FILE", &key_file)
                .env("LEDGER_TLS_CA_FILE", &ca_file)
                .env("LEDGER_TOKENS_FILE", &tokens)
                .env("LEDGER_ETCD_ENDPOINTS", &etcd)
                .env("LEDGER_ETCD_PREFIX", format!("/api-two-cells/{nanos}"))
                .stderr(Stdio::null())
                .spawn()
                .unwrap(),
        ));
    }
    let ca_pem = ca.pem();
    let port = |i: usize| ports[i].0;
    for i in 0..2 {
        let started = Instant::now();
        loop {
            if https(
                port(i),
                &ca_pem,
                "GET /healthz HTTP/1.1\r\nhost: localhost\r\nconnection: close\r\n\r\n",
            )
            .await
            .is_some()
            {
                break;
            }
            assert!(
                started.elapsed() < Duration::from_secs(20),
                "cell {i} did not start"
            );
            tokio::time::sleep(Duration::from_millis(200)).await;
        }
    }

    // The public listener serves TLS too, and refuses plain HTTP.
    assert!(
        http(
            &format!("127.0.0.1:{}", port(0)),
            "GET /healthz HTTP/1.1\r\nhost: x\r\nconnection: close\r\n\r\n"
        )
        .is_none()
    );

    let (status, payer) = https(
        port(0),
        &ca_pem,
        &post_request(
            "/v1/accounts",
            "p-1",
            r#"{"currency":"GBP","overdraft_limit":{"minor":1000,"currency":"GBP"}}"#,
        ),
    )
    .await
    .unwrap();
    assert_eq!(status, 201, "{payer}");
    let (status, payee) = https(
        port(1),
        &ca_pem,
        &post_request("/v1/accounts", "p-2", r#"{"currency":"GBP"}"#),
    )
    .await
    .unwrap();
    assert_eq!(status, 201, "{payee}");
    let (payer, payee) = (field(&payer, "account_id"), field(&payee, "account_id"));

    let body = format!(
        r#"{{"payer_account_id":"{payer}","payee_account_id":"{payee}","amount":{{"minor":40,"currency":"GBP"}}}}"#
    );
    let (status, done) = https(
        port(0),
        &ca_pem,
        &post_request("/v1/transfers", "t-1", &body),
    )
    .await
    .unwrap();
    assert_eq!(status, 201, "{done}");
    assert!(
        done.contains(r#""replayed":false"#) && done.contains("cell-b"),
        "{done}"
    );
    let (status, again) = https(
        port(0),
        &ca_pem,
        &post_request("/v1/transfers", "t-1", &body),
    )
    .await
    .unwrap();
    assert_eq!(status, 201);
    assert!(again.contains(r#""replayed":true"#), "{again}");

    // The payee's own cell shows the credit.
    let (status, balances) = https(
        port(1),
        &ca_pem,
        &format!("GET /v1/accounts/{payee}/balances HTTP/1.1\r\nhost: localhost\r\nconnection: close\r\nauthorization: Bearer {TOKEN}\r\n\r\n"),
    )
    .await
    .unwrap();
    assert_eq!(status, 200, "{balances}");
    assert!(balances.contains(r#""posted":{"minor":40"#), "{balances}");

    drop(running);
    for port in [5431u16, 5432] {
        let (db, conn) = tokio_postgres::Config::new()
            .host("127.0.0.1")
            .port(port)
            .user("ledger")
            .dbname("postgres")
            .connect(NoTls)
            .await
            .unwrap();
        tokio::spawn(conn);
        db.batch_execute(&format!("drop schema if exists {schema} cascade"))
            .await
            .unwrap();
    }
    let _ = std::fs::remove_dir_all(dir);
}

// K-25: `ledger-api migrate` puts the ledger schema on a cell that was built empty.

#[test]
fn migrate_that_cannot_reach_the_database_says_so_in_one_line_and_prints_no_connection_detail() {
    let (code, said, printed) = ran_both(&["migrate"], &[("LEDGER_DB_TLS", "on")]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: cannot connect to the cell's database: nothing answered at the address in db.conn"
    );
    assert!(printed.is_empty(), "{printed}");
    for leaked in ["127.0.0.1", "user", "port=1"] {
        assert!(!said.contains(leaked), "{said}");
    }
}

#[test]
fn migrate_refuses_a_schema_name_that_is_not_plain_before_it_connects() {
    let (code, said) = ran(&["migrate"], &[("LEDGER_SCHEMA", "bad name; drop")]);
    assert_eq!(code, Some(2));
    assert!(said.starts_with("ledger-api: "), "{said}");
    assert!(!said.contains("cannot connect"), "{said}");
}

#[test]
fn a_word_other_than_migrate_is_refused() {
    let (code, said) = ran(&["serve"], &[]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: the commands are `migrate` and `managed-role`; with none, it serves"
    );
}

async fn lab(schema: &str) -> (tokio_postgres::Client, std::path::PathBuf) {
    let (db, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(5431)
        .user("ledger")
        .dbname("postgres")
        .connect(NoTls)
        .await
        .expect("Postgres is on port 5431");
    tokio::spawn(conn);
    db.batch_execute(&format!("drop schema if exists {schema} cascade"))
        .await
        .unwrap();
    let dir = std::env::temp_dir().join(format!(
        "ledger-api-migrate-{schema}-{}",
        std::process::id()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let file = dir.join("db");
    std::fs::write(
        &file,
        "host=127.0.0.1 port=5431 user=ledger dbname=postgres",
    )
    .unwrap();
    (db, file)
}

fn versions_in(rows: Vec<tokio_postgres::Row>) -> Vec<i32> {
    rows.iter().map(|r| r.get::<_, i32>(0)).collect()
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn migrate_builds_the_schema_on_an_empty_cell_then_changes_nothing_and_prints_no_connection_detail()
 {
    let schema = "api_migrate_cmd";
    let (db, file) = lab(schema).await;
    let latest = ledger_store::MIGRATIONS.last().unwrap().version;
    let count = ledger_store::MIGRATIONS.len();
    let extra = [
        ("LEDGER_DB_FILE", file.to_str().unwrap()),
        ("LEDGER_SCHEMA", schema),
    ];

    let (code, said, printed) = ran_both(&["migrate"], &extra);
    assert_eq!(code, Some(0), "{said}");
    assert_eq!(
        printed.trim_end(),
        format!(
            "ledger-api: schema {schema} is at version {latest} ({count} applied, 0 already there)"
        )
    );
    // What the schema needs, which the service checks at its own start.
    db.query_opt(&format!("select 1 from {schema}.api_request limit 1"), &[])
        .await
        .unwrap();

    let (code, said, printed) = ran_both(&["migrate"], &extra);
    assert_eq!(code, Some(0), "{said}");
    assert_eq!(
        printed.trim_end(),
        format!(
            "ledger-api: schema {schema} is at version {latest} (0 applied, {count} already there)"
        )
    );
    let rows = db
        .query(
            &format!("select version from {schema}.schema_migrations order by 1"),
            &[],
        )
        .await
        .unwrap();
    assert_eq!(versions_in(rows).len(), count);
    for leaked in ["127.0.0.1", "port=5431", "user=ledger"] {
        assert!(!printed.contains(leaked) && !said.contains(leaked));
    }
    db.batch_execute(&format!("drop schema {schema} cascade"))
        .await
        .unwrap();
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn a_migration_that_fails_stops_the_command_and_leaves_the_last_good_version() {
    let schema = "api_migrate_fail";
    let (db, file) = lab(schema).await;
    // Migration 5 makes `repl_buffer`. Something else already holds the name, so migrations 1 to 4
    // apply and 5 fails.
    db.batch_execute(&format!(
        "create schema {schema}; create table {schema}.repl_buffer (x int)"
    ))
    .await
    .unwrap();
    let (code, said, printed) = ran_both(
        &["migrate"],
        &[
            ("LEDGER_DB_FILE", file.to_str().unwrap()),
            ("LEDGER_SCHEMA", schema),
        ],
    );
    assert_eq!(code, Some(2));
    assert!(
        said.starts_with(
            "ledger-api: the migration failed, and the schema stays at its last good version: "
        ),
        "{said}"
    );
    assert!(printed.is_empty(), "{printed}");
    let rows = db
        .query(
            &format!("select version from {schema}.schema_migrations order by 1"),
            &[],
        )
        .await
        .unwrap();
    assert_eq!(versions_in(rows), vec![1, 2, 3, 4]);
    db.batch_execute(&format!("drop schema {schema} cascade"))
        .await
        .unwrap();
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn the_normal_start_never_changes_the_schema_and_still_says_to_migrate_first() {
    let schema = "api_migrate_never";
    let (db, file) = lab(schema).await;
    let (code, said) = refused(&[
        ("LEDGER_DB_FILE", file.to_str().unwrap()),
        ("LEDGER_SCHEMA", schema),
    ]);
    assert_eq!(code, Some(2));
    assert_eq!(
        said.trim_end(),
        "ledger-api: the cell's database has no ledger schema at this version: migrate it first"
    );
    let made: bool = db
        .query_one(
            "select exists (select 1 from pg_namespace where nspname = $1)",
            &[&schema],
        )
        .await
        .unwrap()
        .get(0);
    assert!(!made, "the start must not make the schema");
}

#[test]
fn managed_role_on_azure_and_google_cloud_asks_for_what_ties_the_role_and_prints_none_of_it() {
    let dir = std::env::temp_dir().join(format!("ledger-api-role-clouds-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let admin = dir.join("admin.conn");
    std::fs::write(
        &admin,
        format!(
            "host=db-marker.internal port=1 user=marker_admin {}=marker-secret dbname=postgres",
            "password"
        ),
    )
    .unwrap();
    let admin = admin.to_str().unwrap();
    // The object id file holds something that is not an id: it is refused and never quoted.
    let bad_id = dir.join("object-id");
    std::fs::write(&bad_id, "marker-not-an-object-id\n").unwrap();
    for (pairs, says) in [
        // Azure with no object id and no file.
        (
            vec![("LEDGER_DB_SIGN_IN", "azure_entra")],
            "LEDGER_APPLICATION_OBJECT_ID",
        ),
        // Azure with a file that cannot be read.
        (
            vec![
                ("LEDGER_DB_SIGN_IN", "azure_entra"),
                (
                    "LEDGER_APPLICATION_OBJECT_ID_FILE",
                    "/nonexistent/object-id",
                ),
            ],
            "LEDGER_APPLICATION_OBJECT_ID",
        ),
        // Azure with a file that does not hold an object id.
        (
            vec![
                ("LEDGER_DB_SIGN_IN", "azure_entra"),
                (
                    "LEDGER_APPLICATION_OBJECT_ID_FILE",
                    bad_id.to_str().unwrap(),
                ),
            ],
            "an Entra object id is a lower case UUID",
        ),
        // Google Cloud has no default role, because only the IAM user works.
        (
            vec![("LEDGER_DB_SIGN_IN", "gcp_iam")],
            "LEDGER_APPLICATION_ROLE to the IAM user",
        ),
        // And a role that is not an IAM user is refused with no connection made.
        (
            vec![
                ("LEDGER_DB_SIGN_IN", "gcp_iam"),
                ("LEDGER_APPLICATION_ROLE", "ledger_app"),
            ],
            "a role, database or schema name is not allowed",
        ),
    ] {
        let mut all = vec![("LEDGER_ADMIN_DB_FILE", admin)];
        all.extend(pairs);
        let (code, said) = ran(&["managed-role"], &all);
        assert_eq!(code, Some(2), "{said}");
        assert!(said.contains(says), "{says}: {said}");
        for private in [
            "marker-secret",
            "db-marker",
            "marker_admin",
            "marker-not-an-object-id",
            "/nonexistent",
        ] {
            assert!(!said.contains(private), "{said}");
        }
    }
    let _ = std::fs::remove_dir_all(dir);
}
