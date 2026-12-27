"""Client API Proxmox VE (authentification par jeton API)."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=20)


class ProxmoxError(Exception):
    """Erreur Proxmox."""


class ProxmoxAuthError(ProxmoxError):
    """Jeton refusé ou droits insuffisants."""


class ProxmoxConnectionError(ProxmoxError):
    """Proxmox injoignable."""


class ProxmoxClient:
    """Accès à l'API REST Proxmox."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        token_id: str,
        token_secret: str,
        verify_ssl: bool = False,
    ) -> None:
        self._session = session
        self._base = f"https://{host}:{port}/api2/json"
        self._headers = {"Authorization": f"PVEAPIToken={token_id}={token_secret}"}
        self._ssl: bool | None = None if verify_ssl else False

    async def _request(self, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        try:
            async with self._session.request(
                method,
                self._base + path,
                headers=self._headers,
                data=data,
                ssl=self._ssl,
                timeout=TIMEOUT,
            ) as resp:
                if resp.status in (401, 403):
                    raise ProxmoxAuthError(f"{path} : accès refusé ({resp.status})")
                if resp.status >= 400:
                    raise ProxmoxError(f"{method} {path} : {resp.status} {resp.reason}")
                body = await resp.json(content_type=None)
                return body.get("data")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ProxmoxConnectionError(f"Proxmox injoignable : {err}") from err

    async def nodes(self) -> list[str]:
        return sorted(n["node"] for n in await self._request("GET", "/nodes") or [])

    async def get_data(self, node: str) -> dict[str, Any]:
        status = await self._request("GET", f"/nodes/{node}/status") or {}
        resources = await self._request("GET", "/cluster/resources") or []
        mem = status.get("memory") or {}
        swap = status.get("swap") or {}
        rootfs = status.get("rootfs") or {}
        cpuinfo = status.get("cpuinfo") or {}
        host = {
            "cpu": round(status.get("cpu", 0) * 100, 1),
            "wait": round(status.get("wait", 0) * 100, 1) if "wait" in status else None,
            "load": [float(x) for x in status.get("loadavg", [])],
            "mem_used": mem.get("used"),
            "mem_total": mem.get("total"),
            "swap_used": swap.get("used"),
            "swap_total": swap.get("total"),
            "rootfs_used": rootfs.get("used"),
            "rootfs_total": rootfs.get("total"),
            "uptime": status.get("uptime"),
            "pve_version": status.get("pveversion"),
            "kernel": status.get("kversion"),
            "cpu_model": cpuinfo.get("model"),
            "cpu_threads": cpuinfo.get("cpus"),
        }
        guests: dict[str, Any] = {}
        storages: dict[str, Any] = {}
        for r in resources:
            if r.get("node") != node:
                continue
            rtype = r.get("type")
            if rtype in ("qemu", "lxc") and not r.get("template"):
                guests[f"{rtype}_{r['vmid']}"] = {
                    "vmid": r["vmid"],
                    "type": rtype,
                    "name": r.get("name") or str(r["vmid"]),
                    "status": r.get("status"),
                    "cpu": round(r.get("cpu", 0) * 100, 1),
                    "maxcpu": r.get("maxcpu"),
                    "mem": r.get("mem"),
                    "maxmem": r.get("maxmem"),
                    "disk": r.get("disk"),
                    "maxdisk": r.get("maxdisk"),
                    "netin": r.get("netin"),
                    "netout": r.get("netout"),
                    "diskread": r.get("diskread"),
                    "diskwrite": r.get("diskwrite"),
                    "uptime": r.get("uptime"),
                    "tags": r.get("tags"),
                }
            elif rtype == "storage":
                storages[r["storage"]] = {
                    "name": r["storage"],
                    "used": r.get("disk"),
                    "total": r.get("maxdisk"),
                    "status": r.get("status"),
                    "plugin": r.get("plugintype"),
                    "shared": bool(r.get("shared")),
                }
        return {"host": host, "guests": guests, "storages": storages}

    async def guest_action(self, node: str, gtype: str, vmid: int, action: str) -> None:
        """action : start, shutdown, stop, reboot, suspend, resume."""
        await self._request("POST", f"/nodes/{node}/{gtype}/{vmid}/status/{action}")
