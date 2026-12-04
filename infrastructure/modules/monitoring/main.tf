variable "name" { type = string }
variable "folder_id" { type = string }

resource "yandex_logging_group" "control_plane" {
  name             = "${var.name}-control-plane"
  folder_id        = var.folder_id
  retention_period = "336h"
}

output "log_group_id" { value = yandex_logging_group.control_plane.id }
