"""Intégration Home Assistant pour Dell PowerEdge (iDRAC) + Proxmox VE."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api.ipmi import IpmiClient
from .api.proxmox import ProxmoxClient
from .api.redfish import IdracClient
from .const import (
    ATTR_CONFIG_ENTRY,
    ATTR_SPEED,
    ATTR_TEXT,
    CONF_IPMI_ENABLED,
    CONF_IPMI_PORT,
    CONF_PVE_ENABLED,
    CONF_PVE_HOST,
    CONF_PVE_NODE,
    CONF_PVE_PORT,
    CONF_PVE_TOKEN_ID,
    CONF_PVE_TOKEN_SECRET,
    CONF_PVE_VERIFY_SSL,
    DEFAULT_IPMI_PORT,
    DEFAULT_PVE_PORT,
    DOMAIN,
    LCD_MAX_LEN,
    SERVICE_FAN_AUTO,
    SERVICE_SET_FAN_SPEED,
    SERVICE_SET_LCD_TEXT,
)
from .coordinator import (
    Controller,
    DellRuntimeData,
    IdracFastCoordinator,
    IdracSlowCoordinator,
    ProxmoxCoordinator,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type DellConfigEntry = ConfigEntry[DellRuntimeData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Enregistre les services (une seule fois pour toutes les entrées)."""

    def _entry(call: ServiceCall) -> DellConfigEntry:
        entries = [
            e for e in hass.config_entries.async_loaded_entries(DOMAIN)
        ]
        wanted = call.data.get(ATTR_CONFIG_ENTRY)
        if wanted:
            entries = [e for e in entries if e.entry_id == wanted]
        if not entries:
            raise ServiceValidationError("Aucun serveur Dell iDRAC chargé")
        if len(entries) > 1 and not wanted:
            raise ServiceValidationError("Plusieurs serveurs : précise config_entry_id")
        return entries[0]

    async def set_lcd_text(call: ServiceCall) -> None:
        await _entry(call).runtime_data.controller.async_set_lcd_text(call.data[ATTR_TEXT])

    async def set_fan_speed(call: ServiceCall) -> None:
        await _entry(call).runtime_data.controller.async_set_fan_speed(call.data[ATTR_SPEED])

    async def fan_auto(call: ServiceCall) -> None:
        await _entry(call).runtime_data.controller.async_set_fan_manual(False)

    entry_field = {vol.Optional(ATTR_CONFIG_ENTRY): cv.string}
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_LCD_TEXT,
        set_lcd_text,
        schema=vol.Schema(
            {vol.Required(ATTR_TEXT): vol.All(cv.string, vol.Length(max=LCD_MAX_LEN)), **entry_field}
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_FAN_SPEED,
        set_fan_speed,
        schema=vol.Schema(
            {vol.Required(ATTR_SPEED): vol.All(vol.Coerce(int), vol.Range(0, 100)), **entry_field}
        ),
    )
    hass.services.async_register(
        DOMAIN, SERVICE_FAN_AUTO, fan_auto, schema=vol.Schema(entry_field)
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DellConfigEntry) -> bool:
    """Crée les clients, les coordinateurs puis les entités."""
    data = entry.data
    verify = data.get(CONF_VERIFY_SSL, False)
    idrac = IdracClient(
        async_get_clientsession(hass, verify_ssl=verify),
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        verify,
    )
    ipmi = None
    if data.get(CONF_IPMI_ENABLED, True):
        ipmi = IpmiClient(
            hass,
            data[CONF_HOST],
            data[CONF_USERNAME],
            data[CONF_PASSWORD],
            data.get(CONF_IPMI_PORT, DEFAULT_IPMI_PORT),
        )

    fast = IdracFastCoordinator(hass, entry, idrac)
    slow = IdracSlowCoordinator(hass, entry, idrac)
    await fast.async_config_entry_first_refresh()
    await slow.async_config_entry_first_refresh()

    proxmox = None
    pve = None
    if data.get(CONF_PVE_ENABLED):
        pve_verify = data.get(CONF_PVE_VERIFY_SSL, False)
        proxmox = ProxmoxClient(
            async_get_clientsession(hass, verify_ssl=pve_verify),
            data[CONF_PVE_HOST],
            data.get(CONF_PVE_PORT, DEFAULT_PVE_PORT),
            data[CONF_PVE_TOKEN_ID],
            data[CONF_PVE_TOKEN_SECRET],
            pve_verify,
        )
        pve = ProxmoxCoordinator(hass, entry, proxmox, data[CONF_PVE_NODE])
        await pve.async_config_entry_first_refresh()

    controller = Controller(hass, entry, idrac, ipmi, fast, slow, pve)
    await controller.async_setup()

    entry.runtime_data = DellRuntimeData(
        idrac=idrac,
        ipmi=ipmi,
        proxmox=proxmox,
        fast=fast,
        slow=slow,
        pve=pve,
        controller=controller,
        service_tag=fast.data["system"].get("service_tag") or entry.unique_id or entry.entry_id,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: DellConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: DellConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        rt = entry.runtime_data
        await rt.controller.async_unload()
        await rt.idrac.logout()
        if rt.ipmi:
            await rt.ipmi.close()
    return unloaded
