"""API client for the OpenDomotica REST server.

Confirmed endpoint contract:
- GET  /api/v1/devices                                        -> list of devices (metadata only, no status)
- GET  /api/v1/devices/full                                   -> list of devices with all their attributes
  (used for polling: each device has an "attributes" dict keyed by attribute
  name, each entry shaped as {"value": ..., "readonly": ..., "historical": ...})
- GET  /api/v1/devices/{device_id}/attributes/{attribute}      -> current value of a single device attribute
  (attribute is one of: port_status, current_value, current_power, current_power_ac -
  see const.DEVICE_STATUS_ATTRIBUTE)
- GET  /api/v1/climazones                                  -> climate zones, readings and linked devices
- PUT  /api/v1/climazones/{zone_id}                        -> update a zone mode and its attributes
- POST /api/v1/devices/{device_id}/execute/turn_on             -> turn a device on
- POST /api/v1/devices/{device_id}/execute/turn_off            -> turn a device off
- POST /api/v1/devices/{device_id}/execute/toggle              -> toggle a device
- POST /api/v1/devices/{device_id}/execute/set_value           -> set a value (sent as the "value" JSON body key)

Device list item shape (as returned by /devices; /devices/full adds "attributes"):
{
    "device_id": "178",
    "device_description": "Luce porta 128",
    "node_id": "2",
    "node_port": "128",
    "type": "10001",            # numeric device type code, see const.DEVICE_TYPE_MAP
    "group_id": "12",
    "gui_description": null,     # preferred display name when set
    "gui_icon": null,
    "update_timestamp": "1788109334",
    "event_timestamp": "1788109334"
}
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .const import AUTH_HEADER

_LOGGER = logging.getLogger(__name__)

API_TIMEOUT = 10
API_BASE_PATH = "/api/v1"

# Log messages for the main HTTP error codes the OpenDomotica server may return,
# beyond 401 (handled separately as an auth error).
_HTTP_ERROR_MESSAGES: dict[int, str] = {
    400: "Bad request",
    403: "Access forbidden (check API key permissions)",
    404: "Resource not found",
    429: "Too many requests (rate limited)",
    500: "Internal server error",
    502: "Bad gateway",
    503: "Service unavailable",
    504: "Gateway timeout",
}


class OpenDomoticaApiError(Exception):
    """Raised when communication with the OpenDomotica server fails."""


class OpenDomoticaAuthError(OpenDomoticaApiError):
    """Raised when the OpenDomotica server rejects the API key (HTTP 401)."""


class OpenDomoticaApiClient:
    """Thin HTTP client for the OpenDomotica REST API."""

    def __init__(
        self,
        host: str,
        port: int | None,
        session: aiohttp.ClientSession,
        use_ssl: bool = False,
        api_key: str | None = None,
    ) -> None:
        self._session = session
        scheme = "https" if use_ssl else "http"
        netloc = f"{host}:{port}" if port else host
        self._base_url = f"{scheme}://{netloc}{API_BASE_PATH}"
        self._api_key = api_key

    async def async_get_devices(self) -> list[dict[str, Any]]:
        """Return the list of devices known by the OpenDomotica server (metadata only)."""
        return await self._request("GET", "/devices")

    async def async_get_devices_full(self) -> list[dict[str, Any]]:
        """Return all devices together with their full set of attributes (for polling)."""
        return await self._request("GET", "/devices/full")

    async def async_get_climate_zones(self) -> list[dict[str, Any]]:
        """Return climate zones with their associated devices and current readings."""
        result = await self._request("GET", "/climazones")
        if not isinstance(result, list):
            raise OpenDomoticaApiError("Invalid climate zones response from the OpenDomotica server")
        return result

    async def async_update_climate_zone(self, zone_id: str, data: dict[str, Any]) -> None:
        """Update a climate zone's mode and attributes."""
        await self._request("PUT", f"/climazones/{zone_id}", json=data)

    async def async_get_device_attribute(self, device_id: str, attribute: str) -> Any:
        """Return the current value of a device attribute (e.g. port_status, current_value)."""
        result = await self._request("GET", f"/devices/{device_id}/attributes/{attribute}")
        # Attribute values are always wrapped as {"value": ...}.
        if isinstance(result, dict):
            return result.get("value")
        return result

    async def async_turn_on(self, device_id: str) -> None:
        """Turn a device on."""
        await self._request("POST", f"/devices/{device_id}/execute/turn_on")

    async def async_turn_off(self, device_id: str) -> None:
        """Turn a device off."""
        await self._request("POST", f"/devices/{device_id}/execute/turn_off")

    async def async_toggle(self, device_id: str) -> None:
        """Toggle a device."""
        await self._request("POST", f"/devices/{device_id}/execute/toggle")

    async def async_set_value(self, device_id: str, value: Any) -> None:
        """Set a value on a device (e.g. brightness or position)."""
        await self._request(
            "POST", f"/devices/{device_id}/execute/set_value", json={"value": value}
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self._base_url}{path}"
        if self._api_key:
            headers = {**kwargs.pop("headers", {}), AUTH_HEADER: f"Bearer {self._api_key}"}
            kwargs["headers"] = headers
        try:
            async with asyncio.timeout(API_TIMEOUT):
                response = await self._session.request(method, url, **kwargs)
                if response.status == 401:
                    _LOGGER.error(
                        "Authentication failed calling %s %s: invalid or missing API key",
                        method,
                        url,
                    )
                    raise OpenDomoticaAuthError(f"Authentication failed for {url}: invalid API key")
                if response.status in _HTTP_ERROR_MESSAGES:
                    message = _HTTP_ERROR_MESSAGES[response.status]
                    _LOGGER.error("%s calling %s %s (HTTP %s)", message, method, url, response.status)
                    raise OpenDomoticaApiError(f"{message} for {url} (HTTP {response.status})")
                response.raise_for_status()
                if response.content_type == "application/json":
                    return await response.json()
                return await response.text()
        except aiohttp.ClientError as err:
            _LOGGER.exception("Error calling %s %s: %s", method, url, err)
            raise OpenDomoticaApiError(f"Error communicating with {url}: {err}") from err
        except TimeoutError as err:
            _LOGGER.exception("Timeout calling %s %s after %ss", method, url, API_TIMEOUT)
            raise OpenDomoticaApiError(f"Timeout communicating with {url}") from err
        except ValueError as err:
            # response.json() raises this (json.JSONDecodeError) on a malformed body.
            _LOGGER.exception("Invalid response body from %s %s: %s", method, url, err)
            raise OpenDomoticaApiError(f"Invalid response body from {url}: {err}") from err
        except OpenDomoticaApiError:
            raise
        except Exception as err:  # noqa: BLE001 - last resort so callers never crash unlogged
            _LOGGER.exception("Unexpected error calling %s %s", method, url)
            raise OpenDomoticaApiError(f"Unexpected error communicating with {url}: {err}") from err
