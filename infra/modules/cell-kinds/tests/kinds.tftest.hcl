# I-01wfa: every mixture of the three kinds across aws, azure and gcp, in the UK geography (AWS London,
# Azure UK South, Google London), and the refusals. Lakebase is offered in the first two and not the third.

run "uk_self_hosted_self_hosted_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "self_hosted", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "self_hosted", azure = "self_hosted", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_self_hosted_self_hosted_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "self_hosted", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "self_hosted", azure = "self_hosted", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_self_hosted_self_hosted_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "self_hosted", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_self_hosted_managed_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "managed", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "self_hosted", azure = "managed", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_self_hosted_managed_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "managed", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "self_hosted", azure = "managed", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_self_hosted_managed_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "managed", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_self_hosted_lakebase_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "lakebase", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "self_hosted", azure = "lakebase", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = true, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_self_hosted_lakebase_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "lakebase", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "self_hosted", azure = "lakebase", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = true, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_self_hosted_lakebase_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "self_hosted", azure = "lakebase", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_managed_self_hosted_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "self_hosted", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "self_hosted", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_managed_self_hosted_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "self_hosted", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "self_hosted", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_managed_self_hosted_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "self_hosted", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_managed_managed_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "managed", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "managed", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_managed_managed_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "managed", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "managed", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_managed_managed_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "managed", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_managed_lakebase_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "lakebase", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "lakebase", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = true, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_managed_lakebase_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "lakebase", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "lakebase", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = false, azure = true, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_managed_lakebase_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "managed", azure = "lakebase", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_lakebase_self_hosted_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "self_hosted", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "self_hosted", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = true, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_lakebase_self_hosted_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "self_hosted", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "self_hosted", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = true, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_lakebase_self_hosted_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "self_hosted", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_lakebase_managed_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "managed", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "managed", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = true, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_lakebase_managed_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "managed", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "managed", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = true, azure = false, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_lakebase_managed_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "managed", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "uk_lakebase_lakebase_self_hosted" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "lakebase", gcp = "self_hosted" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "lakebase", gcp = "self_hosted" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = true, azure = true, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_lakebase_lakebase_managed" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "lakebase", gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "lakebase", gcp = "managed" }
    error_message = "Each cloud must take its own kind."
  }

  assert {
    condition     = output.lakebase == { aws = true, azure = true, gcp = false }
    error_message = "Only a Lakebase cloud may be marked."
  }
}


run "uk_lakebase_lakebase_lakebase" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "lakebase", azure = "lakebase", gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}


run "default_kind_applies_to_a_cloud_cell_kinds_does_not_name" {
  command = plan

  variables {
    geo        = "uk"
    cell_kind  = "managed"
    cell_kinds = { aws = "lakebase" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "managed", gcp = "managed" }
    error_message = "A cloud that cell_kinds does not name takes cell_kind."
  }
}

run "an_empty_map_changes_nothing" {
  command = plan

  variables {
    geo       = "uk"
    cell_kind = "managed"
  }

  assert {
    condition     = output.kinds == { aws = "managed", azure = "managed", gcp = "managed" }
    error_message = "With no entries every cloud takes cell_kind."
  }
}

run "lakebase_as_the_default_is_refused_because_google_london_has_none" {
  command = plan

  variables {
    geo       = "uk"
    cell_kind = "lakebase"
  }

  expect_failures = [output.kinds]
}

run "lakebase_as_the_default_is_fine_when_google_is_given_its_own_kind" {
  command = plan

  variables {
    geo        = "uk"
    cell_kind  = "lakebase"
    cell_kinds = { gcp = "managed" }
  }

  assert {
    condition     = output.kinds == { aws = "lakebase", azure = "lakebase", gcp = "managed" }
    error_message = "Google Cloud's own entry must win over the default."
  }
}

run "europe_refuses_lakebase_in_aws_stockholm" {
  command = plan

  variables {
    geo        = "europe"
    cell_kinds = { aws = "lakebase" }
  }

  expect_failures = [output.kinds]
}

run "europe_accepts_lakebase_in_azure_north_europe" {
  command = plan

  variables {
    geo        = "europe"
    cell_kinds = { azure = "lakebase" }
  }

  assert {
    condition     = output.kinds.azure == "lakebase"
    error_message = "Lakebase is offered in Azure North Europe."
  }
}

run "europe_refuses_lakebase_in_google_finland" {
  command = plan

  variables {
    geo        = "europe"
    cell_kinds = { gcp = "lakebase" }
  }

  expect_failures = [output.kinds]
}

run "an_unknown_kind_is_refused" {
  command = plan

  variables {
    geo       = "uk"
    cell_kind = "postgres"
  }

  expect_failures = [var.cell_kind]
}

run "an_unknown_cloud_is_refused" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { oracle = "managed" }
  }

  expect_failures = [var.cell_kinds]
}

run "an_unknown_kind_for_a_cloud_is_refused" {
  command = plan

  variables {
    geo        = "uk"
    cell_kinds = { aws = "serverless" }
  }

  expect_failures = [var.cell_kinds]
}
