"""Client API pour Vivreco PAC."""

import asyncio
import base64
import logging
import time
from typing import Any

import aiohttp
from homeassistant.exceptions import HomeAssistantError

from .const import (
    API_CHART_DATA_TEMPLATE,
    API_CHART_URL_TEMPLATE,
    API_ENERGY_URL_TEMPLATE,
    API_HEATPUMP_URL_TEMPLATE,
    API_LOGIN_URL,
    API_SETTINGS_COMMAND,
    API_SETTINGS_URL_TEMPLATE,
    API_USAGE_TEMPLATE,
    API_USER_URL,
)

_LOGGER = logging.getLogger(__name__)

# Longueur maximale du corps d'une réponse d'erreur repris dans les logs
MAX_ERROR_BODY = 500

# Durée maximale d'un appel (s) ; aiohttp attendrait sinon 5 minutes
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)


class VivrecoApiError(HomeAssistantError):
    """Échec d'un appel à l'API : réseau, statut HTTP ou réponse illisible.

    Hérite de HomeAssistantError : l'échec d'une commande est ainsi affiché à
    l'utilisateur.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        """Initialise l'erreur.

        Args:
            message: Description sans donnée sensible.
            status: Statut HTTP, ou None si aucune réponse exploitable.
        """
        super().__init__(message)
        self.status = status

    @property
    def transient(self) -> bool:
        """Indique si un nouvel essai a des chances d'aboutir."""
        return self.status is None or self.status == 429 or self.status >= 500


class VivrecoAuthError(VivrecoApiError):
    """Identifiants refusés par Vivreco."""


class VivrecoApiClient:
    """Client pour interagir avec l'API Vivreco."""

    def __init__(
        self,
        username: str,
        password: str,
        session: aiohttp.ClientSession,
        hp_id: str | None = None,
    ) -> None:
        """Client API pour Vivreco PAC.

        Args:
            username: Email du compte Vivreco WebControl.
            password: Mot de passe du compte.
            session: Session aiohttp.
            hp_id: PAC choisie à la configuration, ou None pour prendre la
                première du compte.
        """
        self.username = username
        self.password = password
        self.session = session
        self.api_token: str | None = None
        self.hp_id: str | None = hp_id
        # PAC du compte, connues après fetch_hp_id()
        self.hp_ids: list[str] = []
        self.version: str | None = None
        self._login_lock = asyncio.Lock()
        # Derniers settings lus : servent à expliquer une commande refusée
        self._settings_keys: set[str] = set()
        self._settings_read_at: float | None = None

    async def login(self) -> None:
        """Connexion et récupération du token API.

        Raises:
            VivrecoAuthError: Identifiants refusés (HTTP 401 ou 403).
            VivrecoApiError: Serveur injoignable ou en erreur.
        """
        headers = {"Authorization": self._generate_basic_auth_header()}
        try:
            async with self.session.post(
                API_LOGIN_URL, headers=headers, timeout=REQUEST_TIMEOUT
            ) as response:
                status = response.status
                login_data = await response.json() if status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise self._network_error("connexion", err) from None

        # Vivreco répond 403 à un mauvais mot de passe comme à un compte inconnu
        if status in (401, 403):
            raise VivrecoAuthError("Identifiants refusés par Vivreco", status)
        if status != 200:
            raise VivrecoApiError(f"Erreur API connexion : HTTP {status}", status)
        self.api_token = login_data.get("token")
        if not self.api_token:
            raise VivrecoApiError("Erreur API connexion : aucun token reçu")
        _LOGGER.debug("Connexion à l'API réussie")

    async def fetch_hp_id(self) -> None:
        """Récupère les PAC du compte et retient la première."""
        user_data = await self._get_json(API_USER_URL)
        hp_ids = user_data.get("hp_id", [])
        if not hp_ids:
            raise VivrecoApiError("Aucune PAC associée à ce compte Vivreco")
        self.hp_ids = list(hp_ids)
        self.hp_id = hp_ids[0]
        _LOGGER.debug("Identifiant de la PAC récupéré")

    async def get_chart_data(self) -> dict:
        """Récupère les données de type chart."""
        url = API_CHART_URL_TEMPLATE.format(hp_id=self.hp_id)
        api_data = await self._get_json(url)

        self._log_debug("Données API chart récupérées: %s", api_data)
        return api_data

    async def get_chart_data_since1h(self) -> dict:
        """Récupère les données de type chart depuis 1h."""
        url = API_CHART_DATA_TEMPLATE.format(hp_id=self.hp_id)
        api_data = await self._get_json(url)

        self._log_debug("Données API chart since1h récupérées: %s", api_data)
        return api_data

    async def get_usage_data(self) -> dict:
        """Récupère les données de type chart."""
        url = API_USAGE_TEMPLATE.format(hp_id=self.hp_id)
        api_data = await self._get_json(url)

        self._log_debug("Données API Usage récupérées: %s", api_data)
        return api_data

    async def get_energy_data(self) -> dict:
        """Récupère les données de consommation d'énergie."""
        url = API_ENERGY_URL_TEMPLATE.format(hp_id=self.hp_id)
        api_data = await self._get_json(url)

        self._log_debug("Données API énergie récupérées: %s", api_data)
        return api_data

    async def get_heatpump_data(self) -> dict:
        """Récupère les informations générales de la PAC (statut, type, version)."""
        url = API_HEATPUMP_URL_TEMPLATE.format(hp_id=self.hp_id)
        api_data = await self._get_json(url)

        # Réponse complète non journalisée : elle décrit l'installation
        _LOGGER.debug(
            "Statut heatpump récupéré : %s", (api_data.get("data") or {}).get("status")
        )
        return api_data

    async def get_settings_data(self) -> dict:
        """Récupère les paramètres de la PAC."""
        url = API_SETTINGS_URL_TEMPLATE.format(hp_id=self.hp_id)
        api_data = await self._get_json(url)

        if api_data and "values" in api_data:
            values_section = api_data["values"]
            self.version = values_section.get("version")
            self._settings_keys = set(values_section.get("values") or {})
            self._settings_read_at = time.monotonic()
            _LOGGER.debug("Version des settings récupérée : %s", self.version)

        self._log_debug("Données API settings récupérées: %s", api_data)
        return api_data

    async def send_command(self, group: str, values: dict) -> dict:
        """Envoie une commande à la PAC.

        Raises:
            VivrecoApiError: Commande refusée ou non transmise.
        """
        url = API_SETTINGS_COMMAND.format(hp_id=self.hp_id)
        payload = {"group": group, "values": values, "version": self.version}
        self._log_debug("Commande envoyée : %s", payload)
        try:
            return await self._request("post", url, expected_status=201, json=payload)
        except VivrecoApiError as err:
            if err.status is not None:
                self._log_refused_command(values, err)
            raise

    def _log_refused_command(self, values: dict, err: VivrecoApiError) -> None:
        """Journalise de quoi comprendre une commande refusée (cf. issue #13)."""
        age = (
            "jamais lue"
            if self._settings_read_at is None
            else f"lue il y a {time.monotonic() - self._settings_read_at:.0f} s"
        )
        _LOGGER.error(
            "Commande refusée. %s. Version des settings : %s (%s). "
            "Clés envoyées : %d sur %d connues. Clés inconnues de la PAC : %s",
            err,
            self.version,
            age,
            len(values),
            len(self._settings_keys),
            sorted(set(values) - self._settings_keys) or "aucune",
        )

    async def _get_json(self, url: str) -> dict:
        """Envoie une requête GET et retourne la réponse JSON."""
        return await self._request("get", url)

    async def _request(
        self, method: str, url: str, expected_status: int = 200, **kwargs: Any
    ) -> dict:
        """Envoie une requête authentifiée et retourne la réponse JSON.

        Si le token est expiré (HTTP 401), se reconnecte puis réessaie une seule
        fois. Les autres échecs ne sont pas réessayés : une commande pourrait
        être exécutée deux fois.

        Raises:
            VivrecoAuthError: Identifiants refusés pendant la reconnexion.
            VivrecoApiError: Toute autre erreur.
        """
        label = f"{method.upper()} {self._redact(url)}"
        token = self.api_token
        data = await self._send(method, url, label, expected_status, **kwargs)
        if data is None:
            _LOGGER.debug("Token expiré, reconnexion")
            await self._renew_token(token)
            data = await self._send(method, url, label, expected_status, **kwargs)
        if data is None:
            raise VivrecoApiError(f"Erreur API {label} : HTTP 401", 401)
        return data

    async def _send(
        self, method: str, url: str, label: str, expected_status: int, **kwargs: Any
    ) -> dict | None:
        """Envoie une requête et décode la réponse.

        Returns:
            Réponse JSON, ou None si le token est refusé (HTTP 401).
        """
        try:
            async with getattr(self.session, method)(
                url, headers=self._headers, timeout=REQUEST_TIMEOUT, **kwargs
            ) as response:
                status = response.status
                if status == 401:
                    return None
                if status != expected_status:
                    body = self._redact(await response.text())[:MAX_ERROR_BODY]
                    raise VivrecoApiError(
                        f"Erreur API {label} : HTTP {status}, réponse : {body}", status
                    )
                try:
                    # Corps vide : None, à ne pas confondre avec un token refusé
                    return await response.json() or {}
                except (aiohttp.ContentTypeError, ValueError):
                    if method != "post":
                        raise
                    # Commande acceptée : un corps illisible n'est pas un échec
                    return {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise self._network_error(label, err) from None

    async def _renew_token(self, expired: str | None) -> None:
        """Remplace un token expiré, une seule fois pour des appels simultanés."""
        async with self._login_lock:
            if self.api_token is None or self.api_token == expired:
                self.api_token = None
                await self.login()

    def _network_error(self, label: str, err: Exception) -> VivrecoApiError:
        """Construit l'erreur d'un appel sans réponse exploitable.

        À lever avec « from None » : l'exception d'origine peut contenir l'URL,
        donc l'identifiant de la PAC.
        """
        detail = self._redact(f"{type(err).__name__} {err}".strip())
        return VivrecoApiError(f"Erreur réseau {label} : {detail}")

    def _log_debug(self, message: str, value: Any) -> None:
        """Journalise une valeur masquée, convertie seulement si c'est utile."""
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(message, self._redact(value))

    def redact_data(self, value: Any) -> Any:
        """Masque les données sensibles en gardant la structure (diagnostics)."""
        if isinstance(value, dict):
            return {self._redact(k): self.redact_data(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.redact_data(item) for item in value]
        return self._redact(value) if isinstance(value, str) else value

    def _redact(self, value: Any) -> str:
        """Convertit en texte et masque les données sensibles.

        Les utilisateurs collent leurs logs dans des issues publiques.
        """
        text = str(value)
        for secret in (self.api_token, self.password, self.username, self.hp_id):
            if secret:
                text = text.replace(str(secret), "***")
        return text

    def _generate_basic_auth_header(self) -> str:
        """Génère l'en-tête Basic Auth pour la connexion."""
        credentials = f"{self.username}:{self.password}"
        encoded_credentials = base64.b64encode(credentials.encode("utf-8")).decode(
            "utf-8"
        )
        return f"Basic {encoded_credentials}"

    @property
    def _headers(self) -> dict:
        """Retourne les en-têtes d’authentification avec le token."""
        return {"Authorization": f"Bearer {self.api_token}"} if self.api_token else {}
