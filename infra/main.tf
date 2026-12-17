terraform {
  required_version = ">= 1.6.0, < 2.0.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 8.0"
    }
  }
}
variable "region" { type = string }
variable "profile" { type = string }
variable "compartment_id" { type = string }
variable "namespace" { type = string }
variable "demo_id" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{3,11}$", var.demo_id))
    error_message = "demo_id must contain 4-12 lowercase letters and digits, starting with a letter."
  }
}
variable "admin_secret_id" { type = string }
variable "allowed_clients" {
  type = list(string)
  validation {
    condition     = length(var.allowed_clients) > 0 && alltrue([for cidr in var.allowed_clients : can(cidrhost(cidr, 0)) && !endswith(cidr, "/0")])
    error_message = "Provide restricted client and compute egress CIDRs."
  }
}
provider "oci" {
  region              = var.region
  config_file_profile = var.profile
}
locals {
  tags = { DemoOwner = var.demo_id }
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
  db_workload                         = "OLTP"
  compute_model                       = "ECPU"
  compute_count                       = 2
  data_storage_size_in_gb             = 20
  is_auto_scaling_enabled             = false
  is_auto_scaling_for_storage_enabled = false
  license_model                       = "LICENSE_INCLUDED"
  secret_id                           = var.admin_secret_id
  whitelisted_ips                     = var.allowed_clients
  is_mtls_connection_required         = false
  freeform_tags                       = local.tags
}
resource "oci_ai_data_platform_ai_data_platform" "demo" {
  compartment_id         = var.compartment_id
  display_name           = var.demo_id
  default_workspace_name = var.demo_id
  is_enable_ai_feature   = false
  freeform_tags          = local.tags
}
output "aidp" { value = oci_ai_data_platform_ai_data_platform.demo.id }
output "adb" { value = oci_database_autonomous_database.demo.id }
output "bucket" { value = oci_objectstorage_bucket.demo.name }
output "apex_url" { value = oci_database_autonomous_database.demo.connection_urls[0].apex_url }
