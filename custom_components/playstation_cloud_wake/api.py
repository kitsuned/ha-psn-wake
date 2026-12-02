"""Minimal PSN PS5 cloud wake client, with no Home Assistant imports."""

import asyncio
import base64
import json
import secrets
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

from .auth import PSNAuth
from .const import CLIENTS_URL, COMMANDS_URL, SESSIONS_URL
from .models import Console
from .transport import AuthenticationError, ProtocolError, PSNError

PendingCallback = Callable[[dict[str, str]], Awaitable[None]]


class PSNClient:
    def __init__(
        self,
        auth: PSNAuth,
        account_id: str,
        *,
        pending: dict[str, str] | None = None,
        on_pending: PendingCallback | None = None,
        locks: dict[str, asyncio.Lock] | None = None,
    ) -> None:
        self.auth = auth
        self.account_id = account_id
        self.pending = dict(pending or {})
        self.on_pending = on_pending
        self._locks = locks if locks is not None else {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

    async def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        token = await self.auth.access_token()
        for attempt in range(2):
            try:
                return await self.auth.transport.request(
                    method,
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json; charset=utf-8",
                        "User-Agent": "RpNetHttpUtilImpl",
                    },
                    **kwargs,
                )
            except AuthenticationError:
                if attempt:
                    raise
                # Explicit 401 means rejection, so replay after refresh is safe.
                # Timeouts, 429s and 5xx never enter this path.
                token = await self.auth.access_token(rejected=token)
        raise AssertionError("Unreachable")

    async def list_consoles(self) -> list[Console]:
        consoles: dict[str, Console] = {}
        for offset in range(0, 1000, 10):
            response = await self._request(
                "GET",
                CLIENTS_URL,
                params={
                    "platform": "PS5",
                    "includeFields": "device",
                    "limit": 10,
                    "offset": offset,
                },
            )
            clients = response.get("clients")
            if not isinstance(clients, list):
                raise ProtocolError("PSN returned an invalid console list")
            for item in clients:
                try:
                    device = item["device"]
                    if item.get("platform", "PS5") != "PS5" or "remotePlay" not in device.get(
                        "enabledFeatures", []
                    ):
                        continue
                    duid, name = item["duid"], device.get("name", "PlayStation 5")
                    if (
                        not isinstance(duid, str)
                        or len(duid) != 64
                        or len(bytes.fromhex(duid)) != 32
                    ):
                        raise ValueError
                    if not isinstance(name, str):
                        raise ValueError
                    consoles[duid.lower()] = Console(duid.lower(), name)
                except (KeyError, TypeError, ValueError, AttributeError):
                    raise ProtocolError("PSN returned invalid console data") from None
            if len(clients) < 10:
                return list(consoles.values())
        raise ProtocolError("PSN console pagination exceeded its safety limit")

    async def _save_pending(self) -> None:
        if self.on_pending:
            await self.on_pending(dict(self.pending))

    async def _create_session(self, duid: str) -> str:
        response = await self._request(
            "POST",
            SESSIONS_URL,
            json={
                "remotePlaySessions": [
                    {
                        "members": [
                            {
                                "accountId": "me",
                                "deviceUniqueId": "me",
                                "platform": "me",
                                "pushContexts": [{"pushContextId": str(uuid4())}],
                            }
                        ]
                    }
                ],
            },
        )
        try:
            entry = response["remotePlaySessions"][0]
            sid = entry["sessionId"]
            if not isinstance(sid, str) or str(UUID(sid)) != sid:
                raise ValueError
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ProtocolError(
                "PSN did not return a usable session ID; session outcome is unknown"
            ) from None
        # Remember the ID before checking other fields so malformed responses can be cleaned up.
        self.pending[duid] = sid
        await self._save_pending()
        try:
            if str(entry["members"][0]["accountId"]) != self.account_id:
                raise ValueError
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProtocolError("Session account differs from the configured PSN account") from None
        return sid

    async def _cleanup(self, duid: str) -> None:
        if sid := self.pending.get(duid):
            await self._request(
                "DELETE",
                f"{SESSIONS_URL}/{quote(sid, safe='')}/members/me",
                empty_ok=True,
                missing_ok=True,
            )
            del self.pending[duid]
            await self._save_pending()

    async def wake_up(self, console: Console) -> None:
        if self._closed:
            raise PSNError("PSN client is unloading")
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        try:
            async with self._locks.setdefault(console.duid, asyncio.Lock()):
                # Never create another session while cleanup of a known session is pending.
                await self._cleanup(console.duid)
                try:
                    create = asyncio.create_task(self._create_session(console.duid))
                    try:
                        sid = await asyncio.shield(create)
                    except asyncio.CancelledError:
                        await create  # Retrieve and persist the session ID before cleanup.
                        raise
                    params = {
                        "accountId": int(self.account_id),
                        "roomId": 0,
                        "sessionId": sid,
                        "clientType": "Windows",
                        "data1": base64.b64encode(secrets.token_bytes(16)).decode(),
                        "data2": base64.b64encode(secrets.token_bytes(16)).decode(),
                    }
                    await self._request(
                        "POST",
                        COMMANDS_URL,
                        empty_ok=True,
                        json={
                            "commandDetail": {
                                "commandType": "remotePlay",
                                "duid": console.duid,
                                "messageDestination": "SQS",
                                "platform": "PS5",
                                "parameters": {
                                    "initialParams": json.dumps(params, separators=(",", ":"))
                                },
                            }
                        },
                    )
                finally:
                    # Wait for cleanup even when the caller was cancelled. A failure leaves
                    # the persisted ID for the next explicit call, with no replay of the wake.
                    cleanup = asyncio.create_task(self._cleanup(console.duid))
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        await cleanup
                        raise
        finally:
            self._tasks.discard(task)

    async def cleanup_pending(self) -> None:
        """Retry only known, idempotent cleanup after a Home Assistant restart."""
        for duid in list(self.pending):
            async with self._locks.setdefault(duid, asyncio.Lock()):
                await self._cleanup(duid)

    async def close(self) -> None:
        """Cancel active operations and await their cleanup; do not close HA's session."""
        self._closed = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
