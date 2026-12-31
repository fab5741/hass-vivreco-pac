"""Zones de chauffage secondaires : clés de l'API et entité de base."""

from typing import Any

from .const import SECONDARY_ZONES, ZONE_MODES
from .entity import VivrecoBaseEntity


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


def zone_mode_values(zone: str, mode: str) -> dict[str, bool]:
    """Valeurs à envoyer pour choisir un mode, comme Vivreco WebControl.

    En automatique, les trois booléens sont vrais.
    """
    return {
        zone_mode_key(zone, key): mode in (key, "automatique") for key in ZONE_MODES
    }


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
    def _zone_mode(self) -> str | None:
        return read_zone_mode(self._settings, self._zone)

    async def _send(self, values: dict[str, Any]) -> None:
        """Envoie une commande puis relit les données."""
        await self.coordinator.api.send_command(
            group="customer_settings", values=values
        )
        await self.coordinator.async_request_refresh()
