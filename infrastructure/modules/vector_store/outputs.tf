output "vector_bucket_name" {
  description = "S3 vector bucket of the translation memory"
  value       = aws_s3vectors_vector_bucket.memory.vector_bucket_name
}

output "index_name" {
  description = "Vector index of the translation memory"
  value       = aws_s3vectors_index.memory.index_name
}

output "index_arn" {
  description = "ARN of the vector index (IAM resource for GetVectors, QueryVectors, PutVectors)"
  value       = aws_s3vectors_index.memory.index_arn
}

output "dimension" {
  description = "Embedding size the index expects"
  value       = aws_s3vectors_index.memory.dimension
}
