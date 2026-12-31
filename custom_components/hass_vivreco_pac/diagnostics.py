"""Diagnostics téléchargeables, à joindre à une issue."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .const import CONF_HP_ID
from .coordinator import VivrecoConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, CONF_HP_ID}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: VivrecoConfigEntry
) -> dict[str, Any]:
    """Retourne la configuration et les dernières données, sans donnée sensible."""
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "failing_endpoints": coordinator.failing_endpoints,
        "settings_version": coordinator.api.redact_data(coordinator.api.version),
        "data": coordinator.api.redact_data(coordinator.data),
    }
