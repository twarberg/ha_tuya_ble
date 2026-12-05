"""Tests for requesting the device status right after connecting."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice

from custom_components.tuya_ble.tuya_ble.const import TuyaBLECode
from custom_components.tuya_ble.tuya_ble.manager import TuyaBLEDeviceCredentials
from custom_components.tuya_ble.tuya_ble.tuya_ble import TuyaBLEDevice


async def _connect(product_id: str) -> list[TuyaBLECode]:
    """Connect a mocked device and return the codes it sent, in order."""
    device = TuyaBLEDevice(
        MagicMock(),
        BLEDevice(name="Mock", address="00:11:22:33:44:55", details=None),
    )
    device._local_key = b"1234567890123456"
    device._device_info = TuyaBLEDeviceCredentials(
        device_id="dev123",
        product_id=product_id,
        product_name="Mock Product",
        product_model="Mock Model",
        category="cl",
        device_name="Mock Device",
        uuid="uuid123",
        local_key="1234567890123456",
        sec_key="seckey1234567890",
        functions=[],
        status_range=[],
    )

    client = AsyncMock()
    client.is_connected = True
    client.services.get_characteristic.return_value = MagicMock()
    sent: list[TuyaBLECode] = []

    async def send(code, data, response_to, wait_for_response):
        sent.append(code)
        if code == TuyaBLECode.FUN_SENDER_PAIR:
            device._is_paired = True
        return True

    with patch.object(device, "_start_notify_with_retry", return_value=True), patch.object(
        device, "_send_packet_while_connected", side_effect=send
    ), patch(
        "custom_components.tuya_ble.tuya_ble.tuya_ble.establish_connection",
        return_value=client,
    ):
        await device._ensure_connected()
    await device.stop()
    return sent


@pytest.mark.asyncio
async def test_status_requested_after_pairing_for_listed_product():
    """dy4dh1q0 gets a status request right after pairing."""
    sent = await _connect("dy4dh1q0")
    assert TuyaBLECode.FUN_SENDER_PAIR in sent
    assert sent[-1] == TuyaBLECode.FUN_SENDER_DEVICE_STATUS
    assert sent.index(TuyaBLECode.FUN_SENDER_DEVICE_STATUS) > sent.index(
        TuyaBLECode.FUN_SENDER_PAIR
    )


@pytest.mark.asyncio
async def test_no_status_request_for_other_products():
    """Other products connect as before."""
    sent = await _connect("prod123")
    assert TuyaBLECode.FUN_SENDER_PAIR in sent
    assert TuyaBLECode.FUN_SENDER_DEVICE_STATUS not in sent


@pytest.mark.asyncio
async def test_wait_until_quiet_waits_for_a_gap_in_packets():
    """Waits while packets keep arriving, returns once they stop."""
    import time

    device = TuyaBLEDevice(
        MagicMock(),
        BLEDevice(name="Mock", address="00:11:22:33:44:55", details=None),
    )
    device._last_packet_at = time.monotonic()
    start = time.monotonic()
    await device._wait_until_quiet(0.1, 2.0)
    assert 0.1 <= time.monotonic() - start < 1.0


@pytest.mark.asyncio
async def test_wait_until_quiet_gives_up_at_the_cap():
    """Never waits longer than the cap, even if packets keep coming."""
    import asyncio
    import time

    device = TuyaBLEDevice(
        MagicMock(),
        BLEDevice(name="Mock", address="00:11:22:33:44:55", details=None),
    )

    async def chatter() -> None:
        while True:
            device._last_packet_at = time.monotonic()
            await asyncio.sleep(0.01)

    task = asyncio.create_task(chatter())
    await asyncio.sleep(0)  # let the first packet "arrive"
    start = time.monotonic()
    await device._wait_until_quiet(0.1, 0.3)
    elapsed = time.monotonic() - start
    task.cancel()
    assert 0.3 <= elapsed < 0.6
