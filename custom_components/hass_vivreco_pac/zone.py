"""Zones de chauffage secondaires : clés de l'API et entité de base."""

import re
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import SECONDARY_ZONES, ZONE_MODES
from .entity import VivrecoBaseEntity

# Réglages propres à une zone secondaire dans customer_settings
_ZONE_SETTING = re.compile(r"^consigne_z\d+/|_zone/z\d+$")


def is_zone_setting(key: str) -> bool:
    """Indique si un réglage appartient à une zone secondaire."""
    return _ZONE_SETTING.search(key) is not None


def zone_temperature_key(zone: str) -> str:
    """Clé de la température mesurée dans la zone (dashboard)."""
    return f"t_int_{zone}"


def zone_target_key(zone: str) -> str:
    """Clé de la consigne appliquée par la PAC dans la zone (dashboard)."""
    return f"cons_dir_{zone}"


def zone_setpoint_key(zone: str, mode: str) -> str:
    """Clé de la consigne réglable d'un mode de la zone (settings)."""
    return f"consigne_{zone}/cons_{mode}_{zone}"


def zone_mode_key(zone: str, mode: str) -> str:
    """Clé du booléen d'un mode de la zone (settings)."""
    return f"mode_zone/{mode}_zone/{zone}"


def zone_auth_key(zone: str, circuit: str) -> str:
    """Clé de marche/arrêt de la zone (settings).

    Args:
        zone: Identifiant de la zone, par exemple "z1".
        circuit: "ch" (chauffage) ou "raf" (rafraîchissement).
    """
    return f"auth_zone/aut_{circuit}_zone/{zone}"


def detect_zones(values: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    """Liste les zones secondaires équipées.

    La sonde et la consigne sont exigées toutes les deux, pour ne pas créer une
    zone absente dont l'API renverrait quand même une clé vide.

    Args:
        values: Valeurs du dashboard.
        settings: Valeurs de customer_settings.

    Returns:
        Identifiants des zones, par exemple ["z1"].
    """
    return [
        zone
        for zone in SECONDARY_ZONES
        if values.get(zone_temperature_key(zone))
        and zone_setpoint_key(zone, "normal") in settings
    ]


def read_zone_mode(settings: dict[str, Any], zone: str) -> str | None:
    """Retourne le mode actif de la zone, ou None si elle est arrêtée."""
    for mode in ZONE_MODES:
        if settings.get(zone_mode_key(zone, mode)):
            return mode
    return None


def active_circuit(settings: dict[str, Any], zone: str) -> str | None:
    """Circuit de la PAC en marche et disponible dans la zone.

    Returns:
        "ch", "raf", ou None si la PAC est arrêtée ou si la zone n'a pas ce
        circuit (zone sans rafraîchissement, par exemple).
    """
    for circuit in ("ch", "raf"):
        if settings.get(f"auth_p/etat_glob/aut_{circuit}"):
            return circuit if zone_auth_key(zone, circuit) in settings else None
    return None


def zone_mode_values(zone: str, mode: str) -> dict[str, bool]:
    """Valeurs à envoyer pour choisir un mode, comme Vivreco WebControl.

    En automatique, les trois booléens sont vrais.
    """
    return {
        zone_mode_key(zone, key): mode in (key, "automatique") for key in ZONE_MODES
    }


def async_add_zone_entities(
    entry: ConfigEntry,
    coordinator,
    async_add_entities: AddEntitiesCallback,
    create: Callable[[str], list[Entity]],
) -> None:
    """Crée les entités des zones, y compris celles détectées plus tard.

    Une sonde muette au démarrage ne fait ainsi pas perdre sa zone jusqu'au
    prochain rechargement.

    Args:
        entry: Entrée de configuration.
        coordinator: Coordinateur Vivreco.
        async_add_entities: Fonction d'ajout de la plateforme.
        create: Crée les entités d'une zone à partir de son identifiant.
    """
    known: set[str] = set()

    @callback
    def _add_new_zones() -> None:
        zones = coordinator.data.get("config", {}).get("zones", [])
        new_zones = [zone for zone in zones if zone not in known]
        if new_zones:
            known.update(new_zones)
            async_add_entities(
                [entity for zone in new_zones for entity in create(zone)]
            )

    _add_new_zones()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_zones))


class VivrecoZoneEntity(VivrecoBaseEntity):
    """Classe de base des entités d'une zone secondaire."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, zone: str) -> None:
        """Initialise l'entité.

        Args:
            coordinator: Coordinateur Vivreco.
            zone: Identifiant de la zone, par exemple "z1".
        """
        super().__init__(coordinator)
        self._zone = zone
        self._attr_translation_placeholders = {"zone": zone.removeprefix("z")}

    @property
    def _settings(self) -> dict[str, Any]:
        return self.coordinator.data.get("settings", {})

    @property
    def _circuit(self) -> str | None:
        """Circuit en marche, que la zone soit allumée ou non."""
        return active_circuit(self._settings, self._zone)

    @property
    def _is_on(self) -> bool:
        """Indique si la zone est allumée et la PAC en marche."""
        return self._circuit is not None and bool(
            self._settings.get(zone_auth_key(self._zone, self._circuit))
        )

    @property
    def _zone_mode(self) -> str | None:
        return read_zone_mode(self._settings, self._zone)

    @property
    def _applied_setpoint(self) -> float | None:
        """Consigne appliquée par la PAC, qui renvoie 0 si la zone est arrêtée."""
        return self.coordinator.data["values"].get(zone_target_key(self._zone)) or None

    async def _start(self, mode: str) -> None:
        """Allume la zone dans le mode choisi.

        Comme sur Vivreco WebControl, une zone allumée a toujours un mode et une
        zone arrêtée n'en a aucun : les deux sont envoyés ensemble.
        """
        await self._send(
            {
                zone_auth_key(self._zone, self._circuit or "ch"): True,
                **zone_mode_values(self._zone, mode),
            }
        )

    async def _stop(self) -> None:
        """Arrête la zone, sans toucher au reste de la PAC."""
        await self._send(
            {
                zone_auth_key(self._zone, self._circuit or "ch"): False,
                **{zone_mode_key(self._zone, mode): False for mode in ZONE_MODES},
            }
        )

    async def _send(self, values: dict[str, Any]) -> None:
        """Envoie une commande puis relit les données."""
        await self.coordinator.api.send_command(
            group="customer_settings", values=values
        )
        await self.coordinator.async_request_refresh()
