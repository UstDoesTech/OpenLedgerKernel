//! The connection string a cell's service uses for its own database (`db.conn`).
//!
//! A managed cell's is written by the run, with no password (K-24). A self-hosted cell's is
//! written by the node agent itself, on the primary's first start, so no run or person reads the
//! administrator's credential (D-19, K-19da to K-19dd). Nothing here prints a host, a user or a
//! password.

/// The role the service signs in as on a managed cell, unless the manifest says another (K-24ca).
pub const APPLICATION_ROLE: &str = "ledger_app";

/// A managed cell's `db.conn`: the host, port, role and database, and no password. The service asks
/// its token source for a short-lived token each time it connects (K-24a), so nothing here is a
/// secret, and nothing is read from the managed service's administrator secret.
pub fn identity_connection(db: &crate::manifest::Database) -> String {
    format!(
        "host={} port={} user={} dbname={} sslmode=require",
        db.host,
        db.port,
        db.role.as_deref().unwrap_or(APPLICATION_ROLE),
        db.name.as_deref().unwrap_or("postgres"),
    )
}
