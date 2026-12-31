"""Tests des zones de chauffage secondaires (issue #26)."""

import json
from pathlib import Path

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac.const import DOMAIN
from custom_components.hass_vivreco_pac.zone import (
    detect_zones,
    read_zone_mode,
    zone_mode_values,
)

from .test_integration import _entity_id, _setup, entry, server  # noqa: F401

TRANSLATIONS = Path("custom_components/hass_vivreco_pac/translations")


def _add_zone(responses: dict, zone: str, mode: str | None = "normal") -> None:
    """Ajoute une zone secondaire aux réponses de l'API."""
    responses["chart"]["elements"]["values"].update(
        {f"t_int_{zone}": 24.1, f"cons_dir_{zone}": 23.5}
    )
    responses["settings"]["values"]["values"].update(
        {
            f"consigne_{zone}/cons_normal_{zone}": 24.0,
            f"consigne_{zone}/cons_reduit_{zone}": 18.0,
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
        (None, 23.5, "off"),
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
    assert state.attributes["hvac_modes"] == [hvac]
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
    await _setup(hass, entry)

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

    climate = "vivreco_climate_z1"
    await _call(hass, "climate", "set_temperature", climate, temperature=19.5)
    await _call(hass, "climate", "set_preset_mode", climate, preset_mode="automatique")
    await _call(hass, "number", "set_value", f"{DOMAIN}_z1_consigne_normal", value=22.5)
    await _call(
        hass, "select", "select_option", f"{DOMAIN}_mode_zone_z1", option="normal"
    )

    assert [command["values"] for command in server.commands] == [
        {"consigne_z1/cons_reduit_z1": 19.5},
        zone_mode_values("z1", "automatique"),
        {"consigne_z1/cons_normal_z1": 22.5},
        zone_mode_values("z1", "normal"),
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


async def test_zone_cannot_stop_the_heat_pump(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Arrêter le thermostat d'une zone ne coupe pas toute la PAC."""
    _add_zone(mock_api_responses, "z1")
    await _setup(hass, entry)

    with pytest.raises(ServiceValidationError):
        await _call(
            hass, "climate", "set_hvac_mode", "vivreco_climate_z1", hvac_mode="off"
        )

    assert server.commands == []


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
    assert "zone_setpoint_read_only" in data["exceptions"]
