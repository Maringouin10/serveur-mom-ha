"""Client Redfish asynchrone pour iDRAC8 (firmware 2.60+).

Toutes les méthodes « publiques » renvoient des dictionnaires déjà normalisés,
pour que les entités Home Assistant n'aient pas à connaître le format Redfish.
L'iDRAC8 est lent et supporte mal les requêtes parallèles : on limite la
concurrence et on réutilise une session X-Auth-Token.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

SYSTEM = "/redfish/v1/Systems/System.Embedded.1"
CHASSIS = "/redfish/v1/Chassis/System.Embedded.1"
MANAGER = "/redfish/v1/Managers/iDRAC.Embedded.1"

TIMEOUT = aiohttp.ClientTimeout(total=45)


class IdracError(Exception):
    """Erreur générique iDRAC."""


class IdracAuthError(IdracError):
    """Identifiants refusés."""


class IdracConnectionError(IdracError):
    """iDRAC injoignable."""


class IdracNotSupported(IdracError):
    """Ressource absente sur ce firmware (404/405/501)."""


def _health(obj: dict[str, Any] | None) -> str | None:
    if not obj:
        return None
    status = obj.get("Status") or {}
    return status.get("HealthRollup") or status.get("Health")


def _state(obj: dict[str, Any] | None) -> str | None:
    if not obj:
        return None
    return (obj.get("Status") or {}).get("State")


def _links(collection: dict[str, Any] | None) -> list[str]:
    if not collection:
        return []
    return [m["@odata.id"] for m in collection.get("Members", []) if "@odata.id" in m]


def slug(value: str) -> str:
    """Identifiant stable à partir d'un MemberId Redfish."""
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


class IdracClient:
    """Accès Redfish à un iDRAC."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
        verify_ssl: bool = False,
    ) -> None:
        self._session = session
        self.host = host
        self._base = f"https://{host}"
        self._username = username
        self._password = password
        self._ssl: bool | None = None if verify_ssl else False
        self._token: str | None = None
        self._session_uri: str | None = None
        self._use_basic = False
        self._lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(2)

    # ------------------------------------------------------------------ HTTP
    async def _login(self) -> None:
        """Ouvre une session Redfish (plus rapide que Basic Auth à chaque appel)."""
        async with self._lock:
            if self._token or self._use_basic:
                return
            try:
                async with self._session.post(
                    f"{self._base}/redfish/v1/SessionService/Sessions",
                    json={"UserName": self._username, "Password": self._password},
                    ssl=self._ssl,
                    timeout=TIMEOUT,
                ) as resp:
                    if resp.status == 401:
                        raise IdracAuthError("Identifiants iDRAC refusés")
                    if resp.status in (200, 201) and resp.headers.get("X-Auth-Token"):
                        self._token = resp.headers["X-Auth-Token"]
                        self._session_uri = resp.headers.get("Location")
                        return
                    _LOGGER.debug("Session Redfish impossible (%s), Basic Auth", resp.status)
                    self._use_basic = True
            except (aiohttp.ClientError, TimeoutError) as err:
                raise IdracConnectionError(f"iDRAC injoignable : {err}") from err

    async def logout(self) -> None:
        """Ferme la session (l'iDRAC8 n'accepte que quelques sessions simultanées)."""
        if not self._token or not self._session_uri:
            return
        uri = self._session_uri
        if uri.startswith("/"):
            uri = self._base + uri
        try:
            async with self._session.delete(
                uri, headers={"X-Auth-Token": self._token}, ssl=self._ssl, timeout=TIMEOUT
            ):
                pass
        except (aiohttp.ClientError, TimeoutError):
            pass
        self._token = None
        self._session_uri = None

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None, retry: bool = True
    ) -> dict[str, Any]:
        await self._login()
        headers = {"Accept": "application/json"}
        auth = None
        if self._token:
            headers["X-Auth-Token"] = self._token
        else:
            auth = aiohttp.BasicAuth(self._username, self._password)
        url = path if path.startswith("http") else self._base + path
        async with self._sem:
            try:
                async with self._session.request(
                    method,
                    url,
                    json=payload,
                    headers=headers,
                    auth=auth,
                    ssl=self._ssl,
                    timeout=TIMEOUT,
                ) as resp:
                    if resp.status == 401:
                        if retry and self._token:
                            self._token = None  # session expirée : on se reconnecte
                            return await self._request(method, path, payload, retry=False)
                        raise IdracAuthError("Identifiants iDRAC refusés")
                    if resp.status in (404, 405, 501):
                        raise IdracNotSupported(f"{method} {path} : {resp.status}")
                    if resp.status >= 400:
                        text = await resp.text()
                        raise IdracError(f"{method} {path} : {resp.status} {text[:300]}")
                    text = await resp.text()
                    if not text.strip():
                        return {}
                    try:
                        return json.loads(text)
                    except ValueError:
                        return {}
            except (aiohttp.ClientError, TimeoutError) as err:
                raise IdracConnectionError(f"iDRAC injoignable : {err}") from err

    async def get(self, path: str) -> dict[str, Any]:
        return await self._request("GET", path)

    async def get_optional(self, path: str) -> dict[str, Any] | None:
        """GET qui renvoie None si la ressource n'existe pas sur ce firmware."""
        try:
            return await self.get(path)
        except IdracNotSupported:
            return None
        except IdracError as err:
            if isinstance(err, (IdracAuthError, IdracConnectionError)):
                raise
            _LOGGER.debug("Ressource ignorée %s : %s", path, err)
            return None

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", path, payload)

    async def patch(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PATCH", path, payload)

    async def _members(self, path: str) -> list[dict[str, Any]]:
        coll = await self.get_optional(path)
        out = []
        for link in _links(coll):
            item = await self.get_optional(link)
            if item:
                out.append(item)
        return out

    # ------------------------------------------------------------- Lecture
    async def get_identity(self) -> dict[str, Any]:
        """Infos minimales pour le config flow (lève une erreur si KO)."""
        sys = await self.get(SYSTEM)
        return {
            "service_tag": sys.get("SKU") or sys.get("SerialNumber") or sys.get("Id"),
            "model": sys.get("Model"),
            "hostname": sys.get("HostName"),
        }

    async def get_fast(self) -> dict[str, Any]:
        """Données qui bougent : état, énergie, températures, ventilateurs."""
        sys, power, thermal = await asyncio.gather(
            self.get(SYSTEM), self.get_optional(f"{CHASSIS}/Power"), self.get_optional(f"{CHASSIS}/Thermal")
        )
        return {
            "system": self._parse_system(sys),
            "power": self._parse_power(power or {}),
            "thermal": self._parse_thermal(thermal or {}),
        }

    @staticmethod
    def _parse_system(sys: dict[str, Any]) -> dict[str, Any]:
        reset = (sys.get("Actions") or {}).get("#ComputerSystem.Reset") or {}
        boot = sys.get("Boot") or {}
        proc = sys.get("ProcessorSummary") or {}
        mem = sys.get("MemorySummary") or {}
        return {
            "power_state": sys.get("PowerState"),
            "health": _health(sys),
            "indicator_led": sys.get("IndicatorLED"),
            "hostname": sys.get("HostName"),
            "model": sys.get("Model"),
            "manufacturer": sys.get("Manufacturer"),
            "service_tag": sys.get("SKU"),
            "serial": sys.get("SerialNumber"),
            "asset_tag": sys.get("AssetTag"),
            "bios_version": sys.get("BiosVersion"),
            "uuid": sys.get("UUID"),
            "cpu_count": proc.get("Count"),
            "cpu_model": proc.get("Model"),
            "cpu_health": _health(proc),
            "memory_gib": mem.get("TotalSystemMemoryGiB"),
            "memory_health": _health(mem),
            "boot_override_target": boot.get("BootSourceOverrideTarget"),
            "boot_override_enabled": boot.get("BootSourceOverrideEnabled"),
            "boot_targets": boot.get("BootSourceOverrideTarget@Redfish.AllowableValues", []),
            "reset_types": reset.get("ResetType@Redfish.AllowableValues", []),
        }

    @staticmethod
    def _parse_power(power: dict[str, Any]) -> dict[str, Any]:
        ctrl = (power.get("PowerControl") or [{}])[0]
        metrics = ctrl.get("PowerMetrics") or {}
        limit = ctrl.get("PowerLimit") or {}
        psus: dict[str, Any] = {}
        for idx, psu in enumerate(power.get("PowerSupplies") or [], start=1):
            key = slug(psu.get("MemberId") or f"psu{idx}")
            in_w = psu.get("PowerInputWatts")
            out_w = psu.get("LastPowerOutputWatts") or psu.get("PowerOutputWatts")
            volts = psu.get("LineInputVoltage")
            watts = in_w if in_w is not None else out_w
            amps = round(watts / volts, 2) if watts and volts else None
            psus[key] = {
                "name": (psu.get("Name") or f"PSU {idx}").replace(" Status", ""),
                "index": idx,
                "input_watts": in_w,
                "output_watts": out_w,
                "voltage": volts,
                "current": amps,
                "capacity": psu.get("PowerCapacityWatts"),
                "health": _health(psu),
                "state": _state(psu),
                "model": psu.get("Model"),
                "serial": psu.get("SerialNumber"),
                "firmware": psu.get("FirmwareVersion"),
                "part_number": psu.get("PartNumber"),
            }
        voltages = {
            v.get("Name"): v.get("ReadingVolts") if v.get("ReadingVolts") is not None else _health(v)
            for v in power.get("Voltages") or []
            if v.get("Name")
        }
        redundancy = (power.get("Redundancy") or [{}])
        return {
            "consumed": ctrl.get("PowerConsumedWatts"),
            "capacity": ctrl.get("PowerCapacityWatts"),
            "min": metrics.get("MinConsumedWatts"),
            "max": metrics.get("MaxConsumedWatts"),
            "avg": metrics.get("AverageConsumedWatts"),
            "interval_min": metrics.get("IntervalInMin"),
            "limit": limit.get("LimitInWatts"),
            "psus": psus,
            "voltages": voltages,
            "redundancy": _health(redundancy[0]) if redundancy else None,
        }

    @staticmethod
    def _parse_thermal(thermal: dict[str, Any]) -> dict[str, Any]:
        temps: dict[str, Any] = {}
        for t in thermal.get("Temperatures") or []:
            if t.get("ReadingCelsius") is None or _state(t) == "Absent":
                continue
            name = t.get("Name") or t.get("MemberId")
            temps[slug(t.get("MemberId") or name)] = {
                "name": name,
                "value": t.get("ReadingCelsius"),
                "health": _health(t),
                "upper_warning": t.get("UpperThresholdNonCritical"),
                "upper_critical": t.get("UpperThresholdCritical"),
                "context": t.get("PhysicalContext"),
            }
        fans: dict[str, Any] = {}
        for f in thermal.get("Fans") or []:
            if f.get("Reading") is None or _state(f) == "Absent":
                continue
            name = f.get("FanName") or f.get("Name") or f.get("MemberId")
            fans[slug(f.get("MemberId") or name)] = {
                "name": name,
                "rpm": f.get("Reading"),
                "health": _health(f),
                "lower_critical": f.get("LowerThresholdCritical"),
            }
        redundancy = thermal.get("Redundancy") or [{}]
        return {
            "temps": temps,
            "fans": fans,
            "redundancy": _health(redundancy[0]) if redundancy else None,
        }

    async def get_slow(self) -> dict[str, Any]:
        """Inventaire et journaux : rafraîchis rarement."""
        manager = await self.get_optional(MANAGER) or {}
        data: dict[str, Any] = {
            "manager": {
                "firmware": manager.get("FirmwareVersion"),
                "model": manager.get("Model"),
                "health": _health(manager),
            },
            "processors": await self._processors(),
            "memory": await self._memory(),
            "nics": await self._nics(),
            "firmware": await self._firmware(),
            "sel": await self._sel(),
            "lclog": await self._lclog(),
            "lcd": await self._lcd_attributes(),
        }
        data["drives"], data["volumes"], data["controllers"] = await self._storage()
        return data

    async def _processors(self) -> dict[str, Any]:
        out = {}
        for p in await self._members(f"{SYSTEM}/Processors"):
            if _state(p) == "Absent":
                continue
            out[slug(p.get("Id", "cpu"))] = {
                "name": p.get("Socket") or p.get("Id"),
                "model": p.get("Model"),
                "manufacturer": p.get("Manufacturer"),
                "cores": p.get("TotalCores"),
                "threads": p.get("TotalThreads"),
                "max_speed_mhz": p.get("MaxSpeedMHz"),
                "health": _health(p),
            }
        return out

    async def _memory(self) -> dict[str, Any]:
        out = {}
        for m in await self._members(f"{SYSTEM}/Memory"):
            if _state(m) == "Absent" or not m.get("CapacityMiB"):
                continue
            out[slug(m.get("Id", "dimm"))] = {
                "name": m.get("DeviceLocator") or m.get("Name") or m.get("Id"),
                "size_gib": round(m["CapacityMiB"] / 1024, 1),
                "speed_mhz": m.get("OperatingSpeedMhz"),
                "type": m.get("MemoryDeviceType"),
                "manufacturer": m.get("Manufacturer"),
                "part_number": (m.get("PartNumber") or "").strip(),
                "serial": m.get("SerialNumber"),
                "health": _health(m),
            }
        return out

    async def _nics(self) -> dict[str, Any]:
        out = {}
        for n in await self._members(f"{SYSTEM}/EthernetInterfaces"):
            out[slug(n.get("Id", "nic"))] = {
                "name": n.get("Id"),
                "description": n.get("Description"),
                "mac": n.get("MACAddress") or n.get("PermanentMACAddress"),
                "link": n.get("LinkStatus"),
                "speed_mbps": n.get("SpeedMbps"),
                "health": _health(n),
                "state": _state(n),
            }
        return out

    async def _firmware(self) -> list[dict[str, Any]]:
        coll = await self.get_optional("/redfish/v1/UpdateService/FirmwareInventory")
        out = []
        for link in _links(coll):
            if "Previous" in link or "Available" in link:
                continue
            item = await self.get_optional(link)
            if item:
                out.append({"name": item.get("Name"), "version": item.get("Version")})
        return sorted(out, key=lambda x: x["name"] or "")

    async def _log(self, paths: list[str], limit: int) -> list[dict[str, Any]]:
        for path in paths:
            coll = await self.get_optional(path)
            if coll is None:
                continue
            entries = [
                {
                    "id": e.get("Id"),
                    "created": e.get("Created"),
                    "severity": e.get("Severity"),
                    "message": (e.get("Message") or "").strip(),
                    "message_id": e.get("MessageId"),
                }
                for e in coll.get("Members", [])
                if isinstance(e, dict) and e.get("Message")
            ]
            entries.sort(key=lambda e: e["created"] or "", reverse=True)
            return entries[:limit]
        return []

    async def _sel(self) -> list[dict[str, Any]]:
        return await self._log(
            [f"{MANAGER}/LogServices/Sel/Entries", f"{MANAGER}/Logs/Sel"], 15
        )

    async def _lclog(self) -> list[dict[str, Any]]:
        return await self._log(
            [f"{MANAGER}/LogServices/Lclog/Entries", f"{MANAGER}/Logs/Lclog"], 15
        )

    async def _lcd_attributes(self) -> dict[str, Any]:
        attrs = await self.get_optional(f"{MANAGER}/Attributes")
        values = (attrs or {}).get("Attributes") or {}
        return {k: v for k, v in values.items() if k.startswith("LCD.")}

    async def _storage(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Disques et volumes RAID.

        Gère le schéma iDRAC9 (/Storage/{id} avec Drives) et le schéma plus
        ancien de l'iDRAC8 (/Storage/Controllers/... avec Devices).
        """
        drives: dict[str, Any] = {}
        volumes: dict[str, Any] = {}
        controllers: dict[str, Any] = {}
        root = await self.get_optional(f"{SYSTEM}/Storage")
        candidates: list[dict[str, Any]] = []
        for link in _links(root):
            item = await self.get_optional(link)
            if not item:
                continue
            if "Members" in item:  # sous-collection (iDRAC8 : Storage/Controllers)
                for sub in _links(item):
                    ctrl = await self.get_optional(sub)
                    if ctrl:
                        candidates.append(ctrl)
            else:
                candidates.append(item)
        if not candidates:
            candidates = await self._members(f"{SYSTEM}/SimpleStorage")

        for ctrl in candidates:
            cid = ctrl.get("Id", "ctrl")
            sc = (ctrl.get("StorageControllers") or [{}])[0]
            controllers[slug(cid)] = {
                "name": sc.get("Name") or ctrl.get("Name") or cid,
                "firmware": sc.get("FirmwareVersion"),
                "health": _health(ctrl),
            }
            for dlink in ctrl.get("Drives") or []:
                d = await self.get_optional(dlink["@odata.id"])
                if d:
                    drives[slug(d.get("Id", dlink["@odata.id"]))] = self._parse_drive(d, cid)
            for dev in ctrl.get("Devices") or []:
                did = slug(f"{cid}_{dev.get('Name', len(drives))}")
                drives[did] = self._parse_drive(dev, cid)
            vol_link = (ctrl.get("Volumes") or {}).get("@odata.id")
            if vol_link:
                for v in await self._members(vol_link):
                    volumes[slug(v.get("Id", "vol"))] = {
                        "name": v.get("Name") or v.get("Id"),
                        "raid": v.get("VolumeType") or v.get("RAIDType"),
                        "size_gb": round(v["CapacityBytes"] / 1e9, 1) if v.get("CapacityBytes") else None,
                        "health": _health(v),
                        "state": _state(v),
                        "controller": cid,
                    }
        return drives, volumes, controllers

    @staticmethod
    def _parse_drive(d: dict[str, Any], controller: str) -> dict[str, Any]:
        cap = d.get("CapacityBytes")
        return {
            "name": d.get("Name") or d.get("Id"),
            "model": (d.get("Model") or "").strip(),
            "manufacturer": d.get("Manufacturer"),
            "serial": d.get("SerialNumber"),
            "firmware": d.get("Revision"),
            "media": d.get("MediaType"),
            "protocol": d.get("Protocol"),
            "size_gb": round(cap / 1e9, 1) if cap else None,
            "health": _health(d),
            "state": _state(d),
            "failure_predicted": d.get("FailurePredicted"),
            "life_left": d.get("PredictedMediaLifeLeftPercent"),
            "speed_gbs": d.get("NegotiatedSpeedGbs") or d.get("CapableSpeedGbs"),
            "controller": controller,
        }

    # -------------------------------------------------------------- Actions
    async def reset(self, reset_type: str) -> None:
        await self.post(f"{SYSTEM}/Actions/ComputerSystem.Reset", {"ResetType": reset_type})

    async def set_indicator_led(self, on: bool) -> None:
        await self.patch(SYSTEM, {"IndicatorLED": "Blinking" if on else "Off"})

    async def set_boot_override(self, target: str) -> None:
        enabled = "Disabled" if target == "None" else "Once"
        await self.patch(
            SYSTEM,
            {"Boot": {"BootSourceOverrideTarget": target, "BootSourceOverrideEnabled": enabled}},
        )

    async def reset_idrac(self) -> None:
        await self.post(f"{MANAGER}/Actions/Manager.Reset", {"ResetType": "GracefulRestart"})

    async def clear_sel(self) -> None:
        await self.post(f"{MANAGER}/LogServices/Sel/Actions/LogService.ClearLog", {})

    async def set_lcd_user_string(self, text: str) -> None:
        await self.patch(
            f"{MANAGER}/Attributes",
            {"Attributes": {"LCD.1.Configuration": "User Defined", "LCD.1.UserDefinedString": text}},
        )

    async def set_lcd_configuration(self, value: str) -> None:
        await self.patch(f"{MANAGER}/Attributes", {"Attributes": {"LCD.1.Configuration": value}})
