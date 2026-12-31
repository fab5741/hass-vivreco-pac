"""Robustesse, relectures allégées, thermostat, diagnostics et choix de la PAC."""

import asyncio
import json
import logging

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_SCAN_INTERVAL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac import scene_restore
from custom_components.hass_vivreco_pac.const import CONF_HP_ID, DOMAIN
from custom_components.hass_vivreco_pac.coordinator import parse_usage
from custom_components.hass_vivreco_pac.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .test_commands import _call
from .test_integration import (  # noqa: F401
    EMAIL,
    HP_ID,
    PASSWORD,
    _entity_id,
    _refresh,
    _setup,
    _state,
    entry,
    server,
)
from .test_scenes import ApplyingCommands

CH = "auth_p/etat_glob/aut_ch"
RAF = "auth_p/etat_glob/aut_raf"
MODE = "mode_zone_p/ambiance"
NORMAL = "consigne_p/t_normal_ch"
CLIMATE = "vivreco_climate"


@pytest.fixture
def settings(server, mock_api_responses):  # noqa: F811
    """Réglages d'une PAC réversible, modifiés par les commandes."""
    values = mock_api_responses["settings"]["values"]["values"]
    values[RAF] = False
    server.commands = ApplyingCommands(values)
    return values


@pytest.fixture
def calls(server, monkeypatch):  # noqa: F811
    """Fin des URL lues, dans l'ordre."""
    seen = []
    original = server.get

    def get(url, headers, **kwargs):
        assert kwargs["timeout"].total == 30
        seen.append(url.rsplit("/", 1)[-1])
        return original(url, headers, **kwargs)

    monkeypatch.setattr(server, "get", get)
    return seen


@pytest.mark.parametrize(
    "bad", [{"name": "x", "value": None}, {"name": "x"}, {"value": 1}, None]
)
def test_incomplete_usage_line_is_skipped(bad):
    """Une ligne incomplète ne fait pas perdre les autres."""
    data = {"usage": [bad, {"name": "bt", "value": 144}], "rate": 99}
    assert parse_usage(data) == {"bt": 10.0, "rate": 99}
    assert parse_usage(None) == {}
    assert parse_usage({"usage": None}) == {}


async def test_energy_unit_is_converted(hass, entry, server):  # noqa: F811
    """Changer l'unité convertit la valeur."""
    coordinator = await _setup(hass, entry)
    entity_id = _entity_id(hass, "sensor", "vivreco_ch_wh")
    assert float(hass.states.get(entity_id).state) == 7546

    er.async_get(hass).async_update_entity_options(
        entity_id, "sensor", {"unit_of_measurement": "MWh"}
    )
    await _refresh(hass, coordinator)

    assert float(hass.states.get(entity_id).state) == pytest.approx(7.546)


@pytest.mark.parametrize("name", ["ecs", "chauffage"])
async def test_setpoints_unavailable_when_disconnected(
    hass, entry, server, mock_api_responses, name  # noqa: F811
):
    """Aucune consigne périmée si la PAC est déconnectée."""
    coordinator = await _setup(hass, entry)
    mock_api_responses["heatpump"]["data"]["status"] = "0"
    await _refresh(hass, coordinator)
    unique_id = f"{DOMAIN}_{name}_consigne_normal"
    assert _state(hass, "number", unique_id) == "unavailable"


async def test_unknown_state(
    hass, entry, server, mock_api_responses, caplog  # noqa: F811
):
    """Un code inconnu donne « inconnu », signalé une seule fois."""
    coordinator = await _setup(hass, entry)
    mock_api_responses["chart"]["elements"]["values"]["state"] = "piscine"
    await _refresh(hass, coordinator)
    await _refresh(hass, coordinator)

    assert _state(hass, "sensor", "vivreco_state") == "unknown"
    assert caplog.text.count("État de la PAC inconnu, à signaler : piscine") == 1


@pytest.mark.parametrize("season", ["heat", "cool"])
async def test_turn_off_then_on(hass, entry, server, settings, season):  # noqa: F811
    """Rallumer reprend le dernier mode, pas toujours le chauffage."""
    settings.update({CH: season == "heat", RAF: season == "cool"})
    await _setup(hass, entry)

    await _call(hass, "climate", "turn_off", CLIMATE)
    assert server.commands[-1]["values"] == {CH: False, RAF: False}
    assert _state(hass, "climate", CLIMATE) == "off"

    await _call(hass, "climate", "turn_on", CLIMATE)
    assert _state(hass, "climate", CLIMATE) == season


async def test_set_temperature_with_mode(hass, entry, server, settings):  # noqa: F811
    """Mode et consigne partent ensemble, dans le bon preset."""
    settings[MODE] = "confort"
    await _setup(hass, entry)

    async def send(hvac_mode):
        await _call(
            hass,
            "climate",
            "set_temperature",
            CLIMATE,
            temperature=19,
            hvac_mode=hvac_mode,
        )
        return server.commands[-1]["values"]

    assert await send("cool") == {CH: False, RAF: True, MODE: "normal", NORMAL: 19}
    assert await send("off") == {CH: False, RAF: False, NORMAL: 19}


async def test_set_temperature_with_unsupported_mode(hass, entry, server):  # noqa: F811
    """Rafraîchir est refusé sur une PAC qui ne sait que chauffer."""
    await _setup(hass, entry)
    with pytest.raises(ServiceValidationError):
        await _call(
            hass,
            "climate",
            "set_temperature",
            CLIMATE,
            temperature=19,
            hvac_mode="cool",
        )
    assert server.commands == []


async def test_set_temperature_off_in_auto(hass, entry, server, settings):  # noqa: F811
    """En « auto », la consigne n'est pas modifiable mais l'arrêt est respecté."""
    settings[MODE] = "auto"
    await _setup(hass, entry)
    await _call(
        hass, "climate", "set_temperature", CLIMATE, temperature=19, hvac_mode="off"
    )
    assert server.commands[-1]["values"] == {CH: False, RAF: False}


@pytest.mark.parametrize(
    ("state", "heating", "action"),
    [
        ("bt", True, "heating"),
        ("degi", True, "defrosting"),
        ("ecs", True, "idle"),
        ("arret", True, "idle"),
        ("piscine", True, None),
        ("ecs", False, "off"),
    ],
)
async def test_hvac_action(
    hass,  # noqa: F811
    entry,  # noqa: F811
    server,  # noqa: F811
    mock_api_responses,
    settings,
    state,
    heating,
    action,
):
    """L'action suit l'état de la PAC."""
    mock_api_responses["chart"]["elements"]["values"]["state"] = state
    settings[CH] = heating
    await _setup(hass, entry)
    attributes = hass.states.get(_entity_id(hass, "climate", CLIMATE)).attributes
    assert attributes.get("hvac_action") == action


async def test_light_refresh_after_command(hass, entry, server, calls):  # noqa: F811
    """Une commande ne relit que l'essentiel ; le cycle suivant relit tout."""
    coordinator = await _setup(hass, entry)
    assert len(calls) == 7  # utilisateur et 6 endpoints
    before = _state(hass, "sensor", "vivreco_ch_wh")

    calls.clear()
    await _call(hass, "climate", "set_preset_mode", CLIMATE, preset_mode="reduit")
    await hass.async_block_till_done()
    assert calls == ["dashboard", "customer_settings"]
    assert _state(hass, "sensor", "vivreco_ch_wh") == before
    assert coordinator.data["status"] == "connected"

    calls.clear()
    await _refresh(hass, coordinator)
    assert len(calls) == 6


async def test_frequent_commands_do_not_block_full_refresh(
    hass, entry, server, calls  # noqa: F811
):
    """Après un cycle entier sans lecture complète, une commande relit tout."""
    coordinator = await _setup(hass, entry)
    coordinator._full_read_at -= coordinator.update_interval.total_seconds()
    calls.clear()
    await _call(hass, "climate", "set_preset_mode", CLIMATE, preset_mode="reduit")
    await hass.async_block_till_done()
    assert len(calls) == 6


async def test_optional_endpoints_read_together(
    hass, entry, server, monkeypatch  # noqa: F811
):
    """Les quatre endpoints facultatifs sont lus en même temps."""
    coordinator = await _setup(hass, entry)
    barrier = asyncio.Barrier(4)
    for name in (
        "get_chart_data_since1h",
        "get_usage_data",
        "get_energy_data",
        "get_heatpump_data",
    ):

        async def wait(original=getattr(coordinator.api, name)):
            async with asyncio.timeout(1):
                await barrier.wait()
            return await original()

        monkeypatch.setattr(coordinator.api, name, wait)

    await _refresh(hass, coordinator)
    assert coordinator.last_update_success


async def test_no_redaction_without_debug(
    hass, entry, server, monkeypatch  # noqa: F811
):
    """Les réponses ne sont pas converties en texte si le debug est coupé."""
    coordinator = await _setup(hass, entry)
    monkeypatch.setattr(
        logging.getLogger("custom_components.hass_vivreco_pac.api"),
        "level",
        logging.INFO,
    )
    logging.getLogger("custom_components.hass_vivreco_pac.api").manager._clear_cache()
    redacted = []
    original = coordinator.api._redact
    monkeypatch.setattr(
        coordinator.api,
        "_redact",
        lambda value: redacted.append(value) or original(value),
    )
    await _refresh(hass, coordinator)
    assert not any(isinstance(value, dict) for value in redacted)


@pytest.mark.parametrize(
    ("cop", "day", "month"),
    [({"d": 3.6, "m": 3.4}, "3.6", "3.4"), ({"d": 0, "m": 3.4}, "unknown", "3.4")],
)
async def test_day_and_month_cop(
    hass, entry, server, mock_api_responses, cop, day, month  # noqa: F811
):
    """Le COP du mois ne remplace plus celui du jour."""
    mock_api_responses["energy"]["values"]["values"]["tableValues"]["gene"][-1] = cop
    await _setup(hass, entry)
    assert _state(hass, "sensor", "vivreco_cop") == day
    assert _state(hass, "sensor", "vivreco_cop_month") == month


async def test_diagnostics_have_no_secret(
    hass, entry, server, mock_api_responses  # noqa: F811
):
    """Le fichier est lisible en JSON et masque les données sensibles."""
    mock_api_responses["chart"]["elements"]["labels"] = {HP_ID: f"PAC {HP_ID}"}
    await _setup(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diagnostics)

    for secret in (HP_ID, EMAIL, PASSWORD, server.token):
        assert secret not in text
    assert diagnostics["data"]["values"]["t_ext"] == 5.2
    assert diagnostics["data"]["settings"][CH] is True


@pytest.mark.parametrize("missing", ["module", "content"])
async def test_climate_survives_scene_changes(
    hass, entry, server, monkeypatch, caplog, missing  # noqa: F811
):
    """Si Home Assistant change ses scènes, le thermostat reste utilisable."""

    def broken(*args):
        raise AttributeError("scene_config")

    monkeypatch.setattr(
        scene_restore, "scenes_with_entity", None if missing == "module" else broken
    )
    await _setup(hass, entry)
    for temperature in (19, 20):
        await _call(
            hass, "climate", "set_temperature", CLIMATE, temperature=temperature
        )
    assert server.commands[-1]["values"] == {NORMAL: 20}
    assert caplog.text.count("Contenu des scènes illisible") == 1


async def test_choose_heat_pump(hass, server, enable_custom_integrations):  # noqa: F811
    """Un compte à plusieurs PAC demande laquelle ajouter."""
    server.routes["/user/me"] = {"hp_id": ["PAC-A", HP_ID]}
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD, CONF_SCAN_INTERVAL: 5},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "heatpump"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HP_ID: HP_ID}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data[CONF_HP_ID] == HP_ID
    assert result["result"].runtime_data.api.hp_id == HP_ID


async def test_several_heat_pumps_reported(hass, entry, server, caplog):  # noqa: F811
    """Une installation existante signale les autres PAC, sans leur numéro."""
    server.routes["/user/me"] = {"hp_id": [HP_ID, "PAC-B"]}
    await _setup(hass, entry)
    assert "Ce compte a 2 PAC" in caplog.text
    assert "PAC-B" not in caplog.text
