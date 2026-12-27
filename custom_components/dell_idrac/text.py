"""Texte personnalisé de l'écran LCD."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DellConfigEntry
from .const import LCD_MAX_LEN
from .coordinator import DellRuntimeData
from .entity import DellEntity, server_device

PARALLEL_UPDATES = 1


class LcdText(DellEntity, TextEntity):
    """Écrire ici affiche le texte sur l'écran (et passe en mode « Texte perso »)."""

    _attr_icon = "mdi:form-textbox"
    _attr_native_max = LCD_MAX_LEN
    _attr_native_min = 0

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "lcd_text", server_device(rt), "lcd_text")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.rt.controller.async_add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> str:
        return self.rt.controller.lcd_text

    async def async_set_value(self, value: str) -> None:
        await self.rt.controller.async_set_lcd_text(value)


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([LcdText(entry.runtime_data)])
