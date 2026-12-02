"""Wire-level tests cover side effects, cancellation and credential rotation."""

import asyncio
import base64
import json
import re
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from aioresponses import CallbackResult

from custom_components.playstation_cloud_wake.auth import (
    authorization_url,
    generate_device_uid,
    parse_redirect,
)
from custom_components.playstation_cloud_wake.const import (
    CLIENTS_URL,
    COMMANDS_URL,
    REDIRECT_URI,
    SCOPE,
    SESSIONS_URL,
    TOKEN_URL,
)
from custom_components.playstation_cloud_wake.models import Console, Tokens
from custom_components.playstation_cloud_wake.transport import (
    AuthenticationError,
    ForbiddenError,
    HTTPError,
    ProtocolError,
    RateLimitedError,
    TransportError,
    retry_after_seconds,
)

from .conftest import ACCOUNT, CONSOLE, CREATED, DEVICES, DUID, SID

CLIENTS = re.compile(re.escape(CLIENTS_URL) + r"\?.*")
DELETE = f"{SESSIONS_URL}/{SID}/members/me"


def test_authorization_and_redirect():
    uid = generate_device_uid()
    assert len(uid) == 48 and uid.startswith("0000000700410080")
    query = parse_qs(urlsplit(authorization_url(uid, "nonce")).query)
    assert query["duid"] == [uid]
    assert query["scope"] == [SCOPE]
    assert parse_redirect(REDIRECT_URI + "?code=a%2Bb&state=nonce", "nonce") == "a+b"
    for value in [
        "https://evil.example/?code=x&state=nonce",
        REDIRECT_URI + "?code=x",
        REDIRECT_URI + "?code=x&code=y&state=nonce",
        REDIRECT_URI + "?code=x&state=wrong",
    ]:
        with pytest.raises(ValueError):
            parse_redirect(value, "nonce")


async def test_minimal_wake_wire_payload(client, responses):
    changes = []
    client.on_pending = AsyncMock(side_effect=lambda value: changes.append(value))
    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, payload={"commandId": "command"})
    responses.delete(DELETE, status=204)
    await client.wake_up(CONSOLE)
    command = next(
        calls[0] for (_, url), calls in responses.requests.items() if str(url) == COMMANDS_URL
    )
    detail = command.kwargs["json"]["commandDetail"]
    assert detail["duid"] == DUID
    assert detail["platform"] == "PS5" and detail["messageDestination"] == "SQS"
    initial = json.loads(detail["parameters"]["initialParams"])
    assert initial["accountId"] == int(ACCOUNT)
    assert initial["sessionId"] == SID and initial["roomId"] == 0
    assert len(base64.b64decode(initial["data1"])) == 16
    assert initial["data1"] != initial["data2"]
    assert command.kwargs["headers"]["User-Agent"] == "RpNetHttpUtilImpl"
    assert command.kwargs["allow_redirects"] is False
    assert "ssl" not in command.kwargs
    assert changes == [{DUID: SID}, {}]
    assert client.pending == {}


async def test_pagination_filters_disabled_consoles(client, responses):
    responses.get(CLIENTS, payload={"clients": DEVICES["clients"] * 10})
    responses.get(
        CLIENTS, payload={"clients": [{"platform": "PS5", "device": {"enabledFeatures": []}}]}
    )
    assert await client.list_consoles() == [CONSOLE]
    urls = [str(url) for _, url in responses.requests]
    assert any("offset=10" in url for url in urls)


async def test_refresh_single_flight_and_rotation(client, responses):
    client.auth.tokens = Tokens("old-access", "v3.full-token", 0)
    client.auth.on_tokens = AsyncMock()
    responses.post(
        TOKEN_URL,
        payload={"access_token": "new-access", "refresh_token": "rotated", "expires_in": 3600},
    )
    assert (
        await asyncio.gather(*(client.auth.access_token() for _ in range(10)))
        == ["new-access"] * 10
    )
    calls = next(iter(responses.requests.values()))
    assert len(calls) == 1
    assert calls[0].kwargs["data"]["refresh_token"] == "v3.full-token"
    assert client.auth.tokens.refresh_token == "rotated"
    client.auth.on_tokens.assert_awaited_once()


async def test_401_refreshes_then_replays_rejected_request(client, responses):
    responses.get(CLIENTS, status=401)
    responses.post(
        TOKEN_URL,
        payload={"access_token": "new-access", "refresh_token": "rotated", "expires_in": 3600},
    )
    responses.get(CLIENTS, payload=DEVICES)
    assert await client.list_consoles() == [CONSOLE]


@pytest.mark.parametrize(
    ("status", "error"),
    [(403, ForbiddenError), (404, HTTPError), (500, HTTPError), (503, HTTPError)],
)
async def test_command_error_cleans_session_without_replay(client, responses, status, error):
    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, status=status, body="sensitive server error")
    responses.delete(DELETE, status=204)
    with pytest.raises(error) as caught:
        await client.wake_up(CONSOLE)
    assert "sensitive" not in str(caught.value)
    assert client.pending == {}
    assert (
        len(
            next(
                calls for (_, url), calls in responses.requests.items() if str(url) == COMMANDS_URL
            )
        )
        == 1
    )


async def test_unknown_command_outcome_is_not_replayed(client, responses):
    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, exception=TimeoutError())
    responses.delete(DELETE, status=204)
    with pytest.raises(TransportError):
        await client.wake_up(CONSOLE)
    assert client.pending == {}


async def test_creation_timeout_is_not_replayed(client, responses):
    responses.post(SESSIONS_URL, exception=TimeoutError())
    with pytest.raises(TransportError):
        await client.wake_up(CONSOLE)
    assert len(responses.requests) == 1


async def test_retry_after_blocks_followup_and_retains_cleanup(client, responses):
    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, status=429, headers={"Retry-After": "120"})
    with pytest.raises(RateLimitedError):
        await client.wake_up(CONSOLE)
    assert client.pending == {DUID: SID}
    with pytest.raises(RateLimitedError):
        await client.wake_up(CONSOLE)
    assert len(responses.requests) == 2
    client.auth.transport._blocked_until = 0
    responses.delete(DELETE, status=404)
    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, payload={})
    responses.delete(DELETE, status=204)
    await client.wake_up(CONSOLE)
    assert not client.pending


async def test_cleanup_failure_prevents_new_session(client, responses):
    client.pending[DUID] = SID
    responses.delete(DELETE, status=500)
    with pytest.raises(HTTPError):
        await client.wake_up(CONSOLE)
    assert len(responses.requests) == 1
    assert client.pending == {DUID: SID}


async def test_malformed_session_member_still_cleans_up(client, responses):
    responses.post(
        SESSIONS_URL, payload={"remotePlaySessions": [{"sessionId": SID, "members": []}]}
    )
    responses.delete(DELETE, status=204)
    with pytest.raises(ProtocolError):
        await client.wake_up(CONSOLE)
    assert not client.pending


async def test_cancellation_during_creation_retrieves_id_and_cleans(client, responses):
    entered, finish = asyncio.Event(), asyncio.Event()

    async def create(url, **kwargs):
        entered.set()
        await finish.wait()
        return CallbackResult(payload=CREATED)

    responses.post(SESSIONS_URL, callback=create)
    responses.delete(DELETE, status=204)
    wake = asyncio.create_task(client.wake_up(CONSOLE))
    await entered.wait()
    wake.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await wake
    assert not client.pending
    assert all(str(url) != COMMANDS_URL for _, url in responses.requests)


async def test_cancelled_refresh_still_persists_rotation(client, responses):
    entered, finish = asyncio.Event(), asyncio.Event()
    client.auth.tokens = Tokens("old", "old-refresh", 0)
    client.auth.on_tokens = AsyncMock()

    async def refresh(url, **kwargs):
        entered.set()
        await finish.wait()
        return CallbackResult(
            payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600}
        )

    responses.post(TOKEN_URL, callback=refresh)
    task = asyncio.create_task(client.auth.access_token())
    await entered.wait()
    task.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client.auth.tokens.refresh_token == "rotated"
    client.auth.on_tokens.assert_awaited_once()


async def test_simultaneous_wakes_serialize_and_unload_cleans(client, responses):
    entered, finish = asyncio.Event(), asyncio.Event()

    async def command(url, **kwargs):
        entered.set()
        await finish.wait()
        return CallbackResult(payload={})

    responses.post(SESSIONS_URL, payload=CREATED, repeat=True)
    responses.post(COMMANDS_URL, callback=command, repeat=True)
    responses.delete(DELETE, status=204, repeat=True)
    first = asyncio.create_task(client.wake_up(CONSOLE))
    await entered.wait()
    second = asyncio.create_task(client.wake_up(CONSOLE))
    await asyncio.sleep(0)
    assert (
        len(
            next(
                calls for (_, url), calls in responses.requests.items() if str(url) == SESSIONS_URL
            )
        )
        == 1
    )
    await client.close()
    assert first.cancelled() and second.cancelled()
    assert not client.pending


async def test_account_after_code_exchange(client, responses):
    responses.post(
        TOKEN_URL, payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600}
    )
    await client.auth.exchange_code("authorization-code")
    request = next(iter(responses.requests.values()))[0]
    assert request.kwargs["data"]["code"] == "authorization-code"
    responses.get(TOKEN_URL + "/new", payload={"user_id": ACCOUNT})
    assert await client.auth.account_id() == ACCOUNT


async def test_revoked_refresh(client, responses):
    client.auth.tokens = Tokens("old", "invalid", 0)
    responses.post(
        TOKEN_URL, status=400, payload={"error": "invalid_grant", "error_description": "secret"}
    )
    with pytest.raises(AuthenticationError) as caught:
        await client.auth.access_token()
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("value", [None, "garbage", "-1", "NaN"])
def test_bad_retry_after(value):
    assert retry_after_seconds(value) == 60


def test_retry_after_date():
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    assert (
        58 < retry_after_seconds(format_datetime(datetime.now(UTC) + timedelta(seconds=60))) <= 60
    )


async def test_real_aiohttp_transport(aiohttp_server, socket_enabled):
    """Use a real TCP server, not aioresponses, for transport behavior."""
    import aiohttp
    from aiohttp import web

    from custom_components.playstation_cloud_wake.transport import Transport

    async def accept(request):
        assert request.headers["Authorization"] == "Bearer example"
        return web.json_response({"accepted": await request.json()})

    async def redirect(request):
        raise web.HTTPFound("/must-not-follow")

    app = web.Application()
    app.router.add_post("/command", accept)
    app.router.add_get("/redirect", redirect)
    server = await aiohttp_server(app)
    async with aiohttp.ClientSession() as session:
        transport = Transport(session)
        assert await transport.request(
            "POST",
            str(server.make_url("/command")),
            headers={"Authorization": "Bearer example"},
            json={"cloud": True},
        ) == {"accepted": {"cloud": True}}
        with pytest.raises(HTTPError) as caught:
            await transport.request("GET", str(server.make_url("/redirect")))
        assert caught.value.status == 302


@pytest.mark.parametrize(
    "body",
    [
        {"clients": None},
        {"clients": [{"device": {"enabledFeatures": ["remotePlay"]}, "duid": "invalid"}]},
    ],
)
async def test_bad_console_schema(client, responses, body):
    responses.get(CLIENTS, payload=body)
    with pytest.raises(ProtocolError):
        await client.list_consoles()


async def test_cleanup_on_command_cancellation(client, responses):
    entered = asyncio.Event()

    async def command(url, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, callback=command)
    responses.delete(DELETE, status=204)
    task = asyncio.create_task(client.wake_up(CONSOLE))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not client.pending


async def test_different_consoles_can_wake_in_parallel(client, responses):
    both = asyncio.Event()
    starts = 0

    async def command(url, **kwargs):
        nonlocal starts
        starts += 1
        if starts == 2:
            both.set()
        await both.wait()
        return CallbackResult(payload={})

    responses.post(SESSIONS_URL, payload=CREATED, repeat=True)
    responses.post(COMMANDS_URL, callback=command, repeat=True)
    responses.delete(DELETE, status=204, repeat=True)
    await asyncio.wait_for(
        asyncio.gather(client.wake_up(CONSOLE), client.wake_up(Console("cd" * 32, "Other PS5"))),
        timeout=2,
    )
    assert starts == 2


async def test_client_import_does_not_load_homeassistant():
    import subprocess
    import sys

    result = await asyncio.to_thread(
        subprocess.run,
        [
            sys.executable,
            "-c",
            (
                "import sys; from custom_components.playstation_cloud_wake.api import PSNClient; "
                "assert 'homeassistant' not in sys.modules"
            ),
        ],
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr


async def test_empty_accepted_command_response(client, responses):
    responses.post(SESSIONS_URL, payload=CREATED)
    responses.post(COMMANDS_URL, status=202, body="")
    responses.delete(DELETE, status=204)
    await client.wake_up(CONSOLE)
    assert not client.pending
