//! The primary's first start makes the application role and writes its connection string into the
//! API secret (K-19db). This runs a real PostgreSQL server through the agent's own `prepare`, so
//! it needs the server binaries and a user that is not root. Without them it says so and stops.
//! The image workflow proves the same in a container (`containers.rs`).

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use node_agent::config::NodeConfig;
use node_agent::node::{self, NodeError};
use node_agent::plan::Paths;
use node_agent::store::{FileStore, SecretStore, StoreError};

fn bin() -> Option<PathBuf> {
    let found = std::fs::read_dir("/usr/lib/postgresql").ok()?;
    let mut versions: Vec<PathBuf> = found.flatten().map(|e| e.path().join("bin")).collect();
    versions.sort();
    versions.into_iter().rev().find(|b| {
        b.join("postgres").exists() && b.join("initdb").exists() && b.join("psql").exists()
    })
}

fn is_root() -> bool {
    Command::new("id")
        .arg("-u")
        .output()
        .map(|o| o.stdout == b"0\n")
        .unwrap_or(false)
}

const MARKERS: &str = r#"{"ca.crt":"CA-MARKER","tokens.json":"TOKENS-MARKER"}"#;

struct Setup {
    dir: PathBuf,
    paths: Paths,
    config: NodeConfig,
    port: u16,
}

fn openssl(dir: &Path, args: &[&str]) {
    let out = Command::new("openssl")
        .args(args)
        .current_dir(dir)
        .output()
        .expect("openssl");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
}

fn setup(bin: &Path, name: &str) -> Setup {
    let dir = std::env::temp_dir().join(format!("{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let tls = dir.join("tls-in");
    std::fs::create_dir_all(&tls).unwrap();
    // Throwaway certificates for this run, never committed.
    openssl(
        &tls,
        &[
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            "ca.key",
            "-out",
            "ca.crt",
            "-subj",
            "/CN=test-ca",
            "-days",
            "2",
        ],
    );
    openssl(
        &tls,
        &[
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            "server.key",
            "-out",
            "server.csr",
            "-subj",
            "/CN=localhost",
        ],
    );
    openssl(
        &tls,
        &[
            "x509",
            "-req",
            "-in",
            "server.csr",
            "-CA",
            "ca.crt",
            "-CAkey",
            "ca.key",
            "-CAcreateserial",
            "-out",
            "server.crt",
            "-days",
            "2",
        ],
    );
    let port = std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port();
    let config = NodeConfig::from_json(&format!(
        r#"{{"tenant":"ten_test","node":"n1","role":"primary","postgres_version":16,"primary_address":"127.0.0.1","synchronous_standby_names":"ANY 1 (n2)","secret_id":"admin","port":{port},"secret_store":{{"kind":"file","dir":"{d}/secrets"}},"api_secret":"api","api_host":"127.0.0.1"}}"#,
        d = dir.display()
    ))
    .unwrap();
    let _ = bin;
    let paths = Paths {
        bin: bin.to_path_buf(),
        data: dir.join("data"),
        run: dir.join("run"),
        tls_in: tls,
    };
    Setup {
        dir,
        paths,
        config,
        port,
    }
}

fn stores(s: &Setup) -> FileStore {
    FileStore::new(s.dir.join("secrets"))
}

#[test]
fn the_first_start_makes_a_role_that_owns_only_the_ledger_schema_and_writes_its_connection() {
    let Some(bin) = bin() else {
        eprintln!("skipped: no PostgreSQL server binary here");
        return;
    };
    if is_root() {
        eprintln!("skipped: PostgreSQL will not run as root");
        return;
    }
    let s = setup(&bin, "app-role");
    let store = stores(&s);
    store.put("api", MARKERS).unwrap();
    let mut command = node::prepare(
        &s.config,
        &s.paths,
        &store,
        Some(&store),
        Duration::from_secs(1),
    )
    .unwrap_or_else(|e| panic!("prepare: {e}"));

    // The connection string is in the API secret, beside the entries that were there.
    let api: serde_json::Value = serde_json::from_str(&store.get("api").unwrap()).unwrap();
    assert_eq!(api["ca.crt"], "CA-MARKER");
    assert_eq!(api["tokens.json"], "TOKENS-MARKER");
    let conn = api["db.conn"].as_str().unwrap().to_string();
    assert!(conn.contains("user=ledger_app") && conn.contains("sslmode=require"));
    let admin = store.get("admin").unwrap();
    assert!(
        !conn.contains(&admin),
        "the role's password is not the administrator's"
    );

    let mut server = command
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let run = |sql: &str| {
        Command::new(bin.join("psql"))
            .args(["-X", "-At", "-v", "ON_ERROR_STOP=1"])
            .arg(&conn)
            // The test has no standby, so a commit would wait for one. Local is enough here.
            .env("PGOPTIONS", "-c synchronous_commit=local")
            .arg("-c")
            .arg(sql)
            .output()
            .unwrap()
    };
    let mut ready = false;
    for _ in 0..60 {
        if run("select 1").status.success() {
            ready = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(500));
    }
    let result = std::panic::catch_unwind(|| {
        assert!(
            ready,
            "the server did not take the stored connection string"
        );
        let out = run("select current_user || '/' || current_schema()");
        assert_eq!(
            String::from_utf8_lossy(&out.stdout).trim(),
            "ledger_app/ledger"
        );
        assert!(
            run("create table ledger.t (x int)").status.success(),
            "it can make tables in its schema"
        );
        assert!(
            !run("create table public.t (x int)").status.success(),
            "not in the public schema"
        );
        assert!(
            !run("create role other").status.success(),
            "it cannot make roles"
        );
        assert!(
            !run("create database other").status.success(),
            "it cannot make databases"
        );
        assert!(
            !run("create temporary table z (x int)").status.success(),
            "no temporary tables"
        );
        let attrs = run(
            "select rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls from pg_roles where rolname = 'ledger_app'",
        );
        assert_eq!(String::from_utf8_lossy(&attrs.stdout).trim(), "f|f|f|f|f");
        let owned = run(
            "select string_agg(nspname, ',') from pg_namespace n join pg_roles r on r.oid = n.nspowner where r.rolname = 'ledger_app'",
        );
        assert_eq!(
            String::from_utf8_lossy(&owned.stdout).trim(),
            "ledger",
            "it owns one schema"
        );
    });
    let _ = server.kill();
    let _ = server.wait();
    let _ = std::fs::remove_dir_all(&s.dir);
    let _ = s.port;
    if let Err(e) = result {
        std::panic::resume_unwind(e);
    }
}

/// An API secret that takes no writes.
struct ReadOnly(Mutex<String>);
impl SecretStore for ReadOnly {
    fn put(&self, _: &str, _: &str) -> Result<(), StoreError> {
        Err(StoreError::Write("Secrets Manager answered 403".into()))
    }
    fn get(&self, _: &str) -> Result<String, StoreError> {
        Ok(self.0.lock().unwrap().clone())
    }
}

#[test]
fn a_node_that_cannot_write_the_api_secret_stops_before_it_makes_anything() {
    let Some(bin) = bin() else {
        eprintln!("skipped: no PostgreSQL server binary here");
        return;
    };
    if is_root() {
        eprintln!("skipped: PostgreSQL will not run as root");
        return;
    }
    let s = setup(&bin, "app-role-refused");
    let store = stores(&s);
    let api = ReadOnly(Mutex::new(MARKERS.into()));
    let error = node::prepare(
        &s.config,
        &s.paths,
        &store,
        Some(&api),
        Duration::from_secs(1),
    )
    .map(|_| ())
    .unwrap_err();
    assert!(matches!(error, NodeError::ApiSecret(_)), "{error}");
    assert!(!error.to_string().contains("MARKER"));
    // Nothing was made: no cluster, and no administrator credential kept anywhere.
    assert!(!s.paths.data.join("PG_VERSION").exists());
    assert!(store.get("admin").is_err());
    let _ = std::fs::remove_dir_all(&s.dir);
}
