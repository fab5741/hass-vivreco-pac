"""Water heater platform for Vivreco PAC (basé sur states API)."""

import logging

from homeassistant.components.water_heater import (
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_TEMPERATURE,
    STATE_IDLE,
    STATE_OFF,
    STATE_ON,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant

from .const import DOMAIN, ECS_SETPOINTS, MODE_AMBIANCE_ECS
from .entity import VivrecoBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Set up the Vivreco PAC water heater entity."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    config = coordinator.data.get("config", {})

    # Si la PAC ne supporte pas ECS, ne pas créer l'entité
    if not config.get("ecs", False):
        _LOGGER.info("ECS non supporté, l'entité Water Heater ne sera pas ajoutée")
        return

    async_add_entities([VivrecoWaterHeater(coordinator)])


class VivrecoWaterHeater(VivrecoBaseEntity, WaterHeaterEntity):
    """Représentation de l’ECS comme chauffe-eau."""

    _attr_has_entity_name = True
    _attr_translation_key = "ecs"
    _attr_unique_id = f"{DOMAIN}_water_heater"
    _attr_supported_features = (
        WaterHeaterEntityFeature.TARGET_TEMPERATURE
        | WaterHeaterEntityFeature.ON_OFF
        | WaterHeaterEntityFeature.OPERATION_MODE
    )
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    # Anciens noms, lus par Home Assistant avant 2026.11
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_operation_list = MODE_AMBIANCE_ECS

    @property
    def _ecs_mode(self) -> str:
        """Mode ECS choisi dans les settings (hg, reduit, normal, auto)."""
        mode = self.coordinator.data.get("settings", {}).get("mode_ecs/ambiance_ecs")
        return mode if mode is not None else "normal"

    @property
    def _setpoint(self) -> dict:
        """Consigne (clé, min, max) du mode ECS actif.

        Le mode « auto » n'a pas de consigne propre : on utilise celle du mode
        « normal ».
        """
        return ECS_SETPOINTS.get(self._ecs_mode, ECS_SETPOINTS["normal"])

    @property
    def min_temp(self) -> float:
        """Consigne minimale du mode ECS actif."""
        return self._setpoint["min"]

    @property
    def max_temp(self) -> float:
        """Consigne maximale du mode ECS actif."""
        return self._setpoint["max"]

    @property
    def is_on(self) -> bool:
        """Retourne True si l’ECS est activée (dans les settings)."""
        return bool(
            self.coordinator.data.get("settings", {}).get("auth_p/etat_glob/aut_ecs")
        )

    @property
    def native_current_temperature(self):
        """Retourne la température actuelle du ballon ECS (valeur `t_ecs`)."""
        return self.coordinator.data.get("values", {}).get("t_ecs")

    current_temperature = native_current_temperature

    @property
    def current_operation(self) -> str:
        """Retourne l’état de fonctionnement du ballon ECS."""
        state = self.coordinator.data.get("values", {}).get("state")

        if not self.is_on:
            return STATE_OFF
        if state == "ecs":
            return STATE_ON  # chauffe en cours
        return STATE_IDLE  # ECS activée mais pas en chauffe

    @property
    def native_target_temperature(self):
        """Retourne la consigne du mode ECS actif."""
        return self.coordinator.data.get("settings", {}).get(self._setpoint["key"])

    target_temperature = native_target_temperature

    async def async_set_temperature(self, **kwargs):
        """Définit une nouvelle consigne ECS pour le mode actif."""
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return

        _LOGGER.debug(
            "Changement consigne ECS %s → %.1f °C", self._ecs_mode, temperature
        )
        await self.coordinator.api.send_command(
            group="customer_settings", values={self._setpoint["key"]: temperature}
        )
        await self.coordinator.async_request_refresh()

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        """Change le mode ECS (hg, reduit, normal, auto)."""
        if operation_mode not in MODE_AMBIANCE_ECS:
            _LOGGER.warning("Mode ECS invalide: %s", operation_mode)
            return

        # Le mode seul suffit : les consignes de chaque mode restent inchangées
        _LOGGER.debug("Changement mode ECS → %s", operation_mode)
        await self.coordinator.api.send_command(
            group="customer_settings",
            values={"mode_ecs/ambiance_ecs": operation_mode},
        )
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs) -> None:
        """Active l'ECS."""
        await self.coordinator.api.send_command(
            group="customer_settings", values={"auth_p/etat_glob/aut_ecs": True}
        )
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs) -> None:
        """Désactive l'ECS."""
        await self.coordinator.api.send_command(
            group="customer_settings", values={"auth_p/etat_glob/aut_ecs": False}
        )
        await self.coordinator.async_request_refresh()
