"""Constantes de l'intégration Dell iDRAC + Proxmox."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "dell_idrac"
MANUFACTURER: Final = "Dell Inc."

# --- Config entry : iDRAC ---
CONF_IPMI_ENABLED: Final = "ipmi_enabled"
CONF_IPMI_PORT: Final = "ipmi_port"

# --- Config entry : Proxmox ---
CONF_PVE_ENABLED: Final = "pve_enabled"
CONF_PVE_HOST: Final = "pve_host"
CONF_PVE_PORT: Final = "pve_port"
CONF_PVE_TOKEN_ID: Final = "pve_token_id"
CONF_PVE_TOKEN_SECRET: Final = "pve_token_secret"
CONF_PVE_VERIFY_SSL: Final = "pve_verify_ssl"
CONF_PVE_NODE: Final = "pve_node"

# --- Options ---
OPT_SCAN_INTERVAL: Final = "scan_interval"
OPT_SLOW_INTERVAL: Final = "slow_interval"
OPT_FAN_SAFETY: Final = "fan_safety"
OPT_FAN_SAFETY_TEMP: Final = "fan_safety_temp"

DEFAULT_IPMI_PORT: Final = 623
DEFAULT_PVE_PORT: Final = 8006
DEFAULT_SCAN_INTERVAL: Final = 30  # secondes
DEFAULT_SLOW_INTERVAL: Final = 600  # secondes
DEFAULT_FAN_SAFETY_TEMP: Final = 75  # °C

# --- Écran LCD ---
LCD_MAX_LEN: Final = 62

LCD_MODE_DEFAULT: Final = "dell_default"
LCD_MODE_OFF: Final = "off"
LCD_MODE_CUSTOM: Final = "custom"
LCD_MODE_POWER: Final = "power"
LCD_MODE_POWER_TEMP: Final = "power_temp"
LCD_MODE_INLET: Final = "inlet_temp"
LCD_MODE_CPU_TEMP: Final = "cpu_temp"
LCD_MODE_HOSTNAME: Final = "hostname"
LCD_MODE_SERVICE_TAG: Final = "service_tag"
LCD_MODE_PVE_CPU: Final = "pve_cpu"
LCD_MODE_PVE_VMS: Final = "pve_vms"

LCD_MODES: Final = [
    LCD_MODE_DEFAULT,
    LCD_MODE_OFF,
    LCD_MODE_CUSTOM,
    LCD_MODE_POWER,
    LCD_MODE_POWER_TEMP,
    LCD_MODE_INLET,
    LCD_MODE_CPU_TEMP,
    LCD_MODE_HOSTNAME,
    LCD_MODE_SERVICE_TAG,
]
LCD_MODES_PVE: Final = [LCD_MODE_PVE_CPU, LCD_MODE_PVE_VMS]

# --- Démarrage ponctuel (Redfish BootSourceOverrideTarget) ---
BOOT_TARGETS: Final = ["None", "Pxe", "Hdd", "Cd", "BiosSetup", "Utilities", "UefiTarget", "SDCard"]

# --- Services ---
SERVICE_SET_LCD_TEXT: Final = "set_lcd_text"
SERVICE_SET_FAN_SPEED: Final = "set_fan_speed"
SERVICE_FAN_AUTO: Final = "fan_auto"
ATTR_TEXT: Final = "text"
ATTR_SPEED: Final = "speed"
ATTR_CONFIG_ENTRY: Final = "config_entry_id"

EVENT_FAN_SAFETY: Final = f"{DOMAIN}_fan_safety"
