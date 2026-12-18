"""Binary sensor platform for Vivreco PAC."""

import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN, MODE, MODE_ICON_MAPPING, RESISTANCE_KEYS, SOURCE
from .entity import VivrecoBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Set up binary sensors for Vivreco PAC."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    config = coordinator.data.get("config", {})

    if not coordinator.data or "settings" not in coordinator.data:
        _LOGGER.error(
            "Aucune donnée 'settings' disponible pour configurer les binary sensors"
        )
        return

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

    # Ajouter les modes
    if "settings" in coordinator.data:
        for sensor_key, entity_name in MODE.items():
            if sensor_key == "auth_p/etat_glob/aut_app_elec" and not config.get(
                "app_elec", False
            ):
                continue
            if sensor_key == "auth_p/etat_glob/aut_ch" and not config.get("ch", False):
                continue
            if sensor_key == "auth_p/etat_glob/aut_ecs" and not config.get(
                "ecs", False
            ):
                continue
            if sensor_key == "auth_p/etat_glob/aut_raf" and not config.get(
                "raf", False
            ):
                continue

            entities.append(VivrecoModeSensor(coordinator, sensor_key, entity_name))

    entities.extend(
        VivrecoModeSensor(coordinator, key, name)
        for key, name in SOURCE.items()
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
        self.coordinator = coordinator
        self._sensor_key = sensor_key
        self._entity_name = name
        self._attr_has_entity_name = True
        self._attr_translation_key = name
        self._attr_unique_id = f"vivreco_{name}"

    @property
    def is_on(self):
        """Retourne True si le mode est actif."""
        return bool(self.coordinator.data["settings"].get(self._sensor_key))

    @property
    def unique_id(self):
        """Retourne l'identifiant unique du capteur."""
        return self._attr_unique_id

    @property
    def icon(self):
        """Retourne une icône spécifique selon le mode."""
        return MODE_ICON_MAPPING.get(self._entity_name, "mdi:eye")


class VivrecoCompSensor(VivrecoBaseEntity, BinarySensorEntity):
    """Représentation d'un capteur binaire pour le compresseur."""

    def __init__(self, coordinator, sensor_key) -> None:
        """Initialisation du capteur binaire."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._sensor_key = sensor_key
        self._attr_has_entity_name = True
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"

    @property
    def is_on(self):
        """Retourne True si le compresseur est en marche (1), False sinon (0)."""
        return bool(self.coordinator.data["values"].get(self._sensor_key))

    @property
    def unique_id(self):
        """Retourne l'identifiant unique du capteur."""
        return self._attr_unique_id

    @property
    def icon(self):
        """Icone."""
        return "mdi:engine-outline"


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
