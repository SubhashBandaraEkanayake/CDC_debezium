terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 3.95"
    }
  }

  # ─────────────────────────────────────────────────────────────────────
  # CRITICAL: where Terraform state lives matters more than where the
  # infrastructure lives. If state is stored inside a subscription that
  # later closes (trial/sponsorship subscriptions do this), you lose the
  # ability to manage or cleanly destroy resources on the next migration.
  #
  # Recommended: a storage account in a subscription that will NOT expire,
  # or HCP Terraform (Terraform Cloud) free tier — entirely outside Azure
  # and immune to any subscription closure.
  # ─────────────────────────────────────────────────────────────────────
  backend "azurerm" {
    # Leave this block's contents commented out until you have a stable
    # place to store state. An UNCOMMENTED "backend" block with no
    # config will make Terraform prompt you interactively for these
    # values on every `terraform init` — see
    # docs/12-troubleshooting-journal.md for what that looks like.
    #
    # resource_group_name  = "tfstate-rg-stable"
    # storage_account_name = "tfstatestableacct"
    # container_name        = "tfstate"
    # key                    = "cdc-pipeline.tfstate"
  }
}

provider "azurerm" {
  features {}
  subscription_id = var.subscription_id
  tenant_id       = var.tenant_id
}
