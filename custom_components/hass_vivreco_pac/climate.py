"""Plateforme Climate pour Vivreco PAC."""

import asyncio
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .const import (
    CHAUFFAGE_SETPOINTS,
    DOMAIN,
    MODE_AMBIANCE_ZONE_PRINCIPALE,
    ZONE_MAX_TEMP,
    ZONE_MIN_TEMP,
    ZONE_MODES,
    ZONE_SETPOINT_MODES,
)
from .coordinator import VivrecoConfigEntry
from .entity import VivrecoBaseEntity
from .scene_restore import (
    STEP_HVAC_MODE,
    STEP_TEMPERATURE,
    ActiveScene,
    SceneMixin,
)
from .zone import (
    VivrecoZoneEntity,
    active_circuit,
    async_add_zone_entities,
    zone_setpoint_key,
)

_LOGGER = logging.getLogger(__name__)

MAIN_UNIQUE_ID = "vivreco_climate"

# Attente maximale du thermostat principal, rétabli par la même scène (s)
SCENE_CIRCUIT_TIMEOUT = 30

# Action du thermostat principal selon l'état de la PAC. Pendant la production
# d'eau chaude, elle ne chauffe pas le logement.
HVAC_ACTIONS = {
    "bt": HVACAction.HEATING,
    "degi": HVACAction.DEFROSTING,
    "raf": HVACAction.COOLING,
    "ecs": HVACAction.IDLE,
    "arret": HVACAction.IDLE,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: VivrecoConfigEntry, async_add_entities
):
    """Configurer l’entité Climate Vivreco PAC."""
    coordinator = entry.runtime_data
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


class VivrecoClimate(SceneMixin, VivrecoBaseEntity, ClimateEntity):
    """Représentation de la PAC Vivreco en tant qu’entité Climate."""

    _attr_has_entity_name = True
    _attr_translation_key = "climatisation"
    _attr_unique_id = MAIN_UNIQUE_ID
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    # Anciens noms, lus par Home Assistant avant 2026.11
    _attr_temperature_unit = UnitOfTemperature.CELSIUS

    # Fonctionnalités supportées
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator) -> None:
        """Initialisation du Climate."""
        super().__init__(coordinator)
        self.config = coordinator.data.get("config", {})
        # Mode à reprendre par « allumer », sur une PAC réversible
        self._last_active_mode: HVACMode | None = None
        self._remember_active_mode()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Retient le mode en cours, puis met à jour l'état."""
        self._remember_active_mode()
        super()._handle_coordinator_update()

    def _remember_active_mode(self) -> None:
        if (mode := self.hvac_mode) != HVACMode.OFF:
            self._last_active_mode = mode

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
    def hvac_action(self) -> HVACAction | None:
        """Ce que fait la PAC en ce moment, ou None si son état est inconnu."""
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        return HVAC_ACTIONS.get(self.coordinator.data["values"].get("state"))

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

        await self._send_command({"mode_zone_p/ambiance": preset_mode})

    # ---------- Actions ----------

    async def async_set_temperature(self, **kwargs):
        """Définit une nouvelle température de consigne pour le preset actif.

        Avec hvac_mode, la consigne et le mode partent dans la même commande.
        """
        value = kwargs.get(ATTR_TEMPERATURE)
        if value is None:
            return

        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None and hvac_mode not in self.hvac_modes:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="hvac_mode_not_supported"
            )
        mode_values = self._hvac_mode_values(hvac_mode)

        scene = self._take_scene(STEP_TEMPERATURE)
        scene_preset = scene.targets[self.entity_id].preset_mode if scene else None
        preset = (
            scene_preset or mode_values.get("mode_zone_p/ambiance") or self.preset_mode
        )
        key = CHAUFFAGE_SETPOINTS.get(preset, {}).get("key")
        if key is None:
            if scene_preset:
                # Mode « auto » de la scène : il n'a pas de consigne à rétablir
                return
            if hvac_mode == HVACMode.OFF:
                # Pas de consigne en « auto », mais l'arrêt reste demandé
                await self._send_command(mode_values)
                return
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="auto_setpoint_read_only",
            )

        _LOGGER.debug("Mise à jour consigne %s -> %s°C", preset, value)

        await self._send_command({**mode_values, key: value})

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change le mode HVAC (chauffage / rafraîchissement / arrêt)."""
        await self._send_command(self._hvac_mode_values(hvac_mode))

    async def async_turn_on(self) -> None:
        """Rallume la PAC dans son dernier mode, ou le premier disponible.

        Sans cela, Home Assistant choisirait toujours le chauffage, même en été.
        """
        if self.hvac_mode == HVACMode.OFF:
            await self.async_set_hvac_mode(
                self._last_active_mode
                or next(mode for mode in self.hvac_modes if mode != HVACMode.OFF)
            )

    def _hvac_mode_values(self, hvac_mode: HVACMode | None) -> dict[str, Any]:
        """Réglages à envoyer pour un mode, limités à ceux que la PAC expose."""
        if hvac_mode == HVACMode.OFF:
            values = {
                "auth_p/etat_glob/aut_ch": False,
                "auth_p/etat_glob/aut_raf": False,
            }
        elif hvac_mode == HVACMode.HEAT:
            values = {
                "auth_p/etat_glob/aut_ch": True,
                "auth_p/etat_glob/aut_raf": False,
                # On conserve le preset courant
                "mode_zone_p/ambiance": self.preset_mode,
            }
        elif hvac_mode == HVACMode.COOL:
            values = {
                "auth_p/etat_glob/aut_ch": False,
                "auth_p/etat_glob/aut_raf": True,
                # Seul mode possible en rafraîchissement
                "mode_zone_p/ambiance": "normal",
            }
        else:
            values = {}
        return self._known_values(values)


class VivrecoZoneClimate(SceneMixin, VivrecoZoneEntity, ClimateEntity):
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
        circuit = self._circuit
        if scene := self._pending_scene(STEP_HVAC_MODE):
            # Home Assistant vérifie le mode avant de l'envoyer, alors que la scène
            # n'a peut-être pas encore rallumé la PAC
            circuit = self._scene_circuit(scene)
        if circuit is None:
            return [HVACMode.OFF]
        return [HVACMode.OFF, HVACMode.COOL if circuit == "raf" else HVACMode.HEAT]

    def _scene_circuit(self, scene: ActiveScene) -> str | None:
        """Circuit qui alimentera la zone une fois la scène rétablie."""
        main_id = er.async_get(self.hass).async_get_entity_id(
            "climate", DOMAIN, MAIN_UNIQUE_ID
        )
        main = scene.targets.get(main_id)
        if main is None or not main.has_step(STEP_HVAC_MODE):
            return self._circuit
        return active_circuit(
            {
                **self._settings,
                "auth_p/etat_glob/aut_ch": main.state == HVACMode.HEAT,
                "auth_p/etat_glob/aut_raf": main.state == HVACMode.COOL,
            },
            self._zone,
        )

    async def _wait_for_circuit(self, circuit: str) -> None:
        """Attend que le thermostat principal ait mis le circuit en marche.

        Une scène rétablit tous les thermostats en même temps.

        Raises:
            ServiceValidationError: Le circuit n'a pas démarré à temps.
        """
        updated = asyncio.Event()
        remove_listener = self.coordinator.async_add_listener(updated.set)
        try:
            async with asyncio.timeout(SCENE_CIRCUIT_TIMEOUT):
                while self._circuit != circuit:
                    await updated.wait()
                    updated.clear()
        except TimeoutError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="zone_not_supplied"
            ) from err
        finally:
            remove_listener()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Allume ou arrête la zone, sans changer le mode de la PAC."""
        if scene := self._take_scene(STEP_HVAC_MODE):
            circuit = self._scene_circuit(scene)
            if circuit is None:
                # La zone est « off » parce que la PAC ne l'alimente pas : l'arrêter
                # lui ferait perdre son mode au redémarrage de la PAC
                return
            if hvac_mode != HVACMode.OFF:
                await self._wait_for_circuit(circuit)

        if hvac_mode == HVACMode.OFF:
            await self._stop()
        elif self._is_on:
            # Déjà allumée : renvoyer le mode annulerait un changement fait
            # ailleurs depuis la dernière lecture
            await self._send_command(self._auth_values(True))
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
        await self._start(preset_mode)

    async def async_set_temperature(self, **kwargs) -> None:
        """Change la consigne du mode actif de la zone.

        Avec hvac_mode, allume d'abord la zone, ou l'arrête une fois la consigne
        enregistrée. Une zone sans consigne modifiable est seulement arrêtée.
        """
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        scene = self._take_scene(STEP_TEMPERATURE)
        scene_preset = scene.targets[self.entity_id].preset_mode if scene else None

        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None and hvac_mode not in self.hvac_modes:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="zone_not_supplied"
            )
        if hvac_mode not in (None, HVACMode.OFF) and not self._is_on:
            await self.async_set_hvac_mode(hvac_mode)

        mode = scene_preset or (self._zone_mode if self._is_on else None)
        if mode in ZONE_SETPOINT_MODES:
            await self._send_command({zone_setpoint_key(self._zone, mode): temperature})
        elif not scene_preset and hvac_mode != HVACMode.OFF:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="zone_setpoint_read_only",
            )

        if hvac_mode == HVACMode.OFF:
            await self.async_set_hvac_mode(hvac_mode)
