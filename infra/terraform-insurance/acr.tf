resource "azurerm_container_registry" "cdc" {
  name                = var.acr_name
  resource_group_name = azurerm_resource_group.cdc.name
  location            = azurerm_resource_group.cdc.location
  sku                 = "Basic"
  admin_enabled       = true
}

# After this is created, run once:
#   az acr import --name <acr_name> \
#     --source <old-registry>.azurecr.io/cdc-consumer:<tag> \
#     --image cdc-consumer:<tag>
# Same-tenant imports don't require source credentials in most cases —
# see docs/12-troubleshooting-journal.md if you hit a 401 anyway.
