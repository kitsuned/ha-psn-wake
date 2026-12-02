"""Fixtures use actual HA objects; PSN traffic is always intercepted."""

import time

import aiohttp
import pytest
from aioresponses import aioresponses

from custom_components.playstation_cloud_wake.api import PSNClient
from custom_components.playstation_cloud_wake.auth import PSNAuth
from custom_components.playstation_cloud_wake.models import Console, Tokens
from custom_components.playstation_cloud_wake.transport import Transport

pytest_plugins = ["pytest_homeassistant_custom_component"]

ACCOUNT = "1234567890123456789"
DUID = "ab" * 32
SID = "d771f6d5-936e-427f-87be-3477b18b5f05"
CONSOLE = Console(DUID, "PlayStation 5")
CREATED = {"remotePlaySessions": [{"sessionId": SID, "members": [{"accountId": ACCOUNT}]}]}
DEVICES = {
    "clients": [
        {
            "duid": DUID,
            "platform": "PS5",
            "device": {
                "name": "PlayStation 5",
                "enabledFeatures": ["remotePlay"],
            },
        }
    ]
}


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def responses():
    with aioresponses() as mocked:
        yield mocked


@pytest.fixture
async def client():
    async with aiohttp.ClientSession() as session:
        auth = PSNAuth(
            Transport(session), Tokens("access-secret", "refresh-secret", time.time() + 3600)
        )
        yield PSNClient(auth, ACCOUNT)


@pytest.fixture
def entry_data():
    return {
        "account_id": ACCOUNT,
        "device_uid": "0000000700410080" + "cd" * 16,
        "tokens": Tokens("access-secret", "refresh-secret", time.time() + 3600).as_dict(),
    }
