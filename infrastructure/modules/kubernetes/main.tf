variable "name" { type = string }
variable "folder_id" { type = string }
variable "network_id" { type = string }
variable "subnet_ids" { type = map(string) }
variable "master_groups" { type = list(string) }
variable "node_groups" { type = list(string) }
variable "log_group_id" { type = string }
variable "kubernetes_version" { type = string }
variable "gpu_enabled" { type = bool }
variable "gpu_platform" { type = string }
variable "gpu_zone" { type = string }
variable "cpu_min_per_zone" { type = number }
variable "cpu_max_per_zone" { type = number }

resource "yandex_iam_service_account" "cluster" {
  name      = "${var.name}-cluster"
  folder_id = var.folder_id
}
resource "yandex_iam_service_account" "nodes" {
  name      = "${var.name}-nodes"
  folder_id = var.folder_id
}
resource "yandex_resourcemanager_folder_iam_member" "cluster_roles" {
  for_each  = toset(["k8s.clusters.agent", "vpc.publicAdmin", "logging.writer", "kms.keys.encrypterDecrypter"])
  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.cluster.id}"
}
resource "yandex_resourcemanager_folder_iam_member" "node_roles" {
  for_each  = toset(["container-registry.images.puller"])
  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.nodes.id}"
}
resource "yandex_kms_symmetric_key" "secrets" {
  name              = "${var.name}-secrets"
  folder_id         = var.folder_id
  default_algorithm = "AES_256"
  rotation_period   = "8760h"
}

resource "yandex_kubernetes_cluster" "main" {
  name                    = var.name
  folder_id               = var.folder_id
  network_id              = var.network_id
  cluster_ipv4_ranges     = ["10.96.0.0/16"]
  service_ipv4_range      = "10.112.0.0/16"
  network_policy_provider = "CALICO"
  release_channel         = "STABLE"
  service_account_id      = yandex_iam_service_account.cluster.id
  node_service_account_id = yandex_iam_service_account.nodes.id
  master {
    version            = var.kubernetes_version
    public_ip          = true
    security_group_ids = var.master_groups
    dynamic "master_location" {
      for_each = var.subnet_ids
      content {
        zone      = master_location.key
        subnet_id = master_location.value
      }
    }
    maintenance_policy {
      auto_upgrade = true
    }
    master_logging {
      enabled                    = true
      log_group_id               = var.log_group_id
      kube_apiserver_enabled     = true
      cluster_autoscaler_enabled = true
      events_enabled             = true
      audit_enabled              = true
    }
  }
  kms_provider {
    key_id = yandex_kms_symmetric_key.secrets.id
  }
  depends_on = [yandex_resourcemanager_folder_iam_member.cluster_roles, yandex_resourcemanager_folder_iam_member.node_roles]
}

resource "yandex_kubernetes_node_group" "cpu" {
  for_each    = var.subnet_ids
  cluster_id  = yandex_kubernetes_cluster.main.id
  name        = "${var.name}-cpu-${each.key}"
  version     = var.kubernetes_version
  node_labels = { workload = "cpu" }
  instance_template {
    platform_id = "standard-v3"
    network_interface {
      nat                = false
      subnet_ids         = [each.value]
      security_group_ids = var.node_groups
    }
    resources {
      cores         = 4
      memory        = 16
      core_fraction = 100
    }
    boot_disk {
      type = "network-ssd"
      size = 64
    }
    container_runtime {
      type = "containerd"
    }
  }
  scale_policy {
    auto_scale {
      min     = var.cpu_min_per_zone
      max     = var.cpu_max_per_zone
      initial = var.cpu_min_per_zone
    }
  }
  allocation_policy {
    location {
      zone      = each.key
      subnet_id = each.value
    }
  }
  deploy_policy {
    max_expansion   = 1
    max_unavailable = 0
  }
  maintenance_policy {
    auto_upgrade = true
    auto_repair  = true
  }
}

resource "yandex_kubernetes_node_group" "gpu" {
  count       = var.gpu_enabled ? 1 : 0
  cluster_id  = yandex_kubernetes_cluster.main.id
  name        = "${var.name}-gpu"
  version     = var.kubernetes_version
  node_labels = { workload = "gpu" }
  node_taints = ["nvidia.com/gpu=true:NoSchedule"]
  instance_template {
    platform_id = var.gpu_platform
    network_interface {
      nat                = false
      subnet_ids         = [var.subnet_ids[var.gpu_zone]]
      security_group_ids = var.node_groups
    }
    resources {
      cores  = 8
      memory = 48
      gpus   = 1
    }
    gpu_settings {
      gpu_environment = "runc_drivers_cuda"
    }
    boot_disk {
      type = "network-ssd"
      size = 128
    }
    container_runtime {
      type = "containerd"
    }
  }
  scale_policy {
    fixed_scale {
      size = 1
    }
  }
  allocation_policy {
    location {
      zone      = var.gpu_zone
      subnet_id = var.subnet_ids[var.gpu_zone]
    }
  }
  maintenance_policy {
    auto_upgrade = true
    auto_repair  = true
  }
}

output "cluster_id" { value = yandex_kubernetes_cluster.main.id }
output "endpoint" { value = yandex_kubernetes_cluster.main.master[0].external_v4_endpoint }
