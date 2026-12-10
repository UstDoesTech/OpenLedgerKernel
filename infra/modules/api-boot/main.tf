# The boot configuration for one API machine on Flatcar Container Linux, in Ignition, for all
# three clouds. The machine has no route to the internet, so it does only what a private network
# allows:
#
#   - signs in to the private registry with its own cloud identity (no stored credential),
#   - reads this cell's one API secret with the same identity, into /etc/ledger-api/secrets,
#   - pulls the API image by digest and runs it read-only with every capability dropped,
#   - and turns off the operating system's own updates, which need the internet.
#
# It writes no credential. The machine's own listeners are TLS: the service ends TLS itself, on
# the public port with the cell's certificate and on the internal port with mutual TLS, and the
# service refuses to start otherwise. There is no load balancer in front of it, so TLS does not
# end anywhere else.
locals {
  registry = split("/", var.image)[0]

  secret_files = [
    "db.conn",
    "tokens.json",
    "internal-auth.json",
    "cells.json",
    "server.crt",
    "server.key",
    "ca.crt",
    "etcd-ca.crt",
    "etcd-client.crt",
    "etcd-client.key",
  ]

  # Entries the service reads when they are there and does without when they are not. The writer
  # takes each as "optional:<name>", so a secret without one does not stop the start.
  optional_secret_files = [
    "db-ca.crt",
    "users.json",
    "db-sign-in",
  ]

  # A public certificate of its own for the public listener (S-16d, D-37), such as one for the public name
  # from a public authority that a load balancer can check. The two files are then needed, so a secret
  # without them stops the start instead of serving the cell's certificate by mistake.
  public_secret_files = var.public_certificate ? ["public.crt", "public.key"] : []

  secret_arguments = "${var.secret} ${join(" ", concat(local.secret_files, local.public_secret_files, [for f in local.optional_secret_files : "optional:${f}"]))}"

  login_arguments = {
    aws   = "${coalesce(var.aws_region, "unset")} ${local.registry}"
    azure = "${local.registry} ${coalesce(var.azure_tenant_id, "unset")}"
    gcp   = local.registry
  }[var.cloud]

  secrets_dir = "/run/secrets/api"

  # A Lakebase cell only (K-24bd): a second cloud secret, which holds the one entry db-oauth.json, the Databricks
  # workspace, the service principal's client id and secret and the project's endpoint. The machine reads it with
  # the same identity, after the API secret, and writes the file beside the others. A cell that is not Lakebase has
  # no such secret, and the units are exactly what they were. The file is not an entry of the API secret, because
  # reading that secret removes any optional file it does not hold.
  databricks_pre     = var.databricks_secret == "" ? "" : "ExecStartPre=/opt/ledger-api/report.sh fetch-databricks /opt/ledger-api/fetch-secrets.sh ${var.databricks_secret} db-oauth.json\n"
  databricks_refresh = var.databricks_secret == "" ? "" : "\nExecStart=/opt/ledger-api/fetch-secrets.sh ${var.databricks_secret} db-oauth.json"

  # How often the machine reads its secret again. A rotation reaches the service within this and
  # the service's own check (30 seconds). The rotation job waits for both before it goes on.
  refresh_minutes = 5

  environment = {
    LEDGER_NODE               = var.cell
    LEDGER_DB_FILE            = "${local.secrets_dir}/db.conn"
    LEDGER_DB_CA_FILE         = "${local.secrets_dir}/db-ca.crt"
    LEDGER_DB_SIGN_IN_FILE    = "${local.secrets_dir}/db-sign-in"
    LEDGER_DB_OAUTH_FILE      = "${local.secrets_dir}/db-oauth.json"
    LEDGER_TOKENS_FILE        = "${local.secrets_dir}/tokens.json"
    LEDGER_USERS_FILE         = "${local.secrets_dir}/users.json"
    LEDGER_LISTEN             = "0.0.0.0:${var.public_port}"
    LEDGER_INTERNAL_LISTEN    = "0.0.0.0:${var.internal_port}"
    LEDGER_INTERNAL_AUTH_FILE = "${local.secrets_dir}/internal-auth.json"
    LEDGER_CELLS_FILE         = "${local.secrets_dir}/cells.json"
    LEDGER_TLS_CERT_FILE      = "${local.secrets_dir}/server.crt"
    LEDGER_TLS_KEY_FILE       = "${local.secrets_dir}/server.key"
    LEDGER_TLS_CA_FILE        = "${local.secrets_dir}/ca.crt"
    LEDGER_ETCD_ENDPOINTS     = join(",", var.etcd_endpoints)
    LEDGER_ETCD_PREFIX        = var.etcd_prefix
    LEDGER_ETCD_CA_FILE       = "${local.secrets_dir}/etcd-ca.crt"
    LEDGER_ETCD_CERT_FILE     = "${local.secrets_dir}/etcd-client.crt"
    LEDGER_ETCD_KEY_FILE      = "${local.secrets_dir}/etcd-client.key"
  }

  # Set only when a load balancer is in front of the machine. The service believes the forwarded
  # client address only from these ranges, to limit sign-in for each address (K-23d).
  public_environment = var.public_certificate ? {
    LEDGER_PUBLIC_TLS_CERT_FILE = "${local.secrets_dir}/public.crt"
    LEDGER_PUBLIC_TLS_KEY_FILE  = "${local.secrets_dir}/public.key"
  } : {}

  # Set only when a Front Door profile is in front of the public listener (S-16f, D-36). The service then
  # refuses a public request that does not carry the profile's id in X-Azure-FDID.
  front_door_environment = var.front_door_id != "" ? {
    LEDGER_FRONT_DOOR_ID = var.front_door_id
  } : {}

  proxy_environment = length(var.trusted_proxy_cidrs) > 0 ? {
    LEDGER_TRUSTED_PROXIES = join(",", var.trusted_proxy_cidrs)
  } : {}

  # What the one-off migration step is given: where the database is and how to trust it, and no more.
  migrate_environment = {
    LEDGER_DB_FILE    = local.environment.LEDGER_DB_FILE
    LEDGER_DB_CA_FILE = local.environment.LEDGER_DB_CA_FILE

    # The migration signs in to the database the same way the service does.
    LEDGER_DB_SIGN_IN_FILE = local.environment.LEDGER_DB_SIGN_IN_FILE
    LEDGER_DB_OAUTH_FILE   = local.environment.LEDGER_DB_OAUTH_FILE
  }

  # With the step on, the API waits for it and does not start if it fails. With it off the unit
  # does not exist and the API's own unit is exactly what it was.
  migration_lines = var.migrate_database ? "Requires=ledger-api-migrate.service\nAfter=ledger-api-migrate.service\n" : ""

  # The one-off role step, AWS and Google Cloud so far. Its environment is the database's settings,
  # where the administrator's connection is and, on Google Cloud, the IAM user to limit, and no more.
  role_environment_base = {
    LEDGER_DB_CA_FILE      = local.environment.LEDGER_DB_CA_FILE
    LEDGER_DB_SIGN_IN_FILE = local.environment.LEDGER_DB_SIGN_IN_FILE
    LEDGER_ADMIN_DB_FILE   = "/run/administrator/admin.conn"
  }
  # On Azure the machine's object id is not known when this is made, so the unit writes it to a file
  # next to the administrator's connection and the command reads it from there (K-24cda).
  role_environment_role = var.application_role == "" ? local.role_environment_base : merge(local.role_environment_base, {
    LEDGER_APPLICATION_ROLE = var.application_role
  })
  role_environment_cloud = var.cloud == "azure" ? merge(local.role_environment_role, {
    LEDGER_APPLICATION_OBJECT_ID_FILE = "/run/administrator/object-id"
  }) : local.role_environment_role

  # A Lakebase cell (K-24bo). The project's administrator is a Databricks service principal, and it signs in
  # with its own two files, in memory, beside the API's secret (D-29). The sign-in word is the API secret's own
  # db-sign-in, which rotate-credentials writes from the cell's manifest (lakebase_oauth), as on every cloud, and
  # this module never sets it. The API's own sign-in file is named, so the command can refuse an administrator file
  # that is the same one. The role to make is the API principal's application id. It is not known when the
  # machine is made, so the fetch script reads it from the API's sign-in file and writes it to role.env, which
  # the container is given as an environment file.
  lakebase = var.databricks_secret != ""
  role_environment_lakebase = {
    LEDGER_DB_CA_FILE       = local.environment.LEDGER_DB_CA_FILE
    LEDGER_DB_SIGN_IN_FILE  = local.environment.LEDGER_DB_SIGN_IN_FILE
    LEDGER_DB_OAUTH_FILE    = local.environment.LEDGER_DB_OAUTH_FILE
    LEDGER_ADMIN_DB_FILE    = "/run/administrator/admin.conn"
    LEDGER_ADMIN_OAUTH_FILE = "/run/administrator/admin-oauth.json"
  }
  role_environment = local.lakebase ? local.role_environment_lakebase : local.role_environment_cloud
  role_arguments = join(" ", concat(
    [for k, v in local.role_environment : "--env ${k}=${v}"],
    local.lakebase ? ["--env-file /run/ledger-administrator/role.env"] : [],
  ))
  # The fetch script is given the API's sign-in secret as well, to read the application id from.
  administrator_references = local.lakebase ? "${var.administrator_secret} ${var.databricks_secret}" : var.administrator_secret

  # With the step on, the schema step and the API wait for it and do not start if it fails.
  role_lines = var.create_database_role ? "Requires=ledger-api-managed-role.service\nAfter=ledger-api-managed-role.service\n" : ""

  file_mode = {
    executable = 493
    readable   = 420
  }

  data_url = { for k, v in {
    login         = file("${path.module}/../node-boot/files/registry-login-${var.cloud}.sh")
    fetch_secrets = file("${path.module}/files/fetch-secrets-${var.cloud}.sh")
    write_secrets = file("${path.module}/files/write-secrets.sh")
    report        = file("${path.module}/files/report.sh")
    # Not read at all unless the step is on, so a machine without it has no such file.
    fetch_administrator = var.create_database_role ? file("${path.module}/files/fetch-administrator-${var.databricks_secret == "" ? var.cloud : "lakebase"}.sh") : ""
  } : k => { source = "data:;base64,${base64gzip(v)}", compression = "gzip" } }

  # EC2 holds 16,384 bytes of user data, and this configuration with every step switched on was 19,362.
  # Two things bring it down, neither of which changes what the machine does:
  #   - each script is gzip-compressed, which Ignition undoes when it writes the file (`compression`);
  #   - each unit is written without its comment lines. systemd ignores a line that starts with `#`.
  # The comments stay in the files in this repository, where they are read. A test holds the size.
  unit_text = {
    managed_role = var.create_database_role ? templatefile("${path.module}/files/ledger-api-managed-role.service.tpl", {
      name                  = var.name
      image                 = var.image
      login_arguments       = local.login_arguments
      secret_arguments      = local.secret_arguments
      administrator_secret  = local.administrator_references
      environment_arguments = local.role_arguments
    }) : ""
    migrate = var.migrate_database ? templatefile("${path.module}/files/ledger-api-migrate.service.tpl", {
      name                  = var.name
      image                 = var.image
      login_arguments       = local.login_arguments
      secret_arguments      = local.secret_arguments
      databricks_pre        = local.databricks_pre
      environment_arguments = join(" ", [for k, v in local.migrate_environment : "--env ${k}=${v}"])
      role_lines            = local.role_lines
    }) : ""
    api = templatefile("${path.module}/files/ledger-api.service.tpl", {
      name                  = var.name
      image                 = var.image
      login_arguments       = local.login_arguments
      secret_arguments      = local.secret_arguments
      databricks_pre        = local.databricks_pre
      public_port           = var.public_port
      internal_port         = var.internal_port
      environment_arguments = join(" ", concat([for k, v in merge(local.environment, local.proxy_environment) : "--env ${k}=${v}"], [for k, v in local.public_environment : "--env ${k}=${v}"], [for k, v in local.front_door_environment : "--env ${k}=${v}"]))
      migration_lines       = "${local.migration_lines}${local.role_lines}"
    })
    refresh = templatefile("${path.module}/files/ledger-api-refresh.service.tpl", {
      secret_arguments   = local.secret_arguments
      databricks_refresh = local.databricks_refresh
    })
    timer = templatefile("${path.module}/files/ledger-api-refresh.timer.tpl", {
      every_minutes = local.refresh_minutes
    })
  }

  unit_contents = { for k, v in local.unit_text : k => join("\n", [for line in split("\n", v) : line if !startswith(trimspace(line), "#")]) }

  # The units are written as compressed files too, and the `systemd.units` list below only enables them.
  # Each boot step now runs through `report.sh`, which made the plain units too long to fit.
  unit_data_url = { for k, v in local.unit_contents : k => { source = "data:;base64,${base64gzip(v)}", compression = "gzip" } }

  ignition = {
    ignition = { version = "3.4.0" }

    storage = {
      directories = [
        { path = "/etc/ledger-api", mode = 493 },
        { path = "/etc/ledger-api/secrets", mode = 493 },
        { path = "/opt/ledger-api", mode = 493 },
      ]

      files = concat([
        { path = "/opt/ledger-api/registry-login.sh", mode = local.file_mode.executable, contents = local.data_url.login },
        { path = "/opt/ledger-api/fetch-secrets.sh", mode = local.file_mode.executable, contents = local.data_url.fetch_secrets },
        { path = "/opt/ledger-api/write-secrets.sh", mode = local.file_mode.executable, contents = local.data_url.write_secrets },
        { path = "/opt/ledger-api/report.sh", mode = local.file_mode.executable, contents = local.data_url.report },
        { path = "/etc/systemd/system/ledger-api.service", mode = local.file_mode.readable, contents = local.unit_data_url.api },
        { path = "/etc/systemd/system/ledger-api-refresh.service", mode = local.file_mode.readable, contents = local.unit_data_url.refresh },
        { path = "/etc/systemd/system/ledger-api-refresh.timer", mode = local.file_mode.readable, contents = local.unit_data_url.timer },
        ], var.create_database_role ? [
        { path = "/opt/ledger-api/fetch-administrator.sh", mode = local.file_mode.executable, contents = local.data_url.fetch_administrator },
        { path = "/etc/systemd/system/ledger-api-managed-role.service", mode = local.file_mode.readable, contents = local.unit_data_url.managed_role },
        ] : [], var.migrate_database ? [
        { path = "/etc/systemd/system/ledger-api-migrate.service", mode = local.file_mode.readable, contents = local.unit_data_url.migrate },
      ] : [])
    }

    systemd = {
      units = concat(var.create_database_role ? [
        { name = "ledger-api-managed-role.service", enabled = true },
        ] : [], var.migrate_database ? [
        { name = "ledger-api-migrate.service", enabled = true },
        ] : [], [
        { name = "ledger-api.service", enabled = true },
        { name = "ledger-api-refresh.timer", enabled = true },
        # The operating system's own updates need the internet. An API image is updated by
        # replacing the machine, one at a time, on purpose.
        { name = "update-engine.service", mask = true },
        { name = "locksmithd.service", mask = true },
      ])
    }
  }
}
