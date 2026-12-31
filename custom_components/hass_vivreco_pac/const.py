"""Les constantes pour l'intégration Vivreco PAC."""

from homeassistant.const import Platform

DOMAIN = "hass_vivreco_pac"

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.WATER_HEATER,
]

# Constantes pour les URLs de l'API
API_BASE_URL = "https://vivrecocontrol.com/api/v1"
API_LOGIN_URL = f"{API_BASE_URL}/herja/login"
API_USER_URL = f"{API_BASE_URL}/herja/user/me"
API_CHART_URL_TEMPLATE = f"{API_BASE_URL}/charts/{{hp_id}}/dashboard"
API_CHART_DATA_TEMPLATE = f"{API_BASE_URL}/charts/{{hp_id}}/data/since1h"
API_USAGE_TEMPLATE = f"{API_BASE_URL}/charts/{{hp_id}}/usage"
API_ENERGY_URL_TEMPLATE = f"{API_BASE_URL}/commands/{{hp_id}}/values/energy_meters"
API_SETTINGS_URL_TEMPLATE = (
    f"{API_BASE_URL}/commands/{{hp_id}}/values/customer_settings"
)
API_SETTINGS_COMMAND = f"{API_BASE_URL}/commands/{{hp_id}}/command"
API_HEATPUMP_URL_TEMPLATE = f"{API_BASE_URL}/sveith/heatpump/{{hp_id}}"

# Codes de data.status renvoyés par l'endpoint heatpump
HEATPUMP_STATUS = {
    0: "disconnected",
    1: "connected",
    2: "non_blocking_alarm",
    3: "blocking_alarm",
}

# Mode de fonctionnement de la PAC
MODE = {
    "auth_p/etat_glob/aut_app_elec": "mode_appoint_elec",
    "auth_p/etat_glob/aut_ch": "mode_ch",
    "auth_p/etat_glob/aut_ecs": "mode_ecs",
    "auth_p/etat_glob/aut_raf": "mode_raf",
}

# Sources d'énergie autorisées par circuit (plusieurs possibles en même temps)
SOURCE = {
    "source/source_bt/pac": "source_bt_pac",
    "source/source_bt/res": "source_bt_res",
    "source/source_ecs/pac": "source_ecs_pac",
    "source/source_ecs/res": "source_ecs_res",
}

# Résistances électriques remontées par l'API since1h
RESISTANCE_KEYS = ("res_ch", "res_ecs")

MODE_ICON_MAPPING = {
    "mode_appoint_elec": "mdi:flash",
    "mode_ch": "mdi:fire",
    "mode_ecs": "mdi:shower",
    "mode_raf": "mdi:snowflake",
    "source_bt_pac": "mdi:heat-pump",
    "source_bt_res": "mdi:flash",
    "source_ecs_pac": "mdi:heat-pump",
    "source_ecs_res": "mdi:flash",
}

SENSORS = {
    "t_ecs": {
        "requires": "ecs",
    },
    "t_ext": {
        "requires": None,
    },
    "t_int": {
        "requires": "ch",
    },
    "cons_t_ecs": {
        "requires": "ecs",
    },
    "cons_t_int": {
        "requires": "ch",
    },
}

MODE_AMBIANCE_ZONE_PRINCIPALE = [
    "hg",
    "reduit",
    "confort",
    "auto",
    "normal",
]

MODE_AMBIANCE_ECS = [
    "hg",
    "reduit",
    "auto",
    "normal",
]

ECS_SETPOINTS = {
    "hg": {
        "key": "consigne_ecs/t_hg_ecs",
        "name": "Consigne ECS Hors-gel",
        "min": 5,
        "max": 20,
    },
    "normal": {
        "key": "consigne_ecs/t_normal_ecs",
        "name": "Consigne ECS Normal",
        "min": 30,
        "max": 60,
    },
    "reduit": {
        "key": "consigne_ecs/t_reduit_ecs",
        "name": "Consigne ECS Réduit",
        "min": 20,
        "max": 50,
    },
}

CHAUFFAGE_SETPOINTS = {
    "confort": {"key": "consigne_p/t_confort_ch", "min": 5, "max": 30},
    "hg": {"key": "consigne_p/t_hg_ch", "min": 5, "max": 30},
    "normal": {"key": "consigne_p/t_normal_ch", "min": 5, "max": 30},
    "reduit": {"key": "consigne_p/t_reduit_ch", "min": 5, "max": 30},
}

# Zones de chauffage secondaires prévues par l'API (z1 à z10)
SECONDARY_ZONES = tuple(f"z{index}" for index in range(1, 11))

# Modes d'une zone secondaire. L'API les stocke en un booléen par mode, tous
# vrais en automatique : « automatique » doit donc être lu en premier.
ZONE_MODES = ("automatique", "normal", "reduit")

# Modes d'une zone secondaire ayant leur propre consigne
ZONE_SETPOINT_MODES = ("normal", "reduit")
ZONE_MIN_TEMP = 5
ZONE_MAX_TEMP = 35

# Intervalle de récupération des données (en minutes)
DEFAULT_UPDATE_INTERVAL = 5

MODE_EMOJI = {
    "app_elec": "🔌",
    "ch": "🔥",
    "ecs": "🚿",
    "raf": "❄️",
}
