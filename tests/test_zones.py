"""Tests des zones de chauffage secondaires (issue #26)."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac.const import DOMAIN
from custom_components.hass_vivreco_pac.zone import (
    detect_zones,
    read_zone_mode,
    zone_auth_key,
    zone_mode_values,
)

from .test_integration import (  # noqa: F401
    _entity_id,
    _refresh,
    _setup,
    _state,
    _switch_on,
    entry,
    server,
)

AUTH = "auth_zone/aut_ch_zone/z1"
TRANSLATIONS = Path("custom_components/hass_vivreco_pac/translations")


def _add_zone(responses: dict, zone: str, mode: str | None = "normal") -> None:
    """Ajoute une zone secondaire, arrêtée si mode vaut None (cf. issue #26)."""
    responses["chart"]["elements"]["values"].update(
        {f"t_int_{zone}": 24.1, f"cons_dir_{zone}": 23.5 if mode else 0}
    )
    responses["settings"]["values"]["values"].update(
        {
            f"consigne_{zone}/cons_normal_{zone}": 24.0,
            f"consigne_{zone}/cons_reduit_{zone}": 18.0,
            zone_auth_key(zone, "ch"): mode is not None,
            **zone_mode_values(zone, mode or "aucun"),
        }
    )


def _zone_entities(hass) -> set[str]:  # noqa: F811
    """Identifiants uniques des entités de zones secondaires."""
    return {
        item.unique_id
        for item in er.async_get(hass).entities.values()
        if item.platform == DOMAIN
        and any(f"_z{index}" in item.unique_id for index in range(1, 11))
    }


async def _enable_select(hass, entry) -> None:  # noqa: F811
    """Active le sélecteur de mode de la zone 1, désactivé par défaut."""
    er.async_get(hass).async_update_entity(
        _entity_id(hass, "select", f"{DOMAIN}_mode_zone_z1"), disabled_by=None
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def _call(hass, domain, service, unique_id, **data) -> None:  # noqa: F811
    await hass.services.async_call(
        domain,
        service,
        {"entity_id": _entity_id(hass, domain, unique_id), **data},
        blocking=True,
    )


def test_detect_zones_needs_probe_and_setpoint():
    """Une clé vide ou isolée ne crée pas de zone."""
    settings = {f"consigne_z{i}/cons_normal_z{i}": 20.0 for i in (1, 2, 10)}

    assert detect_zones({}, settings) == []
    assert detect_zones({"t_int_z1": 20.0}, {}) == []
    assert detect_zones({"t_int_z1": None, "t_int_z2": 0}, settings) == []
    assert detect_zones({"t_int_z10": 19.0, "t_int_z1": 20.0}, settings) == [
        "z1",
        "z10",
    ]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("automatique", (True, True, True)),
        ("normal", (False, True, False)),
        ("reduit", (False, False, True)),
    ],
)
def test_zone_mode_round_trip(mode, expected):
    """Les booléens envoyés suivent WebControl et se relisent à l'identique."""
    values = zone_mode_values("z1", mode)

    assert values == dict(
        zip(
            (
                "mode_zone/automatique_zone/z1",
                "mode_zone/normal_zone/z1",
                "mode_zone/reduit_zone/z1",
            ),
            expected,
            strict=True,
        )
    )
    assert read_zone_mode(values, "z1") == mode
    assert read_zone_mode(values, "z2") is None


async def test_single_zone_has_no_new_entity(hass, entry, server):  # noqa: F811
    """Une PAC à une seule zone ne change pas."""
    await _setup(hass, entry)

    assert _zone_entities(hass) == set()


async def test_two_secondary_zones(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Chaque zone a ses six entités."""
    _add_zone(mock_api_responses, "z1")
    _add_zone(mock_api_responses, "z2")

    await _setup(hass, entry)

    assert _zone_entities(hass) == {
        unique_id
        for zone in ("z1", "z2")
        for unique_id in (
            f"vivreco_climate_{zone}",
            f"vivreco_t_int_{zone}",
            f"vivreco_cons_dir_{zone}",
            f"{DOMAIN}_{zone}_consigne_normal",
            f"{DOMAIN}_{zone}_consigne_reduit",
            f"{DOMAIN}_mode_zone_{zone}",
        )
    }


@pytest.mark.parametrize(
    ("mode", "target", "hvac"),
    [
        ("normal", 24.0, "heat"),
        ("reduit", 18.0, "heat"),
        ("automatique", 23.5, "heat"),
        (None, None, "off"),
    ],
)
async def test_climate_state(
    hass, entry, server, mock_api_responses, mode, target, hvac  # noqa: F811
):
    """Le thermostat suit le mode de la zone, pas celui de la zone principale."""
    _add_zone(mock_api_responses, "z1", mode)
    await _setup(hass, entry)

    state = hass.states.get(_entity_id(hass, "climate", "vivreco_climate_z1"))

    assert state.state == hvac
    assert state.attributes["hvac_modes"] == ["off", "heat"]
    assert state.attributes["current_temperature"] == 24.1
    assert state.attributes["temperature"] == target
    assert state.attributes["preset_mode"] == mode
    assert state.attributes["max_temp"] == 35


async def test_climate_cooling_only_offers_normal(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """En rafraîchissement, seul le mode normal existe."""
    _add_zone(mock_api_responses, "z1")
    settings = mock_api_responses["settings"]["values"]["values"]
    settings["auth_p/etat_glob/aut_ch"] = False
    settings["auth_p/etat_glob/aut_raf"] = True
    settings["auth_zone/aut_raf_zone/z1"] = True
    await _setup(hass, entry)
    await _enable_select(hass, entry)

    state = hass.states.get(_entity_id(hass, "climate", "vivreco_climate_z1"))
    select = hass.states.get(_entity_id(hass, "select", f"{DOMAIN}_mode_zone_z1"))

    assert state.state == "cool"
    assert state.attributes["preset_modes"] == ["normal"]
    assert select.state == "unavailable"


async def test_commands_only_touch_the_zone(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Consignes et modes n'envoient que les clés de la zone."""
    _add_zone(mock_api_responses, "z1", "reduit")
    await _setup(hass, entry)
    await _enable_select(hass, entry)

    climate = "vivreco_climate_z1"
    await _call(hass, "climate", "set_temperature", climate, temperature=19.5)
    await _call(hass, "climate", "set_preset_mode", climate, preset_mode="automatique")
    await _call(hass, "number", "set_value", f"{DOMAIN}_z1_consigne_normal", value=22.5)
    await _call(
        hass, "select", "select_option", f"{DOMAIN}_mode_zone_z1", option="normal"
    )

    assert [command["values"] for command in server.commands] == [
        {"consigne_z1/cons_reduit_z1": 19.5},
        {AUTH: True, **zone_mode_values("z1", "automatique")},
        {"consigne_z1/cons_normal_z1": 22.5},
        {AUTH: True, **zone_mode_values("z1", "normal")},
    ]


@pytest.mark.parametrize("mode", ["automatique", None])
async def test_setpoint_refused_without_active_setpoint(
    hass, entry, server, mock_api_responses, mode  # noqa: F811
):
    """En automatique ou à l'arrêt, aucune consigne n'est modifiée en silence."""
    _add_zone(mock_api_responses, "z1", mode)
    await _setup(hass, entry)

    with pytest.raises(ServiceValidationError):
        await _call(
            hass, "climate", "set_temperature", "vivreco_climate_z1", temperature=20
        )

    assert server.commands == []


@pytest.mark.parametrize(
    ("before", "service", "data", "expected"),
    [
        ("reduit", "set_hvac_mode", {"hvac_mode": "off"}, None),
        ("reduit", "turn_off", {}, None),
        (None, "set_hvac_mode", {"hvac_mode": "heat"}, "normal"),
        (None, "turn_on", {}, "normal"),
        (None, "set_preset_mode", {"preset_mode": "reduit"}, "reduit"),
    ],
)
async def test_zone_on_off(
    hass,  # noqa: F811
    entry,  # noqa: F811
    server,  # noqa: F811
    mock_api_responses,
    before,
    service,
    data,
    expected,
):
    """Marche et arrêt n'envoient que les clés de la zone, comme WebControl."""
    _add_zone(mock_api_responses, "z1", before)
    await _setup(hass, entry)

    await _call(hass, "climate", service, "vivreco_climate_z1", **data)

    assert [command["values"] for command in server.commands] == [
        {
            AUTH: expected is not None,
            **zone_mode_values("z1", expected or "aucun"),
        }
    ]


async def test_heat_on_running_zone_keeps_its_mode(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Rallumer une zone déjà allumée ne renvoie pas un mode peut-être périmé."""
    _add_zone(mock_api_responses, "z1")
    await _setup(hass, entry)

    await _call(hass, "climate", "turn_on", "vivreco_climate_z1")

    assert [command["values"] for command in server.commands] == [{AUTH: True}]


async def test_stopped_zone_has_no_setpoint(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """La consigne 0 d'une zone arrêtée n'est pas affichée comme 0 °C."""
    _add_zone(mock_api_responses, "z1", None)
    await _setup(hass, entry)

    assert (
        hass.states.get(_entity_id(hass, "sensor", "vivreco_cons_dir_z1")).state
        == "unknown"
    )
    assert (
        hass.states.get(_entity_id(hass, "sensor", "vivreco_t_int_z1")).state == "24.1"
    )


@pytest.mark.parametrize("cooling", [False, True])
async def test_zone_follows_heat_pump_mode(
    hass, entry, server, mock_api_responses, cooling  # noqa: F811
):
    """PAC arrêtée, ou zone sans rafraîchissement : la zone ne peut pas chauffer."""
    _add_zone(mock_api_responses, "z1")
    settings = mock_api_responses["settings"]["values"]["values"]
    settings["auth_p/etat_glob/aut_ch"] = False
    settings["auth_p/etat_glob/aut_raf"] = cooling
    await _setup(hass, entry)

    state = hass.states.get(_entity_id(hass, "climate", "vivreco_climate_z1"))

    assert state.state == "off"
    assert state.attributes["hvac_modes"] == ["off"]


async def test_mode_select_disabled_by_default(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Le sélecteur, en double avec le thermostat, n'encombre pas l'interface."""
    _add_zone(mock_api_responses, "z1")
    await _setup(hass, entry)

    entity_id = _entity_id(hass, "select", f"{DOMAIN}_mode_zone_z1")

    assert er.async_get(hass).async_get(entity_id).disabled
    assert hass.states.get(entity_id) is None


async def test_zone_detected_after_startup(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Une sonde muette au démarrage : la zone est ajoutée à son retour."""
    _add_zone(mock_api_responses, "z1")
    values = mock_api_responses["chart"]["elements"]["values"]
    values["t_int_z1"] = None
    coordinator = await _setup(hass, entry)
    assert _zone_entities(hass) == set()

    values["t_int_z1"] = 24.1
    await _refresh(hass, coordinator)
    assert len(_zone_entities(hass)) == 6

    # Nouvelle coupure puis retour : ni doublon ni entité perdue
    for temperature in (None, 23.0):
        values["t_int_z1"] = temperature
        await _refresh(hass, coordinator)
    assert len(_zone_entities(hass)) == 6
    state = hass.states.get(_entity_id(hass, "climate", "vivreco_climate_z1"))
    assert state.attributes["current_temperature"] == 23.0


async def test_main_switch_keeps_recent_zone_change(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Un interrupteur général ne renvoie aucun réglage des zones."""
    _add_zone(mock_api_responses, "z1")
    await _setup(hass, entry)
    settings = mock_api_responses["settings"]["values"]["values"]
    settings.update(zone_mode_values("z1", "reduit"))

    await _switch_on(hass)

    assert server.commands[0]["values"] == {
        "auth_p/etat_glob/aut_ch": True,
        "mode_zone_p/ambiance": "normal",
    }


async def test_mode_then_setpoint_without_waiting(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """La consigne va au mode qui vient d'être choisi, sans attendre l'API."""
    _add_zone(mock_api_responses, "z1", None)
    await _setup(hass, entry)
    climate = "vivreco_climate_z1"

    with patch(
        "custom_components.hass_vivreco_pac.coordinator."
        "VivrecoDataUpdateCoordinator.async_request_refresh"
    ):
        await _call(hass, "climate", "turn_on", climate)
        await _call(hass, "climate", "set_preset_mode", climate, preset_mode="reduit")
        await _call(hass, "climate", "set_temperature", climate, temperature=17)

    assert server.commands[-1]["values"] == {"consigne_z1/cons_reduit_z1": 17}
    state = hass.states.get(_entity_id(hass, "climate", climate))
    assert state.attributes["temperature"] == 17


async def test_refused_command_changes_nothing(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Une commande refusée n'est pas affichée comme appliquée."""
    _add_zone(mock_api_responses, "z1")
    await _setup(hass, entry)
    server.failures["/command"] = 400

    with pytest.raises(HomeAssistantError):
        await _call(hass, "climate", "turn_off", "vivreco_climate_z1")

    assert _state(hass, "climate", "vivreco_climate_z1") == "heat"


@pytest.mark.parametrize("cooling", [False, True])
async def test_mode_refused_when_zone_not_supplied(
    hass, entry, server, mock_api_responses, cooling  # noqa: F811
):
    """Choisir un mode n'allume pas en cachette une zone non alimentée."""
    _add_zone(mock_api_responses, "z1", None)
    settings = mock_api_responses["settings"]["values"]["values"]
    settings["auth_p/etat_glob/aut_ch"] = False
    settings["auth_p/etat_glob/aut_raf"] = cooling
    await _setup(hass, entry)
    await _enable_select(hass, entry)

    with pytest.raises(ServiceValidationError):
        await _call(
            hass,
            "climate",
            "set_preset_mode",
            "vivreco_climate_z1",
            preset_mode="reduit",
        )

    assert server.commands == []
    assert _state(hass, "select", f"{DOMAIN}_mode_zone_z1") == "unavailable"


async def test_cooling_starts_in_normal_and_stops_both_circuits(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Zone réversible : démarrage en normal, arrêt des deux circuits."""
    _add_zone(mock_api_responses, "z1", "automatique")
    settings = mock_api_responses["settings"]["values"]["values"]
    settings["auth_p/etat_glob/aut_ch"] = False
    settings["auth_p/etat_glob/aut_raf"] = True
    settings["auth_zone/aut_raf_zone/z1"] = False
    await _setup(hass, entry)

    await _call(hass, "climate", "turn_on", "vivreco_climate_z1")
    await _call(hass, "climate", "turn_off", "vivreco_climate_z1")

    raf = "auth_zone/aut_raf_zone/z1"
    assert [command["values"] for command in server.commands] == [
        {raf: True, **zone_mode_values("z1", "normal")},
        {AUTH: False, raf: False, **zone_mode_values("z1", "aucun")},
    ]


async def test_zone_without_on_off_key(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Sans clé de marche/arrêt, l'état vient du mode et la clé n'est pas envoyée."""
    _add_zone(mock_api_responses, "z1", "reduit")
    del mock_api_responses["settings"]["values"]["values"][AUTH]
    await _setup(hass, entry)
    climate = "vivreco_climate_z1"
    assert _state(hass, "climate", climate) == "heat"

    await _call(hass, "climate", "turn_on", climate)
    await _call(hass, "climate", "turn_off", climate)
    await _call(hass, "climate", "set_preset_mode", climate, preset_mode="normal")

    assert [command["values"] for command in server.commands] == [
        zone_mode_values("z1", "aucun"),
        zone_mode_values("z1", "normal"),
    ]


async def test_silent_probe_is_not_zero_degrees(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Une sonde qui renvoie 0 n'enregistre pas 0 °C."""
    _add_zone(mock_api_responses, "z1")
    coordinator = await _setup(hass, entry)
    mock_api_responses["chart"]["elements"]["values"]["t_int_z1"] = 0
    await _refresh(hass, coordinator)

    assert _state(hass, "sensor", "vivreco_t_int_z1") == "unknown"
    state = hass.states.get(_entity_id(hass, "climate", "vivreco_climate_z1"))
    assert state.attributes["current_temperature"] is None


@pytest.mark.parametrize("language", ["fr", "en"])
def test_zone_translations(language):
    """Les noms de zone sont traduits et contiennent le numéro."""
    data = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))
    entity = data["entity"]

    for platform, key in (
        ("climate", "zone"),
        ("sensor", "zone_temperature"),
        ("sensor", "zone_target"),
        ("number", "zone_consigne_normal"),
        ("number", "zone_consigne_reduit"),
        ("select", "mode_zone"),
    ):
        assert "{zone}" in entity[platform][key]["name"]
    assert {"zone_setpoint_read_only", "zone_not_supplied"} <= set(data["exceptions"])
