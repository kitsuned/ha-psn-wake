"""Manual Sony OAuth redirect flow."""

import secrets
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import PSNClient
from .auth import PSNAuth, authorization_url, generate_device_uid, parse_redirect
from .const import DOMAIN
from .transport import AuthenticationError, ForbiddenError, PSNError, RateLimitedError, Transport


class NoConsolesError(PSNError):
    """No wake-capable PS5 is currently linked."""


class PlayStationCloudWakeConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._device_uid = generate_device_uid()
        self._state = secrets.token_urlsafe(32)
        self._candidate: dict[str, Any] | None = None
        self._auth: PSNAuth | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_authorize(user_input)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        self._device_uid = self._get_reauth_entry().data["device_uid"]
        return await self.async_step_user()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-discover consoles and optionally replace authorization."""
        self._device_uid = self._get_reconfigure_entry().data["device_uid"]
        return await self.async_step_user()

    async def async_step_authorize(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                # Keep rotated credentials within the flow if discovery temporarily fails.
                if self._candidate is None:
                    if self._auth is None:
                        self._auth = PSNAuth(Transport(async_get_clientsession(self.hass)))
                    auth = self._auth
                    await auth.exchange_code(
                        parse_redirect(user_input["redirect_url"], self._state)
                    )
                    assert auth.tokens is not None
                    self._candidate = {
                        "device_uid": self._device_uid,
                        "tokens": auth.tokens.as_dict(),
                    }
                return await self._finish()
            except ValueError:
                errors["redirect_url"] = "invalid_redirect"
            except AuthenticationError:
                self._candidate = None
                self._auth = None
                errors["base"] = "invalid_auth"
            except ForbiddenError:
                errors["base"] = "forbidden"
            except RateLimitedError:
                errors["base"] = "rate_limited"
            except NoConsolesError:
                errors["base"] = "no_consoles"
            except PSNError:
                errors["base"] = "cannot_connect"
        return self.async_show_form(
            step_id="authorize",
            data_schema=vol.Schema(
                {
                    vol.Required("redirect_url"): TextSelector(
                        TextSelectorConfig(
                            type=TextSelectorType.TEXT,
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "authorization_url": authorization_url(self._device_uid, self._state)
            },
        )

    async def _finish(self) -> ConfigFlowResult:
        from .models import Tokens

        assert self._candidate is not None
        assert self._auth is not None
        auth = self._auth

        async def save(tokens: Tokens) -> None:
            assert self._candidate is not None
            self._candidate["tokens"] = tokens.as_dict()

        auth.on_tokens = save
        account_id = await auth.account_id()
        await self.async_set_unique_id(account_id)
        if self.source == "reauth":
            self._abort_if_unique_id_mismatch(reason="wrong_account")
        elif self.source == "reconfigure":
            self._abort_if_unique_id_mismatch(reason="wrong_account")
        else:
            self._abort_if_unique_id_configured()
        consoles = await PSNClient(auth, account_id).list_consoles()
        if not consoles and self.source not in ("reauth", "reconfigure"):
            raise NoConsolesError
        data = {**self._candidate, "account_id": account_id}
        if self.source in ("reauth", "reconfigure"):
            entry = (
                self._get_reauth_entry()
                if self.source == "reauth"
                else self._get_reconfigure_entry()
            )
            return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_create_entry(title="PlayStation Network", data=data)
