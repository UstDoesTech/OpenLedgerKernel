output "tenant" {
  description = "The tenant these machines belong to."
  value       = local.tenant
}

output "apis" {
  description = "Each API machine: the cell it runs next to, its private address and port, and where its secret is. Never a secret's contents. Whoever fills the secrets needs secret_ref and secret_files. The Google Cloud entry also gives database_user, the IAM database user the service signs in as on a managed cell (null otherwise), which the rotation manifest carries (K-24ce). A name, never a credential."
  value = {
    "aws" = {
      cell           = local.names.aws
      address        = module.api_aws.address
      port           = local.client_port
      internal_port  = local.internal_port
      secret_ref     = module.api_aws.secret_ref
      secret_files   = module.api_aws.secret_files
      tls_terminates = module.api_aws.tls_terminates
    }
    "azure" = {
      cell           = local.names.azure
      address        = module.api_azure.address
      port           = local.client_port
      internal_port  = local.internal_port
      secret_ref     = module.api_azure.secret_ref
      secret_files   = module.api_azure.secret_files
      tls_terminates = module.api_azure.tls_terminates
    }
    "gcp" = {
      cell           = local.names.gcp
      address        = module.api_gcp.address
      port           = local.client_port
      internal_port  = local.internal_port
      secret_ref     = module.api_gcp.secret_ref
      secret_files   = module.api_gcp.secret_files
      tls_terminates = module.api_gcp.tls_terminates
      database_user  = module.api_gcp.database_user
    }
  }
}

output "front" {
  description = "The load balancer's DNS records for the owner to make, and nothing else. Empty with no name. No account identifier is in it."
  value = length(module.front_aws) == 0 ? null : {
    certificate_validation_records = module.front_aws[0].certificate_validation_records
    load_balancer_dns_name         = module.front_aws[0].load_balancer_dns_name
    web_acl_attached               = module.front_aws[0].web_acl_attached
  }
}

output "machines" {
  description = "The identity of each API machine, which the lakebase-access layers give a Databricks federation policy to trust and a Lakebase project permission to (I-01wfd). Names of identities and roles, never a credential. Google Cloud has none: it runs no Lakebase cell."
  value = {
    "aws" = {
      role_arn  = module.api_aws.machine_role_arn
      role_name = module.api_aws.machine_role_name

      databricks_secret_name = module.api_aws.databricks_secret_name
    }
    "azure" = {
      principal_id              = module.api_azure.machine_principal_id
      tenant_id                 = module.api_azure.machine_tenant_id
      secret_role_definition_id = module.api_azure.secret_role_definition_id
      databricks_secret_name    = module.api_azure.databricks_secret_name
    }
  }
}

output "front_gcp" {
  description = "The Google Cloud load balancer's DNS record for the owner to make, its public address once it exists, and nothing else. Null with no front. No account identifier is in it."
  value = length(module.front_gcp) == 0 ? null : {
    certificate_validation_record = module.front_gcp[0].certificate_validation_record
    address                       = module.front_gcp[0].address
    security_policy_attached      = module.front_gcp[0].security_policy_attached
  }
}

output "front_azure_door" {
  description = "Azure Front Door's endpoint name (the public name points at it), the value of the DNS record that proves the name to Front Door, the profile id the API checks, and the key exchange groups offered. Null with no Front Door. Identifiers only: no credential and no account identifier."
  value = length(module.front_azure_door) == 0 ? null : {
    address                  = module.front_azure_door[0].endpoint_host_name
    domain_validation_token  = module.front_azure_door[0].domain_validation_token
    front_door_id            = module.front_azure_door[0].front_door_id
    key_exchange_groups      = module.front_azure_door[0].key_exchange_groups
    firewall_policy_attached = module.front_azure_door[0].firewall_policy_attached
  }
}

output "front_azure" {
  description = "The old Azure Application Gateway: the name of the secret its certificate goes in and its public address once it exists. Null when it is not kept (front_azure_gateway_enabled). No account identifier is in it."
  value = length(module.front_azure) == 0 ? null : {
    certificate_secret_name  = module.front_azure[0].certificate_secret_name
    address                  = module.front_azure[0].address
    firewall_policy_attached = module.front_azure[0].firewall_policy_attached
  }
}
