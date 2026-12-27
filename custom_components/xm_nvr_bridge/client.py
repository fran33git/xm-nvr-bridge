"""Client for the HTTP API of the bridge."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout

TIMEOUT = ClientTimeout(total=60)
# The bridge sends an empty line every 15 seconds.
EVENTS_TIMEOUT = ClientTimeout(total=None, connect=10, sock_read=40)
DOWNLOAD_TIMEOUT = ClientTimeout(total=None, connect=10, sock_read=60)


class BridgeError(Exception):
    """The bridge did not answer, or refused a request."""


class BridgeAuthError(BridgeError):
    """The token is wrong."""


class BridgeClient:
    def __init__(self, session: ClientSession, host: str, port: int, token: str) -> None:
        self.host = host
        self._session = session
        self._base = f"http://{host}:{port}"
        self._headers = {"X-API-Token": token}

    async def _request(self, method: str, path: str, **options: Any) -> ClientResponse:
        options.setdefault("timeout", TIMEOUT)
        headers = self._headers | options.pop("headers", {})
        try:
            response = await self._session.request(
                method, self._base + path, headers=headers, **options
            )
            if response.status < 400:
                return response
            if response.status in (401, 403):
                response.release()
                raise BridgeAuthError("the token was refused")
            try:
                message = (await response.json())["error"]
            except (ValueError, KeyError, TypeError, ClientError):
                message = f"HTTP status {response.status}"
            raise BridgeError(message)
        except (ClientError, TimeoutError) as exc:
            raise BridgeError(f"cannot reach the bridge: {exc}") from exc

    async def get(self, path: str, **query: str) -> Any:
        response = await self._request("GET", path, params=query)
        try:
            return await response.json()
        except (ClientError, TimeoutError, ValueError) as exc:
            raise BridgeError(f"invalid answer: {exc}") from exc

    async def post(self, path: str, **body: Any) -> None:
        (await self._request("POST", path, json=body)).release()

    async def snapshot(self, camera: str) -> bytes:
        response = await self._request("GET", f"/snapshot/{camera}.jpg")
        try:
            return await response.read()
        except (ClientError, TimeoutError) as exc:
            raise BridgeError(f"incomplete picture: {exc}") from exc

    async def thumbnail(self, camera: str, name: str) -> bytes:
        response = await self._request("GET", f"/thumbnail/{camera}/{name}.jpg")
        try:
            return await response.read()
        except (ClientError, TimeoutError) as exc:
            raise BridgeError(f"incomplete thumbnail: {exc}") from exc
        finally:
            response.close()

    async def recording(self, camera: str, name: str, headers: dict[str, str]) -> ClientResponse:
        """Return an open response: the caller must close it."""
        return await self._request(
            "GET", f"/recording/{camera}/{name}.mp4", headers=headers, timeout=DOWNLOAD_TIMEOUT
        )

    async def events(self) -> AsyncIterator[dict[str, str]]:
        """Yield every value, then the changes, until the connection drops."""
        response = await self._request("GET", "/api/events", timeout=EVENTS_TIMEOUT)
        try:
            async for line in response.content:
                yield json.loads(line) if line.strip() else {}
        except (ClientError, TimeoutError, ValueError) as exc:
            raise BridgeError(f"connection lost: {exc}") from exc
        finally:
            response.close()
