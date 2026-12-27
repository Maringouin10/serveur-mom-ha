"""Tests de bout en bout dans un vrai Home Assistant."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.dell_idrac.const import DOMAIN

from .conftest import ENTRY_DATA, IDRAC, MGR, mock_backends


def eid(hass, unique):
    return er.async_get(hass).async_get_entity_id(
        unique.split(".")[0], DOMAIN, f"ABC1234_{unique.split('.', 1)[1]}"
    )


async def test_setup_and_entities(hass: HomeAssistant, aioclient_mock, entry, ipmi_mock) -> None:
    mock_backends(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    def st(u):
        e = eid(hass, u)
        assert e, f"entité absente : {u}"
        return hass.states.get(e)

    assert st("sensor.power_consumption").state == "182"
    assert st("sensor.power_max").state == "260"
    assert st("sensor.cpu_temp_max").state == "47"
    assert st("sensor.temp_idrac_embedded_1_systemboardinlettemp").state == "24"
    assert st("sensor.fan_0x17_fan_embedded_1a").state == "4920"
    assert st("sensor.psu_psu_slot_1_input_watts").state == "96"
    assert float(st("sensor.psu_psu_slot_1_current").state) == round(96 / 230, 2)
    assert st("sensor.memory_total").state == "128"
    assert st("sensor.idrac_firmware").state == "2.86.86.86"
    assert st("sensor.last_sel").state == "The power supply 2 input is lost."
    assert st("sensor.firmware_inventory").state == "1"
    assert st("sensor.drive_raid_integrated_1_1_physical_disk_0_1_0_health").state == "OK"
    assert st("binary_sensor.power_on").state == "on"
    assert st("binary_sensor.system_problem").state == "off"
    assert st("binary_sensor.nic_nic_integrated_1_1_1_link").state == "on"
    assert st("switch.identify_led").state == "off"
    assert st("select.lcd_mode").state == "dell_default"
    assert st("select.boot_override").state == "None"
    # Proxmox
    reg = er.async_get(hass)
    pve_cpu = reg.async_get_entity_id("sensor", DOMAIN, "ABC1234_pve_cpu")
    assert hass.states.get(pve_cpu).state == "12.3"
    vm_sw = reg.async_get_entity_id("switch", DOMAIN, "ABC1234_pve_pve_lxc_101_power")
    assert hass.states.get(vm_sw).state == "off"
    stor = reg.async_get_entity_id("sensor", DOMAIN, "ABC1234_pve_pve_storage_local-lvm")
    assert hass.states.get(stor).state == "25.0"
    names = sorted(hass.states.get(e.entity_id).name for e in er.async_entries_for_config_entry(reg, entry.entry_id) if hass.states.get(e.entity_id))
    print("\n".join(names))
    print("TOTAL", len(names))

    # Démarrer le LXC
    await hass.services.async_call("switch", "turn_on", {"entity_id": vm_sw}, blocking=True)
    assert any("lxc/101/status/start" in str(c[1]) for c in aioclient_mock.mock_calls)

    # Diagnostics : pas de secrets
    from custom_components.dell_idrac.diagnostics import async_get_config_entry_diagnostics
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["password"] == "**REDACTED**"

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_lcd(hass: HomeAssistant, aioclient_mock, entry, ipmi_mock) -> None:
    mock_backends(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def patches():
        return [c[2] for c in aioclient_mock.mock_calls if c[0] == "PATCH" and "Attributes" in str(c[1])]

    # Texte perso avec accents via le service
    await hass.services.async_call(DOMAIN, "set_lcd_text", {"text": "Été à 25°C !"}, blocking=True)
    assert patches()[-1] == {"Attributes": {"LCD.1.Configuration": "User Defined", "LCD.1.UserDefinedString": "Ete a 25C !"}}
    assert hass.states.get(eid(hass, "select.lcd_mode")).state == "custom"
    assert hass.states.get(eid(hass, "text.lcd_text")).state == "Été à 25°C !"

    # Mode conso + température, mis à jour automatiquement
    await hass.services.async_call("select", "select_option", {"entity_id": eid(hass, "select.lcd_mode"), "option": "power_temp"}, blocking=True)
    assert patches()[-1]["Attributes"]["LCD.1.UserDefinedString"] == "182W | 24C"
    mock_backends(aioclient_mock, power_w=240)
    await entry.runtime_data.fast.async_refresh()
    await hass.async_block_till_done()
    assert patches()[-1]["Attributes"]["LCD.1.UserDefinedString"] == "240W | 24C"
    n = len(patches())
    await entry.runtime_data.fast.async_refresh()
    await hass.async_block_till_done()
    assert len(patches()) == n  # même valeur : pas de réécriture

    # Mode VMs Proxmox
    await hass.services.async_call("select", "select_option", {"entity_id": eid(hass, "select.lcd_mode"), "option": "pve_vms"}, blocking=True)
    assert patches()[-1]["Attributes"]["LCD.1.UserDefinedString"] == "VM 1/2 actives"

    # Défaut Dell -> IPMI config par défaut
    await hass.services.async_call("select", "select_option", {"entity_id": eid(hass, "select.lcd_mode"), "option": "dell_default"}, blocking=True)
    ipmi_mock.lcd_set_config.assert_awaited_with(0x01)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_lcd_ipmi_fallback(hass: HomeAssistant, aioclient_mock, entry, ipmi_mock) -> None:
    mock_backends(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mock_backends(aioclient_mock)
    # remplace le PATCH Attributes par une erreur 400
    aioclient_mock._mocks = [m for m in aioclient_mock._mocks if not (m.method == "patch" and "Attributes" in str(m._url))]
    aioclient_mock.patch(f"{IDRAC}{MGR}/Attributes", status=400, text="bad")
    await hass.services.async_call(DOMAIN, "set_lcd_text", {"text": "Bonjour"}, blocking=True)
    ipmi_mock.lcd_set_text.assert_awaited_with("Bonjour")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_fans_and_safety(hass: HomeAssistant, aioclient_mock, entry, ipmi_mock) -> None:
    mock_backends(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    num = eid(hass, "number.fan_speed")
    sw = eid(hass, "switch.fan_manual")
    await hass.services.async_call("number", "set_value", {"entity_id": num, "value": 20}, blocking=True)
    ipmi_mock.fan_manual.assert_awaited()
    ipmi_mock.fan_speed.assert_awaited_with(20)
    assert hass.states.get(sw).state == "on"
    assert hass.states.get(num).state == "20"

    events = []
    hass.bus.async_listen(f"{DOMAIN}_fan_safety", lambda e: events.append(e))
    mock_backends(aioclient_mock, cpu2=80)  # surchauffe
    await entry.runtime_data.fast.async_refresh()
    await hass.async_block_till_done()
    ipmi_mock.fan_auto.assert_awaited()
    assert hass.states.get(sw).state == "off"
    assert events and events[0].data["temperature"] == 80

    # refus de forcer une vitesse tant que c'est trop chaud
    import pytest
    from homeassistant.exceptions import HomeAssistantError
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "set_fan_speed", {"speed": 10}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_energy_accumulates(hass: HomeAssistant, aioclient_mock, entry, ipmi_mock) -> None:
    mock_backends(aioclient_mock, power_w=360)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    e = eid(hass, "sensor.energy_total")
    now = dt_util.utcnow()
    for i in range(1, 11):
        with patch("custom_components.dell_idrac.sensor.dt_util.utcnow", return_value=now + timedelta(seconds=30 * i)):
            await entry.runtime_data.fast.async_refresh()
            await hass.async_block_till_done()
    val = float(hass.states.get(e).state)
    # 9 intervalles de 30 s à 360 W = 360 * 270 / 3600 / 1000 = 0,027 kWh
    assert abs(val - 0.027) < 0.0005, val
    # un trou de plus de 15 min n'ajoute rien
    with patch("custom_components.dell_idrac.sensor.dt_util.utcnow", return_value=now + timedelta(hours=2)):
        await entry.runtime_data.fast.async_refresh()
        await hass.async_block_till_done()
    assert float(hass.states.get(e).state) == val
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_config_flow(hass: HomeAssistant, aioclient_mock) -> None:
    mock_backends(aioclient_mock)
    with patch("custom_components.dell_idrac.config_flow.IpmiClient") as ipmi, \
         patch("custom_components.dell_idrac.async_setup_entry", return_value=True):
        ipmi.return_value.test = AsyncMock()
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        assert r["type"] is FlowResultType.FORM and r["step_id"] == "user"
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {k: ENTRY_DATA[k] for k in ("host", "username", "password", "verify_ssl", "ipmi_enabled", "ipmi_port")})
        assert r["step_id"] == "proxmox", r
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {k: ENTRY_DATA[k] for k in ("pve_enabled", "pve_host", "pve_port", "pve_token_id", "pve_token_secret", "pve_verify_ssl")})
        assert r["type"] is FlowResultType.CREATE_ENTRY, r
        assert r["title"] == "PowerEdge R630 (ABC1234)"
        assert r["result"].unique_id == "ABC1234"
        assert r["data"]["pve_node"] == "pve"
