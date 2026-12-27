"""Curseur de vitesse des ventilateurs (IPMI)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DellConfigEntry
from .coordinator import DellRuntimeData
from .entity import DellEntity, server_device

PARALLEL_UPDATES = 1


class FanSpeedNumber(DellEntity, NumberEntity):
    """Régler la vitesse passe automatiquement les ventilateurs en mode manuel."""

    _attr_icon = "mdi:fan"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "fan_speed", server_device(rt), "fan_speed")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.rt.controller.async_add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> float:
        return self.rt.controller.fan_speed

    async def async_set_native_value(self, value: float) -> None:
        await self.rt.controller.async_set_fan_speed(int(value))


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    rt = entry.runtime_data
    if rt.ipmi:
        async_add_entities([FanSpeedNumber(rt)])
