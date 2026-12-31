"""Restauration des thermostats par les scènes Home Assistant."""

import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.climate import (
    ATTR_PRESET_MODE,
    HVAC_MODES,
)
from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_SERVICE,
    ATTR_SERVICE_DATA,
    ATTR_TEMPERATURE,
    EVENT_CALL_SERVICE,
)
from homeassistant.core import Event, callback
from homeassistant.helpers.entity import Entity

try:
    # Partie interne de Home Assistant : si elle change, les thermostats doivent
    # rester utilisables, sans la restauration des scènes enregistrées
    from homeassistant.components.homeassistant.scene import (
        DATA_PLATFORM,
        scenes_with_entity,
    )
except ImportError:
    DATA_PLATFORM = scenes_with_entity = None

_LOGGER = logging.getLogger(__name__)

# Commandes d'une scène à reconnaître, envoyées dans cet ordre puis le preset
STEP_HVAC_MODE = "hvac_mode"
STEP_TEMPERATURE = "temperature"

# Activations gardées en mémoire, bien plus qu'il n'y en a en même temps
MAX_REMEMBERED = 20


@dataclass(frozen=True)
class SceneTarget:
    """État voulu par une scène pour un thermostat."""

    state: str
    attributes: dict[str, Any]

    @property
    def preset_mode(self) -> str | None:
        """Mode que la scène rétablira, ou None si elle n'en contient pas."""
        return self.attributes.get(ATTR_PRESET_MODE)

    def has_step(self, step: str) -> bool:
        """Indique si la scène envoie cette commande."""
        if step == STEP_HVAC_MODE:
            return self.state in HVAC_MODES
        return self.attributes.get(ATTR_TEMPERATURE) is not None


@dataclass(frozen=True)
class ActiveScene:
    """Scène dont une commande est en cours."""

    activated: datetime
    # État voulu, par entité de la scène
    targets: dict[str, SceneTarget]


def _parse_applied(entities: Any) -> dict[str, SceneTarget]:
    """Lit les états donnés à scene.apply, avant leur validation."""
    targets = {}
    for entity_id, info in entities.items() if isinstance(entities, dict) else ():
        attributes = dict(info) if isinstance(info, dict) else {"state": info}
        state = attributes.pop("state", None)
        # En YAML, un « off » sans guillemets est lu comme un booléen
        if isinstance(state, bool):
            state = "on" if state else "off"
        targets[str(entity_id).lower()] = SceneTarget(str(state), attributes)
    return targets


class SceneMixin(Entity):
    """Fait connaître à un thermostat l'état voulu par la scène en cours.

    Une scène rétablit la marche/arrêt, puis la consigne, puis le mode. Or chaque
    mode a sa propre consigne : sans précaution, celle du mode encore actif serait
    modifiée. Le contenu de la scène donne le bon mode dès la consigne.

    Une scène se reconnaît au contexte de la commande. Un script donne le même
    contexte à toutes ses étapes : chaque commande n'est donc attribuée à la scène
    qu'une fois, et seulement si la scène la contient.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialise le suivi des scènes."""
        super().__init__(*args, **kwargs)
        # scene.apply ne laisse aucune trace dans les états : à retenir ici
        self._applied_scenes: deque[tuple[str, ActiveScene]] = deque(
            maxlen=MAX_REMEMBERED
        )
        self._unreadable_reported = False
        self._steps_done: deque[tuple[datetime, str]] = deque(maxlen=MAX_REMEMBERED)

    async def async_added_to_hass(self) -> None:
        """Écoute les appels à scene.apply."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._handle_service_call)
        )

    @callback
    def _handle_service_call(self, event: Event) -> None:
        """Retient le contenu d'une scène appliquée sans être enregistrée."""
        if event.data[ATTR_DOMAIN] != "scene" or event.data[ATTR_SERVICE] != "apply":
            return
        targets = _parse_applied(event.data[ATTR_SERVICE_DATA].get("entities"))
        if self.entity_id in targets:
            self._applied_scenes.append(
                (event.context.id, ActiveScene(event.time_fired, targets))
            )

    def _current_scene(self) -> ActiveScene | None:
        """Dernière scène activée par le contexte de la commande en cours."""
        if self._context is None:
            return None
        context_id = self._context.id
        scenes = [scene for key, scene in self._applied_scenes if key == context_id]
        try:
            scenes.extend(self._stored_scenes(context_id))
        except (AttributeError, KeyError, TypeError) as err:
            self._report_unreadable_scenes(err)
        return max(scenes, key=lambda scene: scene.activated, default=None)

    def _stored_scenes(self, context_id: str) -> list[ActiveScene]:
        """Scènes enregistrées dans Home Assistant et activées par ce contexte."""
        if scenes_with_entity is None:
            self._report_unreadable_scenes("module introuvable")
            return []
        scenes = []
        for scene_id in scenes_with_entity(self.hass, self.entity_id):
            state = self.hass.states.get(scene_id)
            if state is None or state.context.id != context_id:
                continue
            config = self.hass.data[DATA_PLATFORM].entities[scene_id].scene_config
            scenes.append(
                ActiveScene(
                    state.last_updated,
                    {
                        entity_id: SceneTarget(target.state, dict(target.attributes))
                        for entity_id, target in config.states.items()
                    },
                )
            )
        return scenes

    def _report_unreadable_scenes(self, reason: Exception | str) -> None:
        """Signale une fois que les scènes ne peuvent plus être lues."""
        if not self._unreadable_reported:
            self._unreadable_reported = True
            _LOGGER.warning(
                "Contenu des scènes illisible avec cette version de Home Assistant, "
                "une consigne peut être rétablie dans le mauvais mode : %r",
                reason,
            )

    def _pending_scene(self, step: str) -> ActiveScene | None:
        """Scène en cours, si elle doit encore envoyer cette commande."""
        scene = self._current_scene()
        if (
            scene is None
            or not scene.targets[self.entity_id].has_step(step)
            or (scene.activated, step) in self._steps_done
        ):
            return None
        return scene

    def _take_scene(self, step: str) -> ActiveScene | None:
        """Comme _pending_scene, en notant la commande comme reçue.

        À appeler avant toute attente : Home Assistant oublie le contexte d'une
        commande au bout de quelques secondes.
        """
        if (scene := self._pending_scene(step)) is not None:
            self._steps_done.append((scene.activated, step))
        return scene
