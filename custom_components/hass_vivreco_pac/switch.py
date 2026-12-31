"""Switch platform for Vivreco PAC."""

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MODE, SOURCE
from .coordinator import VivrecoConfigEntry
from .entity import VivrecoBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VivrecoConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    """Set up Vivreco PAC switches based on config entry."""
    coordinator = entry.runtime_data
    settings = coordinator.data.get("settings", {})
    switches = [
        VivrecoSwitch(coordinator, key, name)
        for key, name in (MODE | SOURCE).items()
        if key in settings
    ]
    async_add_entities(switches)


class VivrecoSwitch(VivrecoBaseEntity, SwitchEntity):
    """Représentation d’un switch Vivreco."""

    def __init__(self, coordinator, key: str, name: str) -> None:
        """Init du switch."""
        super().__init__(coordinator)
        self._key = key
        self._attr_has_entity_name = True
        self._attr_translation_key = name
        self._attr_unique_id = f"{DOMAIN}_{key}"

    @property
    def is_on(self) -> bool:
        """Retourne l'état actuel du switch depuis les données."""
        return bool(self.coordinator.data.get("settings", {}).get(self._key))

    async def async_turn_on(self, **kwargs) -> None:
        """Allume le switch via l’API."""
        # Seulement ce qui change : renvoyer tous les réglages annulerait un
        # changement fait ailleurs depuis la dernière lecture
        companions = {}
        if self._key == "auth_p/etat_glob/aut_raf":
            companions = {
                "auth_p/etat_glob/aut_ch": False,
                # Seul mode possible en rafraîchissement
                "mode_zone_p/ambiance": "normal",
            }
        elif self._key == "auth_p/etat_glob/aut_ch":
            settings = self.coordinator.data.get("settings", {})
            companions = {
                "auth_p/etat_glob/aut_raf": False,
                "mode_zone_p/ambiance": settings.get("mode_zone_p/ambiance"),
            }

        await self._send_command({self._key: True, **self._known_values(companions)})

    async def async_turn_off(self, **kwargs) -> None:
        """Éteint le switch via l’API."""
        await self._send_command({self._key: False})
