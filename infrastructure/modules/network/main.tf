variable "name" { type = string }
variable "subnets" { type = map(string) }
variable "admin_cidrs" { type = list(string) }
variable "client_cidrs" { type = list(string) }

resource "yandex_vpc_network" "main" {
  name = var.name
}

resource "yandex_vpc_gateway" "nat" {
  name = "${var.name}-nat"
  shared_egress_gateway {}
}

resource "yandex_vpc_route_table" "private" {
  name       = "${var.name}-private"
  network_id = yandex_vpc_network.main.id
  static_route {
    destination_prefix = "0.0.0.0/0"
    gateway_id         = yandex_vpc_gateway.nat.id
  }
}

resource "yandex_vpc_subnet" "nodes" {
  for_each       = var.subnets
  name           = "${var.name}-${each.key}"
  zone           = each.key
  network_id     = yandex_vpc_network.main.id
  v4_cidr_blocks = [each.value]
  route_table_id = yandex_vpc_route_table.private.id
}

resource "yandex_vpc_security_group" "common" {
  name       = "${var.name}-common"
  network_id = yandex_vpc_network.main.id
  ingress {
    protocol          = "ANY"
    from_port         = 0
    to_port           = 65535
    predefined_target = "self_security_group"
  }
  ingress {
    protocol          = "TCP"
    from_port         = 0
    to_port           = 65535
    predefined_target = "loadbalancer_healthchecks"
  }
  ingress {
    protocol       = "ICMP"
    v4_cidr_blocks = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
  }
  ingress {
    protocol       = "ANY"
    from_port      = 0
    to_port        = 65535
    v4_cidr_blocks = ["10.96.0.0/16", "10.112.0.0/16"]
  }
  egress {
    protocol       = "ANY"
    from_port      = 0
    to_port        = 65535
    v4_cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "yandex_vpc_security_group" "master" {
  name       = "${var.name}-master"
  network_id = yandex_vpc_network.main.id
  dynamic "ingress" {
    for_each = toset(["443", "6443"])
    content {
      protocol       = "TCP"
      port           = tonumber(ingress.value)
      v4_cidr_blocks = var.admin_cidrs
    }
  }
}

resource "yandex_vpc_security_group" "services" {
  name       = "${var.name}-services"
  network_id = yandex_vpc_network.main.id
  ingress {
    protocol       = "TCP"
    from_port      = 30000
    to_port        = 32767
    v4_cidr_blocks = var.client_cidrs
  }
}

output "network_id" { value = yandex_vpc_network.main.id }
output "subnet_ids" { value = { for zone, subnet in yandex_vpc_subnet.nodes : zone => subnet.id } }
output "master_groups" { value = [yandex_vpc_security_group.common.id, yandex_vpc_security_group.master.id] }
output "node_groups" { value = [yandex_vpc_security_group.common.id, yandex_vpc_security_group.services.id] }
