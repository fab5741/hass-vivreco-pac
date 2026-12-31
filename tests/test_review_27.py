"""Cas limites des thermostats de zone, des scènes et des relectures (PR #27)."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac.const import DOMAIN
from custom_components.hass_vivreco_pac.zone import zone_auth_key, zone_mode_values

from .test_integration import (  # noqa: F401
    FakeResponse,
    _entity_id,
    _refresh,
    _setup,
    _state,
    entry,
    server,
)
from .test_scenes import MAIN_MODE, _set_modes, settings  # noqa: F401
from .test_scenes import _call as _call_service
from .test_zones import AUTH, _call

MAIN = "vivreco_climate"
ZONE = "vivreco_climate_z1"
CH = "auth_p/etat_glob/aut_ch"
RAF = "auth_p/etat_glob/aut_raf"
ZONE_RAF = zone_auth_key("z1", "raf")


class GatedResponse(FakeResponse):
    """Réponse retenue jusqu'à l'ouverture de « gate »."""

    def __init__(self, response, gate, reached=None) -> None:
        """Associe la réponse à retenir."""
        super().__init__(response.status, response._payload)
        self._gate = gate
        self._reached = reached

    async def __aenter__(self):
        """Attend l'ouverture."""
        if self._reached:
            self._reached.set()
        await self._gate.wait()
        return self


async def _snapshot(hass, *unique_ids) -> None:  # noqa: F811
    entities = [_entity_id(hass, "climate", item) for item in unique_ids]
    await _call_service(
        hass, "scene", "create", {"scene_id": "test", "snapshot_entities": entities}
    )


async def _activate(hass) -> None:  # noqa: F811
    await _call_service(hass, "scene", "turn_on", {"entity_id": "scene.test"})


async def _run_script(hass, *steps) -> None:  # noqa: F811
    """Lance un script, dont toutes les étapes ont le même contexte."""
    sequence = [{"action": action, "data": data} for action, data in steps]
    assert await async_setup_component(
        hass, "script", {"script": {"test": {"sequence": sequence}}}
    )
    await _call_service(hass, "script", "test", {})


@pytest.mark.parametrize("order", [(MAIN, ZONE), (ZONE, MAIN)])
@pytest.mark.parametrize("season", ["ch", "raf"])
async def test_scene_turns_on_heat_pump_and_zone(
    hass, entry, server, settings, order, season  # noqa: F811
):
    """La zone attend que la même scène ait mis la PAC dans le bon mode."""
    zone_mode = "reduit" if season == "ch" else "normal"
    _set_modes(settings, "normal", zone_mode)
    settings[ZONE_RAF] = True
    settings[CH], settings[RAF] = season == "ch", season == "raf"
    coordinator = await _setup(hass, entry)
    saved = dict(settings)
    await _snapshot(hass, *order)
    # PAC arrêtée, ou restée dans l'autre mode
    settings[CH], settings[RAF] = season == "raf", False
    settings.update(zone_mode_values("z1", "aucun"))
    settings[AUTH] = settings[ZONE_RAF] = False
    await _refresh(hass, coordinator)

    # Le serveur met du temps à accepter la commande du thermostat principal
    gate = asyncio.Event()
    post = server.post

    def slow_post(url, headers, **kwargs):
        response = post(url, headers, **kwargs)
        if CH in kwargs.get("json", {}).get("values", {}):
            hass.loop.call_later(0.05, gate.set)
            return GatedResponse(response, gate)
        return response

    server.post = slow_post
    await _activate(hass)

    assert settings == saved


async def test_scene_with_heat_pump_off_keeps_zones(
    hass, entry, settings  # noqa: F811
):
    """Une zone « off » parce que la PAC est arrêtée garde son mode."""
    _set_modes(settings, "normal", "reduit")
    settings[CH] = False
    coordinator = await _setup(hass, entry)
    await _snapshot(hass, ZONE, MAIN)
    settings[CH] = True
    await _refresh(hass, coordinator)

    await _activate(hass)

    assert _state(hass, "climate", MAIN) == "off"
    assert settings[AUTH] is True
    assert settings["mode_zone/reduit_zone/z1"] is True


async def test_running_refresh_keeps_accepted_command(
    hass, entry, server, settings  # noqa: F811
):
    """Une lecture commencée avant la commande ne rétablit pas l'ancien mode."""
    coordinator = await _setup(hass, entry)
    gate, reached = asyncio.Event(), asyncio.Event()
    get = server.get

    def slow_get(url, headers, **kwargs):
        response = get(url, headers, **kwargs)
        # Les réglages sont déjà lus quand l'usage est demandé
        return (
            GatedResponse(response, gate, reached)
            if url.endswith("/usage")
            else response
        )

    server.get = slow_get
    refresh = hass.async_create_task(coordinator.async_refresh())
    await reached.wait()
    settings_before = coordinator.data["settings"]
    # La relecture demandée par la commande est différée, comme après une autre
    with patch.object(coordinator, "async_request_refresh"):
        await _call(hass, "climate", "set_preset_mode", MAIN, preset_mode="reduit")
    gate.set()
    await refresh

    assert coordinator.data["settings"] is not settings_before
    assert coordinator.data["settings"][MAIN_MODE] == "reduit"

    # La lecture suivante, elle, fait foi
    settings[MAIN_MODE] = "confort"
    await _refresh(hass, coordinator)
    assert coordinator.data["settings"][MAIN_MODE] == "confort"


@pytest.mark.parametrize("scene_has_thermostat", [False, True])
@pytest.mark.parametrize("unique_id", [MAIN, ZONE])
async def test_script_commands_after_scene(
    hass, entry, settings, unique_id, scene_has_thermostat  # noqa: F811
):
    """Les étapes d'un script qui suivent une scène ne sont pas de la scène."""
    await _setup(hass, entry)
    async_mock_service(hass, "light", "turn_on")
    entity_id = _entity_id(hass, "climate", unique_id)
    scene = (
        {entity_id: {"state": "heat", "temperature": 19}}
        if scene_has_thermostat
        else {"light.salon": "on"}
    )
    before = dict(settings)

    await _run_script(
        hass,
        ("scene.apply", {"entities": scene}),
        ("climate.set_temperature", {"entity_id": entity_id, "temperature": 20}),
        (
            "climate.set_preset_mode",
            {"entity_id": entity_id, "preset_mode": "reduit"},
        ),
    )

    changed = {
        key: value
        for key, value in settings.items()
        if "consigne" in key and value != before[key]
    }
    assert list(changed.values()) == [20]
    assert "normal" in next(iter(changed))


async def test_other_scene_does_not_disturb(
    hass, entry, server, settings  # noqa: F811
):
    """Une autre scène lancée au milieu ne fait pas perdre la consigne."""
    await _setup(hass, entry)
    async_mock_service(hass, "light", "turn_on")
    entity_id = _entity_id(hass, "climate", MAIN)
    before = dict(settings)
    gate, reached = asyncio.Event(), asyncio.Event()
    post = server.post

    def slow_post(url, headers, **kwargs):
        response = post(url, headers, **kwargs)
        if any("consigne" in key for key in kwargs["json"]["values"]):
            return GatedResponse(response, gate, reached)
        return response

    server.post = slow_post
    target = {"state": "heat", "temperature": 16, "preset_mode": "reduit"}
    first = hass.async_create_task(
        hass.services.async_call(
            "scene", "apply", {"entities": {entity_id: target}}, blocking=True
        )
    )
    await reached.wait()
    await hass.services.async_call(
        "scene", "apply", {"entities": {"light.salon": "on"}}, blocking=True
    )
    gate.set()
    await first
    await hass.async_block_till_done()

    assert settings["consigne_p/t_reduit_ch"] == 16
    assert settings["consigne_p/t_normal_ch"] == before["consigne_p/t_normal_ch"]
    assert settings[MAIN_MODE] == "reduit"


async def test_set_temperature_with_hvac_mode(hass, entry, settings):  # noqa: F811
    """set_temperature allume ou arrête la zone si hvac_mode est donné."""
    _set_modes(settings, "normal", None)
    await _setup(hass, entry)

    await _call(
        hass, "climate", "set_temperature", ZONE, temperature=20, hvac_mode="heat"
    )
    assert _state(hass, "climate", ZONE) == "heat"
    assert settings["consigne_z1/cons_normal_z1"] == 20

    await _call(
        hass, "climate", "set_temperature", ZONE, temperature=19, hvac_mode="off"
    )
    assert _state(hass, "climate", ZONE) == "off"
    assert settings["consigne_z1/cons_normal_z1"] == 19

    with pytest.raises(ServiceValidationError):
        await _call(
            hass, "climate", "set_temperature", ZONE, temperature=21, hvac_mode="cool"
        )
    assert settings["consigne_z1/cons_normal_z1"] == 19


async def test_switch_rereads_settings_with_silent_probe(
    hass, entry, mock_api_responses, settings  # noqa: F811
):
    """Une sonde muette n'empêche pas de relire les réglages de sa zone."""
    coordinator = await _setup(hass, entry)
    mock_api_responses["chart"]["elements"]["values"]["t_int_z1"] = 0
    await _refresh(hass, coordinator)
    settings.update(zone_mode_values("z1", "reduit"))

    await _call(hass, "switch", "turn_on", f"{DOMAIN}_auth_p/etat_glob/aut_ecs")

    assert settings["mode_zone/reduit_zone/z1"] is True
    assert settings["mode_zone/normal_zone/z1"] is False


async def test_main_setpoint_refused_in_auto(
    hass, entry, server, settings  # noqa: F811
):
    """En « auto », la consigne du thermostat principal n'est pas ignorée en silence."""
    settings[MAIN_MODE] = "auto"
    await _setup(hass, entry)

    with pytest.raises(ServiceValidationError):
        await _call(hass, "climate", "set_temperature", MAIN, temperature=21)

    assert server.commands == []


@pytest.mark.parametrize("heating_allowed", [True, False])
async def test_reversible_zone_restarted_in_summer(
    hass, entry, settings, heating_allowed  # noqa: F811
):
    """Arrêtée puis rallumée en été, la zone chauffe encore à l'automne."""
    settings.update({CH: False, RAF: True, ZONE_RAF: True, AUTH: True})
    coordinator = await _setup(hass, entry)

    await _call(hass, "climate", "turn_off", ZONE)
    assert settings[AUTH] is settings[ZONE_RAF] is False
    if not heating_allowed:
        # Chauffage seul rallumé ailleurs : le rafraîchissement ne le change pas
        settings[ZONE_RAF] = True
        await _refresh(hass, coordinator)
    await _call(hass, "climate", "turn_on", ZONE)

    assert settings[ZONE_RAF] is True
    assert settings[AUTH] is heating_allowed
