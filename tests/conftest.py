"""Fixtures communes pour les tests."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame


class AsyncContextManagerMock:
    """Mock pour un context manager asynchrone (utilisé pour aiohttp responses)."""

    def __init__(self, return_value):
        """Initialise le context manager mock."""
        self.return_value = return_value

    async def __aenter__(self):
        """Entrée du context manager."""
        return self.return_value

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Sortie du context manager."""
        return None


@pytest.fixture
async def hass():
    """Fixture Home Assistant."""
    hass_instance = HomeAssistant("/tmp/hass-test")
    hass_instance.data = {}
    # Les versions récentes de Home Assistant exigent l'initialisation du helper
    # « frame » (utilisé notamment par DataUpdateCoordinator). La fonction
    # n'existe pas dans les anciennes versions, d'où le getattr.
    frame_setup = getattr(frame, "async_setup", None)
    if frame_setup is not None:
        frame_setup(hass_instance)
    await hass_instance.async_start()
    yield hass_instance
    await hass_instance.async_stop()


@pytest.fixture
def mock_aiohttp_session():
    """Mock de la session aiohttp."""
    session = MagicMock()
    return session


@pytest.fixture
def mock_api_responses():
    """Réponses mockées de l'API Vivreco."""
    return {
        "login": {"token": "test_token_123"},
        "user": {"hp_id": ["test_hp_id_456"]},
        "chart": {
            "elements": {
                "values": {
                    "t_ext": 5.2,
                    "t_int": 21.5,
                    "t_ecs": 55.0,
                    "state": "bt",
                },
                "labels": {},
            }
        },
        "energy": {
            "values": {
                "values": {
                    "energyValues": {
                        "total": [
                            {"name": "ch", "y": 7546.0},
                            {"name": "ecs", "y": 651.0},
                            {"name": "other", "y": 308.0},
                        ]
                    },
                    "timeValues": {
                        "total": [
                            {"name": "ch", "y": 2185.0},
                            {"name": "ecs", "y": 69.0},
                            {"name": "other", "y": 80.0},
                        ]
                    },
                    "tableValues": {
                        "gene": [
                            {"d": "6h49", "total": "2334h"},
                            {"d": 24.0, "total": 8505.0},
                            {"d": 3.6, "m": 3.4, "y": 3.4, "total": None},
                        ]
                    },
                }
            }
        },
        "settings": {
            "values": {
                "version": "v180:test",
                "values": {
                    "auth_p/etat_glob/aut_ch": True,
                    "auth_p/etat_glob/aut_ecs": True,
                    "mode_zone_p/ambiance": "normal",
                    "consigne_p/t_normal_ch": 20.0,
                    "consigne_ecs/t_normal_ecs": 50.0,
                    "source/source_bt/pac": False,
                    "source/source_bt/res": True,
                    "source/source_ecs/pac": True,
                    "source/source_ecs/res": True,
                },
            }
        },
        "chart_since1h": {
            "values": {
                "time": [1770124444882, 1770124504909],
                "comp_one": [0, 1],
                "state": ["arret", "bt"],
                "t_ext": [8.7, 8.6],
                "t_int": [21.0, 21.0],
                "t_ecs": [46.2, 46.1],
                "hyg": [45.0, 44.0],
                "res_ch": [False, True],
                "res_ecs": [True, False],
            },
        },
        "usage": {
            "usage": [
                {"name": "arret", "value": 1071},
                {"name": "ecs", "value": 44},
                {"name": "bt", "value": 322},
            ],
            "rate": 99.79,
        },
        "heatpump": {"data": {"status": "1"}},
    }


@pytest.fixture
def mock_response():
    """Mock d'une réponse HTTP."""

    def _mock_response(status=200, json_data=None):
        response = MagicMock()
        response.status = status
        response.json = AsyncMock(return_value=json_data or {})
        response.text = AsyncMock(return_value=json.dumps(json_data or {}))
        return AsyncContextManagerMock(response)

    return _mock_response


@pytest.fixture
def mock_vivreco_api(mock_api_responses):
    """Prépare un mock complet de l'API Vivreco."""
    api = MagicMock()
    api.api_token = "test_token"
    api.hp_id = "test_hp_id"
    api.login = AsyncMock()
    api.fetch_hp_id = AsyncMock()
    api.get_chart_data = AsyncMock(return_value=mock_api_responses["chart"])
    api.get_chart_data_since1h = AsyncMock(
        return_value=mock_api_responses["chart_since1h"]
    )
    api.get_usage_data = AsyncMock(return_value=mock_api_responses["usage"])
    api.get_energy_data = AsyncMock(return_value=mock_api_responses["energy"])
    api.get_settings_data = AsyncMock(return_value=mock_api_responses["settings"])
    api.get_heatpump_data = AsyncMock(return_value=mock_api_responses["heatpump"])
    return api
