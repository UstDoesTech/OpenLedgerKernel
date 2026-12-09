//! K-24bj: the application role of a Lakebase cell. The statements run against a real Postgres node
//! (port 5431, as the other database tests do), because what they grant and refuse is the point.
//! Lakebase's `databricks_create_role` function and its `databricks_superuser` group exist only on
//! Lakebase, so the tests make stand-ins with the same names: the function makes a role with LOGIN
//! only, as Databricks documents. Every other statement runs as it does on a real project.

use std::sync::atomic::{AtomicUsize, Ordering};

use ledger_api::application_role::{Plan, Tie, apply};
use tokio_postgres::{Client, NoTls};

static NEXT: AtomicUsize = AtomicUsize::new(0);
const ADMIN: &str = "host=127.0.0.1 port=5431 user=ledger dbname=postgres";

struct Lab {
    /// The administrator, connected to the project's own database, as the real step is.
    admin: Client,
    root: Client,
    database: String,
    role: String,
}

async fn open(conn: &str) -> Client {
    let (client, connection) = tokio_postgres::connect(conn, NoTls).await.unwrap();
    tokio::spawn(connection);
    client
}

async fn lab() -> Lab {
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let id = format!("{}_{n}", std::process::id());
    let root = open(ADMIN).await;
    root.batch_execute(
        // Labs run side by side, so a second creator losing the race is not an error.
        "do $$ begin if not exists (select 1 from pg_roles where rolname = 'databricks_superuser') then \
             create role databricks_superuser; end if; \
             exception when duplicate_object or unique_violation then null; end $$",
    )
    .await
    .unwrap();
    let database = format!("lakebase_role_{id}");
    root.batch_execute(&format!("create database {database}"))
        .await
        .unwrap();
    let admin = open(&format!(
        "host=127.0.0.1 port=5431 user=ledger dbname={database}"
    ))
    .await;
    // The stand-in for Databricks' function: a role with LOGIN only, named by the identity.
    admin
        .batch_execute(
            "create function databricks_create_role(identity text, kind text) returns void \
             language plpgsql as $$ begin \
               if kind <> 'SERVICE_PRINCIPAL' then raise exception 'only a service principal'; end if; \
               execute format('create role %I login', identity); end $$",
        )
        .await
        .unwrap();
    // A service principal's application id: a lower case UUID, different for every lab.
    let role = format!("{:08x}-0000-4000-8000-{:012x}", std::process::id(), n);
    Lab {
        admin,
        root,
        database,
        role,
    }
}

impl Lab {
    fn plan(&self) -> Plan {
        Plan::new(Tie::Lakebase, &self.role, &self.database, "ledger").unwrap()
    }

    async fn as_role(&self) -> Client {
        open(&format!(
            "host=127.0.0.1 port=5431 user={} dbname={}",
            self.role, self.database
        ))
        .await
    }

    /// Everything the role and its rights are made of, as text, so two runs can be compared.
    async fn snapshot(&self) -> String {
        let role = &self.role;
        let rows = self
            .admin
            .query(
                &format!(
                    "select concat_ws('|', r.rolname, r.rolsuper, r.rolcreaterole, r.rolcreatedb, r.rolcanlogin,
                        r.rolinherit, r.rolbypassrls, r.rolreplication, r.rolconnlimit, a.rolpassword is null,
                        coalesce(r.rolconfig::text, ''),
                        coalesce((select string_agg(m.rolname, ',' order by m.rolname) from pg_auth_members am
                           join pg_roles m on m.oid = am.roleid where am.member = r.oid), ''),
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

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn the_role_is_made_by_the_function_with_no_powers_and_owns_only_the_ledger_schema() {
    let lab = lab().await;
    let report = apply(&lab.admin, &lab.plan()).await.unwrap();
    assert_eq!(report.statements_run, 10);
    let row = lab.snapshot().await;
    let fields: Vec<&str> = row.split('|').collect();
    // name, super, createrole, createdb, login, inherit, bypassrls, replication, connlimit, no password, config, member of, schema owner
    assert_eq!(fields[1..=3], ["f", "f", "f"], "{row}");
    assert_eq!(fields[4], "t", "{row}");
    assert_eq!(fields[5], "f", "no inheritance, so no group's powers");
    assert_eq!(fields[6..=7], ["f", "f"]);
    assert_eq!(fields[9], "t", "no password");
    assert!(fields[10].contains("search_path"), "{row}");
    assert!(
        !fields[11].contains("databricks_superuser"),
        "never the Databricks superuser group: {row}"
    );
    assert!(
        fields[12].trim_matches('"') == lab.role,
        "owns the schema: {row}"
    );
    lab.finish().await;
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn running_it_again_changes_nothing() {
    let lab = lab().await;
    apply(&lab.admin, &lab.plan()).await.unwrap();
    let first = lab.snapshot().await;
    apply(&lab.admin, &lab.plan()).await.unwrap();
    assert_eq!(lab.snapshot().await, first);
    lab.finish().await;
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn it_takes_back_the_databricks_superuser_group_and_extra_powers_if_they_crept_in() {
    let lab = lab().await;
    apply(&lab.admin, &lab.plan()).await.unwrap();
    let clean = lab.snapshot().await;
    lab.admin
        .batch_execute(&format!(
            "grant databricks_superuser to \"{r}\"; alter role \"{r}\" createrole createdb inherit",
            r = lab.role
        ))
        .await
        .unwrap();
    assert_ne!(lab.snapshot().await, clean, "the drift is there");
    apply(&lab.admin, &lab.plan()).await.unwrap();
    assert_eq!(lab.snapshot().await, clean, "and a run puts it right");
    lab.finish().await;
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn the_role_can_use_the_ledger_schema_and_nothing_else() {
    let lab = lab().await;
    apply(&lab.admin, &lab.plan()).await.unwrap();
    lab.admin
        .batch_execute("create schema other; create table other.t (x int)")
        .await
        .unwrap();
    let app = lab.as_role().await;
    app.batch_execute("create table ledger.entries (x int); insert into ledger.entries values (1)")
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

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn a_failed_step_names_the_step_and_no_host_role_or_token() {
    let lab = lab().await;
    // Without the function the role cannot be made, as on a database where the extension is missing.
    lab.admin
        .batch_execute("drop function databricks_create_role(text, text)")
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
    assert!(!error.contains(&lab.role) && !error.contains("127.0.0.1"));
    lab.finish().await;
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn the_check_for_a_role_the_administrator_did_not_make_is_false_until_it_is_given_admin_on_it()
 {
    // K-24bp. A project's administrator is not a superuser. A role made by someone else has no ADMIN
    // option for it, so PostgreSQL 16 would refuse the limiting statement.
    let lab = lab().await;
    let admin_name = format!("lab_admin_{}", lab.database);
    lab.root
        .batch_execute(&format!(
            "create role \"{admin_name}\" login createrole; grant connect on database {} to \"{admin_name}\"",
            lab.database
        ))
        .await
        .unwrap();
    let admin = open(&format!(
        "host=127.0.0.1 port=5431 user={admin_name} dbname={}",
        lab.database
    ))
    .await;
    let question = lab.plan().alter_check().unwrap();
    async fn ask(client: &Client, question: &str) -> bool {
        client
            .query_one(question, &[])
            .await
            .unwrap()
            .get::<_, bool>(0)
    }
    // No role yet: nothing to refuse.
    assert!(ask(&admin, &question).await);
    // Made by someone else, as the project's permission does: refused.
    lab.root
        .batch_execute(&format!("create role \"{}\" login", lab.role))
        .await
        .unwrap();
    assert!(!ask(&admin, &question).await);
    // Given the ADMIN option: allowed.
    lab.root
        .batch_execute(&format!(
            "grant \"{}\" to \"{admin_name}\" with admin option",
            lab.role
        ))
        .await
        .unwrap();
    assert!(ask(&admin, &question).await);
    // A role the administrator made itself is allowed.
    lab.root
        .batch_execute(&format!("revoke \"{}\" from \"{admin_name}\"", lab.role))
        .await
        .unwrap();
    assert!(!ask(&admin, &question).await);
    lab.root
        .batch_execute(&format!("drop role \"{}\"", lab.role))
        .await
        .unwrap();
    admin
        .batch_execute(&format!("create role \"{}\" login", lab.role))
        .await
        .unwrap();
    assert!(ask(&admin, &question).await);
    drop(admin);
    lab.root
        .batch_execute(&format!(
            "drop role \"{}\"; drop role \"{admin_name}\"",
            lab.role
        ))
        .await
        .ok();
    lab.finish().await;
}
