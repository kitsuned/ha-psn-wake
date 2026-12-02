"""Bounded HTTP transport. Never log URLs, bodies or underlying exceptions."""

import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import aiohttp

from .const import REQUEST_TIMEOUT


class PSNError(Exception):
    """Safe-to-display PSN error, containing no server-provided secrets."""


class AuthenticationError(PSNError):
    """Credentials were rejected; a new Sony login is needed."""


class ForbiddenError(PSNError):
    """Account or scope cannot perform this operation."""


class ProtocolError(PSNError):
    """Response schema differs from the supported protocol."""


class TransportError(PSNError):
    """Request outcome can be uncertain; do not replay POSTs."""


class HTTPError(PSNError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"PSN returned HTTP {status}")


class RateLimitedError(PSNError):
    def __init__(self, retry_after: float) -> None:
        self.retry_after = retry_after
        super().__init__(f"PSN requested a pause; retry after {retry_after:.0f} seconds")


def retry_after_seconds(value: str | None) -> float:
    """Accept seconds and HTTP-date; malformed values use a conservative minute."""
    if value:
        try:
            return (
                max(0.0, float(value))
                if value.isascii() and value.isdigit()
                else max(0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
            )
        except (ValueError, TypeError, OverflowError):
            pass
    return 60.0


class Transport:
    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session
        self._blocked_until = 0.0

    async def request(
        self,
        method: str,
        url: str,
        *,
        oauth: bool = False,
        empty_ok: bool = False,
        missing_ok: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if (remaining := self._blocked_until - time.monotonic()) > 0:
            raise RateLimitedError(remaining)
        try:
            async with self.session.request(
                method,
                url,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
                allow_redirects=False,
                **kwargs,
            ) as response:
                status = response.status
                # Do not parse or expose error bodies (they may echo credentials).
                if status == 401:
                    raise AuthenticationError("PSN rejected the authorization")
                if status == 403:
                    raise ForbiddenError("PSN denied this operation; check account and scopes")
                if status == 429 or (status >= 500 and "Retry-After" in response.headers):
                    delay = retry_after_seconds(response.headers.get("Retry-After"))
                    self._blocked_until = time.monotonic() + delay
                    raise RateLimitedError(delay)
                if method == "DELETE" and missing_ok and status == 404:
                    return {}
                if status == 400 and oauth:
                    try:
                        body = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        body = {}
                    if isinstance(body, dict) and body.get("error") == "invalid_grant":
                        raise AuthenticationError(
                            "Sony login or refresh token has expired or been revoked"
                        )
                if not 200 <= status < 300:
                    raise HTTPError(status)
                if empty_ok:
                    return {}
                try:
                    result = await response.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    raise ProtocolError("PSN returned invalid JSON") from None
                if not isinstance(result, dict):
                    raise ProtocolError("PSN returned an unexpected response")
                return result
        except (TimeoutError, aiohttp.ClientError):
            raise TransportError("PSN request failed; its outcome may be unknown") from None
