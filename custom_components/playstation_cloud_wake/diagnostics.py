"""Allowlisted diagnostics deliberately exclude all identifiers and credentials."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    from . import PSNConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: PSNConfigEntry,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "version": entry.version,
        "pending_cleanup_count": len(entry.data.get("pending_sessions", {})),
    }
    if hasattr(entry, "runtime_data"):
        result["console_count"] = len(entry.runtime_data.consoles)
    return result
