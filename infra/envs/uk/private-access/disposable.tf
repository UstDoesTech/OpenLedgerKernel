# Whether this environment is thrown away and made again (infra/envs/<env>/lifecycle.json, I-04a).
# A disposable environment keeps no name for later when it is destroyed, so that it can be made
# again at once: no recovery window on secrets, the shortest wait on keys, repositories that empty
# themselves, and no protection against deletion. Anything else keeps every protection.
locals {
  disposable = jsondecode(file("${path.module}/../lifecycle.json")).disposable
}
