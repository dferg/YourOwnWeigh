"""Sensors: one device per person, one sensor per metric that person has."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CONF_URL,
    PERCENTAGE,
    UnitOfMass,
    UnitOfSpeed,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import YourOwnWeighConfigEntry, YourOwnWeighCoordinator
from .model import Value

LAST_MEASURED = "last_measured"


def _mass(key: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    )


def _plain(key: str, unit: str | None, precision: int) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=unit,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=precision,
    )


# Keys are the Readings API's named metrics.
METRICS: dict[str, SensorEntityDescription] = {
    d.key: d
    for d in (
        _mass("weight_kg"),
        _mass("fat_mass_kg"),
        _plain("fat_ratio_pct", PERCENTAGE, 1),
        _mass("fat_free_mass_kg"),
        _mass("muscle_mass_kg"),
        _mass("water_mass_kg"),
        _mass("bone_mass_kg"),
        _plain("heart_rate_bpm", "bpm", 0),
        _plain("visceral_fat_index", None, 1),
        _plain("basal_metabolic_rate_kcal", "kcal/d", 0),
        _plain("metabolic_age_years", UnitOfTime.YEARS, 0),
        SensorEntityDescription(
            key="pulse_wave_velocity_mps",
            translation_key="pulse_wave_velocity_mps",
            device_class=SensorDeviceClass.SPEED,
            native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
        ),
        _plain("vascular_age_years", UnitOfTime.YEARS, 0),
    )
}
LAST = SensorEntityDescription(
    key=LAST_MEASURED,
    translation_key=LAST_MEASURED,
    device_class=SensorDeviceClass.TIMESTAMP,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YourOwnWeighConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors now and whenever a new person or metric appears."""
    coordinator = entry.runtime_data
    known: set[tuple[int, str]] = set()

    @callback
    def add_new() -> None:
        new: list[SensorEntity] = []
        for person in coordinator.data.values():
            # Weight and the time are always offered; other metrics only once
            # the person has a value, so a weight-only scale adds no dead sensors.
            wanted = {"weight_kg", LAST_MEASURED} | (set(person.values) & set(METRICS))
            for key in sorted(wanted - {k for (uid, k) in known if uid == person.id}):
                known.add((person.id, key))
                new.append(
                    YourOwnWeighSensor(
                        coordinator, person.id, METRICS.get(key, LAST)
                    )
                )
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class YourOwnWeighSensor(CoordinatorEntity[YourOwnWeighCoordinator], SensorEntity):
    """The latest value of one metric for one person."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: YourOwnWeighCoordinator,
        user_id: int,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._user_id = user_id
        entry = coordinator.config_entry
        person = coordinator.data[user_id]
        self._attr_unique_id = f"{entry.entry_id}_{user_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{user_id}")},
            name=person.name,
            manufacturer="YourOwnWeigh",
            model="Person",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_URL],
        )

    @property
    def _value(self) -> Value | None:
        person = (self.coordinator.data or {}).get(self._user_id)
        return person.values.get(self.entity_description.key) if person else None

    @property
    def available(self) -> bool:
        # A weigh-in stays true while the server is unreachable, so keep showing
        # the last value instead of going unavailable on a failed refresh.
        person = (self.coordinator.data or {}).get(self._user_id)
        if person is None:
            return False
        if self.entity_description.key == LAST_MEASURED:
            return person.last_measured is not None
        return self._value is not None

    @property
    def native_value(self) -> float | datetime | None:
        if self.entity_description.key == LAST_MEASURED:
            person = self.coordinator.data[self._user_id]
            return dt_util.parse_datetime(person.last_measured or "")
        value = self._value
        return value.value if value else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        value = self._value
        if value is None:
            return None
        return {
            "measured_at": value.measured_at,
            "scale": value.scale,
            "reading_id": value.reading_id,
        }
