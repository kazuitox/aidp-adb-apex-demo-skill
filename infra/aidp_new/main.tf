terraform {
  required_version = ">= 1.5.0, < 2.0.0"
  required_providers {
    random = {
      source  = "hashicorp/random"
      version = "= 3.7.2"
    }
    oci = {
      source  = "oracle/oci"
      version = "= 8.29.0"
    }
  }
}
variable "enable_agent" {
  type    = bool
  default = true
  validation {
    condition     = var.enable_agent
    error_message = "AI must be enabled."
  }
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
resource "oci_ai_data_platform_ai_data_platform" "demo" {
  compartment_id         = var.compartment_id
  display_name           = var.demo_id
  default_workspace_name = var.demo_id
  # Agent 以外の RAG 等も同じ ALH を共用する。既存の入力名は維持する。
  is_enable_ai_feature = var.enable_agent
  lifecycle {
    postcondition {
      condition     = self.is_enable_ai_feature == true
      error_message = "The shared Lakehouse requires AI features."
    }
  }
  vector_db_admin_cred = random_password.admin.result
  freeform_tags        = local.tags
}
output "aidp" { value = oci_ai_data_platform_ai_data_platform.demo.id }
output "bucket" { value = oci_objectstorage_bucket.demo.name }
