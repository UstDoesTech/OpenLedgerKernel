# The two private endpoints that let the API machine reach a Lakebase cell's Databricks workspace
# (decision D-26, docs/lakebase-fit.md): the workspace endpoint, for the REST API that mints the
# machine's database token, and the endpoint for performance-intensive services, for the Postgres
# connection itself. Nothing here is made unless var.databricks is set, which only a deployment with a
# Lakebase cell in AWS does.
#
# The endpoints sit in the API tier's private subnets, which have no route to the internet. Each has
# a security group of its own with one ingress rule, from the API tier's group on one port, and no
# egress rule at all. The API tier's group gets the matching egress rule. The ports and the flows
# are in ../../flows.json, and the service names for each region are in ../../databricks_privatelink.json.
locals {
  endpoint_file = jsondecode(file("${path.module}/../../databricks_privatelink.json"))
  flow_file     = jsondecode(file("${path.module}/../../flows.json"))
  all_ports     = merge(local.flow_file.ports, local.flow_file.endpoint_ports)

  region_services = try(local.endpoint_file.aws[var.region], null)

  # One entry per endpoint: its service name and the one flow that may reach it.
  databricks_endpoints = var.databricks == null || local.region_services == null ? {} : {
    for flow in local.flow_file.endpoint_flows : flow.destination => {
      flow_name = flow.name
      source    = flow.source
      port      = local.all_ports[flow.port]
      service   = flow.destination == "databricks_workspace_endpoint" ? local.region_services.workspace : local.region_services.performance_intensive
    }
  }
}

resource "terraform_data" "databricks_region_check" {
  count = var.databricks == null ? 0 : 1

  lifecycle {
    precondition {
      condition     = local.region_services != null
      error_message = "infra/databricks_privatelink.json has no Databricks endpoint service names for this region, so Lakebase private endpoints are refused here."
    }
  }
}

resource "aws_security_group" "databricks" {
  for_each = local.databricks_endpoints

  name        = "${var.name}-${replace(each.key, "_", "-")}"
  description = "Private endpoint to the Databricks workspace, reachable from the API tier on one port"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_ingress_rule" "databricks" {
  for_each = local.databricks_endpoints

  security_group_id            = aws_security_group.databricks[each.key].id
  description                  = each.value.flow_name
  referenced_security_group_id = var.databricks.client_security_group_id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "to_databricks" {
  for_each = local.databricks_endpoints

  security_group_id            = var.databricks.client_security_group_id
  description                  = each.value.flow_name
  referenced_security_group_id = aws_security_group.databricks[each.key].id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
}

resource "aws_vpc_endpoint" "databricks" {
  for_each = local.databricks_endpoints

  vpc_id              = var.vpc_id
  service_name        = each.value.service
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.databricks.subnet_ids
  security_group_ids  = [aws_security_group.databricks[each.key].id]
  private_dns_enabled = var.databricks.private_dns
  tags                = merge(var.tags, { Name = "${var.name}-${replace(each.key, "_", "-")}" })

  depends_on = [terraform_data.databricks_region_check]
}
