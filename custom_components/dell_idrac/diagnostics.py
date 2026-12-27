"""Diagnostics téléchargeables (mots de passe et jetons masqués)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import DellConfigEntry
from .const import CONF_PVE_HOST, CONF_PVE_TOKEN_ID, CONF_PVE_TOKEN_SECRET

TO_REDACT = {
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_PVE_HOST,
    CONF_PVE_TOKEN_ID,
    CONF_PVE_TOKEN_SECRET,
    "serial",
    "service_tag",
    "uuid",
    "mac",
    "asset_tag",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DellConfigEntry
) -> dict[str, Any]:
    rt = entry.runtime_data
    return async_redact_data(
        {
            "entry": {"data": dict(entry.data), "options": dict(entry.options)},
            "fast": rt.fast.data,
            "slow": rt.slow.data,
            "proxmox": rt.pve.data if rt.pve else None,
            "controller": {
                "lcd_mode": rt.controller.lcd_mode,
                "lcd_last_pushed": rt.controller.last_lcd_pushed,
                "fan_manual": rt.controller.fan_manual,
                "fan_speed": rt.controller.fan_speed,
                "ipmi": rt.ipmi is not None,
            },
        },
        TO_REDACT,
    )
