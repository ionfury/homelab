terraform {
  required_version = ">= 1.8.8"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
    talos = {
      source  = "siderolabs/talos"
      version = "0.10.1"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "3.3.0"
    }
    local = {
      source  = "hashicorp/local"
      version = "2.9.1"
    }
    time = {
      source  = "hashicorp/time"
      version = "0.14.2"
    }
    null = {
      source  = "hashicorp/null"
      version = "3.3.2"
    }
  }
}
