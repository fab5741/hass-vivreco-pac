"""Restauration des thermostats par les scènes Home Assistant."""

from typing import Any

from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_SERVICE,
    EVENT_CALL_SERVICE,
    SERVICE_TURN_ON,
)
from homeassistant.core import Event, callback
from homeassistant.helpers.entity import Entity

SCENE_DOMAIN = "scene"
SCENE_SERVICES = (SERVICE_TURN_ON, "apply")


class SceneSetpointMixin(Entity):
    """Associe la consigne d'une scène au mode de cette scène.

    Une scène rétablit la consigne, puis le mode. Or chaque mode a sa propre
    consigne : sans précaution, celle du mode encore actif serait modifiée.
    La consigne reçue est donc retenue, puis placée dans le bon mode quand
    celui-ci arrive. Hors d'une scène, rien ne change.
    """

    _scene_context_id: str | None = None
    # Consigne demandée, clé modifiée (None si aucune) et valeur précédente
    _scene_setpoint: tuple[float, str | None, float | None] | None = None

    async def async_added_to_hass(self) -> None:
        """Écoute le lancement des scènes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._handle_service_call)
        )

    @callback
    def _handle_service_call(self, event: Event) -> None:
        """Retient le contexte de la scène, commun à toutes ses commandes."""
        if (
            event.data[ATTR_DOMAIN] == SCENE_DOMAIN
            and event.data[ATTR_SERVICE] in SCENE_SERVICES
        ):
            self._scene_context_id = event.context.id
            self._scene_setpoint = None

    @property
    def _in_scene(self) -> bool:
        """Indique si la commande en cours vient d'une scène."""
        return self._context is not None and self._context.id == self._scene_context_id

    def _remember_scene_setpoint(
        self, temperature: float, key: str | None, previous: float | None
    ) -> None:
        """Retient la consigne d'une scène, avant de l'envoyer.

        Args:
            temperature: Consigne demandée.
            key: Clé de la consigne du mode actif, None si ce mode n'en a pas.
            previous: Valeur de cette consigne avant la scène.
        """
        if self._in_scene:
            self._scene_setpoint = (temperature, key, previous)

    def _take_scene_values(self, new_key: str | None) -> dict[str, Any]:
        """Corrections à envoyer avec le mode de la scène.

        Args:
            new_key: Clé de la consigne du nouveau mode, None s'il n'en a pas.

        Returns:
            Ancienne consigne à rétablir et nouvelle à appliquer. Vide hors d'une
            scène, ou si le mode ne change pas.
        """
        if not self._in_scene:
            return {}
        setpoint, self._scene_setpoint = self._scene_setpoint, None
        self._scene_context_id = None
        if setpoint is None or setpoint[1] == new_key:
            return {}
        temperature, key, previous = setpoint
        values = {}
        if key is not None and previous is not None:
            values[key] = previous
        if new_key is not None:
            values[new_key] = temperature
        return values
