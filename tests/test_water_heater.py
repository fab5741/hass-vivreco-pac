"""Tests de l'entité chauffe-eau (ballon ECS)."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.hass_vivreco_pac.const import DOMAIN, ECS_SETPOINTS
from custom_components.hass_vivreco_pac.coordinator import VivrecoDataUpdateCoordinator
from custom_components.hass_vivreco_pac.water_heater import VivrecoWaterHeater

MODE_KEY = "mode_ecs/ambiance_ecs"


@pytest.fixture
async def water_heater(hass, mock_vivreco_api):
    """Chauffe-eau en mode « réduit », avec une consigne distincte par mode."""
    mock_vivreco_api.send_command = AsyncMock(return_value={})
    hass.data[DOMAIN] = {"api": mock_vivreco_api}
    coordinator = VivrecoDataUpdateCoordinator(hass, update_interval=5)
    coordinator.async_request_refresh = AsyncMock()
    coordinator.data = {
        "values": {"t_ecs": 48.0, "state": "arret", "cons_t_ecs": 42.0},
        "settings": {
            "auth_p/etat_glob/aut_ecs": True,
            MODE_KEY: "reduit",
            "consigne_ecs/t_hg_ecs": 10.0,
            "consigne_ecs/t_normal_ecs": 50.0,
            "consigne_ecs/t_reduit_ecs": 40.0,
        },
        "config": {"ecs": True},
    }
    return VivrecoWaterHeater(coordinator)


def _sent_values(entity) -> dict:
    """Valeurs de l'unique commande envoyée."""
    entity.coordinator.api.send_command.assert_awaited_once()
    return entity.coordinator.api.send_command.await_args.kwargs["values"]


@pytest.mark.parametrize("mode", ["hg", "reduit", "normal", "auto"])
async def test_set_operation_mode_sends_only_the_mode(water_heater, mode):
    """Changer de mode n'envoie que le mode, « auto » compris, sans consigne."""
    await water_heater.async_set_operation_mode(mode)

    assert _sent_values(water_heater) == {MODE_KEY: mode}


async def test_set_operation_mode_keeps_missing_setpoint(water_heater):
    """Une consigne absente des settings n'est pas remplacée par le minimum."""
    del water_heater.coordinator.data["settings"]["consigne_ecs/t_hg_ecs"]

    await water_heater.async_set_operation_mode("hg")

    assert _sent_values(water_heater) == {MODE_KEY: "hg"}


@pytest.mark.parametrize(
    ("mode", "expected"), [("hg", 10.0), ("reduit", 40.0), ("normal", 50.0)]
)
async def test_target_temperature_follows_ecs_mode(water_heater, mode, expected):
    """La consigne et ses bornes sont celles du mode ECS actif."""
    # Mode changé hors de l'entité (select, application Vivreco)
    water_heater.coordinator.data["settings"][MODE_KEY] = mode

    assert water_heater.target_temperature == expected
    assert water_heater.min_temp == ECS_SETPOINTS[mode]["min"]
    assert water_heater.max_temp == ECS_SETPOINTS[mode]["max"]


@pytest.mark.parametrize("mode", ["hg", "reduit", "normal"])
async def test_set_temperature_updates_active_mode(water_heater, mode):
    """La nouvelle consigne est écrite dans le mode ECS actif."""
    water_heater.coordinator.data["settings"][MODE_KEY] = mode

    await water_heater.async_set_temperature(temperature=35.0)

    assert _sent_values(water_heater) == {ECS_SETPOINTS[mode]["key"]: 35.0}


@pytest.mark.parametrize("mode", ["hg", "reduit", "normal", "auto"])
@pytest.mark.parametrize("pac_state", ["arret", "ecs"])
async def test_state_is_ecs_mode(water_heater, mode, pac_state):
    """L'état est le mode ECS, que le ballon soit en chauffe ou non."""
    water_heater.coordinator.data["settings"][MODE_KEY] = mode
    water_heater.coordinator.data["values"]["state"] = pac_state

    assert water_heater.state == mode
    assert water_heater.state in water_heater.operation_list


async def test_state_is_off_when_ecs_disabled(water_heater):
    """L'état est « off » quand l'ECS est désactivée, quel que soit le mode."""
    water_heater.coordinator.data["settings"]["auth_p/etat_glob/aut_ecs"] = False

    assert water_heater.state == "off"


@pytest.mark.parametrize("setpoint", [10.0, 42.0, 60.0])
async def test_auto_shows_setpoint_applied_by_heat_pump(water_heater, setpoint):
    """En « auto », la consigne est celle que la PAC applique."""
    water_heater.coordinator.data["settings"][MODE_KEY] = "auto"
    water_heater.coordinator.data["values"]["cons_t_ecs"] = setpoint

    assert water_heater.target_temperature == setpoint
    assert water_heater.min_temp <= setpoint <= water_heater.max_temp


async def test_auto_refuses_setpoint_change(water_heater):
    """En « auto », modifier la consigne est refusé, sans commande envoyée."""
    water_heater.coordinator.data["settings"][MODE_KEY] = "auto"

    with pytest.raises(ServiceValidationError):
        await water_heater.async_set_temperature(temperature=45.0)

    water_heater.coordinator.api.send_command.assert_not_awaited()


async def test_unknown_mode_falls_back_to_normal(water_heater):
    """Sans mode dans les settings, la consigne « normal » est utilisée."""
    del water_heater.coordinator.data["settings"][MODE_KEY]

    assert water_heater.target_temperature == 50.0


@pytest.mark.parametrize(
    ("method", "expected"), [("async_turn_on", True), ("async_turn_off", False)]
)
async def test_turn_on_off(water_heater, method, expected):
    """Marche et arrêt de l'ECS."""
    await getattr(water_heater, method)()

    assert _sent_values(water_heater) == {"auth_p/etat_glob/aut_ecs": expected}
