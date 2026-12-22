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
output "bucket" { value = oci_objectstorage_bucket.demo.name }
