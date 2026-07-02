resource "azurerm_resource_group" "cdc" {
  name     = var.resource_group_name
  location = var.location
}

resource "azurerm_virtual_network" "cdc" {
  name                = "cdc-vnet"
  resource_group_name = azurerm_resource_group.cdc.name
  location            = azurerm_resource_group.cdc.location
  address_space       = var.vnet_address_space
}

# Delegated subnet required by the Container Apps Environment
resource "azurerm_subnet" "aca" {
  name                 = "aca-subnet"
  resource_group_name  = azurerm_resource_group.cdc.name
  virtual_network_name = azurerm_virtual_network.cdc.name
  address_prefixes     = [var.aca_subnet_prefix]

  delegation {
    name = "aca-delegation"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

# Subnet for the storage account private endpoint
resource "azurerm_subnet" "pe" {
  name                 = "pe-subnet"
  resource_group_name  = azurerm_resource_group.cdc.name
  virtual_network_name = azurerm_virtual_network.cdc.name
  address_prefixes     = [var.pe_subnet_prefix]
}

resource "azurerm_private_dns_zone" "file" {
  name                = "privatelink.file.core.windows.net"
  resource_group_name = azurerm_resource_group.cdc.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "file_link" {
  name                  = "cdc-file-dns-link"
  resource_group_name   = azurerm_resource_group.cdc.name
  private_dns_zone_name = azurerm_private_dns_zone.file.name
  virtual_network_id    = azurerm_virtual_network.cdc.id
}
