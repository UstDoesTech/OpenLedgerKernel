//! K-24cb: the application role of a managed Azure cell and of a managed Google Cloud cell. The
//! statements run against a real Postgres node (port 5431, as the other database tests do), because
//! what they grant and refuse is the point.
//!
//! Azure's `pgaadauth_create_principal_with_oid` exists only on Azure Database for PostgreSQL, so
//! the Azure lab makes a stand-in with the same name and arguments: it makes a role with LOGIN only,
//! and notes the object id and kind it was given on the role. On Google Cloud only the Cloud SQL
//! API makes an IAM user, so that lab makes the user before the step, as the infrastructure does.
//! Every other statement runs as it does on a real server.

use std::sync::atomic::{AtomicUsize, Ordering};

use ledger_api::application_role::{Plan, Tie, apply};
use tokio_postgres::{Client, NoTls};

static NEXT: AtomicUsize = AtomicUsize::new(0);
const ADMIN: &str = "host=127.0.0.1 port=5431 user=ledger dbname=postgres";

#[derive(Clone, Copy)]
enum Cloud {
    Azure,
    Gcp,
}

struct Lab {
    admin: Client,
    root: Client,
    database: String,
    role: String,
    object_id: String,
    cloud: Cloud,
}

async fn open(conn: &str) -> Client {
    let (client, connection) = tokio_postgres::connect(conn, NoTls).await.unwrap();
    tokio::spawn(connection);
    client
}

/// `made`: whether the IAM user exists before the step (Google Cloud only).
async fn lab(cloud: Cloud, made: bool) -> Lab {
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let id = format!("{}_{n}", std::process::id());
    let root = open(ADMIN).await;
    let database = format!("cloud_role_{id}");
    root.batch_execute(&format!("create database {database}"))
        .await
        .unwrap();
    let admin = open(&format!(
        "host=127.0.0.1 port=5431 user=ledger dbname={database}"
    ))
    .await;
    let object_id = format!("{:08x}-0000-4000-8000-{:012x}", std::process::id(), n);
    let role = match cloud {
        Cloud::Azure => format!("ledger_app_{id}"),
        Cloud::Gcp => format!("ledger-api-{}-{n}@my-project-1.iam", std::process::id()),
    };
    match cloud {
        Cloud::Azure => admin
            .batch_execute(
                "create function pgaadauth_create_principal_with_oid(name text, oid text, kind text, is_admin boolean, is_mfa boolean) \
                 returns void language plpgsql as $$ begin \
                   if kind <> 'service' or is_admin or is_mfa then raise exception 'only a service'; end if; \
                   execute format('create role %I login', name); \
                   execute format('comment on role %I is %L', name, oid || '|' || kind); end $$",
            )
            .await
            .unwrap(),
        Cloud::Gcp if made => admin
            .batch_execute(&format!("create role \"{role}\" login"))
            .await
            .unwrap(),
        Cloud::Gcp => {}
    }
    Lab {
        admin,
        root,
        database,
        role,
        object_id,
        cloud,
    }
}

impl Lab {
    fn plan(&self) -> Plan {
        match self.cloud {
            Cloud::Azure => {
                Plan::azure(&self.role, &self.object_id, &self.database, "ledger").unwrap()
            }
            Cloud::Gcp => Plan::new(Tie::GcpIam, &self.role, &self.database, "ledger").unwrap(),
        }
    }

    async fn as_role(&self) -> Client {
        open(&format!(
            "host=127.0.0.1 port=5431 user={} dbname={}",
            self.role, self.database
        ))
        .await
    }

    async fn snapshot(&self) -> String {
        let role = &self.role;
        let rows = self
            .admin
            .query(
                &format!(
                    "select concat_ws('|', r.rolname, r.rolsuper, r.rolcreaterole, r.rolcreatedb, r.rolcanlogin,
                        r.rolinherit, r.rolbypassrls, r.rolreplication, r.rolconnlimit, a.rolpassword is null,
                        coalesce(r.rolconfig::text, ''),
                        (select nspowner::regrole::text from pg_namespace where nspname = 'ledger'),
                        (select coalesce(datacl::text, '') from pg_database where datname = current_database()))
                     from pg_roles r join pg_authid a on a.oid = r.oid where r.rolname = '{role}'"
                ),
                &[],
            )
            .await
            .unwrap();
        rows[0].get::<_, String>(0)
    }

    async fn finish(self) {
        drop(self.admin);
        self.root
            .batch_execute(&format!("drop database {} with (force)", self.database))
            .await
            .unwrap();
        self.root
            .batch_execute(&format!("drop role if exists \"{}\"", self.role))
            .await
            .unwrap();
    }
}

const BOTH: [Cloud; 2] = [Cloud::Azure, Cloud::Gcp];

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn the_role_has_no_powers_no_password_and_owns_only_the_ledger_schema() {
    for cloud in BOTH {
        let lab = lab(cloud, true).await;
        let report = apply(&lab.admin, &lab.plan()).await.unwrap();
        assert_eq!(report.statements_run, 8);
        let row = lab.snapshot().await;
        let f: Vec<&str> = row.split('|').collect();
        // name, super, createrole, createdb, login, inherit, bypassrls, replication, connlimit, no password, config, schema owner
        assert_eq!(f[1..=3], ["f", "f", "f"], "{row}");
        assert_eq!(f[4], "t", "{row}");
        assert_eq!(f[5], "f", "no inheritance");
        assert_eq!(f[6..=7], ["f", "f"]);
        assert_eq!(f[9], "t", "no password: {row}");
        assert!(f[10].contains("search_path"), "{row}");
        assert_eq!(f[11].trim_matches('"'), lab.role, "owns the schema: {row}");
        lab.finish().await;
    }
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn an_azure_role_is_made_for_the_one_object_id_as_a_service() {
    let lab = lab(Cloud::Azure, false).await;
    apply(&lab.admin, &lab.plan()).await.unwrap();
    let row = lab
        .admin
        .query_one(
            &format!(
                "select shobj_description(oid, 'pg_authid') from pg_roles where rolname = '{}'",
                lab.role
            ),
            &[],
        )
        .await
        .unwrap();
    assert_eq!(
        row.get::<_, String>(0),
        format!("{}|service", lab.object_id)
    );
    lab.finish().await;
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn running_it_again_changes_nothing_and_puts_right_what_crept_in() {
    for cloud in BOTH {
        let lab = lab(cloud, true).await;
        apply(&lab.admin, &lab.plan()).await.unwrap();
        let clean = lab.snapshot().await;
        apply(&lab.admin, &lab.plan()).await.unwrap();
        assert_eq!(lab.snapshot().await, clean, "again changes nothing");
        lab.admin
            .batch_execute(&format!(
                "alter role \"{r}\" createrole createdb inherit connection limit 3",
                r = lab.role
            ))
            .await
            .unwrap();
        assert_ne!(lab.snapshot().await, clean, "the drift is there");
        apply(&lab.admin, &lab.plan()).await.unwrap();
        assert_eq!(lab.snapshot().await, clean, "and a run puts it right");
        lab.finish().await;
    }
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn the_role_can_use_the_ledger_schema_and_nothing_else() {
    for cloud in BOTH {
        let lab = lab(cloud, true).await;
        apply(&lab.admin, &lab.plan()).await.unwrap();
        lab.admin
            .batch_execute("create schema other; create table other.t (x int)")
            .await
            .unwrap();
        let app = lab.as_role().await;
        app.batch_execute(
            "create table ledger.entries (x int); insert into ledger.entries values (1)",
        )
        .await
        .expect("the role owns the ledger schema");
        for refused in [
            "create table public.t (x int)",
            "create table other.u (x int)",
            "select * from other.t",
            "create schema mine",
            "create role sneaky",
            "create database sneaky",
        ] {
            assert!(app.batch_execute(refused).await.is_err(), "{refused}");
        }
        drop(app);
        lab.finish().await;
    }
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn a_google_cloud_run_with_no_iam_user_stops_at_that_step_and_makes_no_role() {
    let lab = lab(Cloud::Gcp, false).await;
    let error = apply(&lab.admin, &lab.plan())
        .await
        .unwrap_err()
        .to_string();
    assert_eq!(
        error,
        "the database refused a statement while finding the IAM user the infrastructure made"
    );
    assert!(!error.contains(&lab.role) && !error.contains("127.0.0.1"));
    let made = lab
        .admin
        .query("select 1 from pg_roles where rolname = $1", &[&lab.role])
        .await
        .unwrap();
    assert!(made.is_empty(), "this step never makes an IAM user");
    lab.finish().await;
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn an_azure_failed_step_names_the_step_and_no_host_role_or_object_id() {
    let lab = lab(Cloud::Azure, false).await;
    lab.admin
        .batch_execute(
            "drop function pgaadauth_create_principal_with_oid(text, text, text, boolean, boolean)",
        )
        .await
        .unwrap();
    let error = apply(&lab.admin, &lab.plan())
        .await
        .unwrap_err()
        .to_string();
    assert_eq!(
        error,
        "the database refused a statement while making the role"
    );
    assert!(
        !error.contains(&lab.role)
            && !error.contains(&lab.object_id)
            && !error.contains("127.0.0.1")
    );
    lab.finish().await;
}
