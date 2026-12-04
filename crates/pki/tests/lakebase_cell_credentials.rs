//! K-24bm: for a Lakebase cell a credentials run writes `db.conn` (the project's host and port, the
//! service principal's application id as the user, no password) and `db-sign-in` as
//! `lakebase_oauth` into the cell's API secret. It never writes the client secret or
//! `db-oauth.json` there, and it leaves the Databricks secret alone. Simulated stores only.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use ledger_pki::manifest::{Authority, CellEntry, Database, DatabaseKind, SignIn};
use ledger_pki::{
    AdministratorCopy, Cloud, Kind, Manifest, MemorySigner, MemoryStore, PkiError, Rotation,
    SecretStore, Signer,
};
use serde_json::Value;
use time::OffsetDateTime;

const CA: &str = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n";
const APPLICATION_ID: &str = "0b6f2d3e-4c1a-4f7e-9a52-3d8e1c7b6a90";
const DATABRICKS_SECRET: &str = "ledger-databricks-client";
const CLIENT_SECRET_MARKER: &str = "CLIENT-SECRET-MARKER";

struct Watching {
    inner: MemoryStore,
    reads: Mutex<Vec<String>>,
    writes: Mutex<Vec<String>>,
}

impl SecretStore for Watching {
    fn read(&self, cloud: Cloud, secret: &str) -> Result<Option<String>, PkiError> {
        self.reads.lock().unwrap().push(secret.to_owned());
        self.inner.read(cloud, secret)
    }
    fn write(&self, cloud: Cloud, secret: &str, value: &str) -> Result<(), PkiError> {
        self.writes.lock().unwrap().push(secret.to_owned());
        self.inner.write(cloud, secret, value)
    }
}

fn lakebase(name: &str, cloud: Cloud, sign_in: SignIn, role: Option<&str>) -> CellEntry {
    CellEntry {
        name: name.into(),
        cloud,
        secret: format!("api-of-{name}"),
        address: "10.1.0.1".into(),
        internal_port: 8444,
        db_ca: Some(CA.to_owned()),
        database: Some(Database {
            host: format!("ep-{name}.database.example.internal"),
            port: 5432,
            kind: DatabaseKind::Managed,
            credential_secret: DATABRICKS_SECRET.into(),
            nodes: vec![],
            sign_in: Some(sign_in),
            role: role.map(str::to_owned),
            name: Some("databricks_postgres".into()),
        }),
    }
}

fn manifest(cells: Vec<CellEntry>, proving: bool) -> Manifest {
    Manifest {
        authority: Authority {
            key_id: "key".into(),
            certificate_secret: "authority".into(),
        },
        tenants: vec!["ten_acme".into()],
        cells,
        etcd_members: vec![],
        proving,
    }
}

fn store_for(m: &Manifest, held: &str) -> Watching {
    let inner = MemoryStore::new();
    inner.put(Cloud::Aws, "authority", "");
    for c in &m.cells {
        inner.put(c.cloud, &c.secret, held);
        inner.put(
            c.cloud,
            DATABRICKS_SECRET,
            &format!(r#"{{"db-oauth.json":"{CLIENT_SECRET_MARKER}"}}"#),
        );
    }
    Watching {
        inner,
        reads: Mutex::new(vec![]),
        writes: Mutex::new(vec![]),
    }
}

fn run(m: &Manifest, store: &Watching, kind: Kind) -> String {
    run_with(m, store, kind, Arc::new(MemorySigner::new().unwrap()))
}

fn run_with(m: &Manifest, store: &Watching, kind: Kind, signer: Arc<dyn Signer>) -> String {
    let copy = AdministratorCopy::new(store);
    Rotation {
        manifest: m,
        signer,
        store,
        now: OffsetDateTime::now_utc(),
        settle: Duration::ZERO,
        sleep: &|_| {},
        database: Some(&copy),
    }
    .run(kind)
    .unwrap()
    .to_string()
}

fn entries(store: &Watching, c: &CellEntry) -> serde_json::Map<String, Value> {
    match serde_json::from_str::<Value>(&store.inner.latest(c.cloud, &c.secret).unwrap()).unwrap() {
        Value::Object(o) => o,
        _ => panic!("not an object"),
    }
}

fn two() -> Vec<CellEntry> {
    vec![
        lakebase(
            "alpha",
            Cloud::Aws,
            SignIn::LakebaseOauth,
            Some(APPLICATION_ID),
        ),
        lakebase(
            "beta",
            Cloud::Azure,
            SignIn::LakebaseOauth,
            Some(APPLICATION_ID),
        ),
    ]
}

#[test]
fn a_lakebase_cell_gets_the_application_id_as_user_and_no_password() {
    let m = manifest(two(), false);
    let store = store_for(&m, r#"{"db.conn":"host=old password=old"}"#);
    run(&m, &store, Kind::All);
    for c in &m.cells {
        let e = entries(&store, c);
        let conn = e["db.conn"].as_str().unwrap();
        assert_eq!(
            conn,
            format!(
                "host=ep-{}.database.example.internal port=5432 user={APPLICATION_ID} dbname=databricks_postgres sslmode=require",
                c.name
            )
        );
        assert!(!conn.contains("password"));
        assert_eq!(e["db-sign-in"].as_str().unwrap(), "lakebase_oauth");
    }
}

#[test]
fn the_client_secret_and_the_databricks_secret_are_never_read_or_written() {
    for proving in [false, true] {
        let m = manifest(two(), proving);
        let store = store_for(&m, "{}");
        run(&m, &store, Kind::All);
        assert!(
            !store
                .reads
                .lock()
                .unwrap()
                .iter()
                .any(|r| r == DATABRICKS_SECRET)
        );
        assert!(
            !store
                .writes
                .lock()
                .unwrap()
                .iter()
                .any(|w| w == DATABRICKS_SECRET)
        );
        for c in &m.cells {
            let e = entries(&store, c);
            assert!(
                !e.contains_key("db-oauth.json"),
                "no sign-in file in the API secret"
            );
            let held = store.inner.latest(c.cloud, &c.secret).unwrap();
            assert!(!held.contains(CLIENT_SECRET_MARKER));
            assert_eq!(
                store.inner.latest(c.cloud, DATABRICKS_SECRET).unwrap(),
                format!(r#"{{"db-oauth.json":"{CLIENT_SECRET_MARKER}"}}"#)
            );
        }
    }
}

#[test]
fn a_run_names_no_host_user_or_word_and_changes_nothing_when_repeated() {
    let m = manifest(two(), false);
    let store = store_for(&m, "{}");
    // The same authority both times, as a real one is.
    let signer: Arc<dyn Signer> = Arc::new(MemorySigner::new().unwrap());
    let line = run_with(&m, &store, Kind::All, signer.clone());
    for private in [
        APPLICATION_ID,
        "ep-",
        "lakebase_oauth",
        "databricks_postgres",
    ] {
        assert!(!line.contains(private), "{line}");
    }
    let first = entries(&store, &m.cells[0])["db.conn"].clone();
    run_with(&m, &store, Kind::All, signer);
    assert_eq!(entries(&store, &m.cells[0])["db.conn"], first);
}

#[test]
fn a_certificates_only_run_leaves_a_lakebase_connection_alone() {
    let m = manifest(two(), false);
    let store = store_for(&m, r#"{"db.conn":"host=kept"}"#);
    run(&m, &store, Kind::Certificates);
    assert_eq!(
        entries(&store, &m.cells[0])["db.conn"].as_str().unwrap(),
        "host=kept"
    );
}

fn json(extra: &str) -> String {
    let ca = serde_json::to_string(CA).unwrap();
    format!(
        r#"{{"authority":{{"key_id":"k","certificate_secret":"a"}},"tenants":["ten_acme"],
        "cells":[{{"name":"alpha","cloud":"aws","secret":"s","address":"10.1.0.1","internal_port":8444,"db_ca":{ca},
        "database":{{"host":"h.internal","port":5432,"kind":"managed","credential_secret":"x","sign_in":"lakebase_oauth"{extra}}}}}]}}"#
    )
}

#[test]
fn the_manifest_wants_an_application_id_as_a_lakebase_role() {
    let role = |r: &str| Manifest::parse(&json(&format!(r#","role":"{r}""#)));
    assert!(role(APPLICATION_ID).is_ok());
    // No default role for Lakebase, and nothing that is not a lower case UUID.
    assert!(Manifest::parse(&json("")).is_err());
    assert!(role("ledger_app").is_err());
    assert!(role("0B6F2D3E-4C1A-4F7E-9A52-3D8E1C7B6A90").is_err());
    assert!(role("0b6f2d3e-4c1a-4f7e-9a52-3d8e1c7b6a9\";").is_err());
    // A hyphen is still not allowed for any other managed sign-in.
    let aws = json(&format!(r#","role":"{APPLICATION_ID}""#)).replace("lakebase_oauth", "aws_iam");
    assert!(Manifest::parse(&aws).is_err());
}
