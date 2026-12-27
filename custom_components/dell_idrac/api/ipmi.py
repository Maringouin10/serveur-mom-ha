"""IPMI sur LAN (librairie Python pure pyghmi, compatible HAOS).

Sert à ce que Redfish ne sait pas faire sur un R630 :
- pilotage manuel des ventilateurs (commandes OEM Dell 0x30 0x30) ;
- texte de l'écran LCD si l'attribut Redfish n'est pas accepté ;
- cycle d'alimentation et vidage du SEL en secours.

pyghmi est bloquant : chaque appel passe par l'executor de Home Assistant.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Paramètres « System Info » OEM Dell (cf. ipmitool delloem)
LCD_STRING_SELECTOR = 0xC1
LCD_CONFIG_SELECTOR = 0xC2
LCD_CONFIG_USER = 0x00
LCD_CONFIG_DEFAULT = 0x01
LCD_CONFIG_NONE = 0x02


class IpmiError(Exception):
    """Erreur IPMI."""


class IpmiClient:
    """Petite surcouche synchrone autour de pyghmi, appelée via l'executor."""

    def __init__(self, hass: Any, host: str, username: str, password: str, port: int = 623) -> None:
        self._hass = hass
        self._host = host
        self._username = username
        self._password = password
        self._port = port
        self._cmd: Any = None
        self._lock = threading.Lock()

    def _command(self) -> Any:
        if self._cmd is None:
            from pyghmi.ipmi import command  # import tardif : lourd

            self._cmd = command.Command(
                bmc=self._host,
                userid=self._username,
                password=self._password,
                port=self._port,
                keepalive=False,
            )
        return self._cmd

    def _raw(self, netfn: int, cmd: int, data: list[int]) -> list[int]:
        with self._lock:
            for attempt in range(2):
                try:
                    rsp = self._command().raw_command(netfn=netfn, command=cmd, data=data)
                except Exception as err:  # noqa: BLE001 - pyghmi lève des types variés
                    self._cmd = None  # session morte : on la recrée
                    if attempt:
                        raise IpmiError(str(err)) from err
                    continue
                if "error" in rsp:
                    raise IpmiError(f"IPMI {netfn:#x}/{cmd:#x} : {rsp['error']}")
                return list(rsp.get("data", []))
        return []

    async def _run(self, func: Any, *args: Any) -> Any:
        return await self._hass.async_add_executor_job(func, *args)

    async def raw(self, netfn: int, cmd: int, data: list[int]) -> list[int]:
        return await self._run(self._raw, netfn, cmd, data)

    # ------------------------------------------------------------ Ventilos
    async def fan_manual(self) -> None:
        """Désactive le contrôle automatique Dell."""
        await self.raw(0x30, 0x30, [0x01, 0x00])

    async def fan_auto(self) -> None:
        """Rend la main au contrôle automatique Dell."""
        await self.raw(0x30, 0x30, [0x01, 0x01])

    async def fan_speed(self, percent: int) -> None:
        """Vitesse de tous les ventilateurs, en % (mode manuel requis)."""
        percent = max(0, min(100, int(percent)))
        await self.raw(0x30, 0x30, [0x02, 0xFF, percent])

    # ----------------------------------------------------------------- LCD
    async def lcd_set_text(self, text: str) -> None:
        """Écrit le texte utilisateur puis affiche le mode « User Defined »."""
        data = text.encode("ascii", "replace")[:62]
        # Bloc 0 : sélecteur, n° de bloc, encodage ASCII, longueur totale, 14 car.
        blocks = [[LCD_STRING_SELECTOR, 0x00, 0x00, len(data), *data[:14]]]
        rest = data[14:]
        n = 1
        while rest:
            blocks.append([LCD_STRING_SELECTOR, n, *rest[:16]])
            rest = rest[16:]
            n += 1
        for block in blocks:
            await self.raw(0x06, 0x58, block)
        await self.lcd_set_config(LCD_CONFIG_USER)

    async def lcd_set_config(self, mode: int) -> None:
        await self.raw(0x06, 0x58, [LCD_CONFIG_SELECTOR, mode])

    # ----------------------------------------------------------- Secours
    async def power_cycle(self) -> None:
        await self.raw(0x00, 0x02, [0x02])  # Chassis Control : power cycle

    def _clear_sel(self) -> None:
        with self._lock:
            for _ in self._command().get_event_log(clear=True):
                pass

    async def clear_sel(self) -> None:
        try:
            await self._run(self._clear_sel)
        except IpmiError:
            raise
        except Exception as err:  # noqa: BLE001
            self._cmd = None
            raise IpmiError(str(err)) from err

    async def test(self) -> None:
        """Vérifie que l'IPMI sur LAN répond (Get Device ID)."""
        await self.raw(0x06, 0x01, [])

    async def close(self) -> None:
        self._cmd = None
        await asyncio.sleep(0)
