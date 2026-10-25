"""Sensors for AquaTrax."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AquaTraxConfigEntry, AquaTraxCoordinator, AquaTraxData


@dataclass(frozen=True, kw_only=True)
class AquaTraxSensorDescription(SensorEntityDescription):
    """Describes an AquaTrax sensor."""

    value_fn: Callable[[AquaTraxData], Any]
    attrs_fn: Callable[[AquaTraxCoordinator], dict[str, Any]] | None = None


SENSORS: tuple[AquaTraxSensorDescription, ...] = (
    AquaTraxSensorDescription(
        key="latest_data",
        translation_key="latest_data",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.latest_hour_end,
        attrs_fn=lambda c: {"statistic_id": c.statistic_id},
    ),
    AquaTraxSensorDescription(
        key="last_full_day",
        translation_key="last_full_day",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        suggested_display_precision=0,
        value_fn=lambda d: d.last_full_day_gallons,
        attrs_fn=lambda c: {
            "date": c.data.last_full_day.isoformat() if c.data.last_full_day else None
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AquaTraxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up AquaTrax sensors."""
    coordinator = entry.runtime_data
    async_add_entities(AquaTraxSensor(coordinator, d) for d in SENSORS)


class AquaTraxSensor(CoordinatorEntity[AquaTraxCoordinator], SensorEntity):
    """A sensor backed by the AquaTrax coordinator."""

    _attr_has_entity_name = True
    entity_description: AquaTraxSensorDescription

    def __init__(
        self, coordinator: AquaTraxCoordinator, description: AquaTraxSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name=f"AquaTrax {coordinator.client.utility.name} water meter",
            manufacturer="AquaTrax",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator) if fn else None
