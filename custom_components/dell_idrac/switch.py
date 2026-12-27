"""Interrupteurs : alimentation, LED d'identification, ventilos manuels, VMs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DellConfigEntry
from .api.proxmox import ProxmoxError
from .api.redfish import IdracError
from .coordinator import DellRuntimeData
from .entity import DellEntity, guest_device, server_device

PARALLEL_UPDATES = 1


class ServerPowerSwitch(DellEntity, SwitchEntity):
    """Marche = « On », arrêt = arrêt propre de l'OS (GracefulShutdown)."""

    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_icon = "mdi:power"

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "power_switch", server_device(rt), "server_power_switch")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data["system"].get("power_state") == "On"

    async def _reset(self, kind: str) -> None:
        try:
            await self.rt.idrac.reset(kind)
        except IdracError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._reset("On")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._reset("GracefulShutdown")


class IdentifyLedSwitch(DellEntity, SwitchEntity):
    _attr_icon = "mdi:led-on"

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "identify_led", server_device(rt), "identify_led")

    @property
    def is_on(self) -> bool | None:
        led = self.coordinator.data["system"].get("indicator_led")
        return None if led is None else led in ("Lit", "Blinking")

    async def _set(self, on: bool) -> None:
        try:
            await self.rt.idrac.set_indicator_led(on)
        except IdracError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


class FanManualSwitch(DellEntity, SwitchEntity):
    """Activé = vitesse fixée par HA, désactivé = contrôle automatique Dell."""

    _attr_icon = "mdi:fan-alert"

    def __init__(self, rt: DellRuntimeData) -> None:
        super().__init__(rt, rt.fast, "fan_manual", server_device(rt), "fan_manual")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.rt.controller.async_add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self.rt.controller.fan_manual

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"speed_percent": self.rt.controller.fan_speed}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.rt.controller.async_set_fan_manual(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.rt.controller.async_set_fan_manual(False)


class GuestSwitch(DellEntity, SwitchEntity):
    """Démarre / arrête proprement une VM ou un conteneur."""

    _attr_icon = "mdi:server"

    def __init__(self, rt: DellRuntimeData, key: str, guest: dict[str, Any]) -> None:
        assert rt.pve is not None
        super().__init__(
            rt, rt.pve, f"pve_{rt.pve.node}_{key}_power", guest_device(rt, key, guest), "guest_power"
        )
        self._key = key

    @property
    def guest(self) -> dict[str, Any] | None:
        return (self.coordinator.data or {}).get("guests", {}).get(self._key)

    @property
    def available(self) -> bool:
        return super().available and self.guest is not None

    @property
    def is_on(self) -> bool | None:
        g = self.guest
        return g["status"] == "running" if g else None

    async def _action(self, action: str) -> None:
        g = self.guest
        if not g:
            raise HomeAssistantError("VM introuvable")
        try:
            await self.rt.proxmox.guest_action(self.rt.pve.node, g["type"], g["vmid"], action)  # type: ignore[union-attr]
        except ProxmoxError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._action("start")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._action("shutdown")


async def async_setup_entry(
    hass: HomeAssistant, entry: DellConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    rt = entry.runtime_data
    entities: list[SwitchEntity] = [ServerPowerSwitch(rt), IdentifyLedSwitch(rt)]
    if rt.ipmi:
        entities.append(FanManualSwitch(rt))
    async_add_entities(entities)

    if rt.pve:
        known: set[str] = set()

        @callback
        def _discover() -> None:
            new = []
            for key, g in (rt.pve.data or {}).get("guests", {}).items():  # type: ignore[union-attr]
                if key not in known:
                    known.add(key)
                    new.append(GuestSwitch(rt, key, g))
            if new:
                async_add_entities(new)

        _discover()
        entry.async_on_unload(rt.pve.async_add_listener(_discover))
