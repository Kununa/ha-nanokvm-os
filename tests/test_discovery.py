"""Tests for discovery."""

from ipaddress import ip_address

import aiohttp
import pytest

from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.nanokvm_os.const import DOMAIN

from .conftest import DEVICE_KEY, ENTRY_DATA, TOKEN, URL, mock_device, ok, setup

INPUT = {CONF_API_TOKEN: TOKEN, CONF_VERIFY_SSL: True}


def service(
    hostname="NanoKVM.local.", address="192.0.2.10", port=443, proto="https"
) -> ZeroconfServiceInfo:
    """Return an announcement as NanoKVM OS sends it."""
    return ZeroconfServiceInfo(
        ip_address=ip_address(address),
        ip_addresses=[ip_address(address)],
        hostname=hostname,
        name=f"{hostname.split('.')[0]}._nanokvm._tcp.local.",
        port=port,
        properties={"proto": proto, "model": "PCIE"},
        type="_nanokvm._tcp.local.",
    )


async def discover(hass, info):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info
    )


async def test_discovered(hass, aioclient_mock, answers) -> None:
    result = await discover(hass, service())
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {
        "name": "nanokvm",
        "model": "PCIE",
        "url": URL,
        "token_url": f"{URL}/#/settings/system-users",
    }
    assert result["data_schema"]({CONF_API_TOKEN: TOKEN})[CONF_VERIFY_SSL] is False
    # Nothing is asked of the device before the user gives a token.
    assert aioclient_mock.mock_calls == []

    mock_device(aioclient_mock, answers)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["title"], result["data"]) == ("nanokvm", ENTRY_DATA)
    assert result["result"].unique_id == DEVICE_KEY


@pytest.mark.parametrize(
    ("info", "url"),
    [
        (service(port=80, proto="http"), "http://nanokvm.local"),
        (service(port=8443), "https://nanokvm.local:8443"),
    ],
)
async def test_scheme_and_port(hass, info, url) -> None:
    result = await discover(hass, info)
    assert result["description_placeholders"]["url"] == url


@pytest.mark.parametrize(
    ("address", "url"),
    [("192.0.2.10", "https://192.0.2.10"), ("2001:db8::1", "https://[2001:db8::1]")],
)
async def test_falls_back_to_the_address(
    hass, aioclient_mock, answers, address, url
) -> None:
    aioclient_mock.get(f"{URL}/api/vm/info", exc=aiohttp.ClientConnectionError())
    for path, data in (answers | {"/api/auth/account": {"role": "admin"}}).items():
        aioclient_mock.get(url + path, json=ok(data))
    result = await discover(hass, service(address=address))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == url


async def test_error_then_recovers(hass, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers, failures={"/api/vm/info": {"status": 401}})
    result = await discover(hass, service())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    assert result["errors"] == {"base": "invalid_auth"}
    # A rejected token isn't tried at the other address.
    assert len(aioclient_mock.mock_calls) == 1

    mock_device(aioclient_mock, answers)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_model_is_not_trusted(hass) -> None:
    info = service()
    info.properties["model"] = "[x](https://example.com)"
    result = await discover(hass, info)
    assert result["description_placeholders"]["model"] == "unknown model"


async def test_announced_twice(hass) -> None:
    await discover(hass, service())
    result = await discover(hass, service())
    assert result["reason"] == "already_in_progress"


@pytest.mark.parametrize(
    "info",
    [
        service(address="192.0.2.99"),
        service(hostname="renamed.local.", address="192.0.2.11"),
    ],
)
async def test_already_configured(hass, entry, aioclient_mock, answers, info) -> None:
    """Known by the name in its URL, or by an address the device reported."""
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    calls = len(aioclient_mock.mock_calls)
    result = await discover(hass, info)
    assert result["reason"] == "already_configured"
    assert entry.data == ENTRY_DATA
    assert len(aioclient_mock.mock_calls) == calls


async def test_known_device_at_a_new_name(hass, entry, aioclient_mock, answers) -> None:
    """The entry isn't loaded, so only the device key can tell."""
    url = "https://renamed.local"
    for path, data in (answers | {"/api/auth/account": {"role": "admin"}}).items():
        aioclient_mock.get(url + path, json=ok(data))
    result = await discover(
        hass, service(hostname="renamed.local.", address="192.0.2.99")
    )
    assert result["type"] is FlowResultType.FORM
    assert entry.data == ENTRY_DATA

    new = {**INPUT, CONF_API_TOKEN: "nkt_new"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)
    await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    assert entry.data == {CONF_URL: url, **new}


async def test_ignored_stays_ignored(hass) -> None:
    result = await discover(hass, service())
    flow = hass.config_entries.flow.async_get(result["flow_id"])
    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IGNORE},
        data={"unique_id": flow["context"]["unique_id"], "title": "nanokvm"},
    )
    await hass.async_block_till_done()
    result = await discover(hass, service())
    assert result["reason"] == "already_configured"


async def test_adding_by_hand_drops_the_discovery(hass, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    await discover(hass, service())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.flow.async_progress() == []
