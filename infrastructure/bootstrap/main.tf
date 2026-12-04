terraform {
  required_version = ">= 1.6.3, < 2.0"
  required_providers {
    yandex = {
      source  = "yandex-cloud/yandex"
      version = ">= 0.140, < 2.0"
    }
  }
}
variable "cloud_id" { type = string }
variable "folder_id" { type = string }
variable "state_bucket" { type = string }
provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = "ru-central1-a"
}
resource "yandex_storage_bucket" "state" {
  bucket        = var.state_bucket
  folder_id     = var.folder_id
  force_destroy = false
  versioning { enabled = true }
  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }
  lifecycle { prevent_destroy = true }
}
output "state_bucket" { value = yandex_storage_bucket.state.bucket }
