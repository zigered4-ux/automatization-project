variable "bucket_name" { type = string }
variable "folder_id" { type = string }

resource "yandex_storage_bucket" "artifacts" {
  bucket        = var.bucket_name
  folder_id     = var.folder_id
  force_destroy = false
  versioning {
    enabled = true
  }
  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }
}

output "bucket_name" { value = yandex_storage_bucket.artifacts.bucket }
output "storage_uri" { value = "s3://${yandex_storage_bucket.artifacts.bucket}/credit" }
