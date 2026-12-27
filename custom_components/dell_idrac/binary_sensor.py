"""Capteurs binaires : alimentation, problèmes matériels, liens réseau."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DellConfigEntry
from .coordinator import DellRuntimeData
from .entity import DellEntity, server_device

PARALLEL_UPDATES = 0

OK_STATES = {"OK", None}


def _problem(health: str | None) -> bool | None:
    if health is None:
        return None
    return health not in OK_STATES


class PowerBinarySensor(DellEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.POWER

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "power_on", server_device(rt), "server_power")

    @property
    def is_on(self) -> bool | None:
        state = self.coordinator.data["system"].get("power_state")
        return None if state is None else state == "On"


class HealthBinarySensor(DellEntity, BinarySensorEntity):
    """Problème (health ≠ OK) pour une valeur simple du coordinateur."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, rt, coordinator, key, tk, path: tuple[str, ...], placeholders=None) -> None:
        super().__init__(rt, coordinator, key, server_device(rt), tk, placeholders)
        self._path = path

    def _value(self) -> Any:
        data: Any = self.coordinator.data or {}
        for p in self._path:
            if not isinstance(data, dict):
                return None
            data = data.get(p)
        return data

    @property
    def is_on(self) -> bool | None:
        return _problem(self._value())


class ItemBinarySensor(DellEntity, BinarySensorEntity):
    def __init__(self, rt, coordinator, coll: tuple[str, ...], item_key, unique, tk, ph, fn) -> None:
        super().__init__(rt, coordinator, unique, server_device(rt), tk, ph)
        self._coll = coll
        self._item_key = item_key
        self._fn = fn

    @property
    def item(self) -> dict[str, Any] | None:
        data: Any = self.coordinator.data or {}
        for p in self._coll:
            data = data.get(p) or {}
        return data.get(self._item_key)

    @property
    def available(self) -> bool:
        return super().available and self.item is not None

    @property
    def is_on(self) -> bool | None:
        item = self.item
        return self._fn(item) if item else None


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    rt = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        PowerBinarySensor(rt),
        HealthBinarySensor(rt, rt.fast, "system_problem", "system_problem", ("system", "health")),
        HealthBinarySensor(rt, rt.slow, "idrac_problem", "idrac_problem", ("manager", "health")),
    ]
    fast = rt.fast.data
    if fast["power"].get("redundancy") is not None:
        entities.append(HealthBinarySensor(rt, rt.fast, "psu_redundancy", "psu_redundancy", ("power", "redundancy")))
    if fast["thermal"].get("redundancy") is not None:
        entities.append(HealthBinarySensor(rt, rt.fast, "fan_redundancy", "fan_redundancy", ("thermal", "redundancy")))

    for key, psu in fast["power"]["psus"].items():
        s = ItemBinarySensor(
            rt, rt.fast, ("power", "psus"), key, f"psu_{key}_problem", "psu_problem",
            {"psu": psu["name"]}, lambda i: _problem(i.get("health")) or i.get("state") not in ("Enabled", None),
        )
        s._attr_device_class = BinarySensorDeviceClass.PROBLEM
        entities.append(s)

    slow = rt.slow.data or {}
    for key, d in slow.get("drives", {}).items():
        s = ItemBinarySensor(
            rt, rt.slow, ("drives",), key, f"drive_{key}_failure", "drive_failure",
            {"drive": d["name"]},
            lambda i: bool(i.get("failure_predicted")) or bool(_problem(i.get("health"))),
        )
        s._attr_device_class = BinarySensorDeviceClass.PROBLEM
        entities.append(s)
    for key, n in slow.get("nics", {}).items():
        if n.get("link") is None:
            continue
        s = ItemBinarySensor(
            rt, rt.slow, ("nics",), key, f"nic_{key}_link", "nic_link", {"nic": n["name"]},
            lambda i: i.get("link") == "LinkUp",
        )
        s._attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
        s._attr_entity_category = EntityCategory.DIAGNOSTIC
        s._attr_extra_state_attributes = {"mac": n.get("mac"), "description": n.get("description")}
        entities.append(s)
    async_add_entities(entities)
