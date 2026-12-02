"""Sony OAuth implementation independent of Home Assistant."""

import asyncio
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from aiohttp import BasicAuth

from .const import AUTHORIZE_URL, CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, SCOPE, TOKEN_URL
from .models import Tokens
from .transport import AuthenticationError, ProtocolError, Transport

TokenCallback = Callable[[Tokens], Awaitable[None]]


def generate_device_uid() -> str:
    return "0000000700410080" + secrets.token_hex(16)


def authorization_url(device_uid: str, state: str) -> str:
    return (
        AUTHORIZE_URL
        + "?"
        + urlencode(
            {
                "service_entity": "urn:service-entity:psn",
                "response_type": "code",
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "scope": SCOPE,
                "duid": device_uid,
                "state": state,
                "request_locale": "en_US",
                "ui": "pr",
                "service_logo": "ps",
                "layout_type": "popup",
                "smcid": "remoteplay",
                "prompt": "always",
                "PlatformPrivacyWs1": "minimal",
            }
        )
    )


def parse_redirect(value: str, state: str) -> str:
    parts = urlsplit(value.strip())
    expected = urlsplit(REDIRECT_URI)
    if (parts.scheme, parts.netloc, parts.path) != (
        expected.scheme,
        expected.netloc,
        expected.path,
    ) or parts.fragment:
        raise ValueError("Invalid Sony redirect URL")
    query = parse_qs(parts.query)
    if query.get("state") != [state] or len(query.get("code", [])) != 1 or "error" in query:
        raise ValueError("Invalid authorization code or state")
    return query["code"][0]


class PSNAuth:
    def __init__(
        self,
        transport: Transport,
        tokens: Tokens | None = None,
        on_tokens: TokenCallback | None = None,
    ) -> None:
        self.transport = transport
        self.tokens = tokens
        self.on_tokens = on_tokens
        self._lock = asyncio.Lock()

    async def _grant(self, data: dict[str, str]) -> Tokens:
        response = await self.transport.request(
            "POST",
            TOKEN_URL,
            oauth=True,
            auth=BasicAuth(CLIENT_ID, CLIENT_SECRET),
            data={**data, "scope": SCOPE, "redirect_uri": REDIRECT_URI},
        )
        try:
            access = response["access_token"]
            refresh = response.get("refresh_token") or (
                self.tokens.refresh_token if self.tokens else None
            )
            expiry = float(response["expires_in"])
            if (
                not isinstance(access, str)
                or not access
                or not isinstance(refresh, str)
                or not refresh
            ):
                raise ValueError
            if not 0 < expiry < 365 * 86400:
                raise ValueError
            tokens = Tokens(access, refresh, time.time() + expiry)
        except (KeyError, ValueError, TypeError, OverflowError):
            raise ProtocolError("Sony returned invalid token data") from None
        self.tokens = tokens
        # Persist rotated tokens before allowing another authenticated request.
        if self.on_tokens:
            await self.on_tokens(tokens)
        return tokens

    async def _protected_grant(self, data: dict[str, str]) -> Tokens:
        task = asyncio.create_task(self._grant(data))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # A refresh can rotate the token even if the caller is cancelled.
            await task
            raise

    async def exchange_code(self, code: str) -> Tokens:
        async with self._lock:
            return await self._protected_grant({"grant_type": "authorization_code", "code": code})

    async def access_token(self, rejected: str | None = None) -> str:
        async with self._lock:
            if self.tokens is None:
                raise AuthenticationError("Sony login is required")
            if self.tokens.expires_at <= time.time() + 60 or self.tokens.access_token == rejected:
                await self._protected_grant(
                    {"grant_type": "refresh_token", "refresh_token": self.tokens.refresh_token}
                )
            assert self.tokens is not None
            return self.tokens.access_token

    async def account_id(self) -> str:
        token = await self.access_token()
        response: dict[str, Any] = await self.transport.request(
            "GET",
            TOKEN_URL + "/" + quote(token, safe=""),
            auth=BasicAuth(CLIENT_ID, CLIENT_SECRET),
        )
        value = str(response.get("user_id", ""))
        if not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**64:
            raise ProtocolError("Sony returned an invalid account ID")
        return str(int(value))
