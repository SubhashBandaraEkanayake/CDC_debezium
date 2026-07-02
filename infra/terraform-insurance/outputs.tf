output "resource_group_name" {
  value = azurerm_resource_group.cdc.name
}

output "container_app_fqdn" {
  value = azurerm_container_app.cdc.latest_revision_fqdn
}

output "acr_login_server" {
  value = azurerm_container_registry.cdc.login_server
}

output "storage_account_name" {
  value = azurerm_storage_account.cdc.name
}

output "vnet_id" {
  value = azurerm_virtual_network.cdc.id
}
