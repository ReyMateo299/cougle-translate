# Every variable needs a description.

variable "project" {
  description = "Project name, used as the first element of every resource name"
  type        = string
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
}

variable "scripts_dir" {
  description = "Folder holding ingest_emea.py and cleaner.py (the repo's data/ folder)"
  type        = string
}

variable "data_bucket_name" {
  description = "Data bucket: scripts go under artifacts/glue/, raw data under raw/emea/, output under processed/emea/"
  type        = string
}

variable "data_bucket_arn" {
  description = "ARN of the data bucket"
  type        = string
}

variable "ingest_capacity" {
  description = "DPUs for the ingest job: 0.0625 (1 GB memory) or 1 (16 GB). It only downloads and uploads one file."
  type        = number
  default     = 0.0625
}

variable "clean_capacity" {
  description = "DPUs for the clean job: 0.0625 or 1. It peaks at about 460 MB, so 1 DPU leaves headroom."
  type        = number
  default     = 1
}
