"""Fixtures : faux iDRAC8 (R630) et faux Proxmox."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dell_idrac.const import DOMAIN

IDRAC = "https://10.0.0.5"
PVE = "https://10.0.0.6:8006/api2/json"
SYS = "/redfish/v1/Systems/System.Embedded.1"
CH = "/redfish/v1/Chassis/System.Embedded.1"
MGR = "/redfish/v1/Managers/iDRAC.Embedded.1"

ENTRY_DATA = {
    "host": "10.0.0.5",
    "username": "root",
    "password": "calvin",
    "verify_ssl": False,
    "ipmi_enabled": True,
    "ipmi_port": 623,
    "pve_enabled": True,
    "pve_host": "10.0.0.6",
    "pve_port": 8006,
    "pve_token_id": "homeassistant@pve!ha",
    "pve_token_secret": "secret",
    "pve_verify_ssl": False,
    "pve_node": "pve",
}

SYSTEM = {
    "Id": "System.Embedded.1",
    "PowerState": "On",
    "Model": "PowerEdge R630",
    "Manufacturer": "Dell Inc.",
    "SKU": "ABC1234",
    "SerialNumber": "CN123",
    "HostName": "pve",
    "BiosVersion": "2.17.0",
    "IndicatorLED": "Off",
    "Status": {"Health": "OK", "HealthRollup": "OK", "State": "Enabled"},
    "ProcessorSummary": {"Count": 2, "Model": "Intel(R) Xeon(R) CPU E5-2680 v4", "Status": {"Health": "OK"}},
    "MemorySummary": {"TotalSystemMemoryGiB": 128, "Status": {"Health": "OK"}},
    "Boot": {
        "BootSourceOverrideTarget": "None",
        "BootSourceOverrideEnabled": "Disabled",
        "BootSourceOverrideTarget@Redfish.AllowableValues": ["None", "Pxe", "Cd", "Hdd", "BiosSetup", "Utilities", "UefiTarget", "SDCard"],
    },
    "Actions": {"#ComputerSystem.Reset": {"ResetType@Redfish.AllowableValues": ["On", "ForceOff", "GracefulRestart", "GracefulShutdown", "PushPowerButton", "Nmi"]}},
}
POWER = {
    "PowerControl": [{
        "PowerConsumedWatts": 182, "PowerCapacityWatts": 1386,
        "PowerMetrics": {"MinConsumedWatts": 150, "MaxConsumedWatts": 260, "AverageConsumedWatts": 180, "IntervalInMin": 60},
        "PowerLimit": {"LimitInWatts": None},
    }],
    "PowerSupplies": [
        {"MemberId": "PSU.Slot.1", "Name": "PS1 Status", "LineInputVoltage": 230, "PowerInputWatts": 96, "LastPowerOutputWatts": 88,
         "PowerCapacityWatts": 750, "Status": {"Health": "OK", "State": "Enabled"}, "Model": "PWR SPLY,750W", "SerialNumber": "X1"},
        {"MemberId": "PSU.Slot.2", "Name": "PS2 Status", "LineInputVoltage": 230, "PowerInputWatts": 90,
         "PowerCapacityWatts": 750, "Status": {"Health": "OK", "State": "Enabled"}},
    ],
    "Voltages": [{"Name": "CPU1 VCORE PG", "Status": {"Health": "OK"}}],
    "Redundancy": [{"Status": {"Health": "OK"}}],
}
THERMAL = {
    "Temperatures": [
        {"MemberId": "iDRAC.Embedded.1#SystemBoardInletTemp", "Name": "System Board Inlet Temp", "ReadingCelsius": 24, "Status": {"Health": "OK", "State": "Enabled"}, "UpperThresholdCritical": 47},
        {"MemberId": "iDRAC.Embedded.1#SystemBoardExhaustTemp", "Name": "System Board Exhaust Temp", "ReadingCelsius": 38, "Status": {"Health": "OK", "State": "Enabled"}},
        {"MemberId": "iDRAC.Embedded.1#CPU1Temp", "Name": "CPU1 Temp", "ReadingCelsius": 45, "Status": {"Health": "OK", "State": "Enabled"}},
        {"MemberId": "iDRAC.Embedded.1#CPU2Temp", "Name": "CPU2 Temp", "ReadingCelsius": 47, "Status": {"Health": "OK", "State": "Enabled"}},
    ],
    "Fans": [
        {"MemberId": "0x17||Fan.Embedded.1A", "FanName": "System Board Fan1A", "Reading": 4920, "ReadingUnits": "RPM", "Status": {"Health": "OK", "State": "Enabled"}},
        {"MemberId": "0x17||Fan.Embedded.2A", "FanName": "System Board Fan2A", "Reading": 5040, "ReadingUnits": "RPM", "Status": {"Health": "OK", "State": "Enabled"}},
    ],
    "Redundancy": [{"Status": {"Health": "OK"}}],
}


def coll(*ids):
    return {"Members": [{"@odata.id": i} for i in ids]}


SLOW = {
    MGR: {"FirmwareVersion": "2.86.86.86", "Model": "13G Monolithic", "Status": {"Health": "OK"}},
    f"{SYS}/Processors": coll(f"{SYS}/Processors/CPU.Socket.1"),
    f"{SYS}/Processors/CPU.Socket.1": {"Id": "CPU.Socket.1", "Socket": "CPU.Socket.1", "Model": "Intel Xeon E5-2680 v4", "TotalCores": 14, "TotalThreads": 28, "Status": {"Health": "OK", "State": "Enabled"}},
    f"{SYS}/Memory": coll(f"{SYS}/Memory/DIMM.Socket.A1"),
    f"{SYS}/Memory/DIMM.Socket.A1": {"Id": "DIMM.Socket.A1", "DeviceLocator": "DIMM A1", "CapacityMiB": 16384, "OperatingSpeedMhz": 2400, "MemoryDeviceType": "DDR4", "Status": {"Health": "OK", "State": "Enabled"}},
    f"{SYS}/EthernetInterfaces": coll(f"{SYS}/EthernetInterfaces/NIC.Integrated.1-1-1"),
    f"{SYS}/EthernetInterfaces/NIC.Integrated.1-1-1": {"Id": "NIC.Integrated.1-1-1", "MACAddress": "aa:bb:cc:dd:ee:ff", "LinkStatus": "LinkUp", "SpeedMbps": 1000, "Status": {"Health": "OK", "State": "Enabled"}},
    "/redfish/v1/UpdateService/FirmwareInventory": coll("/redfish/v1/UpdateService/FirmwareInventory/Installed-25227-2.86", "/redfish/v1/UpdateService/FirmwareInventory/Previous-25227-2.70"),
    "/redfish/v1/UpdateService/FirmwareInventory/Installed-25227-2.86": {"Name": "Integrated Dell Remote Access Controller", "Version": "2.86.86.86"},
    f"{MGR}/Logs/Sel": {"Members": [
        {"Id": "1", "Created": "2026-12-01T10:00:00-05:00", "Severity": "OK", "Message": "Log cleared."},
        {"Id": "2", "Created": "2026-12-20T10:00:00-05:00", "Severity": "Warning", "Message": "The power supply 2 input is lost."},
    ]},
    f"{MGR}/Attributes": {"Attributes": {"LCD.1.Configuration": "Service Tag", "LCD.1.UserDefinedString": "", "Users.2.UserName": "root"}},
    # schéma iDRAC8 : Storage/Controllers/...
    f"{SYS}/Storage": coll(f"{SYS}/Storage/Controllers"),
    f"{SYS}/Storage/Controllers": coll(f"{SYS}/Storage/Controllers/RAID.Integrated.1-1"),
    f"{SYS}/Storage/Controllers/RAID.Integrated.1-1": {
        "Id": "RAID.Integrated.1-1", "Name": "PERC H730 Mini", "Status": {"Health": "OK"},
        "Devices": [{"Name": "Physical Disk 0:1:0", "Model": "ST600MM0088", "CapacityBytes": 600127266816, "Status": {"Health": "OK", "State": "Enabled"}}],
    },
}

PVE_STATUS = {"cpu": 0.123, "wait": 0.01, "loadavg": ["0.50", "0.40", "0.30"], "memory": {"used": 34359738368, "total": 137438953472},
              "swap": {"used": 0, "total": 8589934592}, "rootfs": {"used": 10737418240, "total": 107374182400}, "uptime": 86400,
              "pveversion": "pve-manager/8.3.0", "kversion": "Linux 6.8", "cpuinfo": {"model": "Xeon", "cpus": 56}}
PVE_RES = [
    {"type": "qemu", "node": "pve", "vmid": 100, "name": "homeassistant", "status": "running", "cpu": 0.05, "maxcpu": 2, "mem": 2147483648, "maxmem": 4294967296, "netin": 1048576, "netout": 2097152},
    {"type": "lxc", "node": "pve", "vmid": 101, "name": "plex", "status": "stopped", "cpu": 0, "mem": 0, "maxmem": 2147483648},
    {"type": "storage", "node": "pve", "storage": "local-lvm", "disk": 50e9, "maxdisk": 200e9, "status": "available", "plugintype": "lvmthin"},
]


def mock_backends(aioclient_mock, power_w=182, cpu2=47):
    aioclient_mock._mocks.clear()  # remplace les réponses, garde l'historique des appels
    aioclient_mock.post(f"{IDRAC}/redfish/v1/SessionService/Sessions", status=201,
                        headers={"X-Auth-Token": "tok", "Location": "/redfish/v1/SessionService/Sessions/1"}, json={})
    aioclient_mock.delete(f"{IDRAC}/redfish/v1/SessionService/Sessions/1", status=200, json={})
    aioclient_mock.get(f"{IDRAC}{SYS}", json=SYSTEM)
    p = {**POWER, "PowerControl": [{**POWER["PowerControl"][0], "PowerConsumedWatts": power_w}]}
    aioclient_mock.get(f"{IDRAC}{CH}/Power", json=p)
    t = {**THERMAL, "Temperatures": [*THERMAL["Temperatures"][:3], {**THERMAL["Temperatures"][3], "ReadingCelsius": cpu2}]}
    aioclient_mock.get(f"{IDRAC}{CH}/Thermal", json=t)
    for path, body in SLOW.items():
        aioclient_mock.get(f"{IDRAC}{path}", json=body)
    for missing in (f"{MGR}/LogServices/Sel/Entries", f"{MGR}/LogServices/Lclog/Entries", f"{MGR}/Logs/Lclog"):
        aioclient_mock.get(f"{IDRAC}{missing}", status=404, text="")
    aioclient_mock.patch(f"{IDRAC}{MGR}/Attributes", status=200, json={})
    aioclient_mock.patch(f"{IDRAC}{SYS}", status=204)
    aioclient_mock.post(f"{IDRAC}{SYS}/Actions/ComputerSystem.Reset", status=204)
    aioclient_mock.get(f"{PVE}/nodes", json={"data": [{"node": "pve"}]})
    aioclient_mock.get(f"{PVE}/nodes/pve/status", json={"data": PVE_STATUS})
    aioclient_mock.get(f"{PVE}/cluster/resources", json={"data": PVE_RES})
    aioclient_mock.post(f"{PVE}/nodes/pve/lxc/101/status/start", json={"data": "UPID"})


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def ipmi_mock():
    with patch("custom_components.dell_idrac.IpmiClient") as cls:
        inst = cls.return_value
        for m in ("fan_manual", "fan_auto", "fan_speed", "lcd_set_text", "lcd_set_config", "power_cycle", "clear_sel", "test", "close"):
            setattr(inst, m, AsyncMock())
        yield inst


@pytest.fixture
def entry(hass):
    e = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id="ABC1234", title="PowerEdge R630 (ABC1234)")
    e.add_to_hass(hass)
    return e
