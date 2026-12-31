"""Restauration des thermostats par de vraies scènes Home Assistant."""

import pytest
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac.zone import zone_auth_key, zone_mode_values

from .test_integration import _entity_id, _setup, entry, server  # noqa: F401
from .test_zones import _add_zone

MAIN_MODE = "mode_zone_p/ambiance"
SETPOINTS = {
    "consigne_p/t_normal_ch": 21.0,
    "consigne_p/t_reduit_ch": 18.0,
    "consigne_p/t_confort_ch": 23.0,
    "consigne_p/t_hg_ch": 12.0,
    "consigne_z1/cons_normal_z1": 24.0,
    "consigne_z1/cons_reduit_z1": 17.0,
}


class ApplyingCommands(list):
    """Commandes reçues, appliquées aux réglages comme le vrai serveur."""

    def __init__(self, settings: dict) -> None:
        """Mémorise les réglages à modifier."""
        super().__init__()
        self._settings = settings

    def append(self, command: dict) -> None:
        """Applique la commande."""
        self._settings.update(command["values"])
        super().append(command)


@pytest.fixture
async def settings(hass, entry, server, mock_api_responses):  # noqa: F811
    """Réglages d'une PAC à deux zones, modifiés par les commandes."""
    _add_zone(mock_api_responses, "z1")
    values = mock_api_responses["settings"]["values"]["values"]
    values.update(SETPOINTS)
    server.commands = ApplyingCommands(values)
    assert await async_setup_component(hass, "scene", {})
    return values


def _set_modes(settings: dict, main: str, zone: str | None) -> None:
    settings[MAIN_MODE] = main
    settings[zone_auth_key("z1", "ch")] = zone is not None
    settings.update(zone_mode_values("z1", zone or "aucun"))


async def _call(hass, domain, service, data) -> None:  # noqa: F811
    await hass.services.async_call(domain, service, data, blocking=True)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("saved_main", "saved_zone"),
    [
        ("reduit", "reduit"),
        ("normal", "normal"),
        ("auto", "automatique"),
        ("confort", None),
    ],
)
@pytest.mark.parametrize(
    ("current_main", "current_zone"),
    [
        ("normal", "normal"),
        ("reduit", "reduit"),
        ("auto", "automatique"),
        ("hg", None),
    ],
)
async def test_scene_restores_modes_and_setpoints(
    hass,  # noqa: F811
    entry,  # noqa: F811
    settings,
    saved_main,
    saved_zone,
    current_main,
    current_zone,
):
    """Une scène rétablit les modes sans abîmer aucune consigne."""
    _set_modes(settings, saved_main, saved_zone)
    coordinator = await _setup(hass, entry)
    saved = dict(settings)
    entities = [
        _entity_id(hass, "climate", "vivreco_climate"),
        _entity_id(hass, "climate", "vivreco_climate_z1"),
    ]
    await _call(
        hass, "scene", "create", {"scene_id": "test", "snapshot_entities": entities}
    )
    _set_modes(settings, current_main, current_zone)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    await _call(hass, "scene", "turn_on", {"entity_id": "scene.test"})

    # aut_raf est ajouté par le thermostat principal, comme avant
    assert settings == {**saved, "auth_p/etat_glob/aut_raf": False}


@pytest.mark.parametrize("unique_id", ["vivreco_climate", "vivreco_climate_z1"])
async def test_scene_setpoint_goes_to_scene_mode(
    hass, entry, settings, unique_id  # noqa: F811
):
    """La consigne écrite dans une scène va au mode de la scène, pas à l'actif."""
    await _setup(hass, entry)
    before = dict(settings)

    await _call(
        hass,
        "scene",
        "apply",
        {
            "entities": {
                _entity_id(hass, "climate", unique_id): {
                    "state": "heat",
                    "temperature": 16,
                    "preset_mode": "reduit",
                }
            }
        },
    )

    changed = {key: settings[key] for key in SETPOINTS if settings[key] != before[key]}
    assert changed == {
        (
            "consigne_p/t_reduit_ch"
            if unique_id == "vivreco_climate"
            else "consigne_z1/cons_reduit_z1"
        ): 16
    }


@pytest.mark.parametrize("unique_id", ["vivreco_climate", "vivreco_climate_z1"])
async def test_scene_without_preset_changes_active_mode(
    hass, entry, settings, unique_id  # noqa: F811
):
    """Une scène sans mode modifie la consigne du mode actif."""
    await _setup(hass, entry)
    entity_id = _entity_id(hass, "climate", unique_id)

    await _call(
        hass,
        "scene",
        "apply",
        {"entities": {entity_id: {"state": "heat", "temperature": 19}}},
    )

    key = (
        "consigne_p/t_normal_ch"
        if unique_id == "vivreco_climate"
        else "consigne_z1/cons_normal_z1"
    )
    assert {name: settings[name] for name in SETPOINTS} == {**SETPOINTS, key: 19}


@pytest.mark.parametrize("unique_id", ["vivreco_climate", "vivreco_climate_z1"])
async def test_commands_after_scene_are_unchanged(
    hass, entry, server, settings, unique_id  # noqa: F811
):
    """Hors d'une scène, consigne puis mode restent deux réglages distincts."""
    await _setup(hass, entry)
    entity_id = _entity_id(hass, "climate", unique_id)
    await _call(
        hass,
        "scene",
        "apply",
        {"entities": {entity_id: {"state": "heat", "preset_mode": "normal"}}},
    )
    before = dict(settings)

    await _call(
        hass, "climate", "set_temperature", {"entity_id": entity_id, "temperature": 20}
    )
    await _call(
        hass,
        "climate",
        "set_preset_mode",
        {"entity_id": entity_id, "preset_mode": "reduit"},
    )

    changed = {key: settings[key] for key in SETPOINTS if settings[key] != before[key]}
    assert list(changed.values()) == [20]
    assert "normal" in next(iter(changed))
    assert not any("consigne" in key for key in server.commands[-1]["values"])
