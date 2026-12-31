"""Sensor."""

import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN, HEATPUMP_STATES, HEATPUMP_STATUS, SENSORS
from .coordinator import VivrecoConfigEntry, VivrecoDataUpdateCoordinator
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
    "cop_month",
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VivrecoConfigEntry, async_add_entities
):
    """Initialisation de la plateforme des capteurs."""
    coordinator = entry.runtime_data
    config = coordinator.data.get("config", {})

    sensors: list[SensorEntity] = []
    if "state" in coordinator.data["values"]:
        sensors.append(VivrecoStateSensor(coordinator))

    for key, meta in SENSORS.items():
        required = meta.get("requires")
        if (
            required == "ch"
            and not (config.get("ch", False) or config.get("raf", False))
        ) or (required not in (None, "ch") and not config.get(required, False)):
            _LOGGER.debug("Sensor %s ignoré (feature %s non supportée)", key, required)
            continue

        sensors.append(VivrecoTemperatureSensor(coordinator, key))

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
    # « other » n'est lié à aucune fonctionnalité : toujours créé
    kinds = [
        kind
        for kind in ("ch", "ecs", "raf", "other")
        if kind == "other" or config[kind]
    ]
    return [
        *(VivrecoConsumptionSensor(coordinator, kind) for kind in kinds),
        *(VivrecoDurationSensor(coordinator, kind) for kind in kinds),
        VivrecoCOPSensor(coordinator),
        VivrecoMonthlyCOPSensor(coordinator),
    ]


class VivrecoTemperatureSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation d'un capteur de température Vivreco."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, sensor_key: str) -> None:
        """Initialisation du capteur."""
        super().__init__(coordinator)
        self._sensor_key = sensor_key
        self._attr_translation_key = sensor_key
        self._attr_unique_id = f"vivreco_{sensor_key}"

    @property
    def native_value(self):
        """Dernière température connue."""
        return self.coordinator.data["values"].get(self._sensor_key)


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
        return self._measured_temperature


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

    _attr_has_entity_name = True
    _attr_translation_key = "state"
    _attr_unique_id = "vivreco_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(HEATPUMP_STATES)

    def __init__(self, coordinator) -> None:
        """Initialisation du capteur d'état."""
        super().__init__(coordinator)
        self._reported: set[str] = set()

    @property
    def native_value(self) -> str | None:
        """État actuel, inconnu si l'intégration ne connaît pas ce code.

        Home Assistant refuse une valeur hors de la liste : le capteur resterait
        figé sur l'ancienne.
        """
        state = self.coordinator.data["values"].get("state")
        if state is None or state in HEATPUMP_STATES:
            return state
        if str(state) not in self._reported:
            self._reported.add(str(state))
            _LOGGER.warning("État de la PAC inconnu, à signaler : %s", state)
        return None


class VivrecoCumulativeSensor(VivrecoBaseEntity, SensorEntity):
    """Compteur cumulatif d'un usage : ch, ecs, raf ou other."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    # Clé de coordinator.data et suffixe de l'identifiant
    _data_key: str
    _suffix: str

    def __init__(self, coordinator, kind: str) -> None:
        """Initialise le compteur de l'usage choisi."""
        super().__init__(coordinator)
        self._kind = kind
        self._attr_translation_key = f"{kind}_{self._suffix}"
        self._attr_unique_id = f"vivreco_{kind}_{self._suffix}"

    @property
    def native_value(self) -> float | None:
        """Cumul de cet usage, ou None s'il est absent."""
        items = self.coordinator.data.get(self._data_key)
        if not isinstance(items, list):
            return None
        for item in items:
            if item.get("name") == self._kind:
                return item.get("y")
        return None


class VivrecoConsumptionSensor(VivrecoCumulativeSensor):
    """Consommation d'un usage."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _data_key = "energy"
    _suffix = "wh"


class VivrecoDurationSensor(VivrecoCumulativeSensor):
    """Durée de fonctionnement d'un usage."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _data_key = "time_values"
    _suffix = "duration"


class VivrecoCOPSensor(VivrecoBaseEntity, SensorEntity):
    """COP (Coefficient de Performance) du jour."""

    _attr_has_entity_name = True
    _attr_translation_key = "cop"
    _attr_unique_id = "vivreco_cop"
    _attr_device_class = SensorDeviceClass.POWER_FACTOR
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _period = "d"

    @property
    def native_value(self) -> float | None:
        """COP de la période ; 0 signifie que la PAC n'a pas tourné."""
        return self.coordinator.data["cop"].get(self._period) or None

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


class VivrecoMonthlyCOPSensor(VivrecoCOPSensor):
    """COP du mois en cours."""

    _attr_translation_key = "cop_month"
    _attr_unique_id = "vivreco_cop_month"
    _period = "m"

    @property
    def extra_state_attributes(self) -> None:
        """Aucun : l'historique est déjà sur le COP du jour."""
        return


class VivrecoHumiditySensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur d'humidité intérieure Vivreco."""

    _attr_has_entity_name = True
    _attr_translation_key = "indoor_humidity"
    _attr_unique_id = "vivreco_humidity"
    _attr_device_class = SensorDeviceClass.HUMIDITY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1

    @property
    def native_value(self):
        """Retourne l'humidité actuelle."""
        return self.coordinator.data.get("humidity")


class VivrecoUsageSensor(VivrecoBaseEntity, SensorEntity):
    """Représentation du capteur d'utilisation (Usage) Vivreco."""

    _attr_has_entity_name = True
    _attr_translation_key = "usage"
    _attr_unique_id = "vivreco_usage"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 2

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

    _available_when_disconnected = True
    _attr_has_entity_name = True
    _attr_translation_key = "connection_rate"
    _attr_unique_id = "vivreco_connection_rate"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 2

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
