terraform {
  required_version = ">= 1.6.3, < 2.0"
  required_providers {
    yandex = {
      source  = "yandex-cloud/yandex"
      version = ">= 0.140, < 2.0"
    }
  }
  backend "s3" {}
}
provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = "ru-central1-a"
}
variable "cloud_id" { type = string }
variable "folder_id" { type = string }
variable "bucket_name" { type = string }
variable "admin_cidrs" { type = list(string) }
variable "client_cidrs" { type = list(string) }
variable "kubernetes_version" {
  type = string
}
variable "gpu_enabled" {
  type    = bool
  default = false
}
variable "gpu_platform" {
  type    = string
  default = "gpu-standard-v2"
}
variable "gpu_zone" {
  type    = string
  default = "ru-central1-a"
}
locals {
  name = "credit-production"
  subnets = {
    "ru-central1-a" = "10.20.1.0/24"
    "ru-central1-b" = "10.20.2.0/24"
    "ru-central1-d" = "10.20.3.0/24"
  }
}
module "network" {
  source       = "../../modules/network"
  name         = local.name
  subnets      = local.subnets
  admin_cidrs  = var.admin_cidrs
  client_cidrs = var.client_cidrs
}
module "monitoring" {
  source    = "../../modules/monitoring"
  name      = local.name
  folder_id = var.folder_id
}
module "storage" {
  source      = "../../modules/storage"
  bucket_name = var.bucket_name
  folder_id   = var.folder_id
}
module "kubernetes" {
  source             = "../../modules/kubernetes"
  name               = local.name
  folder_id          = var.folder_id
  network_id         = module.network.network_id
  subnet_ids         = module.network.subnet_ids
  master_groups      = module.network.master_groups
  node_groups        = module.network.node_groups
  log_group_id       = module.monitoring.log_group_id
  kubernetes_version = var.kubernetes_version
  gpu_enabled        = var.gpu_enabled
  gpu_platform       = var.gpu_platform
  gpu_zone           = var.gpu_zone
  cpu_min_per_zone   = 1
  cpu_max_per_zone   = 4
}
output "cluster_id" { value = module.kubernetes.cluster_id }
output "cluster_endpoint" { value = module.kubernetes.endpoint }
output "storage_uri" { value = module.storage.storage_uri }
output "control_plane_log_group" { value = module.monitoring.log_group_id }
