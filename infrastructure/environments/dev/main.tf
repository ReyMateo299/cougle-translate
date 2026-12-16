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

# Translation memory: reviewer-verified translations, exact matches reused (api/memory.py).
module "vector_store" {
  source      = "../../modules/vector_store"
  project     = var.project
  environment = var.environment
}

module "live_api" {
  source           = "../../modules/live_api"
  project          = var.project
  environment      = var.environment
  source_root      = abspath("${path.root}/../../..")
  data_bucket_name = module.storage.bucket_name
  data_bucket_arn  = module.storage.bucket_arn
  judge_api_url    = var.judge_api_url

  memory_enabled       = true
  memory_vector_bucket = module.vector_store.vector_bucket_name
  memory_index_name    = module.vector_store.index_name
  memory_index_arn     = module.vector_store.index_arn
  embed_dimensions     = module.vector_store.dimension

  ner_enabled = var.ner_enabled
}

module "monitoring" {
  source                  = "../../modules/monitoring"
  project                 = var.project
  environment             = var.environment
  api_id                  = module.live_api.api_id
  translate_function_name = module.live_api.translate_function_name
  reviews_function_name   = module.live_api.reviews_function_name
  glue_job_names          = [module.glue.ingest_job_name, module.glue.clean_job_name]
  alert_email             = var.alert_email
  decision_model_expected = var.decision_model_expected

  # By-prompt-version alarms (modules/monitoring/by_version.tf).
  prompt_versions             = var.prompt_versions
  alarm_period_seconds        = var.monitoring_alarm_period_seconds
  min_sentences_for_flag_rate = var.monitoring_min_sentences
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
