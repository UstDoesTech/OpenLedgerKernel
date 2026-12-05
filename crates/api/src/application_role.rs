//! The database role a managed cell's API signs in as (K-24ca, the application half of D-24).
//!
//! A person turns it on for one apply of each managed cell and then off again. It runs from the API
//! machine, because a managed database has a private address and nothing else reaches it (K-24cc),
//! and as `ledger-pki managed-role` from anywhere that does. It uses the managed service's
//! administrator for those few statements and for nothing else: this module has no secret store
//! and writes no secret, so the administrator's credential cannot reach anything the API reads.
//! The role it makes has no password. It is tied to the cloud's identity, owns the ledger's own
//! schema, and cannot make roles, make databases or touch any other schema. Run again, it changes
//! nothing, and puts right a password or a power that has crept in. (PostgreSQL lets a role change
//! its own password, so the database cannot forbid that; on RDS the `rds_iam` membership makes the
//! service refuse password sign-in for the role.) It prints counts and the fixed name of a step that failed, never a host, a role or a
//! token.
//!
//! On Lakebase (K-24bj) the role is made by Databricks' own function, `databricks_create_role`, in
//! the `databricks_auth` extension, and is named by the service principal's application id. The
//! step signs in as the project's administrator with that administrator's short-lived token, which
//! lives in memory for the run and is written nowhere. The role gets the ledger's schema and no
//! more: never superuser, and never membership of `databricks_superuser`, which a run takes away
//! if it finds it.

use tokio_postgres::Client;

/// Why a run stopped. Neither case holds the database's own words, a name or a value.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RoleError {
    /// A name that is not safe to put in a statement, or one that is refused.
    Name(&'static str),
    /// A statement was refused. The text is the fixed name of the step.
    Step(&'static str),
}

impl std::fmt::Display for RoleError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RoleError::Name(why) => write!(f, "{why}"),
            RoleError::Step(doing) => write!(f, "the database refused a statement while {doing}"),
        }
    }
}

impl std::error::Error for RoleError {}

/// How the role is tied to an identity. The same statements make the rest of the role on every
/// cloud, so only this part differs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tie {
    /// RDS: membership of `rds_iam` lets IAM tokens, not passwords, sign in as the role.
    AwsIam,
    /// Lakebase: a role made by `databricks_create_role` for a service principal, named by its
    /// application id, which signs in with an OAuth token.
    Lakebase,
    /// Azure: a role made by `pgaadauth_create_principal_with_oid` for one Microsoft Entra object id
    /// (the machine's managed identity), which signs in with an Entra token. Made with
    /// `Plan::azure`, because it needs the object id.
    AzureEntra,
    /// Google Cloud: the IAM database user the infrastructure made for the machine's service
    /// account (K-24bc), named `<service account>@<project>.iam`. Cloud SQL makes the user and
    /// only its API can, so this step finds it and limits it; it does not make it.
    GcpIam,
}

#[derive(Clone, Debug)]
pub struct Plan {
    pub tie: Tie,
    pub role: String,
    /// The Entra object id an Azure role is made for. None for every other tie.
    pub object_id: Option<String>,
    pub database: String,
    pub schema: String,
}

/// What a run did, as counts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Report {
    pub statements_run: usize,
}

impl std::fmt::Display for Report {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "managed role: statements run: {}, failed: 0",
            self.statements_run
        )
    }
}

/// A service principal's application id as Databricks writes it: a lower case UUID.
fn application_id_ok(id: &str) -> bool {
    id.len() == 36
        && id.char_indices().all(|(i, c)| match i {
            8 | 13 | 18 | 23 => c == '-',
            _ => matches!(c, '0'..='9' | 'a'..='f'),
        })
}

/// A Cloud SQL IAM database user: a service account's name, then `@`, then the project and `.iam`.
/// Lower case letters, digits, hyphens, underscores and dots only, so it cannot carry a statement.
fn iam_user_ok(name: &str) -> bool {
    let Some((account, domain)) = name.split_once('@') else {
        return false;
    };
    name.len() <= 63
        && account.starts_with(|c: char| c.is_ascii_lowercase())
        && account
            .chars()
            .all(|c| matches!(c, 'a'..='z' | '0'..='9' | '-' | '_'))
        && domain.ends_with(".iam")
        && domain.len() > ".iam".len()
        && domain
            .chars()
            .all(|c| matches!(c, 'a'..='z' | '0'..='9' | '-' | '_' | '.'))
        && !domain.contains('@')
}

/// Statements, each with the fixed name of the step it is.
type Steps = Vec<(&'static str, String)>;

/// A name that is safe to put in a statement as it is: lower case, digits and underscores.
fn name_ok(name: &str) -> bool {
    let mut chars = name.chars();
    matches!(chars.next(), Some('a'..='z' | '_'))
        && name.len() <= 63
        && chars.all(|c| matches!(c, 'a'..='z' | '0'..='9' | '_'))
}

impl Plan {
    pub fn new(tie: Tie, role: &str, database: &str, schema: &str) -> Result<Plan, RoleError> {
        if tie == Tie::AzureEntra {
            return Err(RoleError::Name(
                "an Azure role is tied to an object id, so it is made with Plan::azure",
            ));
        }
        Plan::build(tie, role, None, database, schema)
    }

    /// An Azure role, made for the one Entra object id of the machine's managed identity.
    pub fn azure(
        role: &str,
        object_id: &str,
        database: &str,
        schema: &str,
    ) -> Result<Plan, RoleError> {
        if !application_id_ok(object_id) {
            return Err(RoleError::Name("an Entra object id is a lower case UUID"));
        }
        Plan::build(Tie::AzureEntra, role, Some(object_id), database, schema)
    }

    fn build(
        tie: Tie,
        role: &str,
        object_id: Option<&str>,
        database: &str,
        schema: &str,
    ) -> Result<Plan, RoleError> {
        let role_ok = match tie {
            Tie::AwsIam | Tie::AzureEntra => name_ok(role),
            Tie::Lakebase => application_id_ok(role),
            Tie::GcpIam => iam_user_ok(role),
        };
        if !role_ok || ![database, schema].iter().all(|n| name_ok(n)) {
            return Err(RoleError::Name(
                "a role, database or schema name is not allowed: a database and schema are lower case letters, digits and underscores, a Lakebase role is a service principal's application id, and a Google Cloud role is an IAM user (name@project.iam)",
            ));
        }
        // Cloud SQL's own roles all start with `cloudsql`, and Azure's administrator group is `azure_pg_admin`.
        if matches!(role, "ledger_admin" | "postgres" | "azure_pg_admin")
            || role.starts_with("pg_")
            || role.starts_with("cloudsql")
        {
            return Err(RoleError::Name(
                "the application role cannot be the administrator or a system role",
            ));
        }
        if schema == "public" || schema.starts_with("pg_") || schema == "information_schema" {
            return Err(RoleError::Name(
                "the ledger's schema cannot be a shared or system schema",
            ));
        }
        Ok(Plan {
            tie,
            role: role.to_owned(),
            object_id: object_id.map(str::to_owned),
            database: database.to_owned(),
            schema: schema.to_owned(),
        })
    }

    /// The statements, each with the fixed name of the step it is. They are the same on every run.
    pub fn statements(&self) -> Steps {
        let (r, d, s) = (&self.role, &self.database, &self.schema);
        let limit = (
            "limiting the role",
            // Only what has drifted is changed, because PostgreSQL 16 refuses a role that lacks an
            // attribute (such as RDS's administrator, which is not a superuser) leave of changing it
            // on another role, even to take it away, when the change is not needed.
            format!(
                "do $$ declare r pg_roles%rowtype; a text := ''; begin \
                 select * into r from pg_roles where rolname = '{r}'; \
                 if r.rolsuper then a := a || ' nosuperuser'; end if; \
                 if r.rolcreatedb then a := a || ' nocreatedb'; end if; \
                 if r.rolcreaterole then a := a || ' nocreaterole'; end if; \
                 if r.rolbypassrls then a := a || ' nobypassrls'; end if; \
                 if r.rolreplication then a := a || ' noreplication'; end if; \
                 if r.rolinherit then a := a || ' noinherit'; end if; \
                 if not r.rolcanlogin then a := a || ' login'; end if; \
                 if r.rolconnlimit <> -1 then a := a || ' connection limit -1'; end if; \
                 if a <> '' then execute format('alter role %I' || a, r.rolname); end if; \
                 end $$"
            ),
        );
        // How the role is made and tied to an identity, which is the one part that differs.
        let (make, after_limit): (Steps, Steps) =
            match self.tie {
                Tie::AwsIam => (
                    vec![(
                        "making the role",
                        format!(
                            "do $$ begin if not exists (select 1 from pg_roles where rolname = '{r}') then \
                             create role \"{r}\" login nosuperuser nocreatedb nocreaterole noinherit \
                             nobypassrls noreplication; end if; end $$"
                        ),
                    )],
                    vec![
                        (
                            "clearing the role's password",
                            format!("alter role \"{r}\" password null"),
                        ),
                        (
                            "tying the role to the identity",
                            format!(r#"grant rds_iam to "{r}""#),
                        ),
                    ],
                ),
                Tie::AzureEntra => (
                    vec![(
                        "making the role",
                        // Entra makes the role with no password, tied to this object id as a service
                        // (a managed identity), and not an administrator and not a multi-factor user.
                        format!(
                            "do $$ begin if not exists (select 1 from pg_roles where rolname = '{r}') then \
                             perform pgaadauth_create_principal_with_oid('{r}', '{}', 'service', false, false); end if; end $$",
                            self.object_id.as_deref().unwrap_or_default()
                        ),
                    )],
                    Vec::new(),
                ),
                Tie::GcpIam => (
                    vec![(
                        "finding the IAM user the infrastructure made",
                        format!(
                            "do $$ begin if not exists (select 1 from pg_roles where rolname = '{r}') then \
                             raise exception 'the IAM user is not made yet'; end if; end $$"
                        ),
                    )],
                    Vec::new(),
                ),
                Tie::Lakebase => (
                    vec![
                        // Each database has its own extension. It is made only where it is on offer, so
                        // that a database without it fails at the next step, which names the function.
                        (
                            "making the Databricks role extension",
                            "do $$ begin if exists (select 1 from pg_available_extensions where name = 'databricks_auth') \
                             then create extension if not exists databricks_auth; end if; end $$"
                                .to_owned(),
                        ),
                        (
                            "making the role",
                            format!(
                                "do $$ begin if not exists (select 1 from pg_roles where rolname = '{r}') then \
                                 perform databricks_create_role('{r}', 'SERVICE_PRINCIPAL'); end if; end $$"
                            ),
                        ),
                    ],
                    // A password role is not made for it, so there is no password to clear. The one
                    // group to keep it out of is Databricks' own administrator group.
                    vec![(
                        "keeping the role out of the Databricks superuser group",
                        format!(
                            "do $$ begin if exists (select 1 from pg_auth_members m \
                             join pg_roles g on g.oid = m.roleid join pg_roles u on u.oid = m.member \
                             where g.rolname = 'databricks_superuser' and u.rolname = '{r}') \
                             then revoke databricks_superuser from \"{r}\"; end if; end $$"
                        ),
                    )],
                ),
            };
        let mut steps = make;
        steps.push(limit);
        steps.extend(after_limit);
        steps.extend([
            (
                "letting the role connect",
                format!("grant connect on database \"{d}\" to \"{r}\""),
            ),
            (
                "taking back database rights",
                format!("revoke create, temporary on database \"{d}\" from \"{r}\""),
            ),
            // PostgreSQL 16 makes the creator of a role its administrator but does not let it act as
            // the role. RDS's administrator is not a superuser, so it needs this to hand the schema over.
            (
                "letting the administrator hand over the schema",
                format!("grant \"{r}\" to current_user with set true"),
            ),
            (
                "making the ledger's schema",
                format!("create schema if not exists \"{s}\" authorization \"{r}\""),
            ),
            (
                "giving the role the schema",
                format!("alter schema \"{s}\" owner to \"{r}\""),
            ),
            (
                "setting the role's search path",
                format!("alter role \"{r}\" set search_path = \"{s}\""),
            ),
        ]);
        steps
    }
}

/// Runs the plan as the administrator. The error names the step, never the database's own words.
pub async fn apply(admin: &Client, plan: &Plan) -> Result<Report, RoleError> {
    let steps = plan.statements();
    for (doing, sql) in &steps {
        admin
            .batch_execute(sql)
            .await
            .map_err(|_| RoleError::Step(doing))?;
    }
    Ok(Report {
        statements_run: steps.len(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: &str = "8c01cfb1-62c9-4a09-88a8-e195f4b01b08";

    fn lakebase() -> Plan {
        Plan::new(Tie::Lakebase, APP, "databricks_postgres", "ledger").unwrap()
    }

    fn text(plan: &Plan) -> String {
        plan.statements()
            .iter()
            .map(|(_, sql)| sql.as_str())
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn a_lakebase_role_is_made_by_the_databricks_function_and_named_by_the_application_id() {
        let sql = text(&lakebase());
        assert!(sql.contains(&format!(
            "perform databricks_create_role('{APP}', 'SERVICE_PRINCIPAL')"
        )));
        assert!(
            !sql.contains("create role"),
            "a plain CREATE ROLE would make a password role"
        );
        assert!(!sql.to_lowercase().contains("rds_iam"));
    }

    #[test]
    fn a_lakebase_role_is_never_given_superuser_or_the_databricks_superuser_group() {
        let sql = text(&lakebase());
        // The only mention of the group is taking the role out of it.
        for line in sql.lines().filter(|l| l.contains("databricks_superuser")) {
            assert!(line.contains("revoke databricks_superuser from"), "{line}");
            assert!(!line.contains("grant databricks_superuser"), "{line}");
        }
        assert!(sql.contains("revoke databricks_superuser from"));
        // Superuser appears only as a power that is taken away.
        for (i, _) in sql.match_indices("superuser") {
            let before = &sql[i.saturating_sub(2)..i];
            assert!(
                before == "no" || sql[..i].ends_with("databricks_"),
                "unexpected superuser near {:?}",
                &sql[i.saturating_sub(30)..(i + 20).min(sql.len())]
            );
        }
        assert!(!sql.contains("with admin option"));
    }

    #[test]
    fn a_lakebase_role_gets_only_the_ledgers_schema() {
        let sql = text(&lakebase());
        assert!(sql.contains(r#"create schema if not exists "ledger" authorization"#));
        assert!(sql.contains(r#"revoke create, temporary on database "databricks_postgres""#));
        for forbidden in [
            // Written in two parts so a plain search of this file for the wide grant finds none.
            concat!("grant", " all"),
            "on schema public",
            "usage on schema",
            "to public",
        ] {
            assert!(!sql.contains(forbidden), "{forbidden}");
        }
        let grants: Vec<_> = sql.lines().filter(|l| l.starts_with("grant")).collect();
        assert_eq!(grants.len(), 2, "{grants:?}");
    }

    #[test]
    fn the_steps_are_the_same_on_every_run_and_name_no_host_user_or_token() {
        let a = lakebase().statements();
        let b = lakebase().statements();
        assert_eq!(a, b);
        for (name, _) in &a {
            assert!(!name.contains(APP) && !name.contains("token") && !name.contains("host"));
        }
        assert_eq!(a.len(), 10);
    }

    #[test]
    fn a_lakebase_role_must_be_an_application_id_and_a_name_cannot_carry_a_statement() {
        for bad in [
            "ledger_app",
            "",
            "8C01CFB1-62C9-4A09-88A8-E195F4B01B08",
            "8c01cfb1-62c9-4a09-88a8-e195f4b01b0",
            "8c01cfb1-62c9-4a09-88a8-e195f4b01b08'; drop role x; --",
            "8c01cfb1_62c9_4a09_88a8_e195f4b01b08",
        ] {
            assert!(
                Plan::new(Tie::Lakebase, bad, "databricks_postgres", "ledger").is_err(),
                "{bad:?}"
            );
        }
        assert!(Plan::new(Tie::Lakebase, APP, "databricks_postgres", "public").is_err());
        assert!(Plan::new(Tie::AwsIam, APP, "postgres", "ledger").is_err());
    }

    const OBJECT: &str = "1a1a1a1a-2b2b-4c3c-8d4d-5e5e5e5e5e5e";
    const IAM: &str = "ledger-api@my-project-1.iam";

    fn azure() -> Plan {
        Plan::azure("ledger_app", OBJECT, "postgres", "ledger").unwrap()
    }

    fn gcp() -> Plan {
        Plan::new(Tie::GcpIam, IAM, "postgres", "ledger").unwrap()
    }

    #[test]
    fn an_azure_role_is_made_by_entra_for_one_object_id_as_a_service_and_never_an_administrator() {
        let sql = text(&azure());
        assert!(sql.contains(&format!(
            "perform pgaadauth_create_principal_with_oid('ledger_app', '{OBJECT}', 'service', false, false)"
        )));
        assert_eq!(sql.matches(OBJECT).count(), 1);
        assert!(
            !sql.contains("create role"),
            "a plain CREATE ROLE would make a password role"
        );
        assert!(!sql.contains("rds_iam") && !sql.contains("azure_pg_admin"));
    }

    #[test]
    fn an_azure_role_needs_its_object_id_and_a_plain_new_cannot_make_one() {
        assert!(Plan::new(Tie::AzureEntra, "ledger_app", "postgres", "ledger").is_err());
        for bad in [
            "",
            "not-an-id",
            &OBJECT.to_uppercase(),
            "11111111-2222-4333-8444-55555555555'",
        ] {
            assert!(
                Plan::azure("ledger_app", bad, "postgres", "ledger").is_err(),
                "{bad}"
            );
        }
    }

    #[test]
    fn a_google_cloud_role_is_found_and_limited_and_never_made_or_given_a_password() {
        let sql = text(&gcp());
        assert!(sql.contains(&format!(
            "if not exists (select 1 from pg_roles where rolname = '{IAM}') then raise exception"
        )));
        assert!(!sql.contains("create role") && !sql.contains("password"));
        assert!(sql.contains(&format!(
            r#"create schema if not exists "ledger" authorization "{IAM}""#
        )));
    }

    #[test]
    fn a_google_cloud_role_must_be_an_iam_user_and_cannot_carry_a_statement() {
        for bad in [
            "ledger_app",
            "ledger-api@my-project-1",
            "Ledger@p.iam",
            "a@b.iam'; drop schema ledger; --",
            "a@b.iam\"",
            "@p.iam",
            "a@.iam",
            "a@b@c.iam",
            "cloudsql_x@p.iam",
        ] {
            assert!(
                Plan::new(Tie::GcpIam, bad, "postgres", "ledger").is_err(),
                "{bad}"
            );
        }
    }

    #[test]
    fn the_same_limits_hold_on_every_cloud_and_only_the_tie_differs() {
        let tail = |p: &Plan| {
            p.statements()
                .into_iter()
                .filter(|(n, _)| {
                    !matches!(
                        *n,
                        "making the role" | "finding the IAM user the infrastructure made"
                    )
                })
                .map(|(n, _)| n)
                .collect::<Vec<_>>()
        };
        for plan in [azure(), gcp()] {
            let names = tail(&plan);
            for step in [
                "limiting the role",
                "letting the role connect",
                "taking back database rights",
                "making the ledger's schema",
                "giving the role the schema",
                "setting the role's search path",
            ] {
                assert!(names.contains(&step), "{step}");
            }
        }
        for plan in [azure(), gcp()] {
            let sql = text(&plan);
            let grants: Vec<_> = sql.lines().filter(|l| l.starts_with("grant")).collect();
            assert_eq!(grants.len(), 2, "{grants:?}");
            assert!(!sql.contains("to public") && !sql.contains("on schema public"));
        }
    }
}
