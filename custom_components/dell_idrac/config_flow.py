"""Assistant de configuration : iDRAC, puis Proxmox (facultatif), puis options."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api.ipmi import IpmiClient, IpmiError
from .api.proxmox import ProxmoxAuthError, ProxmoxClient, ProxmoxError
from .api.redfish import IdracAuthError, IdracClient, IdracError
from .const import (
    CONF_IPMI_ENABLED,
    CONF_IPMI_PORT,
    CONF_PVE_ENABLED,
    CONF_PVE_HOST,
    CONF_PVE_NODE,
    CONF_PVE_PORT,
    CONF_PVE_TOKEN_ID,
    CONF_PVE_TOKEN_SECRET,
    CONF_PVE_VERIFY_SSL,
    DEFAULT_FAN_SAFETY_TEMP,
    DEFAULT_IPMI_PORT,
    DEFAULT_PVE_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SLOW_INTERVAL,
    DOMAIN,
    OPT_FAN_SAFETY,
    OPT_FAN_SAFETY_TEMP,
    OPT_SCAN_INTERVAL,
    OPT_SLOW_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


async def validate_idrac(hass, data: dict[str, Any]) -> dict[str, Any]:
    client = IdracClient(
        async_get_clientsession(hass, verify_ssl=data[CONF_VERIFY_SSL]),
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        data[CONF_VERIFY_SSL],
    )
    try:
        return await client.get_identity()
    finally:
        await client.logout()


class DellIdracConfigFlow(ConfigFlow, domain=DOMAIN):
    """Assistant de configuration."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._identity: dict[str, Any] = {}
        self._nodes: list[str] = []

    # ------------------------------------------------------------- iDRAC
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._identity = await validate_idrac(self.hass, user_input)
            except IdracAuthError:
                errors["base"] = "invalid_auth"
            except IdracError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Erreur inattendue")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(self._identity["service_tag"])
                self._abort_if_unique_id_configured(updates={CONF_HOST: user_input[CONF_HOST]})
                if user_input[CONF_IPMI_ENABLED]:
                    ipmi = IpmiClient(
                        self.hass,
                        user_input[CONF_HOST],
                        user_input[CONF_USERNAME],
                        user_input[CONF_PASSWORD],
                        user_input[CONF_IPMI_PORT],
                    )
                    try:
                        await ipmi.test()
                    except IpmiError as err:
                        _LOGGER.warning("IPMI sur LAN ne répond pas : %s", err)
                        errors[CONF_IPMI_ENABLED] = "ipmi_failed"
                if not errors:
                    self._data = dict(user_input)
                    return await self.async_step_proxmox()

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_USERNAME, default="root"): str,
                vol.Required(CONF_PASSWORD): PASSWORD,
                vol.Required(CONF_VERIFY_SSL, default=False): bool,
                vol.Required(CONF_IPMI_ENABLED, default=True): bool,
                vol.Required(CONF_IPMI_PORT, default=DEFAULT_IPMI_PORT): int,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    # ----------------------------------------------------------- Proxmox
    async def async_step_proxmox(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input[CONF_PVE_ENABLED]:
                self._data[CONF_PVE_ENABLED] = False
                return self._create()
            client = ProxmoxClient(
                async_get_clientsession(self.hass, verify_ssl=user_input[CONF_PVE_VERIFY_SSL]),
                user_input[CONF_PVE_HOST],
                user_input[CONF_PVE_PORT],
                user_input[CONF_PVE_TOKEN_ID],
                user_input[CONF_PVE_TOKEN_SECRET],
                user_input[CONF_PVE_VERIFY_SSL],
            )
            try:
                self._nodes = await client.nodes()
            except ProxmoxAuthError:
                errors["base"] = "pve_invalid_auth"
            except ProxmoxError:
                errors["base"] = "pve_cannot_connect"
            else:
                if not self._nodes:
                    errors["base"] = "pve_no_node"
                else:
                    self._data.update(user_input)
                    if len(self._nodes) == 1:
                        self._data[CONF_PVE_NODE] = self._nodes[0]
                        return self._create()
                    return await self.async_step_proxmox_node()

        schema = vol.Schema(
            {
                vol.Required(CONF_PVE_ENABLED, default=True): bool,
                vol.Optional(CONF_PVE_HOST, default=""): str,
                vol.Optional(CONF_PVE_PORT, default=DEFAULT_PVE_PORT): int,
                vol.Optional(CONF_PVE_TOKEN_ID, default="homeassistant@pve!ha"): str,
                vol.Optional(CONF_PVE_TOKEN_SECRET, default=""): PASSWORD,
                vol.Optional(CONF_PVE_VERIFY_SSL, default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="proxmox",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_proxmox_node(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._data[CONF_PVE_NODE] = user_input[CONF_PVE_NODE]
            return self._create()
        return self.async_show_form(
            step_id="proxmox_node",
            data_schema=vol.Schema(
                {vol.Required(CONF_PVE_NODE): SelectSelector(SelectSelectorConfig(options=self._nodes))}
            ),
        )

    def _create(self) -> ConfigFlowResult:
        model = self._identity.get("model") or "PowerEdge"
        title = f"{model} ({self._identity.get('service_tag')})"
        return self.async_create_entry(title=title, data=self._data)

    # -------------------------------------------------------------- Reauth
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            new = {**entry.data, **user_input}
            try:
                await validate_idrac(self.hass, new)
                if new.get(CONF_PVE_ENABLED):
                    await ProxmoxClient(
                        async_get_clientsession(self.hass, verify_ssl=new[CONF_PVE_VERIFY_SSL]),
                        new[CONF_PVE_HOST],
                        new[CONF_PVE_PORT],
                        new[CONF_PVE_TOKEN_ID],
                        new[CONF_PVE_TOKEN_SECRET],
                        new[CONF_PVE_VERIFY_SSL],
                    ).nodes()
            except IdracAuthError:
                errors["base"] = "invalid_auth"
            except ProxmoxAuthError:
                errors["base"] = "pve_invalid_auth"
            except (IdracError, ProxmoxError):
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data=new)

        fields: dict[Any, Any] = {
            vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
            vol.Required(CONF_PASSWORD): PASSWORD,
        }
        if entry.data.get(CONF_PVE_ENABLED):
            fields[vol.Required(CONF_PVE_TOKEN_SECRET)] = PASSWORD
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=vol.Schema(fields), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return DellIdracOptionsFlow()


class DellIdracOptionsFlow(OptionsFlow):
    """Fréquences de mise à jour et sécurité des ventilateurs."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    OPT_SCAN_INTERVAL, default=opts.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): NumberSelector(
                    NumberSelectorConfig(min=10, max=600, step=5, unit_of_measurement="s", mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    OPT_SLOW_INTERVAL, default=opts.get(OPT_SLOW_INTERVAL, DEFAULT_SLOW_INTERVAL)
                ): NumberSelector(
                    NumberSelectorConfig(min=60, max=86400, step=60, unit_of_measurement="s", mode=NumberSelectorMode.BOX)
                ),
                vol.Required(OPT_FAN_SAFETY, default=opts.get(OPT_FAN_SAFETY, True)): bool,
                vol.Required(
                    OPT_FAN_SAFETY_TEMP, default=opts.get(OPT_FAN_SAFETY_TEMP, DEFAULT_FAN_SAFETY_TEMP)
                ): NumberSelector(
                    NumberSelectorConfig(min=40, max=95, step=1, unit_of_measurement="°C", mode=NumberSelectorMode.SLIDER)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
