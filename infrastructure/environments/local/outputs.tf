output "s3_bucket_name" {
  description = "Name of data bucket"
  value       = module.storage.bucket_name
}
