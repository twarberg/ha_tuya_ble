"""Connect retries for on-demand (keep_connection off) devices."""

from unittest.mock import MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError

from custom_components.tuya_ble.tuya_ble.const import CONNECT_ATTEMPTS
from custom_components.tuya_ble.tuya_ble.tuya_ble import TuyaBLEDevice


async def _failing_connect(keep_connection: bool) -> tuple[int, bool]:
    """Connect to an unreachable device; return (attempts, reconnect scheduled)."""
    device = TuyaBLEDevice(
        MagicMock(),
        BLEDevice(name="Mock", address="00:11:22:33:44:55", details=None),
        keep_connection=keep_connection,
    )
    with patch(
        "custom_components.tuya_ble.tuya_ble.tuya_ble.establish_connection",
        side_effect=BleakError("No backend with an available connection slot"),
    ) as establish, patch.object(device, "_schedule_reconnect") as reconnect:
        with pytest.raises(BleakNotFoundError):
            await device._ensure_connected()
    await device.stop()
    return establish.call_count, reconnect.called


@pytest.mark.asyncio
async def test_on_demand_unreachable_device_is_tried_once():
    """On demand: one attempt, no background reconnect."""
    attempts, reconnect_scheduled = await _failing_connect(keep_connection=False)
    assert attempts == 1
    assert reconnect_scheduled is False


@pytest.mark.asyncio
async def test_kept_connection_still_retries_and_reconnects():
    """Keep connection: unchanged, all attempts and a scheduled reconnect."""
    attempts, reconnect_scheduled = await _failing_connect(keep_connection=True)
    assert attempts == CONNECT_ATTEMPTS
    assert reconnect_scheduled is True
