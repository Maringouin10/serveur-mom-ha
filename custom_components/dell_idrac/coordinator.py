"""Coordinateurs de mise à jour et contrôleur (écran LCD, ventilateurs)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import Any
import unicodedata

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api.ipmi import LCD_CONFIG_DEFAULT, LCD_CONFIG_NONE, IpmiClient, IpmiError
from .api.proxmox import ProxmoxAuthError, ProxmoxClient, ProxmoxError
from .api.redfish import IdracAuthError, IdracClient, IdracError
from .const import (
    DEFAULT_FAN_SAFETY_TEMP,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SLOW_INTERVAL,
    DOMAIN,
    EVENT_FAN_SAFETY,
    LCD_MAX_LEN,
    LCD_MODE_CPU_TEMP,
    LCD_MODE_CUSTOM,
    LCD_MODE_DEFAULT,
    LCD_MODE_HOSTNAME,
    LCD_MODE_INLET,
    LCD_MODE_OFF,
    LCD_MODE_POWER,
    LCD_MODE_POWER_TEMP,
    LCD_MODE_PVE_CPU,
    LCD_MODE_PVE_VMS,
    LCD_MODE_SERVICE_TAG,
    OPT_FAN_SAFETY,
    OPT_FAN_SAFETY_TEMP,
    OPT_SCAN_INTERVAL,
    OPT_SLOW_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


class IdracFastCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """État, énergie, températures, ventilateurs (toutes les 30 s par défaut)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: IdracClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} iDRAC (rapide)",
            update_interval=timedelta(
                seconds=entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.get_fast()
        except IdracAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except IdracError as err:
            raise UpdateFailed(str(err)) from err


class IdracSlowCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Inventaire, firmwares, disques, journaux (toutes les 10 min par défaut)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: IdracClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} iDRAC (inventaire)",
            update_interval=timedelta(
                seconds=entry.options.get(OPT_SLOW_INTERVAL, DEFAULT_SLOW_INTERVAL)
            ),
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.get_slow()
        except IdracAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except IdracError as err:
            raise UpdateFailed(str(err)) from err


class ProxmoxCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Hôte Proxmox, VMs, conteneurs et stockages."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: ProxmoxClient, node: str
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} Proxmox",
            update_interval=timedelta(
                seconds=entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.node = node

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.get_data(self.node)
        except ProxmoxAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ProxmoxError as err:
            raise UpdateFailed(str(err)) from err


def max_cpu_temp(fast: dict[str, Any] | None) -> float | None:
    """Température CPU la plus haute (ou température d'entrée à défaut)."""
    temps = ((fast or {}).get("thermal") or {}).get("temps") or {}
    cpu = [t["value"] for t in temps.values() if str(t["name"]).upper().startswith("CPU")]
    if cpu:
        return max(cpu)
    inlet = [t["value"] for t in temps.values() if "inlet" in str(t["name"]).lower()]
    return max(inlet) if inlet else None


def inlet_temp(fast: dict[str, Any] | None) -> float | None:
    temps = ((fast or {}).get("thermal") or {}).get("temps") or {}
    for t in temps.values():
        if "inlet" in str(t["name"]).lower():
            return t["value"]
    return None


def to_lcd_ascii(text: str) -> str:
    """L'écran n'affiche que l'ASCII : « Été à 25°C » devient « Ete a 25C »."""
    text = text.replace("°", "")
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "".join(c for c in ascii_text if 32 <= ord(c) < 127)[:LCD_MAX_LEN]


def _fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "--"
    return f"{round(value)}{unit}"


@dataclass
class Controller:
    """État piloté par HA : écran LCD et ventilateurs (persisté sur disque)."""

    hass: HomeAssistant
    entry: ConfigEntry
    idrac: IdracClient
    ipmi: IpmiClient | None
    fast: IdracFastCoordinator
    slow: IdracSlowCoordinator
    pve: ProxmoxCoordinator | None = None
    lcd_mode: str = LCD_MODE_DEFAULT
    lcd_text: str = ""
    fan_manual: bool = False
    fan_speed: int = 30
    last_lcd_pushed: str | None = None
    _redfish_lcd_ok: bool = True
    _listeners: list[CALLBACK_TYPE] = field(default_factory=list)
    _unsubs: list[Callable[[], None]] = field(default_factory=list)
    _store: Store | None = None

    # ------------------------------------------------------------- Cycle
    async def async_setup(self) -> None:
        self._store = Store(self.hass, STORAGE_VERSION, f"{DOMAIN}.{self.entry.entry_id}")
        saved = await self._store.async_load() or {}
        self.lcd_mode = saved.get("lcd_mode", LCD_MODE_DEFAULT)
        self.lcd_text = saved.get("lcd_text", "")
        self.fan_manual = saved.get("fan_manual", False) and self.ipmi is not None
        self.fan_speed = saved.get("fan_speed", 30)
        self._unsubs.append(self.fast.async_add_listener(self._on_fast_update))
        if self.pve:
            self._unsubs.append(self.pve.async_add_listener(self._on_pve_update))

    async def async_unload(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    def _save(self) -> None:
        if self._store:
            self._store.async_delay_save(
                lambda: {
                    "lcd_mode": self.lcd_mode,
                    "lcd_text": self.lcd_text,
                    "fan_manual": self.fan_manual,
                    "fan_speed": self.fan_speed,
                },
                2,
            )

    @callback
    def async_add_listener(self, cb: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(cb)

        def remove() -> None:
            self._listeners.remove(cb)

        return remove

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    @callback
    def _on_fast_update(self) -> None:
        if not self.fast.last_update_success:
            return
        self.hass.async_create_task(self._after_fast_update())

    @callback
    def _on_pve_update(self) -> None:
        if self.lcd_mode in (LCD_MODE_PVE_CPU, LCD_MODE_PVE_VMS):
            self.hass.async_create_task(self.async_refresh_lcd())

    async def _after_fast_update(self) -> None:
        await self._check_fan_safety()
        await self.async_refresh_lcd()

    # --------------------------------------------------------------- LCD
    def render_lcd(self) -> str | None:
        """Texte à afficher pour le mode courant (None = mode natif Dell)."""
        fast = self.fast.data or {}
        system = fast.get("system") or {}
        power = (fast.get("power") or {}).get("consumed")
        mode = self.lcd_mode
        if mode in (LCD_MODE_DEFAULT, LCD_MODE_OFF):
            return None
        if mode == LCD_MODE_CUSTOM:
            text = self.lcd_text
        elif mode == LCD_MODE_POWER:
            text = f"Conso {_fmt(power, ' W')}"
        elif mode == LCD_MODE_POWER_TEMP:
            text = f"{_fmt(power, 'W')} | {_fmt(inlet_temp(fast), 'C')}"
        elif mode == LCD_MODE_INLET:
            text = f"Temp entree {_fmt(inlet_temp(fast), 'C')}"
        elif mode == LCD_MODE_CPU_TEMP:
            temps = (fast.get("thermal") or {}).get("temps") or {}
            cpus = [
                _fmt(t["value"], "C")
                for t in sorted(temps.values(), key=lambda t: t["name"])
                if str(t["name"]).upper().startswith("CPU")
            ]
            text = "CPU " + " / ".join(cpus) if cpus else "CPU --"
        elif mode == LCD_MODE_HOSTNAME:
            text = system.get("hostname") or "--"
        elif mode == LCD_MODE_SERVICE_TAG:
            text = system.get("service_tag") or "--"
        elif mode in (LCD_MODE_PVE_CPU, LCD_MODE_PVE_VMS) and self.pve and self.pve.data:
            host = self.pve.data["host"]
            if mode == LCD_MODE_PVE_CPU:
                mem = (
                    round(host["mem_used"] / host["mem_total"] * 100)
                    if host.get("mem_total")
                    else None
                )
                text = f"CPU {_fmt(host['cpu'], '%')} RAM {_fmt(mem, '%')}"
            else:
                guests = self.pve.data["guests"].values()
                running = sum(1 for g in guests if g["status"] == "running")
                text = f"VM {running}/{len(guests)} actives"
        else:
            text = "--"
        return to_lcd_ascii(text)

    async def async_set_lcd_mode(self, mode: str) -> None:
        self.lcd_mode = mode
        self.last_lcd_pushed = None
        self._save()
        await self.async_refresh_lcd(force=True)
        self._notify()

    async def async_set_lcd_text(self, text: str, switch_to_custom: bool = True) -> None:
        self.lcd_text = text[:LCD_MAX_LEN]
        if switch_to_custom:
            self.lcd_mode = LCD_MODE_CUSTOM
        self.last_lcd_pushed = None
        self._save()
        await self.async_refresh_lcd(force=True)
        self._notify()

    async def async_refresh_lcd(self, force: bool = False) -> None:
        """Pousse le texte sur l'écran seulement s'il a changé."""
        try:
            if self.lcd_mode in (LCD_MODE_DEFAULT, LCD_MODE_OFF):
                if force or self.last_lcd_pushed != self.lcd_mode:
                    await self._lcd_native(self.lcd_mode)
                    self.last_lcd_pushed = self.lcd_mode
                return
            text = self.render_lcd()
            if text is None or (not force and text == self.last_lcd_pushed):
                return
            await self._lcd_push_text(text or " ")
            self.last_lcd_pushed = text
        except (IdracError, IpmiError) as err:
            if force:
                raise HomeAssistantError(f"Écran LCD : {err}") from err
            _LOGGER.warning("Mise à jour de l'écran LCD impossible : %s", err)

    async def _lcd_push_text(self, text: str) -> None:
        if self._redfish_lcd_ok:
            try:
                await self.idrac.set_lcd_user_string(text)
                return
            except IdracError as err:
                if self.ipmi is None:
                    raise
                _LOGGER.info("LCD via Redfish refusé (%s), passage en IPMI", err)
                self._redfish_lcd_ok = False
        if self.ipmi is None:
            raise IdracError("Ni Redfish ni IPMI ne permettent d'écrire sur l'écran")
        await self.ipmi.lcd_set_text(text)

    async def _lcd_native(self, mode: str) -> None:
        if self.ipmi is not None:
            await self.ipmi.lcd_set_config(
                LCD_CONFIG_NONE if mode == LCD_MODE_OFF else LCD_CONFIG_DEFAULT
            )
        else:
            await self.idrac.set_lcd_configuration("None" if mode == LCD_MODE_OFF else "Service Tag")

    # -------------------------------------------------------- Ventilateurs
    def _require_ipmi(self) -> IpmiClient:
        if self.ipmi is None:
            raise HomeAssistantError(
                "IPMI sur LAN désactivé : active-le dans l'iDRAC et dans les options de l'intégration"
            )
        return self.ipmi

    async def async_set_fan_manual(self, manual: bool) -> None:
        ipmi = self._require_ipmi()
        try:
            if manual:
                await ipmi.fan_manual()
                await ipmi.fan_speed(self.fan_speed)
            else:
                await ipmi.fan_auto()
        except IpmiError as err:
            raise HomeAssistantError(f"Ventilateurs : {err}") from err
        self.fan_manual = manual
        self._save()
        self._notify()

    async def async_set_fan_speed(self, percent: int) -> None:
        ipmi = self._require_ipmi()
        temp = max_cpu_temp(self.fast.data)
        if self._safety_enabled and temp is not None and temp >= self._safety_temp:
            raise HomeAssistantError(
                f"Refusé : CPU à {temp} °C, au-dessus du seuil de sécurité ({self._safety_temp} °C)"
            )
        try:
            await ipmi.fan_manual()
            await ipmi.fan_speed(percent)
        except IpmiError as err:
            raise HomeAssistantError(f"Ventilateurs : {err}") from err
        self.fan_speed = int(percent)
        self.fan_manual = True
        self._save()
        self._notify()

    @property
    def _safety_enabled(self) -> bool:
        return self.entry.options.get(OPT_FAN_SAFETY, True)

    @property
    def _safety_temp(self) -> float:
        return self.entry.options.get(OPT_FAN_SAFETY_TEMP, DEFAULT_FAN_SAFETY_TEMP)

    async def _check_fan_safety(self) -> None:
        if not (self.fan_manual and self.ipmi and self._safety_enabled):
            return
        temp = max_cpu_temp(self.fast.data)
        if temp is None or temp < self._safety_temp:
            return
        _LOGGER.warning(
            "Température %s °C >= %s °C : retour des ventilateurs en mode automatique",
            temp,
            self._safety_temp,
        )
        try:
            await self.ipmi.fan_auto()
        except IpmiError as err:
            _LOGGER.error("Impossible de repasser les ventilateurs en auto : %s", err)
            return
        self.fan_manual = False
        self._save()
        self._notify()
        self.hass.bus.async_fire(
            EVENT_FAN_SAFETY, {"temperature": temp, "threshold": self._safety_temp}
        )
        persistent_notification.async_create(
            self.hass,
            f"Température CPU à {temp} °C (seuil {self._safety_temp} °C). "
            "Les ventilateurs du serveur ont été remis en mode automatique Dell.",
            title="Dell iDRAC : sécurité ventilateurs",
            notification_id=f"{DOMAIN}_fan_safety_{self.entry.entry_id}",
        )


@dataclass
class DellRuntimeData:
    """Données partagées de l'entrée (entry.runtime_data)."""

    idrac: IdracClient
    ipmi: IpmiClient | None
    proxmox: ProxmoxClient | None
    fast: IdracFastCoordinator
    slow: IdracSlowCoordinator
    pve: ProxmoxCoordinator | None
    controller: Controller
    service_tag: str
