"""Commandes enchaînées, sans attendre la relecture des données."""

from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac.const import DOMAIN

from .test_integration import (  # noqa: F401
    _entity_id,
    _setup,
    _state,
    entry,
    server,
)

SETPOINTS = {
    "consigne_p/t_reduit_ch": 18.0,
    "consigne_ecs/t_reduit_ecs": 40.0,
    "mode_ecs/ambiance_ecs": "normal",
}


@pytest.fixture
async def no_refresh(hass, entry, server, mock_api_responses):  # noqa: F811
    """Intégration chargée, dont les relectures sont toutes différées."""
    mock_api_responses["settings"]["values"]["values"].update(SETPOINTS)
    await _setup(hass, entry)
    with patch(
        "custom_components.hass_vivreco_pac.coordinator."
        "VivrecoDataUpdateCoordinator.async_request_refresh"
    ):
        yield


async def _call(hass, domain, service, unique_id, **data) -> None:  # noqa: F811
    await hass.services.async_call(
        domain,
        service,
        {"entity_id": _entity_id(hass, domain, unique_id), **data},
        blocking=True,
    )


@pytest.mark.parametrize(
    ("mode_call", "domain", "unique_id", "key"),
    [
        (
            ("climate", "set_preset_mode", "vivreco_climate", "preset_mode"),
            "climate",
            "vivreco_climate",
            "consigne_p/t_reduit_ch",
        ),
        (
            (
                "select",
                "select_option",
                f"{DOMAIN}_mode_zone_principale",
                "option",
            ),
            "climate",
            "vivreco_climate",
            "consigne_p/t_reduit_ch",
        ),
        (
            ("select", "select_option", f"{DOMAIN}_mode_ecs", "option"),
            "water_heater",
            f"{DOMAIN}_water_heater",
            "consigne_ecs/t_reduit_ecs",
        ),
    ],
)
async def test_mode_then_setpoint(
    hass, no_refresh, server, mode_call, domain, unique_id, key  # noqa: F811
):
    """La consigne va au mode qui vient d'être choisi."""
    mode_domain, service, mode_id, argument = mode_call

    await _call(hass, mode_domain, service, mode_id, **{argument: "reduit"})
    await _call(hass, domain, "set_temperature", unique_id, temperature=25)

    assert server.commands[-1]["values"] == {key: 25}


async def test_refused_command_is_not_applied(hass, no_refresh, server):  # noqa: F811
    """Une commande refusée ne change pas l'état affiché."""
    server.failures["/command"] = 400

    with pytest.raises(HomeAssistantError):
        await _call(
            hass, "climate", "set_preset_mode", "vivreco_climate", preset_mode="reduit"
        )

    state = hass.states.get(_entity_id(hass, "climate", "vivreco_climate"))
    assert state.attributes["preset_mode"] == "normal"


@pytest.mark.parametrize("raf_exposed", [False, True])
@pytest.mark.parametrize("mode", ["heat", "off"])
async def test_only_known_keys_are_sent(
    hass, entry, server, mock_api_responses, mode, raf_exposed  # noqa: F811
):
    """aut_raf n'est envoyée qu'à une PAC qui l'expose (cf. #13)."""
    raf = "auth_p/etat_glob/aut_raf"
    settings = mock_api_responses["settings"]["values"]["values"]
    if raf_exposed:
        settings[raf] = False
    await _setup(hass, entry)

    await _call(hass, "climate", "set_hvac_mode", "vivreco_climate", hvac_mode=mode)
    await _call(hass, "switch", "turn_on", f"{DOMAIN}_auth_p/etat_glob/aut_ch")

    for command in server.commands:
        assert set(command["values"]) <= set(settings)
        assert (raf in command["values"]) is raf_exposed


@pytest.mark.parametrize("name", ["ecs", "ch"])
async def test_switch_keeps_changes_made_elsewhere(
    hass, entry, server, mock_api_responses, name  # noqa: F811
):
    """Allumer un interrupteur n'envoie pas les autres réglages, même périmés."""
    await _setup(hass, entry)

    await _call(hass, "switch", "turn_on", f"{DOMAIN}_auth_p/etat_glob/aut_{name}")

    expected = {f"auth_p/etat_glob/aut_{name}": True}
    if name == "ch":
        expected["mode_zone_p/ambiance"] = "normal"
    assert server.commands[0]["values"] == expected
