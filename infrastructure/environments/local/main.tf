# ── environments/local ───────────────────────────────────────────────────────
# Calls the storage module against LocalStack. The other modules are not run
# here: SageMaker, Comprehend Medical, S3 Vectors and API Gateway are either
# not in LocalStack Community or not worth emulating.

module "storage" {
  source      = "../../modules/storage"
  project     = var.project
  environment = var.environment
}
