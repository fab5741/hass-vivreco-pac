"""Plateforme Climate pour Vivreco PAC."""

import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .const import (
    CHAUFFAGE_SETPOINTS,
    DOMAIN,
    MODE_AMBIANCE_ZONE_PRINCIPALE,
    ZONE_MAX_TEMP,
    ZONE_MIN_TEMP,
    ZONE_MODES,
    ZONE_SETPOINT_MODES,
)
from .entity import VivrecoBaseEntity
from .scene_restore import SceneSetpointMixin
from .zone import (
    VivrecoZoneEntity,
    async_add_zone_entities,
    zone_setpoint_key,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Configurer l’entité Climate Vivreco PAC."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    config = coordinator.data.get("config", {})

    # Si la PAC ne supporte pas CH ou RAF, ne pas créer l'entité
    if not config.get("ch", False) and not config.get("raf", False):
        _LOGGER.info(
            "Climate/Chauffage non supporté, l'entité Climate ne sera pas ajoutée"
        )
        return

    async_add_entities([VivrecoClimate(coordinator)])
    async_add_zone_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda zone: [VivrecoZoneClimate(coordinator, zone)],
    )


class VivrecoClimate(SceneSetpointMixin, VivrecoBaseEntity, ClimateEntity):
    """Représentation de la PAC Vivreco en tant qu’entité Climate."""

    _attr_has_entity_name = True
    _attr_translation_key = "climatisation"
    _attr_unique_id = "vivreco_climate"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    # Anciens noms, lus par Home Assistant avant 2026.11
    _attr_temperature_unit = UnitOfTemperature.CELSIUS

    # Modes supportés
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.COOL, HVACMode.OFF]

    # Fonctionnalités supportées
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.PRESET_MODE
    )

    def __init__(self, coordinator) -> None:
        """Initialisation du Climate."""
        super().__init__(coordinator)
        self.coordinator = coordinator
        self.config = coordinator.data.get("config", {})

    # ---------- Températures ----------

    @property
    def native_current_temperature(self):
        """Retourne la température ambiante mesurée."""
        return self.coordinator.data["values"].get("t_int")

    current_temperature = native_current_temperature

    @property
    def native_target_temperature(self):
        """Retourne la consigne correspondant au preset actif."""
        preset = self.preset_mode
        key = CHAUFFAGE_SETPOINTS.get(preset, {}).get("key")
        if key:
            return self.coordinator.data["settings"].get(key)
        return None

    target_temperature = native_target_temperature

    @property
    def min_temp(self):
        """Retourne la température minimale possible pour le preset actif."""
        preset = self.preset_mode
        return CHAUFFAGE_SETPOINTS.get(preset, {}).get("min", 5)

    @property
    def max_temp(self):
        """Retourne la température maximale possible pour le preset actif."""
        preset = self.preset_mode
        return CHAUFFAGE_SETPOINTS.get(preset, {}).get("max", 30)

    # ---------- Modes HVAC ----------

    @property
    def hvac_mode(self) -> HVACMode:
        """Retourne le mode HVAC actuel (chauffage / rafraîchissement / off)."""
        settings = self.coordinator.data.get("settings", {})

        if settings.get("auth_p/etat_glob/aut_ch") and self.config.get("ch", False):
            return HVACMode.HEAT
        if settings.get("auth_p/etat_glob/aut_raf") and self.config.get("raf", False):
            return HVACMode.COOL
        return HVACMode.OFF

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Liste des modes HVAC disponibles selon les capacités de la PAC."""
        modes = [HVACMode.OFF]
        if self.config.get("ch", False):
            modes.append(HVACMode.HEAT)
        if self.config.get("raf", False):
            modes.append(HVACMode.COOL)
        return modes

    # ---------- Presets ----------

    @property
    def preset_modes(self) -> list[str]:
        """Retourne la liste des presets disponibles, « auto » compris."""
        return [*CHAUFFAGE_SETPOINTS, "auto"]

    @property
    def preset_mode(self) -> str:
        """Retourne le preset actuellement actif."""
        return self.coordinator.data.get("settings", {}).get(
            "mode_zone_p/ambiance", "normal"
        )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Change le preset sélectionné."""
        if preset_mode is None:
            preset_mode = "normal"

        if preset_mode not in MODE_AMBIANCE_ZONE_PRINCIPALE:
            _LOGGER.warning("Preset invalide : %s", preset_mode)
            return

        await self.coordinator.api.send_command(
            group="customer_settings",
            values={
                "mode_zone_p/ambiance": preset_mode,
                **self._take_scene_values(
                    CHAUFFAGE_SETPOINTS.get(preset_mode, {}).get("key")
                ),
            },
        )
        await self.coordinator.async_request_refresh()

    # ---------- Actions ----------

    async def async_set_temperature(self, **kwargs):
        """Définit une nouvelle température de consigne pour le preset actif."""
        value = kwargs.get("temperature")
        preset = self.preset_mode
        key = CHAUFFAGE_SETPOINTS.get(preset, {}).get("key")

        if value is None:
            return
        settings = self.coordinator.data.get("settings", {})
        self._remember_scene_setpoint(value, key, settings.get(key))
        if key is None:
            return

        _LOGGER.debug("Mise à jour consigne %s -> %s°C", preset, value)

        await self.coordinator.api.send_command(
            group="customer_settings",
            values={key: value},
        )
        await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change le mode HVAC (chauffage / rafraîchissement / arrêt)."""
        values = {}

        if hvac_mode == HVACMode.OFF:
            values = {
                "auth_p/etat_glob/aut_ch": False,
                "auth_p/etat_glob/aut_raf": False,
            }

        elif hvac_mode == HVACMode.HEAT:
            values["auth_p/etat_glob/aut_ch"] = True
            values["auth_p/etat_glob/aut_raf"] = False

            # On conserve le preset courant, ou "normal" par défaut
            values["mode_zone_p/ambiance"] = self.preset_mode or "normal"

        elif hvac_mode == HVACMode.COOL:
            values["auth_p/etat_glob/aut_ch"] = False
            values["auth_p/etat_glob/aut_raf"] = True

            # en mode rafraîchissement, on force "normal"
            values["mode_zone_p/ambiance"] = "normal"

        else:
            return

        await self.coordinator.api.send_command(
            group="customer_settings", values=values
        )
        await self.coordinator.async_request_refresh()


class VivrecoZoneClimate(SceneSetpointMixin, VivrecoZoneEntity, ClimateEntity):
    """Thermostat d'une zone secondaire.

    Il allume ou arrête la zone. Le choix entre chauffage et rafraîchissement
    concerne toute la PAC : il se fait sur le thermostat principal.
    """

    _attr_translation_key = "zone"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    # Ancien nom, lu par Home Assistant avant 2026.11
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = ZONE_MIN_TEMP
    _attr_max_temp = ZONE_MAX_TEMP

    def __init__(self, coordinator, zone: str) -> None:
        """Initialise le thermostat de la zone."""
        super().__init__(coordinator, zone)
        self._attr_unique_id = f"vivreco_climate_{zone}"

    @property
    def native_current_temperature(self) -> float | None:
        """Température mesurée dans la zone."""
        return self._measured_temperature

    current_temperature = native_current_temperature

    @property
    def native_target_temperature(self) -> float | None:
        """Consigne du mode actif, ou celle appliquée par la PAC en automatique."""
        if not self._is_on:
            return None
        mode = self._zone_mode
        if mode in ZONE_SETPOINT_MODES:
            return self._settings.get(zone_setpoint_key(self._zone, mode))
        return self._applied_setpoint

    target_temperature = native_target_temperature

    @property
    def supported_features(self) -> ClimateEntityFeature:
        """Marche/arrêt seulement si la PAC peut alimenter la zone."""
        features = (
            ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.PRESET_MODE
        )
        if self._circuit is not None:
            features |= ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        return features

    @property
    def hvac_mode(self) -> HVACMode:
        """Mode de la PAC si la zone est allumée, arrêt sinon."""
        if not self._is_on:
            return HVACMode.OFF
        return HVACMode.COOL if self._circuit == "raf" else HVACMode.HEAT

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Arrêt, et le mode en cours de la PAC si la zone le permet."""
        if self._circuit is None:
            return [HVACMode.OFF]
        return [
            HVACMode.OFF,
            HVACMode.COOL if self._circuit == "raf" else HVACMode.HEAT,
        ]

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Allume ou arrête la zone, sans changer le mode de la PAC."""
        if hvac_mode == HVACMode.OFF:
            await self._stop()
        elif self._is_on:
            # Déjà allumée : renvoyer le mode annulerait un changement fait
            # ailleurs depuis la dernière lecture
            await self._send(self._auth_values(True))
        elif self._circuit == "raf":
            await self._start("normal")
        else:
            await self._start(self._zone_mode or "normal")

    @property
    def preset_modes(self) -> list[str]:
        """Modes de la zone ; seul « normal » existe en rafraîchissement."""
        if self._circuit == "raf":
            return ["normal"]
        return list(ZONE_MODES)

    @property
    def preset_mode(self) -> str | None:
        """Mode actif de la zone, ou None si elle est arrêtée."""
        mode = self._zone_mode
        return mode if self._is_on and mode in self.preset_modes else None

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Change le mode de la zone, et l'allume si elle est arrêtée."""
        key = (
            zone_setpoint_key(self._zone, preset_mode)
            if preset_mode in ZONE_SETPOINT_MODES
            else None
        )
        await self._start(preset_mode, self._take_scene_values(key))

    async def async_set_temperature(self, **kwargs) -> None:
        """Change la consigne du mode actif de la zone."""
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        mode = self._zone_mode
        key = (
            zone_setpoint_key(self._zone, mode)
            if self._is_on and mode in ZONE_SETPOINT_MODES
            else None
        )
        self._remember_scene_setpoint(temperature, key, self._settings.get(key))
        if key is None:
            if self._in_scene:
                # Le mode de la scène arrive ensuite, avec sa consigne
                return
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="zone_setpoint_read_only",
            )
        await self._send({key: temperature})
