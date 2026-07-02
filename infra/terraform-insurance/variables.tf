# ───────────────────────────────────────────────────────────────────────
# Subscription and identity
# ───────────────────────────────────────────────────────────────────────

variable "subscription_id" {
  description = "Target Azure subscription ID to deploy into"
  type        = string
}

variable "tenant_id" {
  description = "Microsoft Entra ID tenant"
  type        = string
}

variable "sp_client_id" {
  description = "Existing Service Principal App ID — reuse, don't recreate, if staying in the same tenant"
  type        = string
}

variable "sp_client_secret" {
  description = "Fresh SP client secret (az ad app credential reset)"
  type        = string
  sensitive   = true
}

# ───────────────────────────────────────────────────────────────────────
# Naming and location
# ───────────────────────────────────────────────────────────────────────

variable "location" {
  type    = string
  default = "southeastasia"
}

variable "resource_group_name" {
  type    = string
  default = "cdc-rg"
}

variable "acr_name" {
  description = "Must be globally unique"
  type        = string
}

variable "storage_account_name" {
  description = "Must be globally unique, lowercase, no hyphens"
  type        = string
}

variable "nfs_share_name" {
  type    = string
  default = "kafka-data"
}

variable "nfs_share_quota_gb" {
  type    = number
  default = 100
}

variable "container_app_env_name" {
  type    = string
  default = "cdc-env"
}

variable "container_app_name" {
  type    = string
  default = "cdc-app"
}

# ───────────────────────────────────────────────────────────────────────
# Networking
# ───────────────────────────────────────────────────────────────────────

variable "vnet_address_space" {
  type    = list(string)
  default = ["10.0.0.0/16"]
}

variable "aca_subnet_prefix" {
  description = "Delegated subnet for the Container Apps Environment"
  type        = string
  default     = "10.0.0.0/23"
}

variable "pe_subnet_prefix" {
  description = "Subnet for the storage account private endpoint"
  type        = string
  default     = "10.0.3.0/24"
}

# ───────────────────────────────────────────────────────────────────────
# Fabric and source database
# ───────────────────────────────────────────────────────────────────────

variable "fabric_workspace_id" {
  type = string
}

variable "fabric_lakehouse_id" {
  type = string
}

variable "postgres_host" {
  type = string
}

variable "postgres_db" {
  type = string
}

# ───────────────────────────────────────────────────────────────────────
# Container images
# ───────────────────────────────────────────────────────────────────────

variable "kafka_image" {
  type    = string
  default = "docker.io/apache/kafka:latest"
}

variable "debezium_image" {
  type    = string
  default = "quay.io/debezium/connect:3.4"
}

variable "schema_registry_image" {
  type    = string
  default = "docker.io/apicurio/apicurio-registry-mem:2.5.0.Final"
}

variable "prometheus_image" {
  type    = string
  default = "docker.io/prom/prometheus:latest"
}

variable "grafana_image" {
  type    = string
  default = "docker.io/grafana/grafana:latest"
}

variable "cdc_consumer_image_tag" {
  description = "Tag already imported into your ACR via az acr import"
  type        = string
  default     = "1.0.11"
}

# ───────────────────────────────────────────────────────────────────────
# Kafka / Debezium environment variable overrides
# ───────────────────────────────────────────────────────────────────────
# Rather than hardcoding every KRaft/Connect setting here (risking a
# mismatch with your actual working configuration), pull the exact list
# from a live export before you rely on this for a real migration:
#
#   az containerapp show --name <app> --resource-group <rg> \
#     --query "properties.template.containers[?name=='kafka'].env" -o json
#
variable "kafka_env_overrides" {
  description = "Exact Kafka env vars, copied from a live export"
  type        = map(string)
  default     = {}
}

variable "debezium_env_overrides" {
  description = "Exact Debezium env vars, copied from a live export"
  type        = map(string)
  default     = {}
}
