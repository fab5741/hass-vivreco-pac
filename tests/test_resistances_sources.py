"""Tests des résistances électriques (since1h) et des sources d'énergie (settings)."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.hass_vivreco_pac import binary_sensor, switch
from custom_components.hass_vivreco_pac.binary_sensor import (
    VivrecoModeSensor,
    VivrecoResistanceSensor,
)
from custom_components.hass_vivreco_pac.const import SOURCE
from custom_components.hass_vivreco_pac.coordinator import VivrecoDataUpdateCoordinator
from custom_components.hass_vivreco_pac.switch import VivrecoSwitch

SOURCE_TRANSLATION_KEYS = set(SOURCE.values())


async def _coordinator(hass, api) -> VivrecoDataUpdateCoordinator:
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": api, "test_entry": coordinator}
    coordinator.data = await coordinator._async_update_data()
    return coordinator


async def _setup(hass, api, platform) -> list:
    await _coordinator(hass, api)
    entry = MagicMock()
    entry.entry_id = "test_entry"
    added = []
    await platform.async_setup_entry(hass, entry, added.extend)
    return added


@pytest.mark.asyncio
async def test_coordinator_keeps_last_resistance_value(hass, mock_vivreco_api):
    """Seule la dernière valeur de res_ch / res_ecs est conservée."""
    coordinator = await _coordinator(hass, mock_vivreco_api)

    assert coordinator.data["resistances"] == {"res_ch": True, "res_ecs": False}


@pytest.mark.parametrize(
    ("since1h", "expected"),
    [
        pytest.param({}, {}, id="empty_response"),
        pytest.param(None, {}, id="none_response"),
        pytest.param({"values": {"hyg": [50.0]}}, {}, id="keys_missing"),
        pytest.param(
            {"values": {"res_ch": [], "res_ecs": [0, 1]}},
            {"res_ecs": True},
            id="empty_series_ignored",
        ),
    ],
)
@pytest.mark.asyncio
async def test_coordinator_resistances_edge_cases(
    hass, mock_vivreco_api, since1h: dict | None, expected: dict
):
    """Réponse since1h vide ou incomplète : seules les séries non vides comptent."""
    mock_vivreco_api.get_chart_data_since1h.return_value = since1h
    coordinator = await _coordinator(hass, mock_vivreco_api)

    assert coordinator.data["resistances"] == expected


@pytest.mark.asyncio
async def test_resistance_binary_sensors(hass, mock_vivreco_api):
    """Un binary_sensor par résistance présente, avec son état."""
    entities = await _setup(hass, mock_vivreco_api, binary_sensor)

    resistances = {
        e.unique_id: e for e in entities if isinstance(e, VivrecoResistanceSensor)
    }
    assert set(resistances) == {"vivreco_res_ch", "vivreco_res_ecs"}
    assert resistances["vivreco_res_ch"].is_on is True
    assert resistances["vivreco_res_ecs"].is_on is False
    assert resistances["vivreco_res_ch"].translation_key == "res_ch"


@pytest.mark.asyncio
async def test_resistance_binary_sensors_absent(hass, mock_vivreco_api):
    """Sans res_ch / res_ecs dans since1h, aucun capteur de résistance."""
    mock_vivreco_api.get_chart_data_since1h.return_value = {}
    entities = await _setup(hass, mock_vivreco_api, binary_sensor)

    assert not any(isinstance(e, VivrecoResistanceSensor) for e in entities)


@pytest.mark.asyncio
async def test_source_binary_sensors(hass, mock_vivreco_api):
    """Un binary_sensor par source d'énergie, qui reflète les settings."""
    entities = await _setup(hass, mock_vivreco_api, binary_sensor)

    sources = {
        e.translation_key: e
        for e in entities
        if isinstance(e, VivrecoModeSensor)
        and e.translation_key in SOURCE_TRANSLATION_KEYS
    }
    assert set(sources) == SOURCE_TRANSLATION_KEYS
    assert sources["source_bt_pac"].is_on is False
    assert sources["source_bt_res"].is_on is True
    assert sources["source_ecs_pac"].is_on is True
    assert sources["source_ecs_res"].is_on is True


@pytest.mark.asyncio
async def test_source_switches(hass, mock_vivreco_api):
    """Un switch par source d'énergie, qui reflète les settings."""
    entities = await _setup(hass, mock_vivreco_api, switch)

    sources = {
        e.translation_key: e
        for e in entities
        if e.translation_key in SOURCE_TRANSLATION_KEYS
    }
    assert set(sources) == SOURCE_TRANSLATION_KEYS
    assert sources["source_bt_pac"].is_on is False
    assert sources["source_bt_res"].is_on is True
    assert sources["source_bt_pac"].unique_id == (
        "hass_vivreco_pac_source/source_bt/pac"
    )


@pytest.mark.asyncio
async def test_sources_absent(hass, mock_vivreco_api, mock_api_responses):
    """Sans clés source/ dans les settings, ni switch ni binary_sensor de source."""
    settings = mock_api_responses["settings"]["values"]["values"]
    for key in SOURCE:
        settings.pop(key)

    switches = await _setup(hass, mock_vivreco_api, switch)
    sensors = await _setup(hass, mock_vivreco_api, binary_sensor)

    assert not any(
        e.translation_key in SOURCE_TRANSLATION_KEYS for e in switches + sensors
    )


@pytest.mark.parametrize(
    ("method", "expected_value"),
    [
        pytest.param("async_turn_on", True, id="turn_on"),
        pytest.param("async_turn_off", False, id="turn_off"),
    ],
)
@pytest.mark.asyncio
async def test_source_switch_command(
    hass, mock_vivreco_api, method: str, expected_value: bool
):
    """Une source se commande seule, sans toucher aux autres sources."""
    coordinator = await _coordinator(hass, mock_vivreco_api)
    coordinator.async_request_refresh = AsyncMock()
    mock_vivreco_api.send_command = AsyncMock(return_value={})
    entity = VivrecoSwitch(coordinator, "source/source_bt/pac", "source_bt_pac")

    await getattr(entity, method)()

    mock_vivreco_api.send_command.assert_awaited_once()
    call = mock_vivreco_api.send_command.await_args.kwargs
    assert call["group"] == "customer_settings"
    assert call["values"]["source/source_bt/pac"] is expected_value
    # Les deux sources peuvent être actives : l'autre source du circuit est inchangée
    assert call["values"].get("source/source_bt/res", True) is True
    coordinator.async_request_refresh.assert_awaited_once()
