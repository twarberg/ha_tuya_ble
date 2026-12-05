"""The per-entry option that turns tilt control off for covers with tilt."""

from unittest.mock import MagicMock

from homeassistant.components.cover import CoverEntityFeature
from homeassistant.core import HomeAssistant

from custom_components.tuya_ble.config_flow import _settings_schema
from custom_components.tuya_ble.const import (
    CONF_CATEGORY,
    CONF_COVER_TILT,
    CONF_PRODUCT_ID,
    DOMAIN,
)


def _schema_keys(options: dict) -> set[str]:
    return {str(key) for key in _settings_schema(options).schema}


def test_tilt_option_offered_for_covers_with_tilt() -> None:
    """dy4dh1q0 maps a tilt datapoint, so the option is shown."""
    keys = _schema_keys({CONF_CATEGORY: "cl", CONF_PRODUCT_ID: "dy4dh1q0"})
    assert CONF_COVER_TILT in keys


def test_tilt_option_hidden_for_other_devices() -> None:
    """A device without a tilt datapoint does not get the option."""
    assert CONF_COVER_TILT not in _schema_keys(
        {CONF_CATEGORY: "cl", CONF_PRODUCT_ID: "kcy0x4pi"}
    )
    assert CONF_COVER_TILT not in _schema_keys(
        {CONF_CATEGORY: "szjqr", CONF_PRODUCT_ID: "3yqdo5yt"}
    )


async def _cover_features(hass: HomeAssistant, cover_tilt: bool) -> int:
    from custom_components.tuya_ble import cover

    device = MagicMock()
    device.category = "cl"
    device.product_id = "dy4dh1q0"
    data = MagicMock()
    data.device = device
    data.cover_tilt = cover_tilt
    entry = MagicMock()
    entry.entry_id = "entry"
    hass.data.setdefault(DOMAIN, {})["entry"] = data

    added = []
    original = cover.TuyaBLECover.__init__

    def fake_init(self, hass, coordinator, device, product, mapping):
        self._mapping = mapping

    cover.TuyaBLECover.__init__ = fake_init
    try:
        await cover.async_setup_entry(hass, entry, added.extend)
    finally:
        cover.TuyaBLECover.__init__ = original
    assert len(added) == 1
    return added[0].supported_features


async def test_tilt_on_by_default(hass: HomeAssistant) -> None:
    features = await _cover_features(hass, cover_tilt=True)
    assert features & CoverEntityFeature.SET_TILT_POSITION


async def test_tilt_off_removes_tilt_control(hass: HomeAssistant) -> None:
    features = await _cover_features(hass, cover_tilt=False)
    assert not features & CoverEntityFeature.SET_TILT_POSITION
    assert features & CoverEntityFeature.SET_POSITION
