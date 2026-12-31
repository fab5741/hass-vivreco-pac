"""Base Vivreco entity."""

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import MODE_EMOJI


class VivrecoBaseEntity(CoordinatorEntity):
    """Classe de base pour toutes les entités Vivreco PAC."""

    # Les entités de diagnostic de connexion restent lisibles quand la PAC
    # est déconnectée du cloud ; les autres afficheraient des valeurs périmées.
    _available_when_disconnected = False

    def __init__(self, coordinator) -> None:
        """Base Vivreco entity."""

        super().__init__(coordinator)
        self.coordinator = coordinator

    @property
    def available(self) -> bool:
        """Indisponible si la PAC est déconnectée du cloud Vivreco."""
        if not super().available:
            return False
        return (
            self._available_when_disconnected
            or self.coordinator.data.get("status") != "disconnected"
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Retourne les infos communes de l'appareil."""
        config = self.coordinator.data.get("config", {})

        # Affiche uniquement les icônes des options actives
        active_icons = "".join(
            MODE_EMOJI.get(key, "") for key, value in config.items() if value
        )

        return DeviceInfo(
            identifiers={("vivreco_pac", self.coordinator.api.hp_id)},
            model="PAC Connectée",
            manufacturer="Vivreco",
            name="Vivreco PAC",
            configuration_url="https://vivrecocontrol.com",
            serial_number=self.coordinator.api.hp_id,
            hw_version=active_icons or "Aucune option active",
        )

    def _known_values(self, values: dict[str, Any]) -> dict[str, Any]:
        """Retire les réglages que la PAC n'expose pas.

        Une clé inconnue, comme aut_raf sans rafraîchissement, peut faire refuser
        toute la commande (cf. issue #13).
        """
        settings = self.coordinator.data.get("settings", {})
        return {key: value for key, value in values.items() if key in settings}

    async def _send_command(self, values: dict[str, Any]) -> None:
        """Envoie des réglages à la PAC, puis relit les données.

        Les valeurs acceptées sont appliquées tout de suite : la relecture peut
        être différée de plusieurs secondes, et la commande suivante (changer de
        mode puis de consigne) se baserait sur l'ancien mode.

        Args:
            values: Réglages à modifier. Rien n'est envoyé si c'est vide.
        """
        if not values:
            return
        await self.coordinator.api.send_command(
            group="customer_settings", values=values
        )
        self.coordinator.apply_accepted(values)
        await self.coordinator.async_refresh_after_command()
