include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "../../../.././/modules/aws-billing"
}

locals {
  accounts_vars = read_terragrunt_config(find_in_parent_folders("accounts.hcl"))
}

inputs = {
  clusters    = values.clusters
  alert_email = local.accounts_vars.locals.accounts.cloudflare.email
}
