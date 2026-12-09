# An external HTTPS load balancer in front of one cell's API (D-30, I-06a). It takes HTTPS on 443
# only, on a name the owner gives, with a certificate that Google issues and renews. It passes
# traffic to the API machine over HTTPS on the API's own port and checks /healthz. Cloud Armor
# refuses every address that is not on the owner's list and limits each address's rate.
#
# It is made in two steps, because a certificate can only be issued once its name is proved. With
# certificate_validated false it makes the certificate and the DNS record that proves the name.
# With it true, after that record exists, it makes everything else.
#
# The load balancer does not check the machine's certificate, so the private authority's
# certificate on the machine works behind it.
locals {
  labels = merge(var.labels, { managed_by = "opentofu", component = "api-front" })
  live   = var.certificate_validated ? 1 : 0

  # The ranges Google's front ends and health checks connect from. The firewall lets these reach
  # the API's port, and nothing else.
  google_front_ranges = ["35.191.0.0/16", "130.211.0.0/22"]

  # Cloud Armor allow rules take at most 10 ranges each.
  allowed = chunklist(var.client_cidrs, 10)
}

# DNS authorisation: the owner makes one CNAME, which proves the name without needing the load
# balancer to exist first.
resource "google_certificate_manager_dns_authorization" "this" {
  name   = var.name
  domain = var.domain_name
  labels = local.labels
}

resource "google_certificate_manager_certificate" "this" {
  name   = var.name
  labels = local.labels

  managed {
    domains            = [var.domain_name]
    dns_authorizations = [google_certificate_manager_dns_authorization.this.id]
  }
}

resource "google_certificate_manager_certificate_map" "this" {
  count = local.live

  name   = var.name
  labels = local.labels
}

resource "google_certificate_manager_certificate_map_entry" "this" {
  count = local.live

  name         = var.name
  map          = google_certificate_manager_certificate_map.this[0].name
  hostname     = var.domain_name
  certificates = [google_certificate_manager_certificate.this.id]
  labels       = local.labels
}

# The only way in to the API's port from Google's front ends. It applies to machines that run as
# the API's service account, so it reaches nothing else.
resource "google_compute_firewall" "from_front" {
  count = local.live

  name                    = "${var.name}-from-front"
  network                 = var.network_name
  direction               = "INGRESS"
  priority                = 1000
  source_ranges           = local.google_front_ranges
  target_service_accounts = [var.api_service_account_email]
  description             = "Allow the port of the API from Google's load balancers and health checks"

  allow {
    protocol = "tcp"
    ports    = [tostring(var.api_port)]
  }
}

resource "google_compute_instance_group" "api" {
  count = local.live

  name      = var.name
  zone      = var.zone
  instances = [var.instance_self_link]

  named_port {
    name = "https"
    port = var.api_port
  }

  lifecycle {
    create_before_destroy = true
  }
}

# The service answers /healthz only when the cell is ready, so a cell that is draining or not
# ready takes no traffic.
resource "google_compute_health_check" "api" {
  count = local.live

  name                = var.name
  check_interval_sec  = 15
  timeout_sec         = 5
  healthy_threshold   = 2
  unhealthy_threshold = 2

  https_health_check {
    port         = var.api_port
    request_path = "/healthz"
  }
}

# Cloud Armor. Everything is refused unless a rule below allows it. An address that is allowed is
# still limited to rate_limit requests in the window.
resource "google_compute_security_policy" "this" {
  count = local.live

  name = var.name

  rule {
    action      = "deny(403)"
    priority    = 2147483647
    description = "Refuse every address that is not allowed"

    match {
      versioned_expr = "SRC_IPS_V1"

      config {
        src_ip_ranges = ["*"]
      }
    }
  }

  dynamic "rule" {
    for_each = var.open_to_internet ? [] : { for i, ranges in local.allowed : tostring(1000 + i) => ranges }

    content {
      action      = "throttle"
      priority    = tonumber(rule.key)
      description = "Allow named ranges, with a rate limit for each address"

      match {
        versioned_expr = "SRC_IPS_V1"

        config {
          src_ip_ranges = rule.value
        }
      }

      rate_limit_options {
        conform_action = "allow"
        exceed_action  = "deny(429)"
        enforce_on_key = "IP"

        rate_limit_threshold {
          count        = var.rate_limit
          interval_sec = var.rate_window_seconds
        }
      }
    }
  }

  dynamic "rule" {
    for_each = var.open_to_internet ? [1] : []

    content {
      action      = "throttle"
      priority    = 2000
      description = "Allow any address, with a rate limit for each"

      match {
        versioned_expr = "SRC_IPS_V1"

        config {
          src_ip_ranges = ["*"]
        }
      }

      rate_limit_options {
        conform_action = "allow"
        exceed_action  = "deny(429)"
        enforce_on_key = "IP"

        rate_limit_threshold {
          count        = var.rate_limit
          interval_sec = var.rate_window_seconds
        }
      }
    }
  }
}

resource "google_compute_backend_service" "api" {
  count = local.live

  name                  = var.name
  load_balancing_scheme = "EXTERNAL_MANAGED"
  protocol              = "HTTPS"
  port_name             = "https"
  timeout_sec           = 30
  health_checks         = [google_compute_health_check.api[0].id]
  security_policy       = google_compute_security_policy.this[0].id

  backend {
    group           = google_compute_instance_group.api[0].id
    balancing_mode  = "UTILIZATION"
    max_utilization = 0.8
  }

  log_config {
    enable      = true
    sample_rate = 1.0
  }
}

resource "google_compute_url_map" "api" {
  count = local.live

  name            = var.name
  default_service = google_compute_backend_service.api[0].id
}

# TLS 1.2 is the floor.
#
# Post-quantum key exchange (X25519MLKEM768) is on by default for this front: Google has enabled it since
# October 2026 for any policy that does not set post_quantum_key_exchange, and this one does not.
# Checked 2026-12-09. The argument itself needs google provider 7.34 or later and this module pins ~> 6.0,
# so it is not set here. Task S-15 moves the provider and sets it to ENABLED, so the code states it.
resource "google_compute_ssl_policy" "this" {
  count = local.live

  name            = var.name
  profile         = "MODERN"
  min_tls_version = "TLS_1_2"
}

resource "google_compute_target_https_proxy" "api" {
  count = local.live

  name            = var.name
  url_map         = google_compute_url_map.api[0].id
  certificate_map = "//certificatemanager.googleapis.com/${google_certificate_manager_certificate_map.this[0].id}"
  ssl_policy      = google_compute_ssl_policy.this[0].id

  depends_on = [google_certificate_manager_certificate_map_entry.this]
}

# 443 only. There is no rule for port 80, so nothing is served, or redirected, in the clear.
resource "google_compute_global_forwarding_rule" "https" {
  count = local.live

  name                  = "${var.name}-https"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_protocol           = "TCP"
  port_range            = "443"
  ip_address            = var.address
  target                = google_compute_target_https_proxy.api[0].id
  labels                = local.labels
}
