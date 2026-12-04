# The one rule for which kind each cloud's cell is, so that the cells layer, the workspace layers and
# the Lakebase layers cannot disagree (I-01wfa, decision D-25). A cloud's own entry in cell_kinds wins,
# and cell_kind is the default for the rest. Lakebase is refused for a cloud whose region in the geo is
# not in infra/lakebase_regions.json. That file is the one the region guard reads too; the guard cannot
# see a kind that arrives as a TF_VAR secret, so the layers check it here, at plan time.
module "regions" {
  source = "../regions"
  geo    = var.geo
}

locals {
  clouds = ["aws", "azure", "gcp"]
  kinds  = { for cloud in local.clouds : cloud => lookup(var.cell_kinds, cloud, var.cell_kind) }

  region = {
    aws   = module.regions.aws[0]
    azure = module.regions.azure[0]
    gcp   = module.regions.gcp[0]
  }

  # Region names are compared with the hyphens taken out and in lower case, as the region guard does.
  offered = {
    for cloud, names in jsondecode(file("${path.module}/../../lakebase_regions.json")).regions :
    cloud => [for name in names : lower(replace(name, "-", ""))]
  }

  refused = [
    for cloud in local.clouds : "${cloud} ${local.region[cloud]}"
    if local.kinds[cloud] == "lakebase" && !contains(local.offered[cloud], lower(replace(local.region[cloud], "-", "")))
  ]
}
