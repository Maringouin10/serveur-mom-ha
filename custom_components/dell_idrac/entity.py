"""Classes de base des entités."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DOMAIN, MANUFACTURER
from .coordinator import DellRuntimeData


def server_device(rt: DellRuntimeData) -> DeviceInfo:
    system = rt.fast.data["system"]
    manager = (rt.slow.data or {}).get("manager") or {}
    return DeviceInfo(
        identifiers={(DOMAIN, rt.service_tag)},
        manufacturer=system.get("manufacturer") or MANUFACTURER,
        model=system.get("model"),
        name=f"Dell {system.get('model') or 'PowerEdge'}".replace("PowerEdge ", ""),
        serial_number=system.get("service_tag"),
        sw_version=system.get("bios_version") and f"BIOS {system['bios_version']}",
        hw_version=manager.get("firmware") and f"iDRAC {manager['firmware']}",
        configuration_url=f"https://{rt.idrac.host}",
    )


def pve_device(rt: DellRuntimeData) -> DeviceInfo:
    assert rt.pve is not None
    host = (rt.pve.data or {}).get("host") or {}
    return DeviceInfo(
        identifiers={(DOMAIN, f"{rt.service_tag}_pve_{rt.pve.node}")},
        manufacturer="Proxmox",
        model="Proxmox VE",
        name=f"Proxmox {rt.pve.node}",
        sw_version=host.get("pve_version"),
        via_device=(DOMAIN, rt.service_tag),
    )


def guest_device(rt: DellRuntimeData, key: str, guest: dict[str, Any]) -> DeviceInfo:
    assert rt.pve is not None
    kind = "VM" if guest["type"] == "qemu" else "LXC"
    return DeviceInfo(
        identifiers={(DOMAIN, f"{rt.service_tag}_pve_{rt.pve.node}_{key}")},
        manufacturer="Proxmox",
        model=f"{kind} {guest['vmid']}",
        name=f"{guest['name']} ({kind} {guest['vmid']})",
        via_device=(DOMAIN, f"{rt.service_tag}_pve_{rt.pve.node}"),
    )


class DellEntity(CoordinatorEntity[DataUpdateCoordinator[dict[str, Any]]]):
    """Entité rattachée à un coordinateur et à un appareil."""

    _attr_has_entity_name = True

    def __init__(
        self,
        rt: DellRuntimeData,
        coordinator: DataUpdateCoordinator[dict[str, Any]],
        key: str,
        device: DeviceInfo,
        translation_key: str | None = None,
        placeholders: dict[str, str] | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.rt = rt
        self._attr_unique_id = f"{rt.service_tag}_{key}"
        self._attr_device_info = device
        if translation_key:
            self._attr_translation_key = translation_key
        if placeholders:
            self._attr_translation_placeholders = placeholders
        if name:
            self._attr_name = name
