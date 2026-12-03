# The name of this environment, which is the directory above the layer. Every resource carries it as
# the tag (or label) ledger_environment, so that what is left after a teardown can be counted (I-04e).
locals {
  env_name = basename(dirname(abspath(path.module)))
}
