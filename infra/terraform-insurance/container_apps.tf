resource "azurerm_log_analytics_workspace" "cdc" {
  name                = "cdc-logs"
  location            = azurerm_resource_group.cdc.location
  resource_group_name = azurerm_resource_group.cdc.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
}

resource "azurerm_container_app_environment" "cdc" {
  name                       = var.container_app_env_name
  location                   = azurerm_resource_group.cdc.location
  resource_group_name        = azurerm_resource_group.cdc.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.cdc.id
  infrastructure_subnet_id   = azurerm_subnet.aca.id
}

resource "azurerm_container_app_environment_storage" "kafka_nfs" {
  name                          = "kafka-nfs"
  container_app_environment_id  = azurerm_container_app_environment.cdc.id
  account_name                   = azurerm_storage_account.cdc.name
  access_key                     = azurerm_storage_account.cdc.primary_access_key
  share_name                     = azurerm_storage_share.kafka_data.name
  access_mode                    = "ReadWrite"
}

# ───────────────────────────────────────────────────────────────────────
# kafka_env_overrides / debezium_env_overrides are filled in via
# terraform.tfvars from a live export — see variables.tf for the exact
# command. This avoids guessing at tuned KRaft/Connect settings.
# ───────────────────────────────────────────────────────────────────────

resource "azurerm_container_app" "cdc" {
  name                         = var.container_app_name
  resource_group_name          = azurerm_resource_group.cdc.name
  container_app_environment_id = azurerm_container_app_environment.cdc.id
  revision_mode                 = "Single"

  ingress {
    external_enabled = true
    target_port       = 3000 # Grafana by default — switch to 8083 for
    transport          = "auto" # Debezium's REST API when managing connectors

    traffic_weight {
      latest_revision = true
      percentage       = 100
    }
  }

  registry {
    server               = azurerm_container_registry.cdc.login_server
    username               = azurerm_container_registry.cdc.admin_username
    password_secret_name  = "acr-password"
  }

  secret {
    name  = "acr-password"
    value = azurerm_container_registry.cdc.admin_password
  }

  secret {
    name  = "onelake-sp-secret"
    value = var.sp_client_secret
  }

  template {
    min_replicas = 1
    max_replicas = 1

    # NOTE: termination_grace_period_seconds is a real Container Apps
    # feature, but wasn't supported at the `template` block level until
    # azurerm provider v4.x. If you're on v3.x like this file assumes,
    # set it once via a direct REST API call after your first successful
    # `terraform apply` — see docs/12-troubleshooting-journal.md for the
    # exact incident this came from, and docs/07-build-and-deploy.md for
    # the REST API pattern to use.
    #
    # If you've upgraded to azurerm v4.x, uncomment:
    # termination_grace_period_seconds = 120

    volume {
      name         = "kafka-storage"
      storage_type = "AzureFile"
      storage_name = azurerm_container_app_environment_storage.kafka_nfs.name
    }

    container {
      name   = "kafka"
      image  = var.kafka_image
      cpu    = 1.0
      memory = "2Gi"

      volume_mounts {
        name = "kafka-storage"
        path = "/var/lib/kafka/data"
      }

      dynamic "env" {
        for_each = var.kafka_env_overrides
        content {
          name  = env.key
          value = env.value
        }
      }
    }

    container {
      name   = "debezium"
      image  = var.debezium_image
      cpu    = 1.5
      memory = "3Gi"

      dynamic "env" {
        for_each = var.debezium_env_overrides
        content {
          name  = env.key
          value = env.value
        }
      }
    }

    container {
      name   = "schema-registry"
      image  = var.schema_registry_image
      cpu    = 0.25
      memory = "0.5Gi"
    }

    container {
      name   = "cdc-consumer"
      image  = "${azurerm_container_registry.cdc.login_server}/cdc-consumer:${var.cdc_consumer_image_tag}"
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "KAFKA_BOOTSTRAP"
        value = "localhost:9092"
      }
      env {
        name  = "MAX_RETRIES"
        value = "5"
      }
      env {
        name  = "BATCH_SIZE"
        value = "500"
      }
      env {
        name  = "FLUSH_INTERVAL_SEC"
        value = "60"
      }
      env {
        name  = "AZURE_TENANT_ID"
        value = var.tenant_id
      }
      env {
        name  = "AZURE_CLIENT_ID"
        value = var.sp_client_id
      }
      env {
        name        = "AZURE_CLIENT_SECRET"
        secret_name = "onelake-sp-secret"
      }
      env {
        name  = "FABRIC_WORKSPACE_ID"
        value = var.fabric_workspace_id
      }
      env {
        name  = "FABRIC_LAKEHOUSE_ID"
        value = var.fabric_lakehouse_id
      }
    }

    container {
      name   = "prometheus"
      image  = var.prometheus_image
      cpu    = 0.25
      memory = "0.5Gi"

      args = [
        "--config.file=/mnt/nfs/prometheus.yml",
        "--storage.tsdb.path=/prometheus",
        "--storage.tsdb.retention.time=7d",
        "--web.enable-lifecycle",
      ]

      volume_mounts {
        name = "kafka-storage"
        path = "/mnt/nfs"
      }
    }

    container {
      name   = "grafana"
      image  = var.grafana_image
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name  = "GF_AUTH_ANONYMOUS_ENABLED"
        value = "true"
      }
      env {
        name  = "GF_AUTH_ANONYMOUS_ORG_ROLE"
        value = "Admin"
      }
      env {
        name  = "GF_AUTH_DISABLE_LOGIN_FORM"
        value = "true"
      }
      env {
        name  = "GF_USERS_DEFAULT_THEME"
        value = "dark"
      }
    }
  }
}
