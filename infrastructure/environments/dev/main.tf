# ── environments/dev ─────────────────────────────────────────────────────────
# Wire the four modules together here. Each module call passes var.project and
# var.environment down; nothing in modules/ hardcodes a name.
#
# Uncomment each block as you implement the module it calls.

# module "vpc" {
#   source             = "../../modules/vpc"
#   project            = var.project
#   environment        = var.environment
#   vpc_cidr           = var.vpc_cidr
#   public_subnet_cidr = var.public_subnet_cidr
#   availability_zone  = var.availability_zone
# }

module "storage" {
  source      = "../../modules/storage"
  project     = var.project
  environment = var.environment
}

module "glue" {
  source           = "../../modules/glue"
  project          = var.project
  environment      = var.environment
  scripts_dir      = abspath("${path.root}/../../../data")
  data_bucket_name = module.storage.bucket_name
  data_bucket_arn  = module.storage.bucket_arn
}

module "live_api" {
  source                = "../../modules/live_api"
  project               = var.project
  environment           = var.environment
  source_root           = abspath("${path.root}/../../..")
  data_bucket_name      = module.storage.bucket_name
  data_bucket_arn       = module.storage.bucket_arn
  decider_endpoint_name = var.decider_endpoint_name
}

# module "iam" {
#   source      = "../../modules/iam"
#   project     = var.project
#   environment = var.environment
# }

# module "sagemaker" {
#   source             = "../../modules/sagemaker"
#   project            = var.project
#   environment        = var.environment
#   vpc_id             = module.vpc.vpc_id
#   subnet_ids         = [module.vpc.public_subnet_id]
#   security_group_ids = [module.vpc.security_group_id]
#   execution_role_arn = module.iam.ml_engineer_role_arn
#   instance_type      = var.sagemaker_instance_type
# }
