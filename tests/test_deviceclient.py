"""Tests for the device client."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import nullcontext
from datetime import time
from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio
from aiomqtt import Client, Message, MqttError

from letpot.deviceclient import LetPotDeviceClient
from letpot.exceptions import LetPotConnectionException, LetPotFeatureException
from letpot.models import LightMode, LightSwitchMode, TemperatureUnit

from . import (
    AUTHENTICATION,
    DEVICE_STATUS_GARDEN_LPH21,
    DEVICE_STATUS_GROW_LIGHT_LPL69,
)


class MockMessagesIterator:
    """A simple iterator which waits for messages in a queue."""

    def __init__(self, queue=None):
        self.queue = queue or asyncio.Queue()
        self.next_call_count = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.next_call_count += 1
        item = await self.queue.get()
        if item is StopAsyncIteration:
            raise StopAsyncIteration
        return item


@pytest.fixture
async def device_client() -> LetPotDeviceClient:
    """Fixture for device client."""
    return LetPotDeviceClient(AUTHENTICATION)


@pytest_asyncio.fixture()
async def mock_aiomqtt() -> AsyncGenerator[MagicMock]:
    """Mock a aiomqtt.Client."""

    with patch("letpot.deviceclient.aiomqtt.Client") as mock_client_class:
        client = MagicMock(spec=Client)
        client.messages = MockMessagesIterator()

        mock_client_class.return_value.__aenter__.return_value = client

        yield mock_client_class


async def test_subscribe_setup_shutdown(
    device_client: LetPotDeviceClient, mock_aiomqtt: MagicMock
) -> None:
    """Test subscribing/unsubscribing creates a client and shuts it down."""
    device = "LPH21ABCD"

    # Test subscribing sets up a client + subscription
    await device_client.subscribe(device, lambda _: None)
    assert device_client._client is not None
    assert (
        device_client._connected is not None
        and device_client._connected.result() is True
    )

    # Test unsubscribing cancels the subscription + shuts down client
    await device_client.unsubscribe(device)
    assert device_client._client is None
    assert device_client._client_task.cancelled()


async def test_subscribe_multiple(
    device_client: LetPotDeviceClient, mock_aiomqtt: MagicMock
) -> None:
    """Test multiple subscriptions use one client and shuts down only when all are done."""
    device1 = "LPH21ABCD"
    device2 = "LPH21DEFG"

    await device_client.subscribe(device1, lambda _: None)
    await device_client.subscribe(device2, lambda _: None)
    assert device_client._client is not None
    assert device_client._client.subscribe.call_count == 2  # type: ignore[attr-defined]
    # Check number of calls on message queue. Nothing is sent so 1 call = 1 client.
    assert device_client._client.messages.next_call_count == 1  # type: ignore[attr-defined]

    await device_client.unsubscribe(device1)
    assert device_client._client.unsubscribe.call_count == 1  # type: ignore[attr-defined]
    assert device_client._client is not None

    await device_client.unsubscribe(device2)
    assert device_client._client is None
    assert device_client._client_task.cancelled()


async def test_subscribe_callback(
    device_client: LetPotDeviceClient, mock_aiomqtt: MagicMock
) -> None:
    """Test subscription receiving a status update passing it to the callback."""
    device1 = "LPH21ABCD"
    device2 = "LPH21DEFG"
    callback1 = MagicMock()
    callback2 = MagicMock()

    await device_client.subscribe(device1, callback1)
    await device_client.subscribe(device2, callback2)

    assert device_client._client is not None
    device_client._handle_message(
        Message(
            topic=f"{device1}/data",
            payload=b"4d0001126201000101010100000f000f1e01f4000000",
            qos=0,
            retain=False,
            mid=1,
            properties=None,
        )
    )
    # Only device1 should be called
    assert callback1.call_count == 1
    assert not callback2.called

    device_client._handle_message(
        Message(
            topic=f"{device2}/data",
            payload=b"4d0001126201000101010100000f000f1e01f4000000",
            qos=0,
            retain=False,
            mid=1,
            properties=None,
        )
    )
    # Only device2 should be called, device1 should be same as before
    assert callback1.call_count == 1
    assert callback2.call_count == 1

    # Shutdown gracefully
    await device_client.unsubscribe(device1)
    await device_client.unsubscribe(device2)


async def test_subscribe_failure_shutdown(
    device_client: LetPotDeviceClient, mock_aiomqtt: MagicMock
) -> None:
    """Test subscribing failure will shutdown the connection."""
    device = "LPH21ABCD"

    mock_mqtt = mock_aiomqtt.return_value.__aenter__.return_value
    mock_aiomqtt.return_value.__aenter__.side_effect = [
        MqttError("Operation timed out"),
        mock_mqtt,
    ]

    with pytest.raises(LetPotConnectionException):
        await device_client.subscribe(device, lambda _: None)

    assert device_client._client is None
    assert (
        device_client._client_task is not None
        and device_client._client_task.cancelled()
    )


async def test_unsubscribe_timeout(
    device_client: LetPotDeviceClient, mock_aiomqtt: MagicMock
) -> None:
    """Test unsubscribing timeout will still continue removing."""
    device = "LPH21ABCD"
    await device_client.subscribe(device, lambda _: None)

    mock_mqtt = mock_aiomqtt.return_value.__aenter__.return_value
    mock_mqtt.unsubscribe.side_effect = MqttError("Operation timed out")

    await device_client.unsubscribe(device)

    mock_mqtt.unsubscribe.assert_awaited_once_with(f"{device}/data")
    assert len(device_client._topics) == 0
    assert device_client._device_callbacks.get(device) is None
    assert (
        device_client._client_task is not None
        and device_client._client_task.cancelled()
    )


@pytest.mark.parametrize(
    ("serial", "expected_result"),
    [
        (
            "LPH21GHIJ",
            pytest.raises(LetPotFeatureException, match="missing required feature"),
        ),
        ("LPH62GHIJ", nullcontext()),
    ],
)
async def test_requires_feature_one(
    device_client: LetPotDeviceClient,
    mock_aiomqtt: MagicMock,
    serial: str,
    expected_result,
) -> None:
    """Test the requires_feature annotation requiring one feature."""
    # Prepare device client and mock status for use in call
    await device_client.subscribe(serial, lambda _: None)
    device_client._device_status_last[serial] = DEVICE_STATUS_GARDEN_LPH21

    with expected_result:
        await device_client.set_temperature_unit(serial, TemperatureUnit.CELSIUS)

    await device_client.unsubscribe(serial)


@pytest.mark.parametrize(
    ("serial", "expected_result"),
    [
        (
            "IGS01JKLM",
            pytest.raises(LetPotFeatureException, match="missing required feature"),
        ),
        ("LPH21JKLM", nullcontext()),
        ("LPH62JKLM", nullcontext()),
    ],
)
async def test_requires_feature_or(
    device_client: LetPotDeviceClient,
    mock_aiomqtt: MagicMock,
    serial: str,
    expected_result,
) -> None:
    """Test the requires_feature annotation requiring any of n features."""
    # Prepare device client and mock status for use in call
    await device_client.subscribe(serial, lambda _: None)
    device_client._device_status_last[serial] = DEVICE_STATUS_GARDEN_LPH21

    with expected_result:
        await device_client.set_light_brightness(serial, 500)

    await device_client.unsubscribe(serial)


# LPL69 status: on, flower mode, 735 days, 06:00-16:00, brightness 500, sunrise/sunset 60 min
LPL69_BASE = [81, 2, 1, 0, 0, 2, 223, 6, 0, 16, 0, 1, 244, 1, 60]


def _lpl69_packet(message: list[int], message_id: int = 0) -> str:
    """Build the expected published packet (maintype 1, subtype 19) for a message."""
    return "".join(f"{b:02x}" for b in [77, 0, message_id, len(message), *message])


@pytest.mark.parametrize(
    ("method", "args", "index_values"),
    [
        ("set_power", (False,), {2: 0}),
        ("set_light_mode", (LightMode.VEGETABLE,), {4: 1}),
        (
            "set_light_schedule",
            (time(7, 30), time(22, 15)),
            {7: 7, 8: 30, 9: 22, 10: 15},
        ),
        ("set_light_schedule", (time(8, 0), None), {7: 8}),
        ("set_light_schedule", (None, time(20, 45)), {9: 20, 10: 45}),
        ("set_light_brightness", (1000,), {11: 3, 12: 232}),
        ("set_light_brightness", (125,), {11: 0, 12: 125}),
        ("set_plant_days", (1,), {5: 0, 6: 1}),
        ("set_light_switch_mode", (LightSwitchMode.IMMEDIATE,), {13: 0}),
        ("set_light_switch_duration", (30,), {14: 30}),
    ],
)
async def test_lpl69_setters_publish_message(
    device_client: LetPotDeviceClient,
    mock_aiomqtt: MagicMock,
    method: str,
    args: tuple,
    index_values: dict[int, int],
) -> None:
    """Test that LPL69 setters change one setting and publish the full state."""
    serial = "LPL69A0A4"
    await device_client.subscribe(serial, lambda _: None)
    device_client._device_status_last[serial] = DEVICE_STATUS_GROW_LIGHT_LPL69

    await getattr(device_client, method)(serial, *args)

    expected = list(LPL69_BASE)
    for index, value in index_values.items():
        expected[index] = value
    mock_mqtt = mock_aiomqtt.return_value.__aenter__.return_value
    mock_mqtt.publish.assert_awaited_once_with(
        f"{serial}/cmd", payload=_lpl69_packet(expected)
    )

    await device_client.unsubscribe(serial)


async def test_lpl69_light_brightness_levels(
    device_client: LetPotDeviceClient,
) -> None:
    """Test the LPL69 brightness levels and that other values are rejected."""
    serial = "LPL69A0A4"
    assert device_client.get_light_brightness_levels(serial) == [
        125, 250, 375, 500, 625, 750, 875, 1000
    ]  # fmt: skip
    device_client._device_status_last[serial] = DEVICE_STATUS_GROW_LIGHT_LPL69
    with pytest.raises(LetPotFeatureException, match="light brightness"):
        await device_client.set_light_brightness(serial, 100)


@pytest.mark.parametrize("minutes", [-1, 256])
async def test_lpl69_light_switch_duration_out_of_range(
    device_client: LetPotDeviceClient, minutes: int
) -> None:
    """Test that an out of range sunrise/sunset duration is rejected."""
    serial = "LPL69A0A4"
    device_client._device_status_last[serial] = DEVICE_STATUS_GROW_LIGHT_LPL69
    with pytest.raises(LetPotFeatureException, match="light switch duration"):
        await device_client.set_light_switch_duration(serial, minutes)


async def test_lpl69_missing_garden_features(
    device_client: LetPotDeviceClient,
) -> None:
    """Test that garden-only features are unavailable for a grow light."""
    serial = "LPL69A0A4"
    device_client._device_status_last[serial] = DEVICE_STATUS_GROW_LIGHT_LPL69
    with pytest.raises(LetPotFeatureException, match="missing required feature"):
        await device_client.set_sound(serial, True)
    with pytest.raises(LetPotFeatureException, match="missing required feature"):
        await device_client.set_temperature_unit(serial, TemperatureUnit.CELSIUS)


async def test_grow_light_features_unavailable_for_garden(
    device_client: LetPotDeviceClient,
) -> None:
    """Test that grow light features are unavailable for a hydroponic garden."""
    serial = "LPH21ABCD"
    device_client._device_status_last[serial] = DEVICE_STATUS_GARDEN_LPH21
    with pytest.raises(LetPotFeatureException, match="missing required feature"):
        await device_client.set_light_switch_mode(serial, LightSwitchMode.IMMEDIATE)
    with pytest.raises(LetPotFeatureException, match="missing required feature"):
        await device_client.set_light_switch_duration(serial, 30)
