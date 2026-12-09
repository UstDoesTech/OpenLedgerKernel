# Whether this environment is thrown away and made again (infra/envs/<env>/lifecycle.json, I-04a).
# A disposable environment keeps no name for later when it is destroyed, so that it can be made
# again at once: no recovery window on secrets, the shortest wait on keys, repositories that empty
# themselves, and no protection against deletion. Anything else keeps every protection.
locals {
  disposable = jsondecode(file("${path.module}/../lifecycle.json")).disposable
}

# Cloud SQL holds an instance's name back for days after it is deleted. A disposable environment
# gets a new suffix each time it is made, kept for as long as its state lives.
resource "terraform_data" "generation" {
  count = local.disposable ? 1 : 0

  input = formatdate("YYMMDDhhmm", timestamp())

  lifecycle {
    ignore_changes = [input]
  }
}

locals {
  generation = local.disposable ? "-${terraform_data.generation[0].output}" : ""
}
