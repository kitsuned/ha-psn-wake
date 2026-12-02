"""Exercise the integration inside a real Home Assistant test instance."""

import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_get_all_descriptions
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.playstation_cloud_wake.const import (
    CLIENTS_URL,
    COMMANDS_URL,
    DOMAIN,
    REDIRECT_URI,
    SESSIONS_URL,
    TOKEN_URL,
)
from custom_components.playstation_cloud_wake.diagnostics import async_get_config_entry_diagnostics
from custom_components.playstation_cloud_wake.transport import AuthenticationError

from .conftest import ACCOUNT, CREATED, DEVICES, DUID, SID

CLIENTS = re.compile(re.escape(CLIENTS_URL) + r"\?.*")


def redirect_input(result):
    url = result["description_placeholders"]["authorization_url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    return {"redirect_url": REDIRECT_URI + "?" + urlencode({"code": "auth-code", "state": state})}


def entry(hass, entry_data, account=ACCOUNT):
    value = MockConfigEntry(domain=DOMAIN, unique_id=account, data=entry_data)
    value.add_to_hass(hass)
    return value


async def test_setup_button_service_and_unload(hass, responses, entry_data):
    value = entry(hass, entry_data)
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_setup(value.entry_id)
    await hass.async_block_till_done()
    assert value.state is ConfigEntryState.LOADED
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, value.entry_id)
    assert len(entities) == 1
    button = entities[0]
    assert button.domain == Platform.BUTTON
    assert button.unique_id == f"{ACCOUNT}_{DUID}_wake_up"
    device = dr.async_get(hass).async_get(button.device_id)
    assert device.model == "PlayStation 5"
    descriptions = await async_get_all_descriptions(hass)
    selector = descriptions[DOMAIN]["wake_up"]["fields"]["device_id"]["selector"]["device"]
    assert selector["multiple"] is True
    assert selector["filter"] == [{"integration": DOMAIN}]
    for service, data, target in [
        ("button", {"entity_id": button.entity_id}, None),
        (DOMAIN, {"device_id": [device.id]}, None),
        (DOMAIN, {}, {"device_id": device.id}),
    ]:
        responses.post(SESSIONS_URL, payload=CREATED)
        responses.post(COMMANDS_URL, payload={"commandId": "accepted"})
        responses.delete(f"{SESSIONS_URL}/{SID}/members/me", status=204)
        await hass.services.async_call(
            service,
            "press" if service == "button" else "wake_up",
            data,
            target=target,
            blocking=True,
        )
    assert value.data["pending_sessions"] == {}
    diagnostics = await async_get_config_entry_diagnostics(hass, value)
    assert diagnostics == {"version": 1, "pending_cleanup_count": 0, "console_count": 1}
    assert "secret" not in str(diagnostics) and ACCOUNT not in str(diagnostics)
    client = value.runtime_data.client
    assert await hass.config_entries.async_unload(value.entry_id)
    assert client._closed


async def test_refresh_is_saved_to_config_entry_and_reused_after_reload(
    hass, responses, entry_data
):
    entry_data["tokens"]["expires_at"] = 0
    value = entry(hass, entry_data)
    responses.post(
        TOKEN_URL, payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600}
    )
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_setup(value.entry_id)
    await hass.async_block_till_done()
    assert value.data["tokens"]["refresh_token"] == "rotated"
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_reload(value.entry_id)
    assert value.runtime_data.client.auth.tokens.refresh_token == "rotated"
    assert await hass.config_entries.async_unload(value.entry_id)


async def test_runtime_auth_failure_starts_reauth(hass, responses, entry_data):
    value = entry(hass, entry_data)
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_setup(value.entry_id)
    await hass.async_block_till_done()
    button = er.async_entries_for_config_entry(er.async_get(hass), value.entry_id)[0]
    with patch.object(
        value.runtime_data.client, "wake_up", side_effect=AuthenticationError("expired")
    ):
        with pytest.raises(HomeAssistantError, match="reauthenticate"):
            await hass.services.async_call(
                "button", "press", {"entity_id": button.entity_id}, blocking=True
            )
    await hass.async_block_till_done()
    assert any(
        flow["context"]["source"] == SOURCE_REAUTH
        for flow in hass.config_entries.flow.async_progress()
    )
    assert await hass.config_entries.async_unload(value.entry_id)


async def test_setup_revoked_credentials_requests_reauth(hass, responses, entry_data):
    entry_data["tokens"]["expires_at"] = 0
    value = entry(hass, entry_data)
    responses.post(TOKEN_URL, status=400, payload={"error": "invalid_grant"})
    assert not await hass.config_entries.async_setup(value.entry_id)
    assert value.state is ConfigEntryState.SETUP_ERROR
    await hass.async_block_till_done()
    assert any(
        flow["context"]["source"] == SOURCE_REAUTH
        for flow in hass.config_entries.flow.async_progress()
    )


async def test_service_rejects_unknown_device_before_side_effects(hass, responses, entry_data):
    value = entry(hass, entry_data)
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_setup(value.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="Unknown PlayStation"):
        await hass.services.async_call(DOMAIN, "wake_up", {"device_id": "invalid"}, blocking=True)
    assert len(responses.requests) == 1
    await hass.config_entries.async_unload(value.entry_id)


async def test_flow_sony_redirect(hass, responses):
    with patch("custom_components.playstation_cloud_wake.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert result["type"] is FlowResultType.FORM
        url = result["description_placeholders"]["authorization_url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        responses.post(
            TOKEN_URL,
            payload={"access_token": "new", "refresh_token": "refresh", "expires_in": 3600},
        )
        responses.get(TOKEN_URL + "/new", payload={"user_id": ACCOUNT})
        responses.get(CLIENTS, payload=DEVICES)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"redirect_url": REDIRECT_URI + "?" + urlencode({"code": "auth-code", "state": state})},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].unique_id == ACCOUNT
        assert result["data"]["tokens"]["refresh_token"] == "refresh"
        assert result["data"]["device_uid"] == parse_qs(urlsplit(url).query)["duid"][0]
        await hass.async_block_till_done()


async def test_flow_discovery_retry_keeps_tokens(hass, responses):
    with patch("custom_components.playstation_cloud_wake.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        responses.post(
            TOKEN_URL,
            payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600},
        )
        responses.get(TOKEN_URL + "/new", status=503)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], redirect_input(result)
        )
        assert result["errors"] == {"base": "cannot_connect"}
        responses.get(TOKEN_URL + "/new", payload={"user_id": ACCOUNT})
        responses.get(CLIENTS, payload=DEVICES)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], redirect_input(result)
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"]["tokens"]["refresh_token"] == "rotated"
        await hass.async_block_till_done()


async def test_reauth_updates_same_entry_and_preserves_pending(hass, responses, entry_data):
    entry_data["pending_sessions"] = {DUID: SID}
    value = entry(hass, entry_data)
    with patch("custom_components.playstation_cloud_wake.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_REAUTH, "entry_id": value.entry_id}, data=entry_data
        )
        responses.post(
            TOKEN_URL,
            payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600},
        )
        responses.get(TOKEN_URL + "/new", payload={"user_id": ACCOUNT})
        responses.get(CLIENTS, payload=DEVICES)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], redirect_input(result)
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reauth_successful"
        assert value.data["tokens"]["refresh_token"] == "rotated"
        assert value.data["pending_sessions"] == {DUID: SID}
        await hass.async_block_till_done()


async def test_multiple_accounts_and_consoles(hass, responses, entry_data):
    entries = []
    for account in [ACCOUNT, "987654321"]:
        value = entry(hass, {**entry_data, "account_id": account}, account)
        entries.append(value)
        devices = {"clients": DEVICES["clients"] + [{**DEVICES["clients"][0], "duid": "ef" * 32}]}
        responses.get(CLIENTS, payload=devices)
        assert await hass.config_entries.async_setup(value.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    buttons = [
        button
        for value in entries
        for button in er.async_entries_for_config_entry(registry, value.entry_id)
    ]
    assert len(buttons) == 4
    assert len({button.unique_id for button in buttons}) == 4
    for value in entries:
        await hass.config_entries.async_unload(value.entry_id)


async def test_flow_invalid_redirect_does_not_contact_sony(hass, responses):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"redirect_url": "https://evil.example/?code=secret"}
    )
    assert result["errors"] == {"redirect_url": "invalid_redirect"}
    assert not responses.requests


async def test_flow_no_console_can_retry_without_reusing_code(hass, responses):
    with patch("custom_components.playstation_cloud_wake.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        responses.post(
            TOKEN_URL,
            payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600},
        )
        responses.get(TOKEN_URL + "/new", payload={"user_id": ACCOUNT}, repeat=True)
        responses.get(CLIENTS, payload={"clients": []})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], redirect_input(result)
        )
        assert result["errors"] == {"base": "no_consoles"}
        responses.get(CLIENTS, payload=DEVICES)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], redirect_input(result)
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()


async def test_reauth_rejects_different_account(hass, responses, entry_data):
    value = entry(hass, entry_data)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_REAUTH, "entry_id": value.entry_id}, data=entry_data
    )
    responses.post(
        TOKEN_URL, payload={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600}
    )
    responses.get(TOKEN_URL + "/new", payload={"user_id": "999"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], redirect_input(result)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert value.data["tokens"]["refresh_token"] == "refresh-secret"


async def test_restart_cleans_persisted_session_before_discovery(hass, responses, entry_data):
    entry_data["pending_sessions"] = {DUID: SID}
    value = entry(hass, entry_data)
    responses.delete(f"{SESSIONS_URL}/{SID}/members/me", status=204)
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_setup(value.entry_id)
    assert value.data["pending_sessions"] == {}
    assert [method for method, url in responses.requests] == ["DELETE", "GET"]
    await hass.config_entries.async_unload(value.entry_id)


async def test_homeassistant_stop_closes_client(hass, responses, entry_data):
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP

    value = entry(hass, entry_data)
    responses.get(CLIENTS, payload=DEVICES)
    assert await hass.config_entries.async_setup(value.entry_id)
    client = value.runtime_data.client
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert client._closed
    await hass.config_entries.async_unload(value.entry_id)


@pytest.mark.parametrize("failure_stage", ["account", "consoles"])
async def test_flow_can_authorize_again_after_credentials_rejected(hass, responses, failure_stage):
    with patch("custom_components.playstation_cloud_wake.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        responses.post(
            TOKEN_URL,
            payload={"access_token": "first", "refresh_token": "first-refresh", "expires_in": 3600},
        )
        if failure_stage == "account":
            responses.get(TOKEN_URL + "/first", status=401)
        else:
            responses.get(TOKEN_URL + "/first", payload={"user_id": ACCOUNT})
            responses.get(CLIENTS, status=401)
            responses.post(TOKEN_URL, status=400, payload={"error": "invalid_grant"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], redirect_input(result)
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}
        responses.post(
            TOKEN_URL,
            payload={
                "access_token": "second",
                "refresh_token": "second-refresh",
                "expires_in": 3600,
            },
        )
        responses.get(TOKEN_URL + "/second", payload={"user_id": ACCOUNT})
        responses.get(CLIENTS, payload=DEVICES)
        new_redirect = redirect_input(result)
        new_redirect["redirect_url"] = new_redirect["redirect_url"].replace("auth-code", "new-code")
        result = await hass.config_entries.flow.async_configure(result["flow_id"], new_redirect)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"]["tokens"]["refresh_token"] == "second-refresh"
        await hass.async_block_till_done()
