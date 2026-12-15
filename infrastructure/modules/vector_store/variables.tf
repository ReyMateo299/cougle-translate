# Every variable needs a description.

variable "project" {
  description = "Project name, used as the first element of every resource name"
  type        = string
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
}

variable "index_name" {
  description = "Name of the vector index (3-63 characters: lowercase letters, numbers, hyphens, dots)"
  type        = string
  default     = "translation-memory"
}

variable "dimension" {
  description = "Embedding size; must match EMBED_DIMENSIONS in the Lambdas (Titan Text Embeddings V2: 256, 512 or 1024)"
  type        = number
  default     = 512
}

variable "non_filterable_metadata_keys" {
  description = "Metadata stored with each vector but not usable in query filters (everything except target_lang)"
  type        = list(string)
  default     = ["source", "translation", "review_id", "reviewer", "decided_at", "status"]
}
