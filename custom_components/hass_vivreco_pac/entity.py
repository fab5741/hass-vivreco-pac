"""Base Vivreco entity."""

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
