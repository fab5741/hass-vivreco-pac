"""Binary sensor platform for Vivreco PAC."""

import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory

from .const import MODE, RESISTANCE_KEYS, SOURCE
from .coordinator import VivrecoConfigEntry
from .entity import VivrecoBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivrecoConfigEntry, async_add_entities
):
    """Set up binary sensors for Vivreco PAC."""
    coordinator = entry.runtime_data

    entities = []

    # Ajouter le compresseur si présent
    if "comp_one" in coordinator.data.get("values", {}):
        entities.append(
            VivrecoCompSensor(
                coordinator,
                "comp_one",
            )
        )

    entities.extend(
        VivrecoResistanceSensor(coordinator, key)
        for key in RESISTANCE_KEYS
        if key in coordinator.data.get("resistances", {})
    )

    entities.extend(
        VivrecoModeSensor(coordinator, key, name)
        for key, name in (MODE | SOURCE).items()
        if key in coordinator.data["settings"]
    )

    entities.append(VivrecoConnectivitySensor(coordinator))
    entities.append(VivrecoAlarmSensor(coordinator))

    async_add_entities(entities)


class VivrecoModeSensor(VivrecoBaseEntity, BinarySensorEntity):
    """Représentation d'un capteur binaire pour les modes de fonctionnement."""

    def __init__(self, coordinator, sensor_key, name) -> None:
        """Initialisation du capteur binaire."""

        super().__init__(coordinator)
        self._sensor_key = sensor_key
        self._attr_has_entity_name = True
        self._attr_translation_key = name
        self._attr_unique_id = f"vivreco_{name}"

    @property
    def is_on(self):
        """Retourne True si le mode est actif."""
        return bool(self.coordinator.data["settings"].get(self._sensor_key))


class VivrecoCompSensor(VivrecoBaseEntity, BinarySensorEntity):
    """Représentation d'un capteur binaire pour le compresseur."""

    def __init__(self, coordinator, sensor_key) -> None:
        """Initialisation du capteur binaire."""

        super().__init__(coordinator)
        self._sensor_key = sensor_key
        self._attr_has_entity_name = True
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"

    @property
    def is_on(self):
        """Retourne True si le compresseur est en marche (1), False sinon (0)."""
        return bool(self.coordinator.data["values"].get(self._sensor_key))


class VivrecoResistanceSensor(VivrecoBaseEntity, BinarySensorEntity):
    """Résistance électrique d'appoint (chauffage ou ECS)."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator, sensor_key) -> None:
        """Initialisation du capteur binaire."""
        super().__init__(coordinator)
        self._sensor_key = sensor_key
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"

    @property
    def is_on(self) -> bool | None:
        """Retourne True si la résistance est en marche."""
        return self.coordinator.data.get("resistances", {}).get(self._sensor_key)


class VivrecoConnectivitySensor(VivrecoBaseEntity, BinarySensorEntity):
    """Connexion de la PAC au cloud Vivreco."""

    _attr_has_entity_name = True
    _attr_translation_key = "connectivity"
    _attr_unique_id = "vivreco_connectivity"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _available_when_disconnected = True

    @property
    def is_on(self) -> bool | None:
        """Retourne True si la PAC est connectée."""
        status = self.coordinator.data.get("status")
        if status is None:
            return None
        return status != "disconnected"


class VivrecoAlarmSensor(VivrecoBaseEntity, BinarySensorEntity):
    """Alarme en cours sur la PAC, bloquante ou non."""

    _attr_has_entity_name = True
    _attr_translation_key = "alarm"
    _attr_unique_id = "vivreco_alarm"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        """Retourne True si une alarme est active."""
        status = self.coordinator.data.get("status")
        if status is None:
            return None
        return status in ("non_blocking_alarm", "blocking_alarm")
