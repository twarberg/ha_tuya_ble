"""Test for tuya_ble cover."""

from unittest.mock import Mock, AsyncMock
from homeassistant.core import HomeAssistant
from homeassistant.components.cover import CoverEntityDescription
from custom_components.tuya_ble.cover import TuyaBLECover, TuyaBLECoverMapping
from custom_components.tuya_ble.tuya_ble import TuyaBLEDataPointType

from . import *

CONFIG = {
    DEVICE_NAME: {
        **DEVICE_CONFIG,
        "entities": [
            {
                "entity_category": "None",
                "friendly_name": "Cover 1",
                "icon": "",
                "id": "cover",
                "platform": "cover",
                "restore_on_reconnect": False,
                "address": "12:23:44",
            }
        ],
    }
}


async def test_cover(hass: HomeAssistant) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.tuya_ble.const import DOMAIN
    from custom_components.tuya_ble.cloud import HASSTuyaBLEDeviceManager
    from custom_components.tuya_ble.devices import (
        TuyaBLEDevice,
        TuyaBLEProductInfo,
        TuyaBLECoordinator,
        TuyaBLEData,
    )
    from bleak.backends.device import BLEDevice

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "devices": CONFIG,
            "address": DEVICE_ADDRESS,
        },
        title="Mock TuyaBLE",
    )
    entry.add_to_hass(hass)

    ble_device = BLEDevice(name="bob", address="11:22:33", details="", rssi=-50)
    manager = HASSTuyaBLEDeviceManager(hass, entry.options.copy())
    device = TuyaBLEDevice(manager, ble_device)
    await device.initialize()
    product_info = TuyaBLEProductInfo("Fake Cover Product")

    # Mock _send_datapoints to prevent actual BLE calls and exceptions
    device._send_datapoints = AsyncMock()
    device.update = AsyncMock()

    hass.data.setdefault(DOMAIN, {})
    coordinator = TuyaBLECoordinator(hass, device)

    tuya_ble_hass_data = TuyaBLEData(
        title="Hello",
        device=device,
        manager=manager,
        product=product_info,
        coordinator=coordinator,
    )
    hass.data[DOMAIN][entry.entry_id] = tuya_ble_hass_data

    # Map our cover entity
    mapping = TuyaBLECoverMapping(
        description=CoverEntityDescription(
            key="ble_blind_controller",
        ),
        cover_state_dp_id=1,
        cover_position_set_dp=2,
        cover_position_dp_id=3,
    )

    entity = TuyaBLECover(hass, coordinator, device, product_info, mapping)
    entity.async_write_ha_state = Mock()

    # Initial state
    assert entity.available is False
    coordinator._async_handle_connect()
    assert entity.available is True
    assert entity.current_cover_position == 0

    # Update coordinator state: position DP 3 to 20 -> current_cover_position = 80
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 20)
    entity._handle_coordinator_update()
    assert entity.current_cover_position == 80

    # Call async_open_cover (sets state DP 1 to 0)
    await entity.async_open_cover()
    await hass.async_block_till_done()
    device._send_datapoints.assert_any_call([1])
    assert device.datapoints[1].value == 0

    # Call async_close_cover (sets state DP 1 to 2)
    await entity.async_close_cover()
    await hass.async_block_till_done()
    device._send_datapoints.assert_any_call([1])
    assert device.datapoints[1].value == 2

    # Call async_stop_cover (sets state DP 1 to 1)
    await entity.async_stop_cover()
    await hass.async_block_till_done()
    device._send_datapoints.assert_any_call([1])
    assert device.datapoints[1].value == 1

    # Call async_set_cover_position (sets position DP 2 to 100 - 70 = 30)
    await entity.async_set_cover_position(position=70)
    await hass.async_block_till_done()
    device._send_datapoints.assert_any_call([2])
    assert device.datapoints[2].value == 30


async def test_cover_inverted(hass: HomeAssistant) -> None:
    """cover_inverted swaps commands, positions and reported direction."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.tuya_ble.const import DOMAIN
    from custom_components.tuya_ble.cloud import HASSTuyaBLEDeviceManager
    from custom_components.tuya_ble.devices import (
        TuyaBLEDevice,
        TuyaBLEProductInfo,
        TuyaBLECoordinator,
        TuyaBLEData,
    )
    from bleak.backends.device import BLEDevice

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"devices": CONFIG, "address": DEVICE_ADDRESS},
        title="Mock TuyaBLE",
    )
    entry.add_to_hass(hass)

    ble_device = BLEDevice(name="bob", address="11:22:33", details="", rssi=-50)
    manager = HASSTuyaBLEDeviceManager(hass, entry.options.copy())
    device = TuyaBLEDevice(manager, ble_device)
    await device.initialize()
    product_info = TuyaBLEProductInfo("Curtain Robot")
    device._send_datapoints = AsyncMock()
    device.update = AsyncMock()

    coordinator = TuyaBLECoordinator(hass, device)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = TuyaBLEData(
        title="Hello",
        device=device,
        manager=manager,
        product=product_info,
        coordinator=coordinator,
    )

    mapping = TuyaBLECoverMapping(
        description=CoverEntityDescription(key="ble_curtain_controller"),
        cover_state_dp_id=1,
        cover_position_set_dp=2,
        cover_position_dp_id=3,
        cover_inverted=True,
    )
    entity = TuyaBLECover(hass, coordinator, device, product_info, mapping)
    entity.async_write_ha_state = Mock()
    coordinator._async_handle_connect()

    # Device position is reported as-is (no 100 - x)
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 20)
    entity._handle_coordinator_update()
    assert entity.current_cover_position == 20

    # Device reports "close" (2) while the curtain is opening
    device.datapoints._update_from_device(1, 0, 0, TuyaBLEDataPointType.DT_VALUE, 2)
    entity._handle_coordinator_update()
    assert entity.is_opening is True
    assert entity.is_closing is False

    # Open sends the device's "close" command and vice versa
    await entity.async_open_cover()
    await hass.async_block_till_done()
    assert device.datapoints[1].value == 2

    await entity.async_close_cover()
    await hass.async_block_till_done()
    assert device.datapoints[1].value == 0

    await entity.async_stop_cover()
    await hass.async_block_till_done()
    assert device.datapoints[1].value == 1

    # Position is sent without inversion
    await entity.async_set_cover_position(position=70)
    await hass.async_block_till_done()
    assert device.datapoints[2].value == 70


async def _make_status_poll_cover(hass: HomeAssistant, interval: int):
    """Build a cover entity whose mapping polls status at the given interval."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.tuya_ble.const import DOMAIN
    from custom_components.tuya_ble.cloud import HASSTuyaBLEDeviceManager
    from custom_components.tuya_ble.devices import (
        TuyaBLEDevice,
        TuyaBLEProductInfo,
        TuyaBLECoordinator,
        TuyaBLEData,
    )
    from bleak.backends.device import BLEDevice

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"devices": CONFIG, "address": DEVICE_ADDRESS},
        title="Mock TuyaBLE",
    )
    entry.add_to_hass(hass)

    ble_device = BLEDevice(name="bob", address="11:22:33", details="", rssi=-50)
    manager = HASSTuyaBLEDeviceManager(hass, entry.options.copy())
    device = TuyaBLEDevice(manager, ble_device)
    await device.initialize()
    product_info = TuyaBLEProductInfo("Venetian Blind Motor")
    device._send_datapoints = AsyncMock()
    device.update = AsyncMock()

    coordinator = TuyaBLECoordinator(hass, device)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = TuyaBLEData(
        title="Hello",
        device=device,
        manager=manager,
        product=product_info,
        coordinator=coordinator,
    )

    mapping = TuyaBLECoverMapping(
        description=CoverEntityDescription(key="ble_venetian_blind_motor"),
        cover_state_dp_id=1,
        cover_position_set_dp=2,
        cover_position_dp_id=3,
        status_poll_after_move=interval,
    )
    entity = TuyaBLECover(hass, coordinator, device, product_info, mapping)
    entity.async_write_ha_state = Mock()
    coordinator._async_handle_connect()
    return entity, device


async def test_cover_status_poll_after_move(hass: HomeAssistant) -> None:
    """A motor that never reports stopping is polled until it has settled."""
    from unittest.mock import patch

    entity, device = await _make_status_poll_cover(hass, 5)

    # Closed-ish: device position 80 -> HA position 20
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 80)
    entity._handle_coordinator_update()
    assert entity.current_cover_position == 20

    calls = 0

    async def fake_update() -> None:
        # Immediate request: still moving. Next one: fully open.
        nonlocal calls
        calls += 1
        if calls == 2:
            device.datapoints._update_from_device(
                3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 0
            )
            entity._handle_coordinator_update()

    device.update.side_effect = fake_update
    sleep = AsyncMock()
    with patch("custom_components.tuya_ble.cover._settle_sleep", sleep):
        await entity.async_open_cover()
        await entity._settle_task

    assert entity.current_cover_position == 100
    assert entity.is_opening is False
    assert device.update.await_count == 2
    # Start delay first, then the poll interval.
    assert [c.args[0] for c in sleep.await_args_list] == [3, 5, 5]


async def test_cover_status_poll_after_move_disabled(hass: HomeAssistant) -> None:
    """Mappings without status_poll_after_move are not polled."""
    entity, device = await _make_status_poll_cover(hass, 0)
    await entity.async_close_cover()
    await hass.async_block_till_done()
    assert entity._settle_task is None
    device.update.assert_not_awaited()


async def test_cover_status_poll_restarts_on_new_command(hass: HomeAssistant) -> None:
    """A new command cancels the poll for the previous one."""
    from unittest.mock import patch
    import asyncio

    entity, device = await _make_status_poll_cover(hass, 20)
    never = asyncio.Event()

    async def block(_seconds: float) -> None:
        await never.wait()

    with patch("custom_components.tuya_ble.cover._settle_sleep", block):
        await entity.async_open_cover()
        first = entity._settle_task
        await entity.async_stop_cover()
        await asyncio.sleep(0)
        assert first.cancelled() or first.done()
        assert entity._settle_task is not first
        entity._settle_task.cancel()


async def test_cover_status_poll_waits_for_command(hass: HomeAssistant) -> None:
    """Status is only requested after the move command has been sent.

    Asked any sooner, the motor reports its pre-move state (stopped), which
    would clear opening/closing and end the poll.
    """
    from unittest.mock import patch
    import asyncio

    entity, device = await _make_status_poll_cover(hass, 20)
    command_sent = asyncio.Event()

    async def slow_send(*_args, **_kwargs) -> None:
        await command_sent.wait()

    device._send_datapoints.side_effect = slow_send
    with patch("custom_components.tuya_ble.cover._settle_sleep", AsyncMock()):
        await entity.async_close_cover()
        for _ in range(5):
            await asyncio.sleep(0)
        device.update.assert_not_awaited()

        command_sent.set()
        for _ in range(5):
            await asyncio.sleep(0)
        device.update.assert_awaited()
        entity._settle_task.cancel()


async def test_cover_resends_command_the_motor_ignored(hass: HomeAssistant) -> None:
    """If the motor reports stopped where it was, the command is sent once more."""
    from unittest.mock import patch

    entity, device = await _make_status_poll_cover(hass, 20)

    # Closed: device position 100 -> HA position 0
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 100)
    entity._handle_coordinator_update()
    assert entity.current_cover_position == 0

    calls = 0

    async def fake_update() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            # Command acknowledged but ignored: still stopped, still closed.
            device.datapoints._update_from_device(
                1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1
            )
        else:
            # After the resend: fully open and stopped.
            device.datapoints._update_from_device(
                3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 0
            )
            device.datapoints._update_from_device(
                1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1
            )
        entity._handle_coordinator_update()

    device.update.side_effect = fake_update
    with patch("custom_components.tuya_ble.cover._settle_sleep", AsyncMock()):
        await entity.async_open_cover()
        await entity._settle_task

    assert device._send_datapoints.await_count == 2
    assert entity.current_cover_position == 100
    assert entity.is_opening is False


async def test_cover_does_not_resend_when_moving(hass: HomeAssistant) -> None:
    """A motor that reports moving after the command is not sent it again."""
    from unittest.mock import patch

    entity, device = await _make_status_poll_cover(hass, 20)
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 100)
    entity._handle_coordinator_update()

    calls = 0

    async def fake_update() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            # Moving: opening, part way.
            device.datapoints._update_from_device(
                1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 0
            )
            device.datapoints._update_from_device(
                3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 60
            )
        else:
            device.datapoints._update_from_device(
                3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 0
            )
            device.datapoints._update_from_device(
                1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1
            )
        entity._handle_coordinator_update()

    device.update.side_effect = fake_update
    with patch("custom_components.tuya_ble.cover._settle_sleep", AsyncMock()):
        await entity.async_open_cover()
        await entity._settle_task

    assert device._send_datapoints.await_count == 1
    assert entity.current_cover_position == 100


async def test_cover_stop_before_first_status_cancels_resend(
    hass: HomeAssistant,
) -> None:
    """A stop pressed before the first status check means no resend of open."""
    from unittest.mock import patch
    import asyncio

    entity, device = await _make_status_poll_cover(hass, 20)
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 100)
    entity._handle_coordinator_update()

    async def fake_update() -> None:
        # Motor reports stopped where it was (as after a stop).
        device.datapoints._update_from_device(1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1)
        entity._handle_coordinator_update()

    device.update.side_effect = fake_update
    release = asyncio.Event()

    async def held_sleep(_seconds: float) -> None:
        await release.wait()

    with patch("custom_components.tuya_ble.cover._settle_sleep", held_sleep):
        await entity.async_open_cover()
        open_poll = entity._settle_task
        await asyncio.sleep(0)
        await entity.async_stop_cover()
        await asyncio.sleep(0)
        assert open_poll.cancelled() or open_poll.done()
        release.set()
        await entity._settle_task
        await hass.async_block_till_done()

    sent = [c.args[0] for c in device._send_datapoints.await_args_list]
    assert len(sent) == 2  # open, stop; no resend
    assert device.datapoints[1].value == 1


async def test_cover_failed_command_does_not_stay_moving(hass: HomeAssistant) -> None:
    """If the command cannot be sent, the cover stops showing opening/closing."""
    from unittest.mock import patch

    entity, device = await _make_status_poll_cover(hass, 20)
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 100)
    device.datapoints._update_from_device(1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1)
    entity._handle_coordinator_update()

    device._send_datapoints.side_effect = OSError("no connection slot")
    with patch("custom_components.tuya_ble.cover._settle_sleep", AsyncMock()):
        await entity.async_open_cover()
        assert entity.is_opening is True
        await entity._settle_task

    assert entity.is_opening is False
    device.update.assert_not_awaited()
    # A later coordinator update must not bring "opening" back.
    entity._handle_coordinator_update()
    assert entity.is_opening is False


async def test_cover_stops_showing_moving_when_no_stop_is_reported(
    hass: HomeAssistant,
) -> None:
    """After the status window, a cover that never reported stopping is cleared."""
    from unittest.mock import patch

    entity, device = await _make_status_poll_cover(hass, 60)
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 80)
    entity._handle_coordinator_update()

    with patch("custom_components.tuya_ble.cover._settle_sleep", AsyncMock()):
        await entity.async_open_cover()
        await entity._settle_task

    assert device.update.await_count == 4  # 1 + 180 // 60
    assert entity.is_opening is False


async def test_cover_keeps_direction_until_command_is_sent(
    hass: HomeAssistant,
) -> None:
    """A "stopped" report that arrives before the command is sent (e.g. the
    status reply on connect) does not show a closing cover as open."""
    from unittest.mock import patch
    import asyncio

    entity, device = await _make_status_poll_cover(hass, 20)
    device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 0)
    entity._handle_coordinator_update()
    assert entity.current_cover_position == 100

    command_sent = asyncio.Event()

    async def slow_send(*_args, **_kwargs) -> None:
        await command_sent.wait()

    device._send_datapoints.side_effect = slow_send
    with patch("custom_components.tuya_ble.cover._settle_sleep", AsyncMock()):
        await entity.async_close_cover()
        await asyncio.sleep(0)
        assert entity.is_closing is True

        # Status reply on connect, before the close goes out: stopped, open.
        device.datapoints._update_from_device(1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1)
        entity._handle_coordinator_update()
        assert entity.is_closing is True

        command_sent.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        # Once sent, device reports are shown as they are again.
        device.datapoints._update_from_device(1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 2)
        entity._handle_coordinator_update()
        assert entity.is_closing is True
        device.datapoints._update_from_device(3, 0, 0, TuyaBLEDataPointType.DT_VALUE, 100)
        device.datapoints._update_from_device(1, 0, 0, TuyaBLEDataPointType.DT_ENUM, 1)
        entity._handle_coordinator_update()
        assert entity.is_closing is False
        assert entity.is_closed is True
        entity._settle_task.cancel()
