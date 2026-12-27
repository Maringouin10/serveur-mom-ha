"""Capteurs : énergie, températures, ventilateurs, inventaire, Proxmox."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfInformation,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import DellConfigEntry
from .coordinator import DellRuntimeData, max_cpu_temp
from .entity import DellEntity, guest_device, pve_device, server_device

PARALLEL_UPDATES = 0


def _pct(used: float | None, total: float | None) -> float | None:
    if used is None or not total:
        return None
    return round(used / total * 100, 1)


def _gib(value: float | None) -> float | None:
    return None if value is None else round(value / 1024**3, 2)


# --------------------------------------------------------------------------
# Capteurs fixes (une instance par serveur)
# --------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class DellSensorDescription(SensorEntityDescription):
    source: str  # "fast" | "slow" | "pve"
    value_fn: Callable[[DellRuntimeData], Any]
    attrs_fn: Callable[[DellRuntimeData], dict[str, Any] | None] | None = None


def _fast(rt: DellRuntimeData) -> dict[str, Any]:
    return rt.fast.data or {}


def _slow(rt: DellRuntimeData) -> dict[str, Any]:
    return rt.slow.data or {}


def _host(rt: DellRuntimeData) -> dict[str, Any]:
    return (rt.pve.data or {}).get("host", {}) if rt.pve else {}


def _log_state(entries: list[dict[str, Any]]) -> str | None:
    if not entries:
        return None
    return entries[0]["message"][:255]


IDRAC_SENSORS: tuple[DellSensorDescription, ...] = (
    DellSensorDescription(
        key="power_consumption",
        translation_key="power_consumption",
        source="fast",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda rt: _fast(rt)["power"].get("consumed"),
        attrs_fn=lambda rt: {
            "capacity_w": _fast(rt)["power"].get("capacity"),
            "power_limit_w": _fast(rt)["power"].get("limit"),
        },
    ),
    DellSensorDescription(
        key="power_min",
        translation_key="power_min",
        source="fast",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda rt: _fast(rt)["power"].get("min"),
        attrs_fn=lambda rt: {"interval_min": _fast(rt)["power"].get("interval_min")},
    ),
    DellSensorDescription(
        key="power_max",
        translation_key="power_max",
        source="fast",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda rt: _fast(rt)["power"].get("max"),
        attrs_fn=lambda rt: {"interval_min": _fast(rt)["power"].get("interval_min")},
    ),
    DellSensorDescription(
        key="power_avg",
        translation_key="power_avg",
        source="fast",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda rt: _fast(rt)["power"].get("avg"),
        attrs_fn=lambda rt: {"interval_min": _fast(rt)["power"].get("interval_min")},
    ),
    DellSensorDescription(
        key="cpu_temp_max",
        translation_key="cpu_temp_max",
        source="fast",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda rt: max_cpu_temp(rt.fast.data),
    ),
    DellSensorDescription(
        key="system_health",
        translation_key="system_health",
        source="fast",
        value_fn=lambda rt: _fast(rt)["system"].get("health"),
        attrs_fn=lambda rt: {
            "power_state": _fast(rt)["system"].get("power_state"),
            "cpu_health": _fast(rt)["system"].get("cpu_health"),
            "memory_health": _fast(rt)["system"].get("memory_health"),
            "psu_redundancy": _fast(rt)["power"].get("redundancy"),
            "fan_redundancy": _fast(rt)["thermal"].get("redundancy"),
            "voltages": _fast(rt)["power"].get("voltages"),
        },
    ),
    DellSensorDescription(
        key="cpu",
        translation_key="cpu",
        source="slow",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: _fast(rt)["system"].get("cpu_model"),
        attrs_fn=lambda rt: {
            "count": _fast(rt)["system"].get("cpu_count"),
            "processors": list(_slow(rt).get("processors", {}).values()),
        },
    ),
    DellSensorDescription(
        key="memory_total",
        translation_key="memory_total",
        source="slow",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: _fast(rt)["system"].get("memory_gib"),
        attrs_fn=lambda rt: {
            "dimm_count": len(_slow(rt).get("memory", {})),
            "dimms": list(_slow(rt).get("memory", {}).values()),
        },
    ),
    DellSensorDescription(
        key="bios_version",
        translation_key="bios_version",
        source="fast",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: _fast(rt)["system"].get("bios_version"),
    ),
    DellSensorDescription(
        key="idrac_firmware",
        translation_key="idrac_firmware",
        source="slow",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: _slow(rt).get("manager", {}).get("firmware"),
    ),
    DellSensorDescription(
        key="service_tag",
        translation_key="service_tag",
        source="fast",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: _fast(rt)["system"].get("service_tag"),
        attrs_fn=lambda rt: {
            "serial": _fast(rt)["system"].get("serial"),
            "asset_tag": _fast(rt)["system"].get("asset_tag"),
            "uuid": _fast(rt)["system"].get("uuid"),
            "hostname": _fast(rt)["system"].get("hostname"),
        },
    ),
    DellSensorDescription(
        key="firmware_inventory",
        translation_key="firmware_inventory",
        source="slow",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: len(_slow(rt).get("firmware", [])),
        attrs_fn=lambda rt: {
            f["name"]: f["version"] for f in _slow(rt).get("firmware", []) if f.get("name")
        },
    ),
    DellSensorDescription(
        key="last_sel",
        translation_key="last_sel",
        source="slow",
        value_fn=lambda rt: _log_state(_slow(rt).get("sel", [])),
        attrs_fn=lambda rt: {"entries": _slow(rt).get("sel", [])},
    ),
    DellSensorDescription(
        key="last_lclog",
        translation_key="last_lclog",
        source="slow",
        value_fn=lambda rt: _log_state(_slow(rt).get("lclog", [])),
        attrs_fn=lambda rt: {"entries": _slow(rt).get("lclog", [])},
    ),
    DellSensorDescription(
        key="lcd_display",
        translation_key="lcd_display",
        source="slow",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: rt.controller.last_lcd_pushed,
        attrs_fn=lambda rt: {"idrac_attributes": _slow(rt).get("lcd", {})},
    ),
)

PVE_SENSORS: tuple[DellSensorDescription, ...] = (
    DellSensorDescription(
        key="pve_cpu",
        translation_key="pve_cpu",
        source="pve",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: _host(rt).get("cpu"),
        attrs_fn=lambda rt: {
            "model": _host(rt).get("cpu_model"),
            "threads": _host(rt).get("cpu_threads"),
        },
    ),
    DellSensorDescription(
        key="pve_iowait",
        translation_key="pve_iowait",
        source="pve",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: _host(rt).get("wait"),
    ),
    DellSensorDescription(
        key="pve_mem_pct",
        translation_key="pve_mem_pct",
        source="pve",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: _pct(_host(rt).get("mem_used"), _host(rt).get("mem_total")),
    ),
    DellSensorDescription(
        key="pve_mem_used",
        translation_key="pve_mem_used",
        source="pve",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: _gib(_host(rt).get("mem_used")),
        attrs_fn=lambda rt: {"total_gib": _gib(_host(rt).get("mem_total"))},
    ),
    DellSensorDescription(
        key="pve_swap_pct",
        translation_key="pve_swap_pct",
        source="pve",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: _pct(_host(rt).get("swap_used"), _host(rt).get("swap_total")),
    ),
    DellSensorDescription(
        key="pve_rootfs_pct",
        translation_key="pve_rootfs_pct",
        source="pve",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: _pct(_host(rt).get("rootfs_used"), _host(rt).get("rootfs_total")),
        attrs_fn=lambda rt: {
            "used_gib": _gib(_host(rt).get("rootfs_used")),
            "total_gib": _gib(_host(rt).get("rootfs_total")),
        },
    ),
    *(
        DellSensorDescription(
            key=f"pve_load_{label}",
            translation_key=f"pve_load_{label}",
            source="pve",
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda rt, i=i: (_host(rt).get("load") or [None] * 3)[i],
        )
        for i, label in enumerate(("1", "5", "15"))
    ),
    DellSensorDescription(
        key="pve_boot",
        translation_key="pve_boot",
        source="pve",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda rt: (
            (dt_util.utcnow() - timedelta(seconds=_host(rt)["uptime"])).replace(second=0, microsecond=0)
            if _host(rt).get("uptime")
            else None
        ),
    ),
    DellSensorDescription(
        key="pve_version",
        translation_key="pve_version",
        source="pve",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: _host(rt).get("pve_version"),
        attrs_fn=lambda rt: {"kernel": _host(rt).get("kernel")},
    ),
    DellSensorDescription(
        key="pve_guests_running",
        translation_key="pve_guests_running",
        source="pve",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: sum(
            1 for g in (rt.pve.data or {}).get("guests", {}).values() if g["status"] == "running"
        ),
        attrs_fn=lambda rt: {
            "total": len((rt.pve.data or {}).get("guests", {})),
            "running": sorted(
                g["name"]
                for g in (rt.pve.data or {}).get("guests", {}).values()
                if g["status"] == "running"
            ),
        },
    ),
)


class DellSensor(DellEntity, SensorEntity):
    entity_description: DellSensorDescription

    def __init__(self, rt: DellRuntimeData, description: DellSensorDescription) -> None:
        coordinator = {"fast": rt.fast, "slow": rt.slow, "pve": rt.pve}[description.source]
        device = pve_device(rt) if description.source == "pve" else server_device(rt)
        super().__init__(rt, coordinator, description.key, device)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        try:
            return self.entity_description.value_fn(self.rt)
        except (KeyError, TypeError, IndexError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        try:
            return self.entity_description.attrs_fn(self.rt)
        except (KeyError, TypeError):
            return None


# --------------------------------------------------------------------------
# Énergie cumulée (intégration de la puissance)
# --------------------------------------------------------------------------
class DellEnergySensor(DellEntity, RestoreSensor):
    """kWh consommés, calculés à partir de la puissance (méthode des trapèzes)."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "energy_total", server_device(rt), "energy_total")
        self._total = 0.0
        self._last_w: float | None = None
        self._last_t: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last and last.native_value is not None:
            try:
                self._total = float(last.native_value)
            except (TypeError, ValueError):
                self._total = 0.0

    @callback
    def _handle_coordinator_update(self) -> None:
        watts = (self.coordinator.data or {}).get("power", {}).get("consumed")
        now = dt_util.utcnow()
        if watts is not None:
            if self._last_w is not None and self._last_t is not None:
                hours = (now - self._last_t).total_seconds() / 3600
                if 0 < hours < 0.25:  # trou > 15 min : on n'invente pas de conso
                    self._total += (self._last_w + watts) / 2 * hours / 1000
            self._last_w, self._last_t = watts, now
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> float:
        return round(self._total, 4)


# --------------------------------------------------------------------------
# Capteurs dynamiques (un par température, ventilo, alim, disque, VM...)
# --------------------------------------------------------------------------
class _ItemSensor(DellEntity, SensorEntity):
    """Capteur lié à un élément d'une collection du coordinateur."""

    def __init__(
        self,
        rt: DellRuntimeData,
        coordinator: Any,
        path: tuple[str, ...],
        item_key: str,
        field: str,
        unique: str,
        device: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(rt, coordinator, unique, device, **kwargs)
        self._path = path
        self._item_key = item_key
        self._field = field

    @property
    def item(self) -> dict[str, Any] | None:
        data: Any = self.coordinator.data or {}
        for p in self._path:
            data = data.get(p) or {}
        return data.get(self._item_key)

    @property
    def available(self) -> bool:
        return super().available and self.item is not None

    @property
    def native_value(self) -> Any:
        item = self.item
        return item.get(self._field) if item else None


class TempSensor(_ItemSensor):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        item = self.item or {}
        return {k: item.get(k) for k in ("health", "upper_warning", "upper_critical", "context")}


class FanSensor(_ItemSensor):
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = REVOLUTIONS_PER_MINUTE
    _attr_icon = "mdi:fan"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        item = self.item or {}
        return {"health": item.get("health"), "lower_critical": item.get("lower_critical")}


class PsuSensor(_ItemSensor):
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._field not in ("input_watts", "output_watts"):
            return None
        item = self.item or {}
        return {
            k: item.get(k)
            for k in ("health", "state", "capacity", "model", "serial", "firmware", "part_number")
        }


class DriveSensor(_ItemSensor):
    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._field != "health":
            return None
        return dict(self.item or {})


class GuestSensor(_ItemSensor):
    pass


def _psu_sensors(rt: DellRuntimeData, key: str, psu: dict[str, Any]) -> list[SensorEntity]:
    ph = {"psu": psu["name"]}
    dev = server_device(rt)
    out: list[SensorEntity] = []
    specs = (
        ("input_watts", "psu_input_power", SensorDeviceClass.POWER, UnitOfPower.WATT),
        ("output_watts", "psu_output_power", SensorDeviceClass.POWER, UnitOfPower.WATT),
        ("voltage", "psu_voltage", SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT),
        ("current", "psu_current", SensorDeviceClass.CURRENT, UnitOfElectricCurrent.AMPERE),
    )
    for field, tk, dc, unit in specs:
        if psu.get(field) is None:
            continue
        s = PsuSensor(
            rt, rt.fast, ("power", "psus"), key, field, f"psu_{key}_{field}", dev,
            translation_key=tk, placeholders=ph,
        )
        s._attr_device_class = dc
        s._attr_native_unit_of_measurement = unit
        out.append(s)
    return out


def _guest_sensors(rt: DellRuntimeData, key: str, guest: dict[str, Any]) -> list[SensorEntity]:
    dev = guest_device(rt, key, guest)
    base = f"pve_{rt.pve.node}_{key}"  # type: ignore[union-attr]
    path = ("guests",)

    def make(field: str, tk: str, **attrs: Any) -> GuestSensor:
        s = GuestSensor(rt, rt.pve, path, key, field, f"{base}_{field}", dev, translation_key=tk)
        for k, v in attrs.items():
            setattr(s, f"_attr_{k}", v)
        return s

    class _MemPct(GuestSensor):
        @property
        def native_value(self) -> Any:
            g = self.item
            return _pct(g.get("mem"), g.get("maxmem")) if g else None

    class _Bytes(GuestSensor):
        @property
        def native_value(self) -> Any:
            g = self.item
            v = g.get(self._field) if g else None
            return None if v is None else round(v / 1024**2, 1)

    mem_pct = _MemPct(rt, rt.pve, path, key, "mem", f"{base}_mem_pct", dev, translation_key="guest_mem_pct")
    mem_pct._attr_native_unit_of_measurement = PERCENTAGE
    mem_pct._attr_state_class = SensorStateClass.MEASUREMENT

    sensors: list[SensorEntity] = [
        make("status", "guest_status", icon="mdi:server"),
        make(
            "cpu", "guest_cpu",
            native_unit_of_measurement=PERCENTAGE, state_class=SensorStateClass.MEASUREMENT,
        ),
        mem_pct,
    ]
    for field, tk in (("mem", "guest_mem"), ("netin", "guest_netin"), ("netout", "guest_netout")):
        s = _Bytes(rt, rt.pve, path, key, field, f"{base}_{field}", dev, translation_key=tk)
        s._attr_device_class = SensorDeviceClass.DATA_SIZE
        s._attr_native_unit_of_measurement = UnitOfInformation.MEBIBYTES
        s._attr_state_class = (
            SensorStateClass.MEASUREMENT if field == "mem" else SensorStateClass.TOTAL_INCREASING
        )
        sensors.append(s)
    return sensors


class StorageSensor(_ItemSensor):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:harddisk"

    @property
    def native_value(self) -> Any:
        s = self.item
        return _pct(s.get("used"), s.get("total")) if s else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        s = self.item or {}
        return {
            "used_gib": _gib(s.get("used")),
            "total_gib": _gib(s.get("total")),
            "free_gib": _gib((s.get("total") or 0) - (s.get("used") or 0)) if s.get("total") else None,
            "type": s.get("plugin"),
            "status": s.get("status"),
            "shared": s.get("shared"),
        }


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    rt = entry.runtime_data
    dev = server_device(rt)
    entities: list[SensorEntity] = [DellSensor(rt, d) for d in IDRAC_SENSORS]
    entities.append(DellEnergySensor(rt))

    fast = rt.fast.data
    for key, t in fast["thermal"]["temps"].items():
        entities.append(TempSensor(rt, rt.fast, ("thermal", "temps"), key, "value", f"temp_{key}", dev, name=t["name"]))
    for key, f in fast["thermal"]["fans"].items():
        entities.append(FanSensor(rt, rt.fast, ("thermal", "fans"), key, "rpm", f"fan_{key}", dev, name=f["name"]))
    for key, psu in fast["power"]["psus"].items():
        entities.extend(_psu_sensors(rt, key, psu))

    slow = rt.slow.data or {}
    for key, d in slow.get("drives", {}).items():
        ph = {"drive": d["name"]}
        entities.append(DriveSensor(rt, rt.slow, ("drives",), key, "health", f"drive_{key}_health", dev, translation_key="drive_health", placeholders=ph))
        if d.get("life_left") is not None:
            life = DriveSensor(rt, rt.slow, ("drives",), key, "life_left", f"drive_{key}_life", dev, translation_key="drive_life", placeholders=ph)
            life._attr_native_unit_of_measurement = PERCENTAGE
            life._attr_state_class = SensorStateClass.MEASUREMENT
            entities.append(life)
    for key, v in slow.get("volumes", {}).items():
        entities.append(DriveSensor(rt, rt.slow, ("volumes",), key, "health", f"volume_{key}", dev, translation_key="volume_health", placeholders={"volume": v["name"]}))

    if rt.pve:
        entities.extend(DellSensor(rt, d) for d in PVE_SENSORS)
        known: set[str] = set()
        pdev = pve_device(rt)

        @callback
        def _discover() -> None:
            data = rt.pve.data or {}  # type: ignore[union-attr]
            new: list[SensorEntity] = []
            for key, g in data.get("guests", {}).items():
                if key not in known:
                    known.add(key)
                    new.extend(_guest_sensors(rt, key, g))
            for name in data.get("storages", {}):
                skey = f"storage_{name}"
                if skey not in known:
                    known.add(skey)
                    new.append(
                        StorageSensor(
                            rt, rt.pve, ("storages",), name, "used",
                            f"pve_{rt.pve.node}_storage_{name}", pdev,  # type: ignore[union-attr]
                            translation_key="pve_storage", placeholders={"storage": name},
                        )
                    )
            if new:
                async_add_entities(new)

        _discover()
        entry.async_on_unload(rt.pve.async_add_listener(_discover))

    async_add_entities(entities)
