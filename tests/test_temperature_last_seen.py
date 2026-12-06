"""Tests for temperature sensor last_seen timestamps."""
from datetime import datetime, timezone
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components.opendomotica_bridge.api import OpenDomoticaApiError
from custom_components.opendomotica_bridge.coordinator import (
    OpenDomoticaDataUpdateCoordinator,
    dt_util,
)
from custom_components.opendomotica_bridge.entity import OpenDomoticaBridgeEntity
from custom_components.opendomotica_bridge.sensor import OpenDomoticaSensor


def _init_entity(entity, coordinator, device_id):
    entity.coordinator = coordinator
    entity._device_id = device_id
    entity._attr_unique_id = device_id


class LastSeenTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = {
            "device_id": "1",
            "type": "20002",
            "attributes": {"current_value": {"value": "21"}},
        }
        self.coordinator = OpenDomoticaDataUpdateCoordinator.__new__(
            OpenDomoticaDataUpdateCoordinator
        )
        self.coordinator.client = Mock(
            async_get_devices_full=AsyncMock(return_value=[self.device]),
            async_get_climate_zones=AsyncMock(return_value=[]),
        )
        self.coordinator.data = {}
        self.coordinator.climate_zones = {}
        self.coordinator.last_seen = {}
        self.coordinator._consecutive_poll_failures = 0
        self.coordinator.async_update_listeners = Mock()
        self.time = datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc)
        self.clock = patch.object(dt_util, "utcnow", return_value=self.time)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.entity_init = patch.object(OpenDomoticaBridgeEntity, "__init__", _init_entity)
        self.entity_init.start()
        self.addCleanup(self.entity_init.stop)

    async def test_poll_updates_attribute_even_when_temperature_is_unchanged(self):
        self.coordinator.data = await self.coordinator._async_update_data()
        sensor = OpenDomoticaSensor(self.coordinator, "1")
        self.assertEqual(sensor.extra_state_attributes, {"last_seen": self.time.isoformat()})

        later = datetime(2026, 12, 6, 8, 1, tzinfo=timezone.utc)
        with patch.object(dt_util, "utcnow", return_value=later):
            self.coordinator.data = await self.coordinator._async_update_data()
        self.assertEqual(sensor.native_value, 21.0)
        self.assertEqual(sensor.extra_state_attributes, {"last_seen": later.isoformat()})

    async def test_push_and_failed_poll_do_not_update_last_seen(self):
        self.coordinator.data = await self.coordinator._async_update_data()
        sensor = OpenDomoticaSensor(self.coordinator, "1")
        self.now.return_value = datetime(2026, 12, 6, 8, 1, tzinfo=timezone.utc)
        self.coordinator.async_handle_push_update("1", "current_value", "22")
        self.assertEqual(sensor.extra_state_attributes, {"last_seen": self.time.isoformat()})
        self.coordinator.client.async_get_devices_full.side_effect = OpenDomoticaApiError("offline")
        self.coordinator.data = await self.coordinator._async_update_data()
        self.assertEqual(sensor.native_value, 22.0)
        self.assertEqual(sensor.extra_state_attributes, {"last_seen": self.time.isoformat()})

    async def test_missing_device_keeps_last_seen_and_other_sensors_do_not_expose_it(self):
        self.coordinator.data = await self.coordinator._async_update_data()
        self.now.return_value = datetime(2026, 12, 6, 8, 1, tzinfo=timezone.utc)
        self.coordinator.client.async_get_devices_full.return_value = [
            {"device_id": "2", "type": "20003", "attributes": {}}
        ]
        self.coordinator.data = await self.coordinator._async_update_data()
        self.assertEqual(self.coordinator.last_seen["1"], self.time.isoformat())
        self.assertIsNone(OpenDomoticaSensor(self.coordinator, "2").extra_state_attributes)

    async def test_climate_poll_failure_does_not_hide_successful_device_poll(self):
        self.coordinator.client.async_get_climate_zones.side_effect = OpenDomoticaApiError("offline")
        self.coordinator.data = await self.coordinator._async_update_data()
        sensor = OpenDomoticaSensor(self.coordinator, "1")
        self.assertEqual(sensor.extra_state_attributes, {"last_seen": self.time.isoformat()})


if __name__ == "__main__":
    unittest.main()
