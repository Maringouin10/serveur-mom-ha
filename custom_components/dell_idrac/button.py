"""Boutons : actions d'alimentation, maintenance iDRAC, actions VM."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DellConfigEntry
from .api.ipmi import IpmiError
from .api.proxmox import ProxmoxError
from .api.redfish import IdracError, IdracNotSupported
from .coordinator import DellRuntimeData
from .entity import DellEntity, guest_device, server_device

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 1


async def _power_cycle(rt: DellRuntimeData) -> None:
    if "PowerCycle" in (rt.fast.data["system"].get("reset_types") or []):
        await rt.idrac.reset("PowerCycle")
    elif rt.ipmi:
        await rt.ipmi.power_cycle()
    else:
        raise HomeAssistantError("Cycle d'alimentation non supporté sans IPMI")


async def _clear_sel(rt: DellRuntimeData) -> None:
    try:
        await rt.idrac.clear_sel()
    except IdracNotSupported:
        if not rt.ipmi:
            raise
        await rt.ipmi.clear_sel()
    await rt.slow.async_request_refresh()


@dataclass(frozen=True, kw_only=True)
class DellButtonDescription(ButtonEntityDescription):
    press_fn: Callable[[DellRuntimeData], Awaitable[Any]]


BUTTONS: tuple[DellButtonDescription, ...] = (
    DellButtonDescription(key="power_on", translation_key="power_on", icon="mdi:power-on",
                          press_fn=lambda rt: rt.idrac.reset("On")),
    DellButtonDescription(key="graceful_shutdown", translation_key="graceful_shutdown", icon="mdi:power",
                          press_fn=lambda rt: rt.idrac.reset("GracefulShutdown")),
    DellButtonDescription(key="force_off", translation_key="force_off", icon="mdi:power-off",
                          press_fn=lambda rt: rt.idrac.reset("ForceOff")),
    DellButtonDescription(key="graceful_restart", translation_key="graceful_restart",
                          device_class=ButtonDeviceClass.RESTART,
                          press_fn=lambda rt: rt.idrac.reset("GracefulRestart")),
    DellButtonDescription(key="force_restart", translation_key="force_restart", icon="mdi:restart-alert",
                          press_fn=lambda rt: rt.idrac.reset("ForceRestart")),
    DellButtonDescription(key="power_cycle", translation_key="power_cycle", icon="mdi:power-cycle",
                          press_fn=_power_cycle),
    DellButtonDescription(key="nmi", translation_key="nmi", icon="mdi:alert-octagon",
                          entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False,
                          press_fn=lambda rt: rt.idrac.reset("Nmi")),
    DellButtonDescription(key="clear_sel", translation_key="clear_sel", icon="mdi:notification-clear-all",
                          entity_category=EntityCategory.CONFIG, press_fn=_clear_sel),
    DellButtonDescription(key="reset_idrac", translation_key="reset_idrac", icon="mdi:restart",
                          entity_category=EntityCategory.CONFIG,
                          press_fn=lambda rt: rt.idrac.reset_idrac()),
    DellButtonDescription(key="refresh", translation_key="refresh", icon="mdi:refresh",
                          entity_category=EntityCategory.DIAGNOSTIC,
                          press_fn=lambda rt: rt.slow.async_request_refresh()),
)


class DellButton(DellEntity, ButtonEntity):
    entity_description: DellButtonDescription

    def __init__(self, rt: DellRuntimeData, description: DellButtonDescription) -> None:
        super().__init__(rt, rt.fast, f"button_{description.key}", server_device(rt))
        self.entity_description = description

    async def async_press(self) -> None:
        try:
            await self.entity_description.press_fn(self.rt)
        except (IdracError, IpmiError) as err:
            raise HomeAssistantError(f"{self.entity_description.key} : {err}") from err
        await self.rt.fast.async_request_refresh()


class GuestButton(DellEntity, ButtonEntity):
    def __init__(self, rt: DellRuntimeData, key: str, guest: dict[str, Any], action: str) -> None:
        assert rt.pve is not None
        super().__init__(
            rt, rt.pve, f"pve_{rt.pve.node}_{key}_{action}", guest_device(rt, key, guest), f"guest_{action}"
        )
        self._key = key
        self._action = action
        if action == "reboot":
            self._attr_device_class = ButtonDeviceClass.RESTART
        else:
            self._attr_icon = "mdi:stop-circle"

    @property
    def available(self) -> bool:
        return super().available and self._key in (self.coordinator.data or {}).get("guests", {})

    async def async_press(self) -> None:
        g = self.coordinator.data["guests"][self._key]
        try:
            await self.rt.proxmox.guest_action(self.rt.pve.node, g["type"], g["vmid"], self._action)  # type: ignore[union-attr]
        except ProxmoxError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    rt = entry.runtime_data
    async_add_entities(DellButton(rt, d) for d in BUTTONS)

    if rt.pve:
        known: set[str] = set()

        @callback
        def _discover() -> None:
            new = []
            for key, g in (rt.pve.data or {}).get("guests", {}).items():  # type: ignore[union-attr]
                if key not in known:
                    known.add(key)
                    new += [GuestButton(rt, key, g, "reboot"), GuestButton(rt, key, g, "stop")]
            if new:
                async_add_entities(new)

        _discover()
        entry.async_on_unload(rt.pve.async_add_listener(_discover))
