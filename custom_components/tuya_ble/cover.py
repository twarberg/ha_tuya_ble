"""The Tuya BLE integration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

from datetime import datetime, timezone
from enum import IntEnum
import logging
from collections.abc import Callable
from typing import Any

from homeassistant.components.cover import (
    CoverEntityDescription,
    CoverEntityFeature,
    CoverEntity,
    ATTR_POSITION,
    ATTR_TILT_POSITION,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .devices import TuyaBLEData, TuyaBLEEntity, TuyaBLEProductInfo
from .tuya_ble import TuyaBLEDataPointType, TuyaBLEDevice

_LOGGER = logging.getLogger(__name__)

# How long to keep requesting the status after a move command, for mappings
# that set status_poll_after_move.
STATUS_POLL_AFTER_MOVE_WINDOW = 180
# Seconds between the device acknowledging a move command and the first
# status request. Asked any sooner, the motor reports its state from before
# the move (stopped at the old position), which would end the poll early.
STATUS_POLL_START_DELAY = 3


async def _settle_sleep(seconds: float) -> None:
    """Sleep between status requests (patched in tests)."""
    await asyncio.sleep(seconds)


class TuyaCoverState(IntEnum):
    """State of cover"""

    OPEN = 0
    STOP = 1
    CLOSE = 2


@dataclass
class TuyaBLECoverMapping:
    """Model a DP, description and default values"""

    description: CoverEntityDescription

    cover_state_dp_id: int = 0
    cover_position_dp_id: int = 0
    cover_opening_mode_dp_id: int = 0
    cover_work_state_dp_id: int = 0
    cover_battery_dp_id: int = 0
    cover_motor_direction_dp_id: int = 0
    cover_set_upper_limit_dp_id: int = 0
    cover_factory_reset_dp_id: int = 0
    cover_position_set_dp: int = 0
    cover_tilt_dp_id: int = 0
    # Swap open/close commands, position and reported direction for motors
    # that use the opposite convention.
    cover_inverted: bool = False
    # Seconds between status requests after a move command, until the cover
    # reports it has stopped (0 = off). For motors that only push datapoint
    # reports on a connection where the status has been requested.
    status_poll_after_move: int = 0


@dataclass
class TuyaBLECategoryCoverMapping:
    """Models a dict of products and their mappings"""

    products: dict[str, list[TuyaBLECoverMapping]] | None = None
    mapping: list[TuyaBLECoverMapping] | None = None


# Blind Controller
# - [X] 1   - State (0=open, 1=stop, 2=close)
# - [X] 2   - Position (SET)
# - [X] 3   - Position (RAW)
# - [ ] 4   - Opening Mode
# - [ ] 5   - UNKNOWN?
# - [X] 7   - Work State (0=stdby, 1=success, 2=learning)
# - [X] 13  - Battery
# - [ ] 101 - Direction
# - [ ] 102 - Upper Limit
# - [ ] 103 - UNKNOWN? DT_BOOL
# - [ ] 104 - UNKNOWN? DT_BOOL
# - [X] 105 - Speed
# - [ ] 107 - Reset

# Curtain Controller
# - [X] 1   - State (0=open, 1=stop, 2=close)
# - [X] 2   - Position Set
# - [X] 3   - Position (RAW)
# - [X] 13  - Battery (RAW)


mapping: dict[str, TuyaBLECategoryCoverMapping] = {
    "cl": TuyaBLECategoryCoverMapping(
        products={
            **dict.fromkeys(
                ["4pbr8eig", "qqdxfdht", "ulughw4g", "vlwf3ud6"],
                [
                    TuyaBLECoverMapping(  # BLE Blind Controller
                        description=CoverEntityDescription(
                            key="ble_blind_controller",
                        ),
                        cover_state_dp_id=1,
                        cover_position_set_dp=2,
                        cover_position_dp_id=3,
                        cover_opening_mode_dp_id=4,
                        cover_work_state_dp_id=7,
                        cover_battery_dp_id=13,
                        cover_motor_direction_dp_id=101,
                        cover_set_upper_limit_dp_id=102,
                        cover_factory_reset_dp_id=107,
                    )
                ],
            ),
            "v3fzfd2y": [
                TuyaBLECoverMapping(
                    description=CoverEntityDescription(key="ble_blind_controller"),
                    cover_state_dp_id=1,
                    cover_position_set_dp=2,
                    cover_position_dp_id=3,
                    cover_work_state_dp_id=7,
                    cover_battery_dp_id=13,
                    cover_factory_reset_dp_id=102,
                )
            ],
            "kcy0x4pi": [
                TuyaBLECoverMapping(
                    description=CoverEntityDescription(key="ble_curtain_controller"),
                    cover_state_dp_id=1,
                    cover_position_set_dp=2,
                    cover_position_dp_id=3,
                    cover_battery_dp_id=13,
                )
            ],
            "cq7xquhj": [  # Curtain Robot (rechargeable)
                TuyaBLECoverMapping(
                    description=CoverEntityDescription(key="ble_curtain_controller"),
                    cover_state_dp_id=1,
                    cover_position_set_dp=2,
                    cover_position_dp_id=3,
                    cover_battery_dp_id=13,
                    cover_inverted=True,
                )
            ],
            "dy4dh1q0": [
                TuyaBLECoverMapping(
                    description=CoverEntityDescription(key="ble_venetian_blind_motor"),
                    cover_state_dp_id=1,
                    cover_position_set_dp=2,
                    cover_position_dp_id=3,
                    cover_tilt_dp_id=101,
                    status_poll_after_move=20,
                )
            ],
            "ousymtkt": [
                TuyaBLECoverMapping(
                    description=CoverEntityDescription(key="ble_blind_controller"),
                    cover_state_dp_id=1,
                    cover_position_set_dp=9,
                    cover_position_dp_id=8,
                )
            ],
        },
    ),
}


def get_mapping_by_device(device: TuyaBLEDevice) -> list[TuyaBLECategoryCoverMapping]:
    """For a given device, work out the category cover mapping"""
    return get_mapping_by_product(device.category, device.product_id)


def get_mapping_by_product(
    category_id: str | None, product_id: str | None
) -> list[TuyaBLECategoryCoverMapping]:
    """Cover mapping for a category and product ID."""
    category = mapping.get(category_id)
    if category is not None and category.products is not None:
        product_mapping = category.products.get(product_id)
        if product_mapping is not None:
            return product_mapping
        if category.mapping is not None:
            return category.mapping

    return []


class TuyaBLECover(TuyaBLEEntity, CoverEntity):
    """Representation of a Tuya BLE Cover."""

    platform = Platform.COVER

    _attr_is_closed = False
    _attr_current_cover_position = 0
    _attr_current_cover_tilt_position = 0

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: DataUpdateCoordinator,
        device: TuyaBLEDevice,
        product: TuyaBLEProductInfo,
        mapping: TuyaBLECoverMapping,
    ) -> None:
        super().__init__(hass, coordinator, device, product, mapping.description)
        self._mapping = mapping
        self._settle_task: asyncio.Task | None = None
        # Open/close command not yet sent, and the direction it moves in.
        self._pending_command: asyncio.Task | None = None
        self._pending_state: TuyaCoverState | None = None

    def _start_settle_poll(
        self,
        command: asyncio.Task | None,
        resend: Callable[[], asyncio.Task | None] | None = None,
        target: int | None = None,
    ) -> None:
        """Make sure the cover's final state reaches Home Assistant.

        Some motors (e.g. the A-OK AM24, product dy4dh1q0) only push
        datapoint reports on a connection where the device status has been
        requested. The status is requested at setup, but not after an
        on-demand (keep_connection off) reconnect or a dropped permanent
        connection, so the motor acknowledges the move but never reports
        that it stopped, and the cover stays at opening/closing.

        Request the status once the command has been sent and the motor has
        had STATUS_POLL_START_DELAY seconds to start; that both refreshes
        the state and makes such motors report their own stop. As a fallback,
        request it again every status_poll_after_move seconds while the
        cover still reports opening/closing, for up to
        STATUS_POLL_AFTER_MOVE_WINDOW seconds. Only mappings that set
        status_poll_after_move get this.

        If the first status shows the cover stopped where it was, short of
        `target` (HA position), the motor ignored the command: `resend` sends
        it once more.
        """
        if self._settle_task and not self._settle_task.done():
            self._settle_task.cancel()
        self._settle_task = None
        interval = self._mapping.status_poll_after_move
        if interval <= 0:
            return
        self._settle_task = self._hass.async_create_background_task(
            self._poll_until_settled(
                interval,
                command,
                resend,
                target,
                self._attr_current_cover_position,
            ),
            f"tuya_ble cover status poll {self._device.address}",
        )

    async def _request_status(self, attempt: int, attempts: int) -> None:
        _LOGGER.debug(
            "%s: requesting status after move (%d of %d)",
            self._device.name,
            attempt,
            attempts,
        )
        try:
            await self._device.update()
        except Exception:  # pylint: disable=broad-except
            _LOGGER.debug(
                "%s: status request after move failed",
                self._device.name,
                exc_info=True,
            )

    async def _poll_until_settled(
        self,
        interval: int,
        command: asyncio.Task | None,
        resend: Callable[[], asyncio.Task | None] | None = None,
        target: int | None = None,
        before: int | None = None,
    ) -> None:
        if not await self._wait_for_command_then_start_delay(command):
            self._mark_not_moving("the command could not be sent")
            return
        attempts = 1 + max(1, STATUS_POLL_AFTER_MOVE_WINDOW // interval)
        await self._request_status(1, attempts)
        if (
            resend is not None
            and target is not None
            and before is not None
            and before != target
            and not (self._attr_is_opening or self._attr_is_closing)
            and self._attr_current_cover_position == before
        ):
            _LOGGER.debug(
                "%s: cover did not start moving, sending the command again",
                self._device.name,
            )
            if not await self._wait_for_command_then_start_delay(resend()):
                self._mark_not_moving("the command could not be sent again")
                return
            await self._request_status(1, attempts)
        for attempt in range(2, attempts + 1):
            await _settle_sleep(interval)
            if not (self._attr_is_opening or self._attr_is_closing):
                return
            await self._request_status(attempt, attempts)
        await _settle_sleep(interval)
        if self._attr_is_opening or self._attr_is_closing:
            self._mark_not_moving("no stop was reported")

    def _mark_not_moving(self, reason: str) -> None:
        """Stop showing opening/closing when the move cannot be confirmed.

        The open/close command already set the state datapoint locally, so
        reset that too; otherwise the next coordinator update (e.g. on
        disconnect) would show opening/closing again.
        """
        _LOGGER.warning(
            "%s: %s, no longer showing the cover as moving",
            self._device.name,
            reason,
        )
        if self._mapping.cover_state_dp_id != 0:
            datapoint = self._device.datapoints[self._mapping.cover_state_dp_id]
            if datapoint and datapoint.value in (
                TuyaCoverState.OPEN,
                TuyaCoverState.CLOSE,
            ):
                datapoint._value = TuyaCoverState.STOP.value
        self._attr_is_opening = False
        self._attr_is_closing = False
        self.async_write_ha_state()

    @staticmethod
    async def _wait_for_command_then_start_delay(
        command: asyncio.Task | None,
    ) -> bool:
        """Wait for the command, then the start delay. False if it failed."""
        if command is not None:
            # asyncio.wait, not await: cancelling the poll (a newer command)
            # must not cancel the command itself.
            await asyncio.wait({command})
            if command.cancelled() or command.exception() is not None:
                return False
        await _settle_sleep(STATUS_POLL_START_DELAY)
        return True

    async def async_will_remove_from_hass(self) -> None:
        """Stop a pending status poll."""
        if self._settle_task and not self._settle_task.done():
            self._settle_task.cancel()
        await super().async_will_remove_from_hass()

    def _to_ha_position(self, raw: Any) -> int:
        """Device position -> HA position (0 = closed, 100 = open)."""
        return int(raw) if self._mapping.cover_inverted else 100 - int(raw)

    def _to_device_position(self, ha_position: Any) -> int:
        """HA position -> device position."""
        if self._mapping.cover_inverted:
            return int(ha_position)
        return 100 - int(ha_position)

    def _to_device_state(self, state: TuyaCoverState) -> TuyaCoverState:
        """HA command -> command the device expects."""
        if self._mapping.cover_inverted:
            if state == TuyaCoverState.OPEN:
                return TuyaCoverState.CLOSE
            if state == TuyaCoverState.CLOSE:
                return TuyaCoverState.OPEN
        return state

    @property
    def supported_features(self) -> CoverEntityFeature:
        """Return the supported features of the device."""
        result = (
            CoverEntityFeature.CLOSE
            | CoverEntityFeature.OPEN
            | CoverEntityFeature.SET_POSITION
            | CoverEntityFeature.STOP
        )
        if self._mapping.cover_tilt_dp_id != 0:
            result |= CoverEntityFeature.SET_TILT_POSITION
        return result

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        _LOGGER.debug(
            "Updated data for %s: %s",
            self._device.name,
            self._device.datapoints.__dict__(),
        )
        if self._mapping.cover_state_dp_id != 0:
            datapoint = self._device.datapoints[self._mapping.cover_state_dp_id]
            if datapoint:
                self._attr_is_opening = False
                self._attr_is_closing = False
                opening_value = (
                    TuyaCoverState.CLOSE
                    if self._mapping.cover_inverted
                    else TuyaCoverState.OPEN
                )
                closing_value = (
                    TuyaCoverState.OPEN
                    if self._mapping.cover_inverted
                    else TuyaCoverState.CLOSE
                )
                if datapoint.value == opening_value:
                    self._attr_is_opening = True
                elif datapoint.value == closing_value:
                    self._attr_is_closing = True

        if self._mapping.cover_position_dp_id != 0:
            datapoint = self._device.datapoints[self._mapping.cover_position_dp_id]
            if datapoint:
                self._attr_current_cover_position = self._to_ha_position(
                    datapoint.value
                )
                if self._attr_current_cover_position == 0:
                    self._attr_is_closed = True
                    self._attr_is_closing = False
                else:
                    self._attr_is_closed = False

                if self._attr_current_cover_position == 100:
                    self._attr_is_opening = False

        if self._mapping.cover_tilt_dp_id != 0:
            datapoint = self._device.datapoints[self._mapping.cover_tilt_dp_id]
            if datapoint:
                self._attr_current_cover_tilt_position = int(
                    (int(datapoint.value) - 1) / 9 * 100
                )

        self._apply_pending_command()
        self.async_write_ha_state()

    async def async_open_cover_tilt(self, **kwargs: Any) -> None:
        """Open the cover tilt."""
        if self._mapping.cover_tilt_dp_id != 0:
            datapoint = self._device.datapoints.get_or_create(
                self._mapping.cover_tilt_dp_id,
                TuyaBLEDataPointType.DT_VALUE,
                10,
            )
            if datapoint:
                self._hass.create_task(datapoint.set_value(10))

    async def async_close_cover_tilt(self, **kwargs: Any) -> None:
        """Close the cover tilt."""
        if self._mapping.cover_tilt_dp_id != 0:
            datapoint = self._device.datapoints.get_or_create(
                self._mapping.cover_tilt_dp_id,
                TuyaBLEDataPointType.DT_VALUE,
                1,
            )
            if datapoint:
                self._hass.create_task(datapoint.set_value(1))

    async def async_set_cover_tilt_position(self, **kwargs: Any) -> None:
        """Move the cover tilt to a specific position."""
        tilt_position = kwargs[ATTR_TILT_POSITION]
        new_tilt_position = round(tilt_position / 100 * 9 + 1)
        if self._mapping.cover_tilt_dp_id != 0:
            datapoint = self._device.datapoints.get_or_create(
                self._mapping.cover_tilt_dp_id,
                TuyaBLEDataPointType.DT_VALUE,
                new_tilt_position,
            )
            if datapoint:
                self._hass.create_task(datapoint.set_value(new_tilt_position))

    async def async_open_cover(self, **kwargs) -> None:
        """Open a cover."""
        await self._update_cover_state(TuyaCoverState.OPEN)

    async def async_stop_cover(self, **kwargs: logging.Any) -> None:
        """Stop a cover."""
        await self._update_cover_state(TuyaCoverState.STOP)

    async def async_close_cover(self, **kwargs) -> None:
        """Set new target temperature."""
        await self._update_cover_state(TuyaCoverState.CLOSE)

    async def _update_cover_state(self, state: TuyaCoverState) -> None:
        if self._mapping.cover_state_dp_id != 0:
            # In some circumstances (presumably due to a communication error in between where packets were lost)
            # It can be the case that the device does not update the state of the cover and does not accept new commands.
            # This is why a timer is here to verify that the state is updated and to manually request the status update
            # if no new data has come in within 1 second as it points to a communication error (as happened in tests with
            # the kcy0x4pi product).
            self._hass.add_job(
                self._validate_data_update_from_device_and_reconnect_if_needed(
                    time_now=datetime.now(timezone.utc)
                )
            )
            target = {TuyaCoverState.OPEN: 100, TuyaCoverState.CLOSE: 0}.get(state)

            def resend() -> asyncio.Task | None:
                task = self._update_cover_state_without_validation(state)
                self._set_pending_command(task, state)
                self._update_ha_state_for_cover_state(state)
                return task

            command = self._update_cover_state_without_validation(state)
            self._set_pending_command(command, state)
            self._update_ha_state_for_cover_state(state)
            self._start_settle_poll(command, resend, target)

    def _set_pending_command(
        self, command: asyncio.Task | None, state: TuyaCoverState
    ) -> None:
        """Remember an open/close command until it has been sent.

        Connecting can make the device report its current state (e.g. the
        status reply some motors need on connect) before the command goes
        out. That report says "stopped", which is true but would briefly
        show a closing cover as open; keep the commanded direction instead.
        """
        if state in (TuyaCoverState.OPEN, TuyaCoverState.CLOSE):
            self._pending_command = command
            self._pending_state = state
        else:
            self._pending_command = None
            self._pending_state = None

    def _apply_pending_command(self) -> None:
        """Show the direction of an open/close command not sent yet."""
        if self._pending_command is None or self._pending_command.done():
            self._pending_command = None
            self._pending_state = None
            return
        position = self._attr_current_cover_position
        self._attr_is_opening = (
            self._pending_state == TuyaCoverState.OPEN and position != 100
        )
        self._attr_is_closing = (
            self._pending_state == TuyaCoverState.CLOSE and position != 0
        )

    def _update_cover_state_without_validation(
        self, state: TuyaCoverState
    ) -> asyncio.Task | None:
        if self._mapping.cover_state_dp_id != 0:
            device_state = self._to_device_state(state)
            datapoint = self._device.datapoints.get_or_create(
                self._mapping.cover_state_dp_id,
                TuyaBLEDataPointType.DT_VALUE,
                device_state.value,
            )
            if datapoint:
                return self._hass.async_create_task(
                    datapoint.set_value(device_state.value)
                )
        return None

    async def _validate_data_update_from_device_and_reconnect_if_needed(
        self,
        sleep_ms: int = 1000,
        time_now: datetime | None = None,
    ) -> None:
        time_now = time_now or datetime.now(timezone.utc)
        await asyncio.sleep(sleep_ms / 1000.0)
        if self._device._is_paired and (
            not self._device.last_data_received
            or self._device.last_data_received < time_now
        ):
            _LOGGER.warning(
                "No data received from device (cover) %s within %dms, manually requesting status update",
                self._device.name,
                sleep_ms,
            )
            await self._device.update()

    def _update_ha_state_for_cover_state(self, state: TuyaCoverState) -> None:
        # sometimes the device does not update DP 1 so force the current state
        self._attr_is_closed = False
        self._attr_is_closing = False
        self._attr_is_opening = False

        if self._attr_current_cover_position == 0:
            self._attr_is_closed = True

        if state == TuyaCoverState.OPEN and self._attr_current_cover_position != 100:
            self._attr_is_opening = True
        elif state == TuyaCoverState.CLOSE and self._attr_current_cover_position != 0:
            self._attr_is_closing = True
        self.async_write_ha_state()

    async def async_set_cover_position(self, **kwargs: logging.Any) -> None:
        """Set cover position"""
        position = self._to_device_position(kwargs[ATTR_POSITION])
        if self._mapping.cover_position_set_dp != 0:
            datapoint = self._device.datapoints.get_or_create(
                self._mapping.cover_position_set_dp,
                TuyaBLEDataPointType.DT_VALUE,
                position,
            )
            if datapoint:

                def resend() -> asyncio.Task:
                    return self._hass.async_create_task(datapoint.set_value(position))

                self._start_settle_poll(resend(), resend, int(kwargs[ATTR_POSITION]))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Tuya BLE sensors."""
    data: TuyaBLEData = hass.data[DOMAIN][entry.entry_id]
    mappings = get_mapping_by_device(data.device)
    entities: list[TuyaBLECover] = []
    for mapping in mappings:
        if not data.cover_tilt and mapping.cover_tilt_dp_id != 0:
            mapping = replace(mapping, cover_tilt_dp_id=0)
        entities.append(
            TuyaBLECover(
                hass,
                data.coordinator,
                data.device,
                data.product,
                mapping,
            )
        )
    async_add_entities(entities)
