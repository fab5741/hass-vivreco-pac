"""Tests de bout en bout : vrai Home Assistant, faux serveur Vivreco."""

import copy
import json
import logging
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_SCAN_INTERVAL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

# Remplace la fixture « hass » allégée de conftest.py par la version complète
from pytest_homeassistant_custom_component.plugins import hass  # noqa: F401

from custom_components.hass_vivreco_pac.const import DOMAIN

EMAIL = "jean@example.com"
PASSWORD = "mot-de-passe-secret"
HP_ID = "PAC-SERIE-4242"


class FakeResponse:
    """Réponse aiohttp minimale, utilisable avec « async with »."""

    def __init__(self, status: int, payload) -> None:
        """Mémorise le statut et le contenu."""
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        """Entrée du contexte."""
        return self

    async def __aexit__(self, *args):
        """Sortie du contexte."""

    async def json(self):
        """Contenu décodé."""
        return copy.deepcopy(self._payload)

    async def text(self):
        """Contenu brut."""
        return json.dumps(self._payload, ensure_ascii=False)


class FakeVivreco:
    """Serveur Vivreco simulé, à la place de la session aiohttp."""

    def __init__(self, responses: dict) -> None:
        """Associe la fin de chaque URL à sa réponse."""
        self.routes = {
            "/user/me": {"hp_id": [HP_ID]},
            "/dashboard": responses["chart"],
            "/since1h": responses["chart_since1h"],
            "/usage": responses["usage"],
            "/energy_meters": responses["energy"],
            "/customer_settings": responses["settings"],
            f"/heatpump/{HP_ID}": responses["heatpump"],
        }
        # Statut HTTP ou exception à renvoyer, par fin d'URL
        self.failures: dict[str, int | Exception] = {}
        self.error_body: dict = {"message": "refusé"}
        self.commands: list[dict] = []
        self.logins = 0
        self.token: str | None = None

    def expire_token(self) -> None:
        """Invalide le token en cours."""
        self.token = None

    def _failure(self, url: str) -> FakeResponse | None:
        for suffix, failure in self.failures.items():
            if url.endswith(suffix):
                if isinstance(failure, Exception):
                    raise failure
                return FakeResponse(failure, self.error_body)
        return None

    def _authorized(self, headers: dict) -> bool:
        return (
            self.token is not None
            and headers.get("Authorization") == f"Bearer {self.token}"
        )

    def get(self, url: str, headers: dict, **kwargs) -> FakeResponse:
        """Requête GET."""
        if failure := self._failure(url):
            return failure
        if not self._authorized(headers):
            return FakeResponse(401, {})
        for suffix, payload in self.routes.items():
            if url.endswith(suffix):
                return FakeResponse(200, payload)
        raise AssertionError(f"URL inattendue : {url}")

    def post(self, url: str, headers: dict, **kwargs) -> FakeResponse:
        """Requête POST : connexion ou commande."""
        if url.endswith("/login"):
            self.logins += 1
            if failure := self._failure(url):
                return failure
            self.token = f"jeton-secret-{self.logins}"
            return FakeResponse(200, {"token": self.token})
        if not self._authorized(headers):
            return FakeResponse(401, {})
        if failure := self._failure(url):
            return failure
        self.commands.append(kwargs["json"])
        return FakeResponse(201, {"status": "ok"})


@pytest.fixture
def server(mock_api_responses):
    """Serveur simulé, branché sur l'intégration et sur le config flow."""
    fake = FakeVivreco(mock_api_responses)
    with (
        patch(
            "custom_components.hass_vivreco_pac.async_get_clientsession",
            return_value=fake,
        ),
        patch(
            "custom_components.hass_vivreco_pac.config_flow.async_get_clientsession",
            return_value=fake,
        ),
    ):
        yield fake


@pytest.fixture
def entry(hass, enable_custom_integrations):  # noqa: F811
    """Entrée de configuration, pas encore chargée."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Vivreco PAC",
        data={CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD, CONF_SCAN_INTERVAL: 5},
    )
    config_entry.add_to_hass(hass)
    return config_entry


async def _setup(hass, entry):  # noqa: F811
    """Charge l'intégration et retourne le coordinateur."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return getattr(entry, "runtime_data", None)


async def _refresh(hass, coordinator) -> None:  # noqa: F811
    """Lance un cycle de mise à jour."""
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def _entity_id(hass, platform: str, unique_id: str) -> str:  # noqa: F811
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


def _state(hass, platform: str, unique_id: str) -> str:  # noqa: F811
    return hass.states.get(_entity_id(hass, platform, unique_id)).state


async def _switch_on(hass) -> None:  # noqa: F811
    """Active le chauffage par le service Home Assistant."""
    entity_id = _entity_id(hass, "switch", f"{DOMAIN}_auth_p/etat_glob/aut_ch")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": entity_id}, blocking=True
    )


async def test_expired_token_renewed_in_same_cycle(hass, entry, server):  # noqa: F811
    """Un token expiré est renouvelé sans perdre le cycle en cours."""
    coordinator = await _setup(hass, entry)
    server.expire_token()

    await _refresh(hass, coordinator)

    assert coordinator.last_update_success
    assert server.logins == 2
    assert _state(hass, "sensor", "vivreco_ch_wh") == "7546.0"


async def test_expired_token_does_not_lose_command(hass, entry, server):  # noqa: F811
    """Une commande envoyée avec un token expiré est renvoyée une seule fois."""
    await _setup(hass, entry)
    server.expire_token()

    await _switch_on(hass)

    assert len(server.commands) == 1
    assert server.logins == 2


@pytest.mark.parametrize("endpoint", ["/dashboard", "/customer_settings"])
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(500, id="http_500"),
        pytest.param(aiohttp.ClientError("coupure"), id="network"),
        pytest.param(TimeoutError(), id="timeout"),
    ],
)
async def test_required_endpoint_failure(
    hass, entry, server, endpoint, failure  # noqa: F811
):
    """Sans tableau de bord ni settings, la mise à jour échoue, puis reprend."""
    coordinator = await _setup(hass, entry)
    server.failures[endpoint] = failure

    await _refresh(hass, coordinator)

    assert not coordinator.last_update_success
    assert _state(hass, "climate", "vivreco_climate") == "unavailable"

    server.failures.clear()
    await _refresh(hass, coordinator)

    assert coordinator.last_update_success
    assert _state(hass, "climate", "vivreco_climate") == "heat"


@pytest.mark.parametrize(
    "endpoint", ["/since1h", "/usage", "/energy_meters", f"/heatpump/{HP_ID}"]
)
async def test_optional_endpoint_failure(hass, entry, server, endpoint):  # noqa: F811
    """Un endpoint facultatif en panne ne bloque pas les autres entités."""
    coordinator = await _setup(hass, entry)
    server.failures[endpoint] = 500

    await _refresh(hass, coordinator)

    assert coordinator.last_update_success
    assert _state(hass, "climate", "vivreco_climate") == "heat"
    assert _state(hass, "sensor", "vivreco_t_ext") == "5.2"


async def test_failed_command_is_reported(hass, entry, server):  # noqa: F811
    """Une commande refusée remonte une erreur à l'utilisateur."""
    await _setup(hass, entry)
    server.failures["/command"] = 400

    with pytest.raises(HomeAssistantError):
        await _switch_on(hass)


async def test_refused_command_is_explained(hass, entry, server, caplog):  # noqa: F811
    """Le log d'une commande refusée suffit au diagnostic, sans secret (#13)."""
    coordinator = await _setup(hass, entry)
    server.failures["/command"] = 400
    server.error_body = {"message": "clé invalide", "url": f"/commands/{HP_ID}"}

    with pytest.raises(HomeAssistantError):
        await coordinator.api.send_command("customer_settings", {"cle/inconnue": True})

    [log] = [r.getMessage() for r in caplog.records if "Commande refusée" in r.message]
    assert "HTTP 400" in log
    assert "clé invalide" in log
    assert "v180:test" in log
    assert "Clés inconnues de la PAC : ['cle/inconnue']" in log
    assert HP_ID not in log


@pytest.mark.parametrize("status", [401, 403])
async def test_refused_credentials_start_reauth(
    hass, entry, server, status  # noqa: F811
):
    """Mot de passe refusé : Home Assistant demande le nouveau, puis recharge."""
    coordinator = await _setup(hass, entry)
    server.expire_token()
    server.failures["/login"] = status

    await _refresh(hass, coordinator)

    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]

    server.failures.clear()
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "nouveau"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "nouveau"
    assert entry.data[CONF_EMAIL] == EMAIL
    assert entry.state is ConfigEntryState.LOADED


async def test_server_down_at_login_is_not_an_auth_error(
    hass, entry, server  # noqa: F811
):
    """Une panne du serveur à la connexion ne redemande pas le mot de passe."""
    server.failures["/login"] = 503

    await _setup(hass, entry)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.config_entries.flow.async_progress() == []


async def test_logs_contain_no_secret(hass, entry, server, caplog):  # noqa: F811
    """Les logs, souvent collés dans des issues publiques, restent anonymes."""
    caplog.set_level(logging.DEBUG)
    server.routes["/energy_meters"]["progress"] = {"_url": f"/pac/{HP_ID}"}
    coordinator = await _setup(hass, entry)
    server.failures["/usage"] = 500
    server.failures["/customer_settings"] = aiohttp.ClientError(f"url=/{HP_ID}/x")
    await _refresh(hass, coordinator)

    logs = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.hass_vivreco_pac")
    )
    assert logs
    for secret in ("jeton-secret", HP_ID, PASSWORD, EMAIL):
        assert secret not in logs
