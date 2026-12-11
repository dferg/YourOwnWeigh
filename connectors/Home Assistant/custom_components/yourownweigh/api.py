"""Client for the YourOwnWeigh Readings API."""

from __future__ import annotations

from typing import Any

import aiohttp

from .const import API_USERNAME


class YourOwnWeighError(Exception):
    """The server could not be reached or answered unexpectedly."""


class AuthError(YourOwnWeighError):
    """The Sync API password was rejected."""


class UnsupportedServer(YourOwnWeighError):
    """The server is YourOwnWeigh but too old to list its users."""


class Client:
    """Read-only access to users and their readings."""

    def __init__(self, session: aiohttp.ClientSession, url: str, password: str) -> None:
        self._session = session
        self.url = url.rstrip("/")
        self._auth = aiohttp.BasicAuth(API_USERNAME, password)

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        try:
            async with self._session.get(
                self.url + path,
                params=params,
                auth=self._auth,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as response:
                if response.status == 401:
                    raise AuthError("password rejected")
                if response.status == 404 and path == "/api/users":
                    raise UnsupportedServer("server has no /api/users")
                if response.status != 200:
                    raise YourOwnWeighError(f"HTTP {response.status} from {path}")
                return await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            raise YourOwnWeighError(
                f"{type(error).__name__} talking to the server"
            ) from error

    async def users(self) -> list[dict[str, Any]]:
        """Active users: id, name, short_name."""
        return (await self._get("/api/users"))["users"]

    async def readings(
        self, user_id: int, limit: int, cursor: str | None = None
    ) -> dict[str, Any]:
        """One page of a user's readings, newest first."""
        params = {"limit": str(limit)}
        if cursor:
            params["cursor"] = cursor
        return await self._get(f"/api/users/{user_id}/readings", params)
