"""Home Assistant integration for PSN cloud wake commands."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .api import PSNClient
from .auth import PSNAuth
from .const import DOMAIN
from .models import Console, Tokens
from .transport import AuthenticationError, PSNError, Transport

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, ServiceCall

    type PSNConfigEntry = ConfigEntry[RuntimeData]

PLATFORMS = ["button"]


@dataclass
class RuntimeData:
    client: PSNClient
    consoles: list[Console]


def _config_schema(config: dict[str, Any]) -> dict[str, Any]:
    # Keep HA imports lazy so the PSN client can also be used independently.
    from homeassistant.helpers import config_validation as cv

    return cv.config_entry_only_config_schema(DOMAIN)(config)


CONFIG_SCHEMA = _config_schema


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register a device-targeted action once, also when entries are unavailable."""
    import voluptuous as vol
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers import device_registry as dr

    async def wake_up(call: ServiceCall) -> None:
        registry = dr.async_get(hass)
        targets: list[tuple[PSNConfigEntry, Console]] = []
        for device_id in dict.fromkeys(call.data["device_id"]):
            device = registry.async_get(device_id)
            if device is None:
                raise HomeAssistantError("Unknown PlayStation device")
            found = False
            for entry in hass.config_entries.async_entries(DOMAIN):
                if entry.entry_id not in device.config_entries or not hasattr(
                    entry, "runtime_data"
                ):
                    continue
                for console in entry.runtime_data.consoles:
                    if (DOMAIN, f"{entry.unique_id}_{console.duid}") in device.identifiers:
                        targets.append((entry, console))
                        found = True
            if not found:
                raise HomeAssistantError("Selected device has no loaded PSN Wake entry")
        # Validate all targets before issuing any command. Execute every requested target.
        results = await asyncio.gather(
            *(async_wake(hass, entry, console) for entry, console in targets),
            return_exceptions=True,
        )
        if errors := [str(result) for result in results if isinstance(result, Exception)]:
            raise HomeAssistantError("; ".join(errors))

    hass.services.async_register(
        DOMAIN,
        "wake_up",
        wake_up,
        schema=vol.Schema(
            {
                vol.Required("device_id"): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
            }
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PSNConfigEntry) -> bool:
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    async def save_tokens(tokens: Tokens) -> None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "tokens": tokens.as_dict()}
        )

    async def save_pending(pending: dict[str, str]) -> None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "pending_sessions": pending}
        )

    auth = PSNAuth(
        Transport(async_get_clientsession(hass)),
        Tokens(**entry.data["tokens"]),
        save_tokens,
    )
    shared_locks = hass.data.setdefault(f"{DOMAIN}_locks", {})
    client = PSNClient(
        auth,
        entry.data["account_id"],
        pending=entry.data.get("pending_sessions"),
        on_pending=save_pending,
        locks=shared_locks,
    )
    try:
        await client.cleanup_pending()
        consoles = await client.list_consoles()
    except AuthenticationError as err:
        raise ConfigEntryAuthFailed(str(err)) from None
    except PSNError as err:
        raise ConfigEntryNotReady(str(err)) from None

    async def shutdown(event: Any) -> None:
        await client.close()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, shutdown))
    entry.runtime_data = RuntimeData(client, consoles)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PSNConfigEntry) -> bool:
    await entry.runtime_data.client.close()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_wake(hass: HomeAssistant, entry: PSNConfigEntry, console: Console) -> None:
    """Convert safe client failures into HA errors, including runtime reauthentication."""
    from homeassistant.exceptions import HomeAssistantError

    try:
        await entry.runtime_data.client.wake_up(console)
    except AuthenticationError as err:
        entry.async_start_reauth(hass)
        raise HomeAssistantError(
            "PSN authorization expired; reauthenticate the integration"
        ) from err
    except PSNError as err:
        raise HomeAssistantError(str(err)) from None
