terraform {
  required_version = ">= 1.5.0, < 2.0.0"
  required_providers {
    random = {
      source  = "hashicorp/random"
      version = "= 3.7.2"
    }
    oci = {
      source  = "oracle/oci"
      version = "~> 8.0"
    }
  }
}
variable "enable_agent" {
  type    = bool
  default = false
}
variable "region" { type = string }
variable "demo_instance" { type = string }
variable "compartment_id" { type = string }
variable "namespace" { type = string }
variable "demo_id" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{3,11}$", var.demo_id))
    error_message = "demo_id must contain 4-12 lowercase letters and digits, starting with a letter."
  }
}
# ADMIN の値は State に残る。output やスタック変数に含めない。
resource "random_password" "admin" {
  length           = 28
  min_upper        = 2
  min_lower        = 2
  min_numeric      = 2
  min_special      = 2
  override_special = "_#!"
  keepers          = { instance = var.demo_instance }
}
variable "allowed_clients" {
  type = list(string)
  validation {
    condition     = length(var.allowed_clients) > 0 && alltrue([for cidr in var.allowed_clients : can(cidrhost(cidr, 0)) && !endswith(cidr, "/0")])
    error_message = "Provide restricted client and compute egress CIDRs."
  }
}
provider "oci" {
  region = var.region
}
locals {
  tags = { DemoOwner = var.demo_id, DemoInstance = var.demo_instance }
}
resource "oci_objectstorage_bucket" "demo" {
  compartment_id = var.compartment_id
  namespace      = var.namespace
  name           = "${var.demo_id}-demo"
  access_type    = "NoPublicAccess"
  freeform_tags  = local.tags
}
resource "oci_database_autonomous_database" "demo" {
  compartment_id                      = var.compartment_id
  db_name                             = upper(var.demo_id)
  display_name                        = var.demo_id
  db_workload                         = var.enable_agent ? "DW" : "OLTP"
  db_version                          = var.enable_agent ? "23ai" : null
  compute_model                       = "ECPU"
  compute_count                       = 2
  data_storage_size_in_gb             = var.enable_agent ? null : 20
  data_storage_size_in_tbs            = var.enable_agent ? 1 : null
  is_auto_scaling_enabled             = false
  is_auto_scaling_for_storage_enabled = false
  license_model                       = "LICENSE_INCLUDED"
  admin_password                      = random_password.admin.result
  whitelisted_ips                     = var.allowed_clients
  is_mtls_connection_required         = false
  freeform_tags                       = local.tags
}
resource "oci_ai_data_platform_ai_data_platform" "demo" {
  compartment_id         = var.compartment_id
  display_name           = var.demo_id
  default_workspace_name = var.demo_id
  is_enable_ai_feature   = var.enable_agent
  vector_db_id           = var.enable_agent ? oci_database_autonomous_database.demo.id : null
  vector_db_admin_cred   = var.enable_agent ? random_password.admin.result : null
  freeform_tags          = local.tags
}
output "aidp" { value = oci_ai_data_platform_ai_data_platform.demo.id }
output "adb" { value = oci_database_autonomous_database.demo.id }
output "bucket" { value = oci_objectstorage_bucket.demo.name }
output "apex_url" { value = oci_database_autonomous_database.demo.connection_urls[0].apex_url }
