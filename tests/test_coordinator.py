"""Tests pour le coordinateur Vivreco."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.hass_vivreco_pac.api import VivrecoApiError
from custom_components.hass_vivreco_pac.coordinator import (
    VivrecoDataUpdateCoordinator,
    parse_heatpump_status,
)


@pytest.fixture
def mock_api_for_coordinator(mock_api_responses):
    """Fixture pour créer un mock complet de l'API."""
    mock_api = MagicMock()
    mock_api.api_token = "test_token"
    mock_api.hp_id = "test_hp_id"
    mock_api.login = AsyncMock()
    mock_api.fetch_hp_id = AsyncMock()

    # Mock des appels de données
    mock_api.get_chart_data = AsyncMock(return_value=mock_api_responses["chart"])
    mock_api.get_chart_data_since1h = AsyncMock(
        return_value=mock_api_responses["chart_since1h"]
    )
    mock_api.get_usage_data = AsyncMock(return_value=mock_api_responses["usage"])
    mock_api.get_energy_data = AsyncMock(return_value=mock_api_responses["energy"])
    mock_api.get_settings_data = AsyncMock(return_value=mock_api_responses["settings"])
    mock_api.get_heatpump_data = AsyncMock(return_value=mock_api_responses["heatpump"])

    return mock_api


@pytest.mark.asyncio
async def test_coordinator_initialization(hass):
    """Test de l'initialisation du coordinateur."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)

    assert coordinator.name == "Vivreco PAC"
    assert "values" in coordinator.data
    assert "humidity" in coordinator.data
    assert "usage" in coordinator.data


@pytest.mark.asyncio
async def test_coordinator_update_data_success(hass, mock_api_for_coordinator):
    """Test complet de mise à jour des données (standard, humidité et usage)."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": mock_api_for_coordinator}

    coordinator.data = await coordinator._async_update_data()

    # Vérification des données de base (chart_data)
    assert coordinator.data["values"]["t_ext"] == 5.2
    assert coordinator.data["values"]["t_int"] == 21.5

    # Vérification de l'humidité (dernière valeur de la liste dans chart_since1h)
    # Dans ton mock_api_responses, la dernière valeur de 't_ext' est 8.6
    # (Adapte ici selon la valeur réelle dans ta fixture pour 'hyg')
    assert coordinator.data["humidity"] is not None

    # Vérification du calcul d'usage
    # Pour 'bt' : (322 * 100) / 1440 = 22.36
    assert coordinator.data["usage"]["bt"] == 22.36
    assert coordinator.data["usage"]["rate"] == 99.79


@pytest.mark.asyncio
async def test_coordinator_parses_energy_and_cop(hass, mock_api_for_coordinator):
    """Test du parsing des données d'énergie et du calcul du COP."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": mock_api_for_coordinator}

    coordinator.data = await coordinator._async_update_data()

    # Vérifier energyValues
    assert isinstance(coordinator.data["energy"], list)
    assert coordinator.data["energy"][0]["name"] == "ch"
    assert coordinator.data["energy"][0]["y"] == 7546.0

    # Vérifier COP (dernière valeur de tableValues.gene)
    assert coordinator.data["cop"]["d"] == 3.6
    assert coordinator.data["cop"]["m"] == 3.4


@pytest.mark.asyncio
async def test_coordinator_detects_features_from_settings(
    hass, mock_api_for_coordinator
):
    """Test de la détection des switches disponibles selon les settings."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    hass.data["hass_vivreco_pac"] = {"api": mock_api_for_coordinator}

    coordinator.data = await coordinator._async_update_data()

    # Vérifier la configuration détectée
    assert coordinator.data["config"]["ch"] is True
    assert coordinator.data["config"]["ecs"] is True
    assert coordinator.data["config"]["raf"] is False  # Car absent du mock settings


@pytest.mark.asyncio
async def test_coordinator_reconnects_if_token_missing(hass, mock_api_for_coordinator):
    """Test que le coordinateur déclenche login() si aucun token n'est présent."""
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)

    # On force l'absence de token
    mock_api_for_coordinator.api_token = None
    mock_api_for_coordinator.hp_id = None

    hass.data["hass_vivreco_pac"] = {"api": mock_api_for_coordinator}

    coordinator.data = await coordinator._async_update_data()

    # Vérifier que les méthodes de connexion ont été appelées
    mock_api_for_coordinator.login.assert_called_once()
    mock_api_for_coordinator.fetch_hp_id.assert_called_once()


@pytest.fixture
def coordinator(hass, mock_api_for_coordinator):
    """Coordinateur branché sur l'API simulée."""
    hass.data["hass_vivreco_pac"] = {"api": mock_api_for_coordinator}
    return VivrecoDataUpdateCoordinator(hass, update_interval=5)


@pytest.mark.asyncio
async def test_optional_endpoints_empty(coordinator, mock_api_for_coordinator):
    """Des réponses facultatives vides donnent des valeurs vides, sans erreur."""
    api = mock_api_for_coordinator
    api.get_chart_data_since1h.return_value = {}
    api.get_usage_data.return_value = {}
    api.get_energy_data.return_value = {}
    api.get_heatpump_data.return_value = {}

    data = await coordinator._async_update_data()

    assert data["energy"] == []
    assert data["cop"] == {}
    assert data["usage"] == {}
    assert data["humidity"] is None
    assert data["status"] is None
    assert data["config"]["ch"] is True


@pytest.mark.asyncio
async def test_failed_update_keeps_previous_data(coordinator, mock_api_for_coordinator):
    """Un cycle en échec ne laisse pas de données partielles."""
    await coordinator.async_refresh()
    before = coordinator.data
    mock_api_for_coordinator.get_settings_data.side_effect = VivrecoApiError("x", 500)

    await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert coordinator.data is before
    assert coordinator.data["settings"]


@pytest.mark.asyncio
async def test_first_load_waits_for_energy(coordinator, mock_api_for_coordinator):
    """Sans l'énergie, le type de régulation est inconnu : réessayer plus tard."""
    mock_api_for_coordinator.get_energy_data.side_effect = VivrecoApiError("x", 503)

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


@pytest.mark.asyncio
async def test_first_load_without_energy_endpoint(
    coordinator, mock_api_for_coordinator
):
    """Un refus définitif de l'énergie n'empêche pas l'intégration de démarrer."""
    mock_api_for_coordinator.get_energy_data.side_effect = VivrecoApiError("x", 404)

    data = await coordinator._async_update_data()

    assert data["energy"] == []


@pytest.mark.asyncio
async def test_legacy_kept_when_energy_fails(coordinator, mock_api_for_coordinator):
    """Une panne de l'énergie ne change pas le type de régulation détecté."""
    gene = [{"total": "10h"}, {"total": 5}, {"total": 2}]
    mock_api_for_coordinator.get_energy_data.return_value = {
        "values": {"values": {"tableValues": {"gene": gene}}}
    }
    await coordinator.async_refresh()
    assert coordinator.data["legacy"] is True

    mock_api_for_coordinator.get_energy_data.side_effect = VivrecoApiError("x", 500)
    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.data["legacy"] is True
    assert coordinator.data["legacy_energy"] == {}


@pytest.mark.parametrize(
    ("status", "success"),
    [
        pytest.param("0", True, id="disconnected"),
        pytest.param("1", False, id="connected"),
    ],
)
@pytest.mark.asyncio
async def test_empty_required_response(
    coordinator, mock_api_for_coordinator, status, success
):
    """Une réponse vide n'est acceptée que si la PAC est déconnectée."""
    await coordinator.async_refresh()
    mock_api_for_coordinator.get_chart_data.return_value = {}
    mock_api_for_coordinator.get_heatpump_data.return_value = {
        "data": {"status": status}
    }

    await coordinator.async_refresh()

    assert coordinator.last_update_success is success


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"data": {"status": "0"}}, "disconnected"),
        ({"data": {"status": "1"}}, "connected"),
        ({"data": {"status": 2}}, "non_blocking_alarm"),
        ({"data": {"status": "3"}}, "blocking_alarm"),
        ({"data": {"status": "9"}}, None),
        ({"data": {"status": "abc"}}, None),
        ({"data": None}, None),
        ({}, None),
        (None, None),
    ],
)
def test_parse_heatpump_status(payload, expected):
    """Test de la traduction du code data.status de l'endpoint heatpump."""
    assert parse_heatpump_status(payload) == expected
