//! `ledger-api`: runs the API next to one cell.
//!
//! Configuration is by environment. Anything secret is read from a file whose path the
//! environment names, never from the environment or the command line, so it cannot show in a
//! process list or a log.
//!
//!   LEDGER_NODE            the cell this runs next to, such as `aws-lon-03`
//!   LEDGER_DB_FILE         a file holding this cell's Postgres connection string
//!   LEDGER_DB_SIGN_IN      password (the default), aws_iam, azure_entra, gcp_iam or lakebase_oauth: with
//!                          any but password, the file holds no password and the service signs in
//!                          as its machine's identity, with a new token for each connection
//!   LEDGER_DB_SIGN_IN_FILE the same word, in a file, when LEDGER_DB_SIGN_IN is not set: the secret's
//!                          `db-sign-in` entry. Missing or empty means password
//!   LEDGER_DB_REGION       aws_iam only: the region, when the host does not carry it
//!   LEDGER_DB_IDENTITY_CLIENT_ID  azure_entra only: picks a user-assigned managed identity
//!   LEDGER_DB_OAUTH_FILE   lakebase_oauth only: a file with the service principal and endpoint
//!   LEDGER_DB_CA_FILE      optional: an authority the database's certificate may come from, as well as
//!                          the system's roots. Missing or empty means the system's roots only
//!   LEDGER_DB_TLS          `off` to connect without TLS (tests only); anything else uses TLS
//!   LEDGER_SCHEMA          the ledger schema, default `ledger`
//!   LEDGER_LISTEN          the address to listen on, default `127.0.0.1:8080`
//!   LEDGER_TOKENS_FILE     a JSON list of `{token, tenant, principal}` (see `ledger_api::auth`)
//!   LEDGER_TRUSTED_PROXIES optional: comma-separated ranges (such as the load balancer's subnets) whose
//!                          `X-Forwarded-For` is believed, for the limits on sign-in. Default none.
//!   LEDGER_USERS_FILE      optional: a JSON list of `{username, password_hash, tenant, principal}` for
//!                          sign-in with a username and password (see `ledger_api::login`)
//!   LEDGER_INTERNAL_LISTEN the address of the internal listener, for calls from other cells. Not
//!                          set means none, and then only transfers within this cell can be made
//!   LEDGER_FORWARD_TO_HOME `off` to answer `wrong_home` for an account homed at another cell. Anything
//!                          else sends the request on to that cell (D-30). It needs LEDGER_CELLS_FILE
//!   LEDGER_PAYMENT_SIMULATOR `on` to run the payment simulator as the rail, and let a person settle or
//!                          return a payment with `POST /v1/payments/{id}/simulate`. Anything else,
//!                          and by default, the controls refuse (K-31)
//!   LEDGER_INTERNAL_AUTH_FILE  a JSON list of `{token, cell, tenants}`: the cells that may call it
//!   LEDGER_CELLS_FILE      a JSON object of other cells' names to `{url, token}`, for transfers to
//!                          accounts homed there
//!   LEDGER_TLS_CERT_FILE, LEDGER_TLS_KEY_FILE   this cell's certificate chain and key, in PEM
//!   LEDGER_TLS_CA_FILE     the authority that signs every cell's certificate, in PEM
//!   LEDGER_FRONT_DOOR_ID   optional: the id of the Azure Front Door profile in front of the public listener.
//!                          When set, a request on the public listener must carry it in `X-Azure-FDID`, and
//!                          any other is refused with 403, health checks included. Not an id stops the start
//!   LEDGER_PUBLIC_TLS_CERT_FILE, LEDGER_PUBLIC_TLS_KEY_FILE   optional: a certificate chain and key of
//!                          their own for the public listener, in PEM, such as one for the public name
//!                          from a public authority. Both or neither. The internal listener keeps the
//!                          cell's own pair above, and when these are not set the public listener
//!                          shows the cell's pair as before
//!
//! A listener on any address but loopback needs TLS, and the internal listener needs mutual TLS:
//! the service refuses to start otherwise. It also refuses to start if the retired
//! `LEDGER_PEERS_FILE` is set, because a cell never connects to another cell's database.
//!   LEDGER_ETCD_ENDPOINTS  comma-separated etcd client URLs
//!   LEDGER_ETCD_PREFIX     the control plane's key prefix, default `/ledger`
//!   LEDGER_ETCD_CA_FILE, LEDGER_ETCD_CERT_FILE, LEDGER_ETCD_KEY_FILE
//!                          the authority that signed etcd's certificates, and the client certificate
//!                          and key this cell presents. All three or none. An https endpoint needs
//!                          all three, and so does any plain http endpoint that is not loopback, which
//!                          is refused when they are set.
//!   LEDGER_LEASE_*         the lease guard's timings (see `control_plane::GuardConfig`)
//!
//! `ledger-api migrate` brings the cell's ledger schema to the latest version and exits (K-25). It
//! reads the same LEDGER_DB_* settings and LEDGER_SCHEMA, and the normal start never does it.
//!
//! `ledger-api managed-role` makes a managed cell's application role and exits (K-24cc). It reads the
//! administrator's connection string from the file `LEDGER_ADMIN_DB_FILE`, which only its boot unit
//! makes, and it is off unless a person switches that unit on. For a Lakebase cell (`lakebase_oauth`,
//! K-24bj) the administrator signs in with a short-lived token instead, from the service principal
//! file `LEDGER_ADMIN_OAUTH_FILE`, and `LEDGER_APPLICATION_ROLE` is the application's service principal id.
//! The token is held in memory for the run and written nowhere, and that file is never the API's own.
//!
//! Exit codes: 2 for a configuration or connection problem at start, 1 for a failure after.

use std::process::ExitCode;
use std::sync::Arc;

use control_plane::{
    EtcdConfig, EtcdControlPlane, EtcdTls, GuardConfig, LeaseGuard, NodeId, SystemClock,
    check_transport,
};
use ledger_api::auth::{PeerTokens, StaticTokens};
use ledger_api::peer::PeerClient;
use ledger_api::reload::{self, Reloadable};
use ledger_api::tls::{self, TlsFiles, TlsListener};
use ledger_api::{AppState, internal_router, router};

fn var(name: &str) -> Result<String, String> {
    std::env::var(name).map_err(|_| format!("{name} is not set"))
}

fn file(name: &str) -> Result<String, String> {
    let path = var(name)?;
    std::fs::read_to_string(&path)
        .map(|s| s.trim().to_owned())
        .map_err(|e| format!("{name}: cannot read {path}: {e}"))
}

/// How the service signs in, as a word: `LEDGER_DB_SIGN_IN` when it is set, and otherwise the file
/// `LEDGER_DB_SIGN_IN_FILE` names, which rotate-credentials writes into the secret (K-24e). No
/// variable, or a file that is missing or empty, means the password, so a cell that is applied does
/// not change. A word the service does not know is refused by the caller, never read as a password.
fn sign_in_word() -> Result<Option<String>, String> {
    if let Ok(text) = std::env::var("LEDGER_DB_SIGN_IN") {
        return Ok(Some(text));
    }
    let Ok(path) = std::env::var("LEDGER_DB_SIGN_IN_FILE") else {
        return Ok(None);
    };
    match std::fs::read_to_string(&path) {
        Ok(text) if !text.trim().is_empty() => Ok(Some(text.trim().to_owned())),
        Ok(_) => Ok(None),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(_) => Err("LEDGER_DB_SIGN_IN_FILE: cannot read it".to_owned()),
    }
}

/// The authority that signed the database's certificate, when the secret holds one. A missing or
/// empty file means the system's roots only.
fn db_ca() -> Result<Option<String>, String> {
    let Ok(path) = std::env::var("LEDGER_DB_CA_FILE") else {
        return Ok(None);
    };
    match std::fs::read_to_string(&path) {
        Ok(text) if !text.trim().is_empty() => Ok(Some(text)),
        Ok(_) => Ok(None),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(_) => Err("LEDGER_DB_CA_FILE: cannot read it".to_owned()),
    }
}

/// Binds an address and serves `app` on it, with TLS when a config is given, until `stopped`.
async fn serve(
    addr: std::net::SocketAddr,
    app: axum::Router,
    config: Option<Reloadable<rustls::ServerConfig>>,
    mut stopped: tokio::sync::watch::Receiver<bool>,
    servers: &mut tokio::task::JoinSet<std::io::Result<()>>,
) -> Result<(), String> {
    let tcp = tokio::net::TcpListener::bind(addr)
        .await
        .map_err(|e| format!("cannot listen on {addr}: {e}"))?;
    let end = async move {
        let _ = stopped.wait_for(|s| *s).await;
    };
    match config {
        Some(config) => {
            let listener = TlsListener::reloadable(tcp, config).map_err(|e| e.to_string())?;
            servers.spawn(async move {
                axum::serve(
                    listener,
                    app.into_make_service_with_connect_info::<ledger_api::client_addr::Peer>(),
                )
                .with_graceful_shutdown(end)
                .await
            });
        }
        None => {
            servers.spawn(async move {
                axum::serve(
                    tcp,
                    app.into_make_service_with_connect_info::<ledger_api::client_addr::Peer>(),
                )
                .with_graceful_shutdown(end)
                .await
            });
        }
    }
    Ok(())
}

/// Reads the list of other cells and builds a client for each, with this cell's certificate.
fn load_cells(text: &str, files: &TlsFiles) -> Result<ledger_api::Peers, String> {
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Cell {
        url: String,
        token: String,
    }
    let cells: std::collections::BTreeMap<String, Cell> = serde_json::from_str(text)
        .map_err(|_| "LEDGER_CELLS_FILE: not a JSON object of cells".to_owned())?;
    let client_tls = if files.cert.is_some() && files.key.is_some() && files.ca.is_some() {
        Some(tls::client_config(files).map_err(|e| e.to_string())?)
    } else {
        None
    };
    let mut peers = ledger_api::Peers::new();
    for (cell, c) in cells {
        let client = PeerClient::new(&c.url, &c.token, client_tls.clone())
            .map_err(|e| format!("LEDGER_CELLS_FILE: cell {cell}: {e}"))?;
        peers.insert(cell, Arc::new(client));
    }
    Ok(peers)
}

/// Connects to the cell's database as `run` and `migrate` both need: with the password in
/// db.conn, or as the machine's identity when the cell's role belongs to one (D-24).
async fn connect_database(
    tls: bool,
) -> Result<
    (
        tokio_postgres::Client,
        Option<Arc<ledger_api::dbconn::Identity>>,
    ),
    String,
> {
    // How the service signs in. Password is the default. For a managed cell the role belongs to an
    // identity, and db.conn holds no password (D-24).
    let sign_in = match sign_in_word()? {
        Some(text) => ledger_api::dbauth::SignIn::parse(&text)?,
        None => ledger_api::dbauth::SignIn::Password,
    };
    Ok(if sign_in.by_identity() {
        let settings = ledger_api::dbauth::Settings {
            region: std::env::var("LEDGER_DB_REGION").ok(),
            identity_client_id: std::env::var("LEDGER_DB_IDENTITY_CLIENT_ID").ok(),
            oauth_file: std::env::var_os("LEDGER_DB_OAUTH_FILE").map(std::path::PathBuf::from),
        };
        let identity = Arc::new(ledger_api::dbconn::Identity::new(
            sign_in,
            &file("LEDGER_DB_FILE")?,
            tls,
            db_ca()?.as_deref(),
            &settings,
        )?);
        (identity.connect().await?, Some(identity))
    } else {
        (
            ledger_api::dbconn::connect(&file("LEDGER_DB_FILE")?, tls, db_ca()?.as_deref()).await?,
            None,
        )
    })
}

async fn run() -> Result<(), String> {
    let node: NodeId = var("LEDGER_NODE")?
        .parse()
        .map_err(|e| format!("LEDGER_NODE: {e}"))?;
    let schema = std::env::var("LEDGER_SCHEMA").unwrap_or_else(|_| "ledger".to_owned());
    let listen = std::env::var("LEDGER_LISTEN").unwrap_or_else(|_| "127.0.0.1:8080".to_owned());
    let tls = std::env::var("LEDGER_DB_TLS")
        .map(|v| v != "off")
        .unwrap_or(true);
    let reload_every = std::time::Duration::from_secs(
        std::env::var("LEDGER_RELOAD_SECS")
            .ok()
            .and_then(|v| v.parse::<u64>().ok())
            .filter(|n| *n > 0)
            .unwrap_or(30),
    );
    let tokens = Reloadable::new(
        StaticTokens::from_json(&file("LEDGER_TOKENS_FILE")?).map_err(|e| e.to_string())?,
    );
    let guard_config = GuardConfig::from_env().map_err(|e| e.to_string())?;
    let endpoints: Vec<String> = var("LEDGER_ETCD_ENDPOINTS")?
        .split(',')
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .collect();
    let prefix = std::env::var("LEDGER_ETCD_PREFIX").unwrap_or_else(|_| "/ledger".to_owned());
    let etcd_files = [
        std::env::var("LEDGER_ETCD_CA_FILE").ok(),
        std::env::var("LEDGER_ETCD_CERT_FILE").ok(),
        std::env::var("LEDGER_ETCD_KEY_FILE").ok(),
    ];
    check_transport(&endpoints, etcd_files.iter().flatten().count())?;
    let etcd_tls = match etcd_files {
        [Some(ca), Some(cert), Some(key)] => Some(EtcdTls {
            ca: ca.into(),
            cert: cert.into(),
            key: key.into(),
        }),
        _ => None,
    };

    if std::env::var_os("LEDGER_PEERS_FILE").is_some() {
        return Err(
            "LEDGER_PEERS_FILE is retired: a cell no longer connects to another cell's database. \
             Use LEDGER_CELLS_FILE and LEDGER_INTERNAL_LISTEN"
                .to_owned(),
        );
    }
    let files = TlsFiles {
        cert: std::env::var("LEDGER_TLS_CERT_FILE").ok(),
        key: std::env::var("LEDGER_TLS_KEY_FILE").ok(),
        ca: std::env::var("LEDGER_TLS_CA_FILE").ok(),
    };
    let have_pair = files.cert.is_some() && files.key.is_some();
    let public_files = tls::PublicFiles::from_env().map_err(|e| e.to_string())?;
    // Read with the other listener settings, so a wrong one stops the start before anything else is touched.
    let front_door = ledger_api::front_door::FrontDoorId::from_env()
        .map_err(|_| "LEDGER_FRONT_DOOR_ID: not an id".to_owned())?;
    let have_public = have_pair || public_files.is_some();
    let public_addr: std::net::SocketAddr = listen
        .parse()
        .map_err(|_| "LEDGER_LISTEN: not an address and port".to_owned())?;
    tls::check_bind(&public_addr, have_public, "LEDGER_LISTEN")?;
    let public_tls = if have_public {
        Some(Reloadable::from_arc(
            tls::public_server_config(&files, public_files.as_ref()).map_err(|e| e.to_string())?,
        ))
    } else {
        None
    };
    let internal = match std::env::var("LEDGER_INTERNAL_LISTEN") {
        Ok(addr) => {
            let addr: std::net::SocketAddr = addr
                .parse()
                .map_err(|_| "LEDGER_INTERNAL_LISTEN: not an address and port".to_owned())?;
            let mutual = have_pair && files.ca.is_some();
            tls::check_bind(&addr, mutual, "LEDGER_INTERNAL_LISTEN")?;
            let config = if mutual {
                Some(Reloadable::from_arc(
                    tls::mutual_server_config(&files).map_err(|e| e.to_string())?,
                ))
            } else {
                None
            };
            Some((addr, config))
        }
        Err(_) => None,
    };
    let peer_auth = if internal.is_some() {
        Some(Reloadable::new(
            PeerTokens::from_json(&file("LEDGER_INTERNAL_AUTH_FILE")?)
                .map_err(|e| e.to_string())?,
        ))
    } else {
        None
    };
    let (db, identity) = connect_database(tls).await?;
    // Fail at start, not at the first request, if the schema this needs is not there.
    ledger_store::validate_schema_name(&schema).map_err(|e| e.to_string())?;
    db.query_opt(&format!("select 1 from {schema}.api_request limit 1"), &[])
        .await
        .map_err(|_| {
            "the cell's database has no ledger schema at this version: migrate it first".to_owned()
        })?;

    let mut etcd_config = EtcdConfig::new(endpoints, prefix, guard_config.lease_ttl);
    if let Some(tls) = etcd_tls {
        etcd_config = etcd_config.with_tls(tls);
    }
    let cp = EtcdControlPlane::connect(etcd_config)
        .await
        .map_err(|e| format!("cannot reach the control plane: {e}"))?;
    let guard = LeaseGuard::new(node.clone(), guard_config, Arc::new(SystemClock::new()))
        .map_err(|e| e.to_string())?;
    let mut state = AppState::new(
        node.clone(),
        &schema,
        db,
        Arc::new(cp),
        guard,
        Arc::new(tokens.clone()),
    );
    if let Some(identity) = identity {
        // A lost connection is made again with a new token. If that cannot be done within a lease,
        // the service stops, because it could no longer serve honestly.
        ledger_api::dbconn::keep_connected(
            state.db_handle(),
            identity,
            guard_config.lease_ttl,
            |why| {
                eprintln!("{why}");
                std::process::exit(1);
            },
        );
    }
    // A request for an account homed at another cell is sent on to it (D-30), unless it is turned off.
    if std::env::var("LEDGER_FORWARD_TO_HOME").as_deref() != Ok("off") {
        state = state.with_forwarding();
    }
    // The simulator controls exist only when this is asked for by name.
    if std::env::var("LEDGER_PAYMENT_SIMULATOR").as_deref() == Ok("on") {
        state = state.with_simulator(Arc::new(ledger_api::rail::Simulator::new()));
    }
    if std::env::var_os("LEDGER_CELLS_FILE").is_some() {
        let peers = load_cells(&file("LEDGER_CELLS_FILE")?, &files)?;
        state.peers_handle().set(Arc::new(peers));
    }
    if let Some(auth) = &peer_auth {
        state = state.with_peer_auth(Arc::new(auth.clone()));
    }
    // Sign-in with a username and password, when the cell has a list of users.
    let users = if std::env::var_os("LEDGER_USERS_FILE").is_some() {
        // A file that is not there yet means no one can sign in yet, not that the service stops: the
        // file is read again when it appears. One that is there and not valid is a mistake.
        let first = match file("LEDGER_USERS_FILE") {
            Ok(text) => ledger_api::login::Users::from_json(&text).map_err(|e| e.to_string())?,
            Err(_) => ledger_api::login::Users::empty(),
        };
        let users = Reloadable::new(first);
        let login = ledger_api::login::Login::new(
            users.clone(),
            Arc::new(ledger_api::login::MonotonicClock::new()),
        );
        state = state.with_login(login);
        // The ranges whose forwarded client address is believed, such as the load balancer's
        // subnets. None means the header is never read.
        let trusted = match std::env::var("LEDGER_TRUSTED_PROXIES") {
            Ok(text) => ledger_api::client_addr::TrustedProxies::parse(&text)
                .map_err(|e| format!("LEDGER_TRUSTED_PROXIES: {e}"))?,
            Err(_) => ledger_api::client_addr::TrustedProxies::none(),
        };
        state = state.with_trusted_proxies(trusted);
        Some(users)
    } else {
        None
    };

    // Certificates, tokens and the list of cells rotate while the service runs. Each is read
    // again when its file changes. A file that cannot be used leaves what is in force alone.
    let path = |name: &str| std::env::var(name).ok().map(std::path::PathBuf::from);
    {
        let (handle, from) = (
            tokens.clone(),
            path("LEDGER_TOKENS_FILE").into_iter().collect(),
        );
        reload::spawn_watch("tokens", from, reload_every, move || {
            let Ok(text) = file("LEDGER_TOKENS_FILE") else {
                return false;
            };
            match StaticTokens::from_json(&text) {
                Ok(t) => {
                    handle.set(Arc::new(t));
                    true
                }
                Err(_) => false,
            }
        });
    }
    if let Some(handle) = users {
        let from = path("LEDGER_USERS_FILE").into_iter().collect();
        reload::spawn_watch("users", from, reload_every, move || {
            let Ok(text) = file("LEDGER_USERS_FILE") else {
                return false;
            };
            match ledger_api::login::Users::from_json(&text) {
                Ok(u) => {
                    handle.set(Arc::new(u));
                    true
                }
                Err(_) => false,
            }
        });
    }
    if let Some(handle) = peer_auth.clone() {
        let from = path("LEDGER_INTERNAL_AUTH_FILE").into_iter().collect();
        reload::spawn_watch("cell credentials", from, reload_every, move || {
            let Ok(text) = file("LEDGER_INTERNAL_AUTH_FILE") else {
                return false;
            };
            match PeerTokens::from_json(&text) {
                Ok(t) => {
                    handle.set(Arc::new(t));
                    true
                }
                Err(_) => false,
            }
        });
    }
    if have_public {
        let mut from: Vec<_> = [
            path("LEDGER_TLS_CERT_FILE"),
            path("LEDGER_TLS_KEY_FILE"),
            path("LEDGER_TLS_CA_FILE"),
            path("LEDGER_PUBLIC_TLS_CERT_FILE"),
            path("LEDGER_PUBLIC_TLS_KEY_FILE"),
        ]
        .into_iter()
        .flatten()
        .collect();
        from.sort();
        let (public, internal_handle) = (
            public_tls.clone(),
            internal.as_ref().and_then(|(_, c)| c.clone()),
        );
        let peers = state.peers_handle();
        let has_cells = std::env::var_os("LEDGER_CELLS_FILE").is_some();
        if let Some(c) = path("LEDGER_CELLS_FILE") {
            from.push(c);
        }
        let files = files.clone();
        let public_files = public_files.clone();
        reload::spawn_watch("certificates", from, reload_every, move || {
            // Everything is built first and swapped only if all of it is usable, so a certificate
            // that does not match its key, or a half-written set, changes nothing.
            let Ok(public_new) = tls::public_server_config(&files, public_files.as_ref()) else {
                return false;
            };
            let internal_new = if internal_handle.is_some() {
                match tls::mutual_server_config(&files) {
                    Ok(c) => Some(c),
                    Err(_) => return false,
                }
            } else {
                None
            };
            let peers_new = if has_cells {
                let Ok(text) = file("LEDGER_CELLS_FILE") else {
                    return false;
                };
                match load_cells(&text, &files) {
                    Ok(p) => Some(p),
                    Err(_) => return false,
                }
            } else {
                None
            };
            if let Some(p) = &public {
                p.set(public_new);
            }
            if let (Some(h), Some(c)) = (&internal_handle, internal_new) {
                h.set(c);
            }
            if let Some(p) = peers_new {
                peers.set(Arc::new(p));
            }
            true
        });
    }

    // A healthy cell renews the leases of the accounts homed here, on a timer.
    let renewing = state.clone();
    tokio::spawn(async move {
        let mut tick = tokio::time::interval(guard_config.renew_every);
        loop {
            tick.tick().await;
            if let Err(e) = renewing.renew().await {
                eprintln!("ledger-api: could not renew leases: {e}");
            }
        }
    });

    let (stop, stopped) = tokio::sync::watch::channel(false);
    let mut servers = tokio::task::JoinSet::new();
    let public_router = match front_door {
        Some(id) => ledger_api::front_door::require(router(state.clone()), id),
        None => router(state.clone()),
    };
    serve(
        public_addr,
        public_router,
        public_tls,
        stopped.clone(),
        &mut servers,
    )
    .await?;
    eprintln!("ledger-api: cell {node} listening on {public_addr}");
    if let Some((addr, config)) = internal {
        serve(
            addr,
            internal_router(state.clone()),
            config,
            stopped.clone(),
            &mut servers,
        )
        .await?;
        eprintln!("ledger-api: cell {node} listening for other cells on {addr}");
    }

    let _ = tokio::signal::ctrl_c().await;
    // Stop taking new requests, then give those in flight a moment.
    state.admission().set_draining(true);
    state
        .admission()
        .wait_idle(std::time::Duration::from_secs(10))
        .await;
    let _ = stop.send(true);
    while let Some(done) = servers.join_next().await {
        if let Ok(Err(e)) = done {
            return Err(e.to_string());
        }
    }
    Ok(())
}

/// `ledger-api migrate`: brings this cell's ledger schema to the latest version, then exits.
///
/// It uses the connection in db.conn and nothing else, and prints the version and counts, never a
/// host, a role or a password. It can be run again and changes nothing the second time. A failed
/// migration leaves the schema at the last version that worked. The normal start never does this.
async fn migrate_command() -> Result<(), String> {
    let schema = std::env::var("LEDGER_SCHEMA").unwrap_or_else(|_| "ledger".to_owned());
    ledger_store::validate_schema_name(&schema).map_err(|e| e.to_string())?;
    let tls = std::env::var("LEDGER_DB_TLS")
        .map(|v| v != "off")
        .unwrap_or(true);
    let (mut db, _) = connect_database(tls).await?;
    let report = ledger_store::migrate(&mut db, &schema).await.map_err(|e| {
        format!("the migration failed, and the schema stays at its last good version: {e}")
    })?;
    let latest = report
        .applied
        .iter()
        .chain(report.already_applied.iter())
        .max()
        .copied()
        .unwrap_or(0);
    println!(
        "ledger-api: schema {schema} is at version {latest} ({} applied, {} already there)",
        report.applied.len(),
        report.already_applied.len()
    );
    Ok(())
}

/// The Lakebase administrator's sign-in: the connection string without a password and a source of
/// short-lived tokens, from its own service principal file. That file is never the one the API signs
/// in with, so the administrator's credential cannot become something the API reads. The token it
/// makes lives in memory for the run (K-24bj).
fn lakebase_administrator(conn: &str, tls: bool) -> Result<ledger_api::dbconn::Identity, String> {
    let admin_file = std::path::PathBuf::from(var("LEDGER_ADMIN_OAUTH_FILE")?);
    if let Ok(api_file) = std::env::var("LEDGER_DB_OAUTH_FILE") {
        let same = |a: &std::path::Path, b: &std::path::Path| {
            a == b
                || matches!((std::fs::canonicalize(a), std::fs::canonicalize(b)), (Ok(x), Ok(y)) if x == y)
        };
        if same(&admin_file, std::path::Path::new(&api_file)) {
            return Err(
                "managed-role: LEDGER_ADMIN_OAUTH_FILE must not be the API's own LEDGER_DB_OAUTH_FILE"
                    .to_owned(),
            );
        }
    }
    let settings = ledger_api::dbauth::Settings {
        oauth_file: Some(admin_file),
        ..Default::default()
    };
    ledger_api::dbconn::Identity::new(
        ledger_api::dbauth::SignIn::LakebaseOauth,
        conn,
        tls,
        db_ca()?.as_deref(),
        &settings,
    )
}

/// `ledger-api managed-role`: makes this managed cell's application role, once (K-24cc).
///
/// It signs in as the administrator, with the connection string in the file `LEDGER_ADMIN_DB_FILE`
/// names, runs the statements of `application_role` and exits. That file is made by the boot unit
/// that runs this, lives only for the unit, and is never in the API's secret. The cell's `db.conn`
/// is not read. It prints counts, never a host, a role or a password.
async fn managed_role_command() -> Result<(), String> {
    let tie = match sign_in_word()?.as_deref() {
        Some("aws_iam") => ledger_api::application_role::Tie::AwsIam,
        Some("lakebase_oauth") => ledger_api::application_role::Tie::Lakebase,
        Some("azure_entra") => ledger_api::application_role::Tie::AzureEntra,
        Some("gcp_iam") => ledger_api::application_role::Tie::GcpIam,
        _ => {
            return Err(
                "managed-role: only a cell that signs in as aws_iam, azure_entra, gcp_iam or lakebase_oauth is supported"
                    .to_owned(),
            );
        }
    };
    use ledger_api::application_role::Tie;
    let lakebase = tie == Tie::Lakebase;
    let conn = file("LEDGER_ADMIN_DB_FILE")?;
    let config: tokio_postgres::Config = conn
        .parse()
        .map_err(|_| "LEDGER_ADMIN_DB_FILE: not a connection string".to_owned())?;
    let database = config
        .get_dbname()
        .ok_or_else(|| "LEDGER_ADMIN_DB_FILE: names no database".to_owned())?
        .to_owned();
    // A Lakebase role is named by the service principal's application id, and a Google Cloud role
    // by the IAM user the infrastructure made, so neither has a default.
    let role = match std::env::var("LEDGER_APPLICATION_ROLE") {
        Ok(role) => role,
        Err(_) if lakebase => {
            return Err(
                "managed-role: set LEDGER_APPLICATION_ROLE to the service principal's application id"
                    .to_owned(),
            );
        }
        Err(_) if tie == Tie::GcpIam => {
            return Err(
                "managed-role: set LEDGER_APPLICATION_ROLE to the IAM user (name@project.iam)"
                    .to_owned(),
            );
        }
        Err(_) => "ledger_app".to_owned(),
    };
    let schema = std::env::var("LEDGER_SCHEMA").unwrap_or_else(|_| "ledger".to_owned());
    let plan = if tie == Tie::AzureEntra {
        // Given directly, or in a file the one-off unit writes, because the machine's identity does not
        // exist when its boot configuration is made (K-24cda). The file's contents are never printed.
        let object_id = match var("LEDGER_APPLICATION_OBJECT_ID") {
            Ok(id) => id,
            Err(_) => std::env::var("LEDGER_APPLICATION_OBJECT_ID_FILE")
                .ok()
                .and_then(|path| std::fs::read_to_string(path).ok())
                .map(|text| text.trim().to_owned())
                .ok_or_else(|| {
                    "managed-role: set LEDGER_APPLICATION_OBJECT_ID, or LEDGER_APPLICATION_OBJECT_ID_FILE to a readable file, to the machine identity's Entra object id"
                        .to_owned()
                })?,
        };
        ledger_api::application_role::Plan::azure(&role, &object_id, &database, &schema)
    } else {
        ledger_api::application_role::Plan::new(tie, &role, &database, &schema)
    }
    .map_err(|e| e.to_string())?;
    let tls = std::env::var("LEDGER_DB_TLS")
        .map(|v| v != "off")
        .unwrap_or(true);
    // `connect` already says why in fixed phrases that name no host, user or password (the
    // certificate, the name on it, a refused sign-in, nothing answering), so they are kept. The
    // machine has no way in, so this line in the system log is how a person finds out which.
    let admin = if lakebase {
        lakebase_administrator(&conn, tls)?.connect().await
    } else {
        ledger_api::dbconn::connect(&conn, tls, db_ca()?.as_deref()).await
    }
    .map_err(|why| {
        format!("managed-role: the administrator could not sign in to the database: {why}")
    })?;
    let report = ledger_api::application_role::apply(&admin, &plan)
        .await
        .map_err(|e| e.to_string())?;
    println!("ledger-api: {report}");
    Ok(())
}

#[tokio::main]
async fn main() -> ExitCode {
    let result = match std::env::args().nth(1).as_deref() {
        None => run().await,
        Some("migrate") => migrate_command().await,
        Some("managed-role") => managed_role_command().await,
        Some(_) => {
            Err("the commands are `migrate` and `managed-role`; with none, it serves".to_owned())
        }
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("ledger-api: {e}");
            ExitCode::from(2)
        }
    }
}
