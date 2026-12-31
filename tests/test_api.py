"""Tests pour le client API Vivreco."""

from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.hass_vivreco_pac.api import (
    VivrecoApiClient,
    VivrecoApiError,
    VivrecoAuthError,
)


@pytest.mark.asyncio
async def test_login_success(mock_aiohttp_session, mock_api_responses, mock_response):
    """Test de connexion réussie."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)

    response = mock_response(200, mock_api_responses["login"])
    mock_aiohttp_session.post = MagicMock(return_value=response)

    await api.login()

    assert api.api_token == "test_token_123"
    mock_aiohttp_session.post.assert_called_once()


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.asyncio
async def test_login_failure_invalid_credentials(
    mock_aiohttp_session, mock_response, status
):
    """Test de connexion échouée avec identifiants invalides."""
    api = VivrecoApiClient("test@example.com", "wrong", mock_aiohttp_session)

    response = mock_response(status, {})
    mock_aiohttp_session.post = MagicMock(return_value=response)

    with pytest.raises(VivrecoAuthError):
        await api.login()


@pytest.mark.asyncio
async def test_login_network_error(mock_aiohttp_session):
    """Test de connexion échouée avec erreur réseau."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)

    mock_aiohttp_session.post = MagicMock(
        side_effect=aiohttp.ClientError("Network error")
    )

    with pytest.raises(VivrecoApiError):
        await api.login()


@pytest.mark.parametrize("status", [429, 500, 503])
@pytest.mark.asyncio
async def test_login_server_error_is_not_auth_error(
    mock_aiohttp_session, mock_response, status
):
    """Une panne du serveur ne met pas en cause les identifiants."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    mock_aiohttp_session.post = MagicMock(return_value=mock_response(status, {}))

    with pytest.raises(VivrecoApiError) as err:
        await api.login()

    assert not isinstance(err.value, VivrecoAuthError)
    assert err.value.status == status


@pytest.mark.asyncio
async def test_fetch_hp_id_success(
    mock_aiohttp_session, mock_api_responses, mock_response
):
    """Test de récupération de l'ID de la PAC."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"

    response = mock_response(200, mock_api_responses["user"])
    mock_aiohttp_session.get = MagicMock(return_value=response)

    await api.fetch_hp_id()

    assert api.hp_id == "test_hp_id_456"


@pytest.mark.asyncio
async def test_get_chart_data_success(
    mock_aiohttp_session, mock_api_responses, mock_response
):
    """Test de récupération des données chart."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"

    response = mock_response(200, mock_api_responses["chart"])
    mock_aiohttp_session.get = MagicMock(return_value=response)

    data = await api.get_chart_data()

    assert data == mock_api_responses["chart"]
    assert data["elements"]["values"]["t_ext"] == 5.2


@pytest.mark.asyncio
async def test_get_energy_data_success(
    mock_aiohttp_session, mock_api_responses, mock_response
):
    """Test de récupération des données d'énergie."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"

    response = mock_response(200, mock_api_responses["energy"])
    mock_aiohttp_session.get = MagicMock(return_value=response)

    data = await api.get_energy_data()

    assert "values" in data
    energy_values = data["values"]["values"]["energyValues"]["total"]
    assert len(energy_values) == 3
    assert energy_values[0]["name"] == "ch"
    assert energy_values[0]["y"] == 7546.0


@pytest.mark.asyncio
async def test_get_json_retries_only_once_after_401(
    mock_aiohttp_session, mock_api_responses, mock_response
):
    """Après un 401 : une reconnexion, un seul nouvel essai, puis une erreur."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "expired"
    api.hp_id = "test_hp_id"
    mock_aiohttp_session.get = MagicMock(return_value=mock_response(401, {}))
    mock_aiohttp_session.post = MagicMock(
        return_value=mock_response(200, mock_api_responses["login"])
    )

    with pytest.raises(VivrecoApiError) as err:
        await api._get_json("http://test.com")

    # La connexion a réussi : les identifiants ne sont pas en cause
    assert not isinstance(err.value, VivrecoAuthError)
    assert mock_aiohttp_session.get.call_count == 2
    mock_aiohttp_session.post.assert_called_once()


@pytest.mark.asyncio
async def test_send_command_success(mock_aiohttp_session, mock_response):
    """Test d'envoi de commande réussi."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"
    api.version = "v180"

    response = mock_response(201, {"status": "ok"})
    mock_aiohttp_session.post = MagicMock(return_value=response)

    result = await api.send_command(
        "customer_settings", {"auth_p/etat_glob/aut_ch": True}
    )

    assert result == {"status": "ok"}
    mock_aiohttp_session.post.assert_called_once()


@pytest.mark.asyncio
async def test_send_command_network_error(mock_aiohttp_session):
    """Test d'envoi de commande avec erreur réseau."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"
    api.version = "v180"

    mock_aiohttp_session.post = MagicMock(
        side_effect=aiohttp.ClientError("Network error")
    )

    with pytest.raises(VivrecoApiError):
        await api.send_command("customer_settings", {"auth_p/etat_glob/aut_ch": True})

    # Pas de nouvel essai : la commande a pu être exécutée
    mock_aiohttp_session.post.assert_called_once()


@pytest.mark.parametrize(
    "json_mock",
    [
        pytest.param(AsyncMock(side_effect=ValueError), id="invalid_json"),
        # aiohttp renvoie None pour un corps vide
        pytest.param(AsyncMock(return_value=None), id="empty_body"),
    ],
)
@pytest.mark.asyncio
async def test_send_command_accepted_with_unreadable_body(
    mock_aiohttp_session, mock_response, json_mock
):
    """Un 201 sans JSON valide reste une commande acceptée, envoyée une fois."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"
    response = mock_response(201)
    response.return_value.json = json_mock
    mock_aiohttp_session.post = MagicMock(return_value=response)

    assert await api.send_command("customer_settings", {}) == {}
    mock_aiohttp_session.post.assert_called_once()


@pytest.mark.asyncio
async def test_generate_basic_auth_header():
    """Test de génération du header Basic Auth."""
    api = VivrecoApiClient("test@example.com", "password", None)

    header = api._generate_basic_auth_header()

    # dGVzdEBleGFtcGxlLmNvbTpwYXNzd29yZA== est l'encodage base64 de "test@example.com:password"
    assert header == "Basic dGVzdEBleGFtcGxlLmNvbTpwYXNzd29yZA=="


def test_headers_property_with_token():
    """Test de la propriété _headers avec token."""
    api = VivrecoApiClient("test@example.com", "password", None)
    api.api_token = "test_token"

    headers = api._headers

    assert headers == {"Authorization": "Bearer test_token"}


def test_headers_property_without_token():
    """Test de la propriété _headers sans token."""
    api = VivrecoApiClient("test@example.com", "password", None)

    headers = api._headers

    assert headers == {}


@pytest.mark.asyncio
async def test_get_chart_data_since1h_success(
    mock_aiohttp_session, mock_api_responses, mock_response
):
    """Test de récupération des données chart depuis 1h."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"

    response = mock_response(200, mock_api_responses["chart_since1h"])
    mock_aiohttp_session.get = MagicMock(return_value=response)

    data = await api.get_chart_data_since1h()

    assert data == mock_api_responses["chart_since1h"]
    assert isinstance(data["values"]["hyg"], list)
    assert data["values"]["hyg"][0] == 45.0
    mock_aiohttp_session.get.assert_called_once()


@pytest.mark.asyncio
async def test_get_usage_data_success(
    mock_aiohttp_session, mock_api_responses, mock_response
):
    """Test de récupération des données d'usage."""
    api = VivrecoApiClient("test@example.com", "password", mock_aiohttp_session)
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"

    response = mock_response(200, mock_api_responses["usage"])
    mock_aiohttp_session.get = MagicMock(return_value=response)

    data = await api.get_usage_data()

    assert data == mock_api_responses["usage"]
    assert data["usage"][0]["name"] == "arret"
    mock_aiohttp_session.get.assert_called_once()
