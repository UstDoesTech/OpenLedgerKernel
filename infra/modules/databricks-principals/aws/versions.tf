terraform {
  required_version = ">= 1.9.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    databricks = {
      source                = "databricks/databricks"
      version               = "~> 1.90"
      configuration_aliases = [databricks.account, databricks.workspace]
    }
  }
}
