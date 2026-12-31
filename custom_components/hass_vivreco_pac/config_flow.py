"""Gère la configuration de l'intégration Vivreco PAC via l'interface UI."""

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_SCAN_INTERVAL
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import VivrecoApiClient, VivrecoApiError, VivrecoAuthError
from .const import CONF_HP_ID, DEFAULT_UPDATE_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)


class VivrecoConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Gérer un flux de configuration pour Vivreco PAC."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise le flux."""
        self._user_input: dict[str, Any] = {}
        self._hp_ids: list[str] = []

    @staticmethod
    def async_get_options_flow(config_entry):
        """Obtenir le flux d'options."""
        return VivrecoOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        """Gérer l'étape initiale."""

        errors = {}

        if user_input is not None:
            errors = await self._async_check_credentials(user_input)
            if not errors and len(self._hp_ids) > 1:
                self._user_input = user_input
                return await self.async_step_heatpump()
            if not errors:
                return self.async_create_entry(title="Vivreco PAC", data=user_input)

        data_schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=DEFAULT_UPDATE_INTERVAL
                ): vol.All(int, vol.Range(min=1)),
            }
        )

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_heatpump(self, user_input=None):
        """Choix de la PAC, si le compte en a plusieurs."""
        if user_input is not None:
            return self.async_create_entry(
                title="Vivreco PAC", data={**self._user_input, **user_input}
            )
        return self.async_show_form(
            step_id="heatpump",
            data_schema=vol.Schema({vol.Required(CONF_HP_ID): vol.In(self._hp_ids)}),
        )

    async def _async_check_credentials(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Tente une connexion et cherche la PAC du compte.

        Returns:
            Erreurs du formulaire, dictionnaire vide si tout est valide.
        """
        api = VivrecoApiClient(
            username=data[CONF_EMAIL],
            password=data[CONF_PASSWORD],
            session=async_get_clientsession(self.hass),
        )
        try:
            await api.login()
            await api.fetch_hp_id()
        except VivrecoAuthError:
            return {"base": "invalid_auth"}
        except VivrecoApiError as err:
            _LOGGER.error("Échec de connexion à l'API Vivreco : %s", err)
            return {"base": "cannot_connect"}
        self._hp_ids = api.hp_ids
        return {}

    async def async_step_reauth(self, entry_data: Mapping[str, Any]):
        """Identifiants refusés par Vivreco : demander le nouveau mot de passe."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Vérifie le nouveau mot de passe, puis recharge l'intégration."""
        entry = self._get_reauth_entry()
        errors = {}

        if user_input is not None:
            data = {**entry.data, **user_input}
            errors = await self._async_check_credentials(data)
            if not errors:
                changed = self.hass.config_entries.async_update_entry(entry, data=data)
                # L'écouteur de __init__.py recharge l'entrée si elle a changé,
                # mais il n'existe pas tant que l'intégration n'est pas chargée
                if not changed or not entry.update_listeners:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )


class VivrecoOptionsFlow(config_entries.OptionsFlow):
    """Gérer les options de l'intégration Vivreco PAC."""

    def __init__(self, config_entry):
        """Initialiser le flux d'options."""
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        """Gérer les options."""
        if user_input is not None:
            # Mettre à jour les données de l'entrée de configuration
            self.hass.config_entries.async_update_entry(
                self._config_entry,
                data={**self._config_entry.data, **user_input},
            )
            return self.async_create_entry(title="", data={})

        # Récupérer la valeur actuelle
        current_interval = self._config_entry.data.get(
            CONF_SCAN_INTERVAL, DEFAULT_UPDATE_INTERVAL
        )

        data_schema = vol.Schema(
            {
                vol.Optional(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                    int, vol.Range(min=1)
                ),
            }
        )

        return self.async_show_form(step_id="init", data_schema=data_schema)
