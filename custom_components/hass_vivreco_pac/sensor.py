"""Sensor."""

import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN, HEATPUMP_STATUS, SENSORS
from .coordinator import VivrecoDataUpdateCoordinator
from .entity import VivrecoBaseEntity
from .zone import (
    VivrecoZoneEntity,
    async_add_zone_entities,
    zone_target_key,
    zone_temperature_key,
)

_LOGGER = logging.getLogger(__name__)

# Capteurs de la régulation récente, jamais alimentés sur l'ancienne régulation
RECENT_ENERGY_SENSOR_KEYS = (
    "ch_wh",
    "ecs_wh",
    "raf_wh",
    "other_wh",
    "ch_duration",
    "ecs_duration",
    "raf_duration",
    "other_duration",
    "cop",
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Initialisation de la plateforme des capteurs."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    config = coordinator.data.get("config", {})

    # Vérifiez si des données sont disponibles avant de configurer les capteurs
    if not coordinator.data or "values" not in coordinator.data:
        _LOGGER.error("Aucune donnée disponible pour configurer les capteurs")
        return

    # Créer les capteurs à partir des données
    sensors = []
    for sensor_key in coordinator.data["values"]:
        if sensor_key == "state":
            sensors.append(VivrecoStateSensor(coordinator, sensor_key))  # noqa: PERF401

    for key, meta in SENSORS.items():
        required = meta.get("requires")
        if (
            required == "ch"
            and not (config.get("ch", False) or config.get("raf", False))
        ) or (required not in (None, "ch") and not config.get(required, False)):
            _LOGGER.debug("Sensor %s ignoré (feature %s non supportée)", key, required)
            continue

        sensors.append(
            VivrecoTemperatureSensor(coordinator, key, SensorDeviceClass.TEMPERATURE)
        )

    if coordinator.data.get("legacy"):
        # Ancienne régulation (Comfile) : pas de détail par usage ni de COP,
        # seulement des compteurs globaux (durée, conso HP/HC, démarrages).
        sensors.extend(_legacy_sensors(coordinator))
        _remove_recent_energy_entities(hass)
    else:
        sensors.extend(_energy_sensors(coordinator, config))

    # Humidité intérieure
    sensors.append(VivrecoHumiditySensor(coordinator))

    # Usage
    sensors.append(VivrecoUsageSensor(coordinator))

    # Taux de connexion
    sensors.append(VivrecoConnectionRateSensor(coordinator))

    # Statut (connexion / alarmes)
    sensors.append(VivrecoStatusSensor(coordinator))

    async_add_entities(sensors)
    async_add_zone_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda zone: [
            VivrecoZoneTemperatureSensor(coordinator, zone),
            VivrecoZoneTargetSensor(coordinator, zone),
        ],
    )


def _remove_recent_energy_entities(hass: HomeAssistant) -> None:
    """Supprime les entités par usage et COP restées orphelines.

    Sur l'ancienne régulation, ces capteurs n'ont jamais eu de valeur valable
    (toujours « Inconnu », ou nombre de démarrages affiché comme COP). Ils
    resteraient « Indisponible » après la mise à jour.

    Args:
        hass: Instance Home Assistant.
    """
    registry = er.async_get(hass)
    for key in RECENT_ENERGY_SENSOR_KEYS:
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"vivreco_{key}")
        if entity_id:
            _LOGGER.info(
                "Ancienne régulation détectée : suppression de l'entité %s", entity_id
            )
            registry.async_remove(entity_id)


def _legacy_sensors(coordinator: VivrecoDataUpdateCoordinator) -> list[SensorEntity]:
    """Capteurs pour l'ancienne régulation (format energy_meters réduit)."""
    legacy = coordinator.data.get("legacy_energy", {})
    sensors = [
        VivrecoLegacyCounterSensor(coordinator, "energy_total", "energy_total"),
        VivrecoLegacyCounterSensor(coordinator, "operating_time", "duration"),
    ]
    if legacy.get("energy_hc"):
        sensors.append(
            VivrecoLegacyCounterSensor(coordinator, "energy_hp", "energy_hp")
        )
        sensors.append(
            VivrecoLegacyCounterSensor(coordinator, "energy_hc", "energy_hc")
        )
    if legacy.get("starts"):
        sensors.append(
            VivrecoLegacyCounterSensor(coordinator, "compressor_starts", "starts")
        )
    return sensors


def _energy_sensors(
    coordinator: VivrecoDataUpdateCoordinator, config: dict[str, bool]
) -> list[SensorEntity]:
    """Capteurs d'énergie, de durée et de COP de la régulation récente."""
    sensors = []
    if config.get("ch", False):
        sensors.append(
            VivrecoConsumptionSensor(
                coordinator, "ch_wh", "ch", SensorDeviceClass.ENERGY
            )
        )

    if config.get("ecs", False):
        sensors.append(
            VivrecoConsumptionSensor(
                coordinator, "ecs_wh", "ecs", SensorDeviceClass.ENERGY
            )
        )

    if config.get("raf", False):
        sensors.append(
            VivrecoConsumptionSensor(
                coordinator, "raf_wh", "raf", SensorDeviceClass.ENERGY
            )
        )

    # Le capteur "other" est toujours créé
    sensors.append(
        VivrecoConsumptionSensor(
            coordinator, "other_wh", "other", SensorDeviceClass.ENERGY
        )
    )

    # Capteurs de durée de fonctionnement
    if config.get("ch", False):
        sensors.append(VivrecoDurationSensor(coordinator, "ch_duration", "ch"))

    if config.get("ecs", False):
        sensors.append(VivrecoDurationSensor(coordinator, "ecs_duration", "ecs"))

    if config.get("raf", False):
        sensors.append(VivrecoDurationSensor(coordinator, "raf_duration", "raf"))

    # Durée "other" toujours créée
    sensors.append(VivrecoDurationSensor(coordinator, "other_duration", "other"))

    # Capteur COP (Coefficient de Performance)
    sensors.append(VivrecoCOPSensor(coordinator))
    return sensors


class VivrecoSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation d'un capteur Vivreco."""

    def __init__(self, coordinator, sensor_key, device_class=None) -> None:
        """Initialisation du capteur."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._sensor_key = sensor_key
        self._device_class = device_class
        self._attr_has_entity_name = True
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"

    @property
    def native_value(self):
        """Valeur native."""
        return self.coordinator.data["values"].get(self._sensor_key)

    @property
    def unique_id(self):
        """Retourne l'identifiant unique du capteur."""
        return f"vivreco_{self._sensor_key}"

    @property
    def device_class(self):
        """Retourne la classe du capteur (température ici)."""
        return self._device_class


class VivrecoTemperatureSensor(VivrecoSensor):
    """Représentation d'un capteur de température Vivreco."""

    @property
    def native_unit_of_measurement(self):
        """Retourne l'unité de mesure (°C pour les températures)."""
        return UnitOfTemperature.CELSIUS

    @property
    def state_class(self):
        """TYpe mesure."""
        return SensorStateClass.MEASUREMENT


class VivrecoZoneTemperatureSensor(VivrecoZoneEntity, SensorEntity):
    """Température mesurée dans une zone secondaire."""

    _attr_translation_key = "zone_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, zone: str) -> None:
        """Initialise le capteur."""
        super().__init__(coordinator, zone)
        self._attr_unique_id = f"vivreco_{zone_temperature_key(zone)}"

    @property
    def native_value(self) -> float | None:
        """Dernière température mesurée."""
        return self.coordinator.data["values"].get(zone_temperature_key(self._zone))


class VivrecoZoneTargetSensor(VivrecoZoneTemperatureSensor):
    """Consigne appliquée par la PAC dans une zone secondaire."""

    _attr_translation_key = "zone_target"

    def __init__(self, coordinator, zone: str) -> None:
        """Initialise le capteur."""
        super().__init__(coordinator, zone)
        self._attr_unique_id = f"vivreco_{zone_target_key(zone)}"

    @property
    def native_value(self) -> float | None:
        """Consigne en cours, inconnue si la zone est arrêtée."""
        return self._applied_setpoint


class VivrecoStateSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur d'état de la pompe à chaleur."""

    def __init__(self, coordinator, sensor_key) -> None:
        """Initialisation du capteur d'état."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._sensor_key = sensor_key
        self._attr_has_entity_name = True
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"

        # Déclaration comme capteur ENUM
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = ["bt", "degi", "raf", "ecs", "arret"]

    @property
    def native_value(self):
        """Retourne l'état actuel de la pompe à chaleur."""
        return self.coordinator.data["values"].get(self._sensor_key)

    @property
    def unique_id(self):
        """Retourne l'identifiant unique du capteur."""
        return f"vivreco_{self._sensor_key}"


class VivrecoConsumptionSensor(VivrecoSensor):
    """Représentation d'un capteur de consommation quotidienne Vivreco."""

    def __init__(self, coordinator, sensor_key, energy_type, device_class=None) -> None:
        """Initialisation du capteur avec un nom et un type d'énergie spécifique."""

        # Appel du constructeur parent
        super().__init__(coordinator, sensor_key, device_class)
        self.energy_type = energy_type  # Stocke le type d'énergie

    @property
    def native_unit_of_measurement(self):
        """Retourne l'unité de mesure (kWh pour la consommation)."""
        return UnitOfEnergy.KILO_WATT_HOUR

    @property
    def state_class(self):
        """Type compteur cumulatif."""
        return SensorStateClass.TOTAL_INCREASING

    def get_consumption(self):
        """Retourne la consommation pour un type d'énergie donné (ch, ecs, raf, other)."""
        ch_consumption = None

        # Vérifier que energy existe et est bien un tableau
        energy_data = self.coordinator.data.get("energy")
        if not energy_data or not isinstance(energy_data, list):
            return None

        for item in energy_data:
            if item.get("name") == self.energy_type:
                ch_consumption = item.get("y")
                break

        return ch_consumption

    @property
    def state(self):
        """Retourne la consommation quotidienne en kWh pour le chauffage (ch)."""
        return self.get_consumption()


class VivrecoDurationSensor(VivrecoSensor):
    """Représentation d'un capteur de durée de fonctionnement Vivreco."""

    def __init__(self, coordinator, sensor_key, duration_type) -> None:
        """Initialisation du capteur avec un nom et un type de durée spécifique."""

        # Appel du constructeur parent
        super().__init__(coordinator, sensor_key, SensorDeviceClass.DURATION)
        self.duration_type = duration_type

    @property
    def native_unit_of_measurement(self):
        """Retourne l'unité de mesure (heures pour la durée)."""
        return UnitOfTime.HOURS

    @property
    def state_class(self):
        """Type compteur cumulatif."""
        return SensorStateClass.TOTAL_INCREASING

    def get_duration(self):
        """Retourne la durée de fonctionnement pour un type donné (ch, ecs, raf, other)."""
        # Vérifier que time_values existe et est bien un tableau
        time_data = self.coordinator.data.get("time_values")
        if not time_data or not isinstance(time_data, list):
            return None

        for item in time_data:
            if item.get("name") == self.duration_type:
                return item.get("y")

        return None

    @property
    def state(self):
        """Retourne la durée totale de fonctionnement en heures."""
        return self.get_duration()


class VivrecoCOPSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur COP (Coefficient de Performance) Vivreco."""

    def __init__(self, coordinator) -> None:
        """Initialisation du capteur COP."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._attr_has_entity_name = True
        self._attr_translation_key = "cop"
        self._attr_unique_id = "vivreco_cop"
        self._attr_device_class = SensorDeviceClass.POWER_FACTOR
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = None
        self._attr_suggested_display_precision = 1

    @property
    def native_value(self):
        """Retourne le COP actuel (du jour)."""
        cop_data = self.coordinator.data.get("cop", {})
        # Retourne le COP du jour (d), sinon du mois (m), sinon None
        return cop_data.get("d") or cop_data.get("m")

    @property
    def extra_state_attributes(self):
        """Attributs supplémentaires avec les COP par période."""
        cop_data = self.coordinator.data.get("cop", {})
        if not cop_data:
            return {}

        return {
            "cop_aujourd_hui": cop_data.get("d"),
            "cop_hier": cop_data.get("d1"),
            "cop_semaine": cop_data.get("w"),
            "cop_semaine_derniere": cop_data.get("w1"),
            "cop_mois": cop_data.get("m"),
            "cop_mois_dernier": cop_data.get("m1"),
            "cop_annee": cop_data.get("y"),
            "cop_annee_derniere": cop_data.get("y1"),
        }


class VivrecoHumiditySensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur d'humidité intérieure Vivreco."""

    def __init__(self, coordinator) -> None:
        """Initialisation du capteur d'humidité intérieure."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._attr_has_entity_name = True
        self._attr_translation_key = "indoor_humidity"
        self._attr_unique_id = "vivreco_humidity"
        self._attr_device_class = SensorDeviceClass.HUMIDITY
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = PERCENTAGE
        self._attr_suggested_display_precision = 1

    @property
    def native_value(self):
        """Retourne l'humidité actuelle."""
        return self.coordinator.data.get("humidity")


class VivrecoUsageSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur d'utilisation (Usage) Vivreco."""

    def __init__(self, coordinator) -> None:
        """Initialisation du capteur Usage."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._attr_has_entity_name = True
        self._attr_translation_key = "usage"
        self._attr_unique_id = "vivreco_usage"
        self._attr_device_class = None
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = PERCENTAGE
        self._attr_suggested_display_precision = 2

    @property
    def native_value(self):
        """Retourne le pourcentage d'arrêt."""
        usage_data = self.coordinator.data.get("usage", {})
        return usage_data.get("arret")

    @property
    def extra_state_attributes(self):
        """Attributs supplémentaires avec tous les états d'utilisation."""
        usage_data = self.coordinator.data.get("usage", {})
        if not usage_data:
            return {}

        # Créer les attributs en excluant 'arret' (qui est déjà la valeur principale) et 'rate'
        attributes = {}
        for key, value in usage_data.items():
            if key not in ["rate", "arret"]:
                attributes[f"usage_{key}"] = value

        return attributes


class VivrecoConnectionRateSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur de taux de connexion Vivreco."""

    def __init__(self, coordinator) -> None:
        """Initialisation du capteur de taux de connexion."""

        super().__init__(coordinator)
        self.coordinator = coordinator
        self._available_when_disconnected = True
        self._attr_has_entity_name = True
        self._attr_translation_key = "connection_rate"
        self._attr_unique_id = "vivreco_connection_rate"
        self._attr_device_class = None
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = PERCENTAGE
        self._attr_suggested_display_precision = 2

    @property
    def native_value(self):
        """Retourne le taux de connexion actuel."""
        usage_data = self.coordinator.data.get("usage", {})
        return usage_data.get("rate")


class VivrecoStatusSensor(VivrecoBaseEntity, SensorEntity):
    """Statut de la PAC : connexion et alarmes."""

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_unique_id = "vivreco_status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _available_when_disconnected = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(HEATPUMP_STATUS.values())

    @property
    def native_value(self) -> str | None:
        """Retourne le statut actuel."""
        return self.coordinator.data.get("status")


LEGACY_PERIOD_ATTRIBUTES = {
    "d": "aujourd_hui",
    "d1": "hier",
    "w": "semaine",
    "w1": "semaine_derniere",
    "m": "mois",
    "m1": "mois_dernier",
    "y": "annee",
    "y1": "annee_derniere",
}


class VivrecoLegacyCounterSensor(VivrecoBaseEntity, SensorEntity):
    """Compteur global de l'ancienne régulation (Comfile, écran bleu).

    La valeur est le cumul depuis la mise en service ("total") ; les autres
    périodes (jour, semaine, mois, année) sont exposées en attributs.
    """

    _UNITS = {
        "energy_total": (UnitOfEnergy.KILO_WATT_HOUR, SensorDeviceClass.ENERGY),
        "energy_hp": (UnitOfEnergy.KILO_WATT_HOUR, SensorDeviceClass.ENERGY),
        "energy_hc": (UnitOfEnergy.KILO_WATT_HOUR, SensorDeviceClass.ENERGY),
        "duration": (UnitOfTime.HOURS, SensorDeviceClass.DURATION),
        "starts": (None, None),
    }

    def __init__(
        self,
        coordinator: VivrecoDataUpdateCoordinator,
        sensor_key: str,
        legacy_key: str,
    ) -> None:
        """Initialise le compteur.

        Args:
            coordinator: Coordinateur de données Vivreco.
            sensor_key: Clé du capteur (translation_key et unique_id).
            legacy_key: Clé du compteur dans coordinator.data["legacy_energy"].
        """
        super().__init__(coordinator)
        self._legacy_key = legacy_key
        unit, device_class = self._UNITS[legacy_key]
        self._attr_has_entity_name = True
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        # Compteurs entiers (kWh, démarrages) ; la durée garde ses décimales
        if legacy_key != "duration":
            self._attr_suggested_display_precision = 0
        if legacy_key == "starts":
            self._attr_icon = "mdi:counter"

    @property
    def _values(self) -> dict[str, Any]:
        """Valeurs du compteur par période."""
        return (
            self.coordinator.data.get("legacy_energy", {}).get(self._legacy_key) or {}
        )

    @property
    def native_value(self) -> float | int | None:
        """Cumul depuis la mise en service."""
        return self._values.get("total")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Valeurs par période (jour, semaine, mois, année)."""
        values = self._values
        return {
            name: values.get(period)
            for period, name in LEGACY_PERIOD_ATTRIBUTES.items()
            if values.get(period) is not None
        }
