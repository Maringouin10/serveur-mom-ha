"""Listes : mode de l'écran LCD, périphérique du prochain démarrage."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DellConfigEntry
from .api.redfish import IdracError
from .const import BOOT_TARGETS, LCD_MODES, LCD_MODES_PVE
from .coordinator import DellRuntimeData
from .entity import DellEntity, server_device

PARALLEL_UPDATES = 1


class LcdModeSelect(DellEntity, SelectEntity):
    _attr_icon = "mdi:monitor-dashboard"

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "lcd_mode", server_device(rt), "lcd_mode")
        self._attr_options = LCD_MODES + (LCD_MODES_PVE if rt.pve else [])

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.rt.controller.async_add_listener(self.async_write_ha_state))

    @property
    def current_option(self) -> str | None:
        mode = self.rt.controller.lcd_mode
        return mode if mode in self.options else None

    async def async_select_option(self, option: str) -> None:
        await self.rt.controller.async_set_lcd_mode(option)


class BootTargetSelect(DellEntity, SelectEntity):
    """Périphérique utilisé au prochain démarrage seulement (« Once »)."""

    _attr_icon = "mdi:harddisk-plus"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "boot_override", server_device(rt), "boot_override")
        allowed = rt.fast.data["system"].get("boot_targets") or []
        self._attr_options = [t for t in BOOT_TARGETS if not allowed or t in allowed] or BOOT_TARGETS

    @property
    def current_option(self) -> str | None:
        system = self.coordinator.data["system"]
        if system.get("boot_override_enabled") in ("Disabled", None):
            return "None"
        target = system.get("boot_override_target")
        return target if target in self.options else None

    async def async_select_option(self, option: str) -> None:
        try:
            await self.rt.idrac.set_boot_override(option)
        except IdracError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    rt = entry.runtime_data
    async_add_entities([LcdModeSelect(rt), BootTargetSelect(rt)])
