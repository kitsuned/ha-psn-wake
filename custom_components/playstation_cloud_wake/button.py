"""A button submits a wake command; it makes no claim about console power."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import async_wake
from .const import DOMAIN
from .models import Console

if TYPE_CHECKING:
    from . import PSNConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PSNConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(WakeButton(entry, console) for console in entry.runtime_data.consoles)


class WakeButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "wake_up"
    _attr_icon = "mdi:power"
    _attr_should_poll = False

    def __init__(self, entry: PSNConfigEntry, console: Console) -> None:
        self._entry = entry
        self._console = console
        identifier = f"{entry.unique_id}_{console.duid}"
        self._attr_unique_id = f"{identifier}_wake_up"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=console.name,
            manufacturer="Sony Interactive Entertainment",
            model="PlayStation 5",
        )

    async def async_press(self) -> None:
        await async_wake(self.hass, self._entry, self._console)
