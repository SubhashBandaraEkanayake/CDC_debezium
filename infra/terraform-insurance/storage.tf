resource "azurerm_storage_account" "cdc" {
  name                = var.storage_account_name
  resource_group_name = azurerm_resource_group.cdc.name
  location            = azurerm_resource_group.cdc.location

  account_tier               = "Premium"
  account_replication_type   = "LRS"
  account_kind                = "FileStorage"
  https_traffic_only_enabled = false # required for NFS shares

  network_rules {
    default_action             = "Deny"
    virtual_network_subnet_ids = [azurerm_subnet.aca.id, azurerm_subnet.pe.id]
  }
}

resource "azurerm_storage_share" "kafka_data" {
  name                 = var.nfs_share_name
  storage_account_name = azurerm_storage_account.cdc.name
  quota                = var.nfs_share_quota_gb
  enabled_protocol     = "NFS"
}

resource "azurerm_private_endpoint" "storage" {
  name                = "cdc-storage-pe"
  location            = azurerm_resource_group.cdc.location
  resource_group_name = azurerm_resource_group.cdc.name
  subnet_id           = azurerm_subnet.pe.id

  private_service_connection {
    name                            = "cdc-storage-psc"
    private_connection_resource_id  = azurerm_storage_account.cdc.id
    subresource_names               = ["file"]
    is_manual_connection             = false
  }

  private_dns_zone_group {
    name                 = "file-dns-zone-group"
    private_dns_zone_ids = [azurerm_private_dns_zone.file.id]
  }
}
