"""Tests pour l'ancienne régulation Vivreco (type Comfile, écran bleu) — issue #8."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.hass_vivreco_pac.coordinator import (
    VivrecoDataUpdateCoordinator,
    is_legacy_energy_format,
    parse_duration_hours,
    parse_legacy_gene,
)
from custom_components.hass_vivreco_pac.sensor import (
    RECENT_ENERGY_SENSOR_KEYS,
    VivrecoConsumptionSensor,
    VivrecoCOPSensor,
    VivrecoLegacyCounterSensor,
    async_setup_entry,
)

# Réponse réelle d'energy_meters d'une ancienne régulation (issue #8)
LEGACY_ENERGY = {
    "values": {
        "time": 1770120894773,
        "values": {
            "tableValues": {
                "gene": [
                    {
                        "d": "2h16",
                        "d1": "3h53",
                        "m": "9h16",
                        "m1": "138h",
                        "total": "21388h16",
                        "w": "5h16",
                        "w1": "28h",
                        "y": "147h16",
                        "y1": "736h",
                    },
                    {
                        "d": 4.845,
                        "d1": 11.0,
                        "m": 27,
                        "m1": 373.0,
                        "total": 43658,
                        "w": 15,
                        "w1": 88.0,
                        "y": 400,
                        "y1": 1886.0,
                    },
                    {
                        "d": 2.583,
                        "d1": 1.0,
                        "m": 4,
                        "m1": 92.0,
                        "total": 12244,
                        "w": 4,
                        "w1": 3.0,
                        "y": 96,
                        "y1": 809.0,
                    },
                    {
                        "d": 7.0,
                        "d1": 6.0,
                        "m": 14.0,
                        "m1": 423.0,
                        "total": 62183.0,
                        "w": 6.0,
                        "w1": 64.0,
                        "y": 437.0,
                        "y1": 2115.0,
                    },
                ]
            }
        },
        "version": "c10:4816ea813c0f49d9a9f83909c3d26adeb1731a0b:4acc",
    }
}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("21388h16", 21388.27),
        ("138h", 138.0),
        ("0h31", 0.52),
        ("0h", 0.0),
        (12, 12.0),
        (None, None),
        ("n/a", None),
        ("xxh10", None),
    ],
)
def test_parse_duration_hours(raw, expected):
    """Conversion des durées "XhYY" en heures décimales."""
    assert parse_duration_hours(raw) == expected


def test_legacy_format_detection(mock_api_responses):
    """Ancien format détecté ; format récent (avec energyValues) non."""
    assert is_legacy_energy_format(LEGACY_ENERGY["values"]["values"]) is True
    assert (
        is_legacy_energy_format(mock_api_responses["energy"]["values"]["values"])
        is False
    )
    assert is_legacy_energy_format({}) is False
    assert is_legacy_energy_format(None) is False
    assert is_legacy_energy_format({"tableValues": None}) is False


def test_recent_partial_response_not_legacy():
    """Réponse récente sans energyValues mais avec timeValues : pas legacy."""
    partial = {
        "timeValues": {"total": []},
        "tableValues": {
            "gene": [
                {"total": "2334h"},
                {"total": 8505.0},
                {"d": 3.6, "total": None},
            ]
        },
    }
    assert is_legacy_energy_format(partial) is False


def test_parse_legacy_gene():
    """gene = [Durée, Conso HP, Conso HC, Démarrages]."""
    parsed = parse_legacy_gene(LEGACY_ENERGY["values"]["values"]["tableValues"]["gene"])
    assert parsed["duration"]["total"] == 21388.27
    assert parsed["energy_hp"]["total"] == 43658
    assert parsed["energy_hc"]["total"] == 12244
    assert parsed["energy_total"]["total"] == 55902
    assert parsed["energy_total"]["d"] == 7.428
    assert parsed["starts"]["total"] == 62183
    assert isinstance(parsed["starts"]["total"], int)


def test_parse_legacy_gene_partial_total_is_unknown():
    """Une ligne manquante rend le total inconnu (pas de somme partielle).

    Une somme partielle ferait baisser le compteur total_increasing et serait
    interprétée comme une remise à zéro par le tableau de bord Énergie.
    """
    gene = [
        {"total": "10h"},
        {"total": 43658, "d": 4.0},
        {"total": None, "d": "?"},
        {"total": 62183.0},
    ]
    parsed = parse_legacy_gene(gene)
    assert parsed["energy_total"]["total"] is None
    assert parsed["energy_total"]["d"] is None
    assert parsed["energy_hp"]["total"] == 43658


def test_parse_legacy_gene_edge_cases():
    """Listes trop courtes ou à deux lignes (Durée, Conso)."""
    assert parse_legacy_gene([]) == {}
    assert parse_legacy_gene(None) == {}

    parsed = parse_legacy_gene([{"total": "10h30"}, {"total": 42, "d": "?"}])
    assert parsed["duration"]["total"] == 10.5
    assert parsed["energy_total"]["total"] == 42
    assert parsed["energy_total"]["d"] is None
    assert parsed["energy_hc"] == {}
    assert parsed["starts"] == {}


@pytest.fixture
def legacy_api(mock_api_responses):
    """API mockée renvoyant le format d'energy_meters de l'ancienne régulation."""
    api = MagicMock()
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"
    api.login = AsyncMock()
    api.fetch_hp_id = AsyncMock()
    api.get_chart_data = AsyncMock(return_value=mock_api_responses["chart"])
    api.get_chart_data_since1h = AsyncMock(return_value={})
    api.get_usage_data = AsyncMock(return_value={})
    api.get_energy_data = AsyncMock(return_value=LEGACY_ENERGY)
    api.get_settings_data = AsyncMock(return_value=mock_api_responses["settings"])
    api.get_heatpump_data = AsyncMock(return_value=mock_api_responses["heatpump"])
    return api


@pytest.mark.asyncio
async def test_coordinator_legacy_has_no_cop(hass, legacy_api):
    """Le nombre de démarrages ne doit plus être pris pour le COP (issue #15)."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": legacy_api}

    coordinator.data = await coordinator._async_update_data()

    assert coordinator.data["legacy"] is True
    assert coordinator.data["cop"] == {}
    assert coordinator.data["legacy_energy"]["starts"]["total"] == 62183.0


@pytest.mark.asyncio
async def test_coordinator_recent_format_unchanged(hass, mock_vivreco_api):
    """La régulation récente garde le COP en dernière ligne de gene."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": mock_vivreco_api}

    coordinator.data = await coordinator._async_update_data()

    assert coordinator.data["legacy"] is False
    assert coordinator.data["legacy_energy"] == {}
    assert coordinator.data["cop"]["m"] == 3.4


async def _setup_sensors(hass, api, registry=None):
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": api}
    coordinator.data = await coordinator._async_update_data()
    entry = MagicMock()
    entry.entry_id = "test_entry"
    hass.data["hass_vivreco_pac"]["test_entry"] = coordinator
    added = []
    registry = registry or MagicMock()
    with patch(
        "custom_components.hass_vivreco_pac.sensor.er.async_get",
        return_value=registry,
    ):
        await async_setup_entry(hass, entry, added.extend)
    return added


def _fake_registry(existing_unique_ids):
    """Registre d'entités mocké contenant les unique_id donnés."""
    registry = MagicMock()
    registry.async_get_entity_id.side_effect = lambda domain, platform, uid: (
        f"sensor.{uid}" if uid in existing_unique_ids else None
    )
    return registry


@pytest.mark.asyncio
async def test_legacy_removes_orphan_entities(hass, legacy_api):
    """Ancienne régulation : les entités par usage et COP sont supprimées."""
    registry = _fake_registry({"vivreco_cop", "vivreco_ch_wh", "vivreco_t_ext"})
    await _setup_sensors(hass, legacy_api, registry)

    removed = {call.args[0] for call in registry.async_remove.call_args_list}
    assert removed == {"sensor.vivreco_cop", "sensor.vivreco_ch_wh"}
    looked_up = {c.args[2] for c in registry.async_get_entity_id.call_args_list}
    assert looked_up == {f"vivreco_{key}" for key in RECENT_ENERGY_SENSOR_KEYS}


@pytest.mark.asyncio
async def test_recent_keeps_energy_entities(hass, mock_vivreco_api):
    """Régulation récente : aucune entité supprimée."""
    registry = _fake_registry({"vivreco_cop", "vivreco_ch_wh"})
    await _setup_sensors(hass, mock_vivreco_api, registry)

    registry.async_remove.assert_not_called()


@pytest.mark.asyncio
async def test_legacy_sensors_created(hass, legacy_api):
    """Ancienne régulation : compteurs globaux, sans COP ni détail par usage."""
    sensors = await _setup_sensors(hass, legacy_api)

    legacy = {
        s.unique_id: s for s in sensors if isinstance(s, VivrecoLegacyCounterSensor)
    }
    assert set(legacy) == {
        "vivreco_energy_total",
        "vivreco_energy_hp",
        "vivreco_energy_hc",
        "vivreco_operating_time",
        "vivreco_compressor_starts",
    }
    assert not any(
        isinstance(s, (VivrecoCOPSensor, VivrecoConsumptionSensor)) for s in sensors
    )

    assert legacy["vivreco_energy_total"].native_value == 55902
    assert legacy["vivreco_operating_time"].native_value == 21388.27
    assert legacy["vivreco_compressor_starts"].native_value == 62183.0
    assert legacy["vivreco_energy_hp"].extra_state_attributes["mois"] == 27

    # Affichage : compteurs sans décimales, durée avec décimales
    assert legacy["vivreco_compressor_starts"].suggested_display_precision == 0
    assert legacy["vivreco_energy_total"].suggested_display_precision == 0
    assert legacy["vivreco_operating_time"].suggested_display_precision is None


@pytest.mark.asyncio
async def test_recent_sensors_unchanged(hass, mock_vivreco_api):
    """Régulation récente : pas de compteur « ancienne régulation »."""
    sensors = await _setup_sensors(hass, mock_vivreco_api)

    assert not any(isinstance(s, VivrecoLegacyCounterSensor) for s in sensors)
    assert any(isinstance(s, VivrecoCOPSensor) for s in sensors)
