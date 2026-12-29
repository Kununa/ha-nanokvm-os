"""Tests for the config flow."""

from unittest.mock import Mock

import aiohttp
import pytest

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.data_entry_flow import FlowResultType

from custom_components.nanokvm_os.api import normalize_url
from custom_components.nanokvm_os.const import DOMAIN

from .conftest import DEVICE_KEY, ENTRY_DATA, URL, mock_device, setup


def test_normalize_url() -> None:
    assert normalize_url(" nanokvm.local ") == "https://nanokvm.local"
    assert normalize_url("192.0.2.10:8443") == "https://192.0.2.10:8443"
    assert normalize_url("http://nanokvm.local/#/desktop") == "http://nanokvm.local"
    for bad in ("", "ftp://nanokvm.local", "https://", "nanokvm.local:port"):
        with pytest.raises(ValueError):
            normalize_url(bad)


async def _start(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return result["flow_id"]


async def test_certificate_is_not_verified_by_default(hass) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    values = result["data_schema"]({CONF_URL: URL, CONF_API_TOKEN: "nkt_test"})
    assert values[CONF_VERIFY_SSL] is False


async def test_user(hass, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    result = await hass.config_entries.flow.async_configure(
        await _start(hass), {**ENTRY_DATA, CONF_URL: "nanokvm.local"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "nanokvm"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == DEVICE_KEY


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        ({"status": 401, "json": "unauthorized"}, "invalid_auth"),
        ({"exc": aiohttp.ClientConnectionError()}, "cannot_connect"),
        ({"status": 404, "text": "404 page not found"}, "cannot_connect"),
        (
            {"exc": aiohttp.ClientConnectorCertificateError(Mock(), Exception())},
            "invalid_certificate",
        ),
        ({"exc": RuntimeError()}, "unknown"),
        ({"json": {"code": 0, "msg": "", "data": {"deviceKey": ""}}}, "no_device_key"),
    ],
)
async def test_user_errors_then_recovers(
    hass, aioclient_mock, answers, failure, error
) -> None:
    mock_device(aioclient_mock, answers, failures={"/api/vm/info": failure})
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ENTRY_DATA)
    assert result["errors"] == {"base": error}

    mock_device(aioclient_mock, answers)
    result = await hass.config_entries.flow.async_configure(flow_id, ENTRY_DATA)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_invalid_url(hass) -> None:
    result = await hass.config_entries.flow.async_configure(
        await _start(hass), {**ENTRY_DATA, CONF_URL: "ftp://nanokvm.local"}
    )
    assert result["errors"] == {CONF_URL: "invalid_url"}


async def test_already_configured(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    result = await hass.config_entries.flow.async_configure(await _start(hass), ENTRY_DATA)
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("flow", ["reauth", "reconfigure"])
@pytest.mark.parametrize("same_device", [True, False])
async def test_reauth_and_reconfigure(
    hass, entry, aioclient_mock, answers, flow, same_device
) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    if not same_device:
        answers["/api/vm/info"]["deviceKey"] = "another"
        mock_device(aioclient_mock, answers)

    new = {CONF_API_TOKEN: "nkt_new"}
    if flow == "reauth":
        result = await entry.start_reauth_flow(hass)
    else:
        result = await entry.start_reconfigure_flow(hass)
        new |= {CONF_URL: URL, CONF_VERIFY_SSL: False}
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["token_url"] == (
        f"{URL}/#/settings/system-users"
    )

    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    if same_device:
        assert result["reason"] == f"{flow}_successful"
        assert entry.data == ENTRY_DATA | new
    else:
        assert result["reason"] == "wrong_device"
        assert entry.data == ENTRY_DATA
