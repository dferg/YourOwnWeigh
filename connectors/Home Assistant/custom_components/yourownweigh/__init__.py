"""YourOwnWeigh: measurements from a YourOwnWeigh server as sensors."""

from __future__ import annotations

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import Client
from .const import CONF_WEBHOOK_ID, DOMAIN
from .coordinator import YourOwnWeighConfigEntry, YourOwnWeighCoordinator

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: YourOwnWeighConfigEntry) -> bool:
    """Set up one YourOwnWeigh server."""
    client = Client(
        async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL]),
        entry.data[CONF_URL],
        entry.data[CONF_PASSWORD],
    )
    coordinator = YourOwnWeighCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    async def new_reading(
        hass: HomeAssistant, webhook_id: str, request: web.Request
    ) -> None:
        # The server's reading webhook. Its body is ignored on purpose: it only
        # says "something changed", and the values are then read from the API,
        # so knowing the webhook address is not enough to plant a measurement.
        await coordinator.async_request_refresh()

    webhook.async_register(
        hass,
        DOMAIN,
        "YourOwnWeigh",
        entry.data[CONF_WEBHOOK_ID],
        new_reading,
        local_only=True,
        allowed_methods=["POST"],
    )
    entry.async_on_unload(
        lambda: webhook.async_unregister(hass, entry.data[CONF_WEBHOOK_ID])
    )
    entry.async_on_unload(entry.add_update_listener(_reload))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _reload(hass: HomeAssistant, entry: YourOwnWeighConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: YourOwnWeighConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
