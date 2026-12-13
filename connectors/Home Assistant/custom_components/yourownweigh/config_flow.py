"""Config flow for YourOwnWeigh."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.components import webhook
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import AuthError, Client, UnsupportedServer, YourOwnWeighError
from .const import (
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def webhook_url(hass: HomeAssistant, webhook_id: str) -> str:
    """Address the YourOwnWeigh server should post to. The server is normally
    on the same network, so prefer Home Assistant's internal address."""
    try:
        base = get_url(hass, prefer_external=False, allow_cloud=False)
    except NoURLAvailableError:
        base = "http://YOUR-HOME-ASSISTANT:8123"
    return f"{base}{webhook.async_generate_path(webhook_id)}"


async def _check(hass: HomeAssistant, data: Mapping[str, Any]) -> str | None:
    """Try the server; return an error key or None."""
    client = Client(
        async_get_clientsession(hass, verify_ssl=data[CONF_VERIFY_SSL]),
        data[CONF_URL],
        data[CONF_PASSWORD],
    )
    try:
        await client.users()
    except AuthError:
        return "invalid_auth"
    except UnsupportedServer:
        return "unsupported_server"
    except YourOwnWeighError:
        return "cannot_connect"
    return None


class YourOwnWeighConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the server address and Sync API password."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = URL(user_input[CONF_URL].strip().rstrip("/"))
                if url.scheme not in ("http", "https") or not url.host:
                    raise ValueError
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                data = {**user_input, CONF_URL: str(url)}
                await self.async_set_unique_id(f"{url.host}:{url.port}".lower())
                self._abort_if_unique_id_configured()
                if error := await _check(self.hass, data):
                    errors["base"] = error
                else:
                    data[CONF_WEBHOOK_ID] = webhook.async_generate_id()
                    return self.async_create_entry(
                        title=f"YourOwnWeigh ({url.host})",
                        data=data,
                        description_placeholders={
                            "webhook_url": webhook_url(
                                self.hass, data[CONF_WEBHOOK_ID]
                            )
                        },
                    )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_URL): str,
                        vol.Required(CONF_PASSWORD): PASSWORD,
                        vol.Required(CONF_VERIFY_SSL, default=True): bool,
                    }
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            if error := await _check(self.hass, {**entry.data, **user_input}):
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return YourOwnWeighOptionsFlow()


class YourOwnWeighOptionsFlow(OptionsFlow):
    """Polling interval; also shows the webhook address again."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=self.config_entry.options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    )
                }
            ),
            description_placeholders={
                "webhook_url": webhook_url(
                    self.hass, self.config_entry.data[CONF_WEBHOOK_ID]
                )
            },
        )
