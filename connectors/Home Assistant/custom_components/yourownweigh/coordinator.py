"""Fetches every person's latest measurements from the YourOwnWeigh server."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthError, Client, YourOwnWeighError
from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .model import Person, merge, missing_metrics

_LOGGER = logging.getLogger(__name__)

RECENT = 25  # readings fetched per person on a normal refresh
SEARCH_PAGE = 200  # page size when looking for a metric's last value
SEARCH_PAGES = 10  # how far back that search goes

type YourOwnWeighConfigEntry = ConfigEntry[YourOwnWeighCoordinator]


class YourOwnWeighCoordinator(DataUpdateCoordinator[dict[int, Person]]):
    """Polls the Readings API; the reading webhook asks for an early refresh."""

    config_entry: YourOwnWeighConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: YourOwnWeighConfigEntry, client: Client
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client

    async def _person(self, user: dict, known: Person | None) -> Person:
        person = Person(
            int(user["id"]),
            user["name"],
            user.get("short_name"),
            dict(known.values) if known else {},
            known.last_measured if known else None,
        )
        page = await self.client.readings(person.id, RECENT)
        person = merge(person, page["readings"])
        # Some metrics arrive rarely (heart rate, or body composition when
        # someone weighs in with socks on). Look further back for any the
        # server has for this person that the recent readings did not contain.
        pages = 0
        cursor = page.get("next_cursor")
        while cursor and missing_metrics(page, person) and pages < SEARCH_PAGES:
            page = await self.client.readings(person.id, SEARCH_PAGE, cursor)
            person = merge(person, page["readings"])
            cursor = page.get("next_cursor")
            pages += 1
        return person

    async def _async_update_data(self) -> dict[int, Person]:
        known = self.data or {}
        try:
            return {
                int(user["id"]): await self._person(user, known.get(int(user["id"])))
                for user in await self.client.users()
            }
        except AuthError as error:
            raise ConfigEntryAuthFailed(str(error)) from error
        except (YourOwnWeighError, KeyError, TypeError, ValueError) as error:
            raise UpdateFailed(str(error) or type(error).__name__) from error
