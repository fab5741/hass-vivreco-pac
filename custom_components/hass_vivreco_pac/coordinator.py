"""Coordinator Vivreco PAC API integration."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import VivrecoApiClient, VivrecoApiError, VivrecoAuthError
from .const import HEATPUMP_STATUS, RESISTANCE_KEYS
from .zone import detect_zones

_LOGGER = logging.getLogger(__name__)

# Minutes par jour (utilisé pour le calcul du pourcentage d'utilisation)
MINUTES_PER_DAY = 1440

# Durée de conservation des commandes acceptées, plus longue qu'une lecture (s)
ACCEPTED_MAX_AGE = 600

# Données des endpoints facultatifs, reprises telles quelles après une commande
OPTIONAL_DATA = (
    "energy",
    "time_values",
    "cop",
    "legacy",
    "legacy_energy",
    "humidity",
    "resistances",
    "usage",
    "status",
)

# Périodes renvoyées par l'API dans tableValues
PERIODS = ("d", "d1", "w", "w1", "m", "m1", "y", "y1", "total")


def parse_duration_hours(value: Any) -> float | None:
    """Convertit une durée Vivreco en heures décimales.

    Args:
        value: Durée renvoyée par l'API, au format "21366h25", "3h" ou "0h31",
            ou déjà numérique.

    Returns:
        Durée en heures arrondie à 2 décimales, ou None si la valeur est
        absente ou illisible.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    if "h" not in text:
        try:
            return float(text)
        except ValueError:
            return None
    hours, _, minutes = text.partition("h")
    try:
        result = int(hours or 0) + (int(minutes) / 60 if minutes else 0)
    except ValueError:
        return None
    return round(result, 2)


def _is_number(value: Any) -> bool:
    """Indique si la valeur est un nombre (bool exclu)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_int(value: Any) -> int | None:
    """Convertit un compteur entier renvoyé en flottant (62183.0 -> 62183)."""
    return int(value) if _is_number(value) else None


def is_legacy_energy_format(energy_values: Any) -> bool:
    """Détecte le format d'energy_meters de l'ancienne régulation (Comfile).

    L'ancienne régulation (écran bleu) ne renvoie que tableValues.gene,
    sans energyValues ni timeValues. Les deux absences sont exigées pour ne
    pas classer à tort une réponse partielle d'une régulation récente.

    Args:
        energy_values: Contenu de values.values de la réponse energy_meters.

    Returns:
        True si la réponse correspond au format de l'ancienne régulation.
    """
    if not isinstance(energy_values, dict):
        return False
    gene = (energy_values.get("tableValues") or {}).get("gene")
    return (
        "energyValues" not in energy_values
        and "timeValues" not in energy_values
        and isinstance(gene, list)
        and len(gene) >= 2
    )


def parse_legacy_gene(gene: Any) -> dict[str, dict[str, Any]]:
    """Interprète tableValues.gene de l'ancienne régulation.

    Structure attendue (cf. issue #8) :
    - ligne 0 : durée de fonctionnement ("21366h25") ;
    - lignes intermédiaires : consommations en kWh (HP puis HC s'il y en a deux) ;
    - dernière ligne (si au moins 3 lignes) : nombre de démarrages.

    Args:
        gene: Liste tableValues.gene de la réponse energy_meters.

    Returns:
        Dictionnaire avec les clés duration, energy_total, energy_hp, energy_hc
        et starts, chacune associant une période (d, d1, w, w1, m, m1, y, y1,
        total) à sa valeur. Dictionnaire vide si gene est inexploitable.
    """
    if not isinstance(gene, list) or len(gene) < 2:
        return {}

    def row(index: int) -> dict[str, Any]:
        item = gene[index] if index < len(gene) else None
        return item if isinstance(item, dict) else {}

    duration = {p: parse_duration_hours(row(0).get(p)) for p in PERIODS}

    if len(gene) >= 3:
        energy_rows = [row(i) for i in range(1, len(gene) - 1)]
        starts = {p: _as_int(row(len(gene) - 1).get(p)) for p in PERIODS}
    else:
        energy_rows = [row(1)]
        starts = {}

    energy_hp = {p: energy_rows[0].get(p) for p in PERIODS}
    energy_hc = (
        {p: energy_rows[1].get(p) for p in PERIODS} if len(energy_rows) >= 2 else {}
    )

    # Total = somme HP + HC. Si une des lignes n'a pas de valeur pour la période,
    # le total est inconnu : une somme partielle ferait baisser ce compteur
    # total_increasing, ce que Home Assistant interpréterait comme une remise à
    # zéro (consommation fictive comptée au retour de la valeur).
    energy_total = {}
    for p in PERIODS:
        values = [r.get(p) for r in energy_rows]
        if all(_is_number(v) for v in values):
            energy_total[p] = round(sum(values), 3)
        else:
            energy_total[p] = None

    return {
        "duration": duration,
        "energy_total": energy_total,
        "energy_hp": energy_hp,
        "energy_hc": energy_hc,
        "starts": starts,
    }


def parse_heatpump_status(heatpump_data: Any) -> str | None:
    """Traduit data.status de l'endpoint heatpump en option du capteur.

    L'API renvoie le code sous forme de chaîne ("3").

    Returns:
        Option du capteur de statut, ou None si le code est absent ou inconnu.
    """
    if not isinstance(heatpump_data, dict):
        return None
    raw = (heatpump_data.get("data") or {}).get("status")
    try:
        code = int(raw)
    except (TypeError, ValueError):
        return None
    return HEATPUMP_STATUS.get(code)


def parse_usage(usage_data: Any) -> dict[str, Any]:
    """Convertit la répartition d'usage en pourcentages de la journée.

    Une ligne incomplète est ignorée : elle ne doit pas bloquer les autres données.

    Returns:
        Pourcentage par état, et « rate » (taux de connexion). Dictionnaire vide
        si la réponse n'a pas de répartition.
    """
    items = usage_data.get("usage") if isinstance(usage_data, dict) else None
    if not isinstance(items, list):
        return {}
    usage = {
        item["name"]: round(item["value"] * 100 / MINUTES_PER_DAY, 2)
        for item in items
        if isinstance(item, dict) and "name" in item and _is_number(item.get("value"))
    }
    usage["rate"] = usage_data.get("rate", 0)
    return usage


def _last_value(series: Any) -> Any:
    """Dernière valeur d'une série, ou None si elle est absente ou vide."""
    return series[-1] if isinstance(series, list) and series else None


def _section(data: Any, *keys: str) -> dict[str, Any]:
    """Descend dans des dictionnaires imbriqués.

    Returns:
        Dictionnaire trouvé, ou dictionnaire vide si un niveau manque.
    """
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _empty_data() -> dict[str, Any]:
    """Structure complète de coordinator.data, sans aucune valeur."""
    return {
        "values": {},
        "labels": {},
        "energy": [],
        "time_values": [],
        "cop": {},
        "legacy": False,
        "legacy_energy": {},
        "humidity": None,
        "resistances": {},
        "settings": {},
        "config": {},
        "usage": {},
        "status": None,
    }


class VivrecoDataUpdateCoordinator(DataUpdateCoordinator):
    """Gère la récupération et la mise à jour des données depuis l'API."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: VivrecoApiClient,
        update_interval,
        config_entry: ConfigEntry | None = None,
    ) -> None:
        """Initialise le coordinateur."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name="Vivreco PAC",
            update_interval=timedelta(minutes=update_interval),
        )

        self.api = api
        self.data = _empty_data()
        self._first_load = True
        self._failing_endpoints: set[str] = set()
        # Valeurs acceptées par la PAC, avec l'heure de l'acceptation
        self._accepted: list[tuple[float, dict[str, Any]]] = []
        self._after_command = False
        # Heure de la dernière lecture de tous les endpoints
        self._full_read_at: float | None = None
        self._several_hp_reported = False

    @property
    def failing_endpoints(self) -> list[str]:
        """Endpoints facultatifs en panne, pour les diagnostics."""
        return sorted(self._failing_endpoints)

    async def async_refresh_after_command(self) -> None:
        """Relit les états et les réglages, seuls changés par une commande."""
        self._after_command = True
        await self.async_request_refresh()

    def apply_accepted(self, values: dict[str, Any]) -> None:
        """Applique aussitôt aux réglages des valeurs acceptées par la PAC.

        Les clés que la PAC n'expose pas sont ignorées, pour ne pas les renvoyer
        ensuite. Les valeurs sont retenues : une lecture commencée avant la
        commande se terminerait sinon en rétablissant les anciennes.
        """
        now = time.monotonic()
        self._accepted = [
            item for item in self._accepted if now - item[0] < ACCEPTED_MAX_AGE
        ]
        self._accepted.append((now, dict(values)))
        settings = self.data["settings"]
        settings.update({key: values[key] for key in values if key in settings})
        self.async_update_listeners()

    def _with_accepted(self, settings: dict[str, Any], since: float) -> dict[str, Any]:
        """Complète des réglages lus avec les commandes acceptées entre-temps.

        Args:
            settings: Réglages renvoyés par l'API.
            since: Heure du début de la lecture.
        """
        result = dict(settings)
        for accepted_at, values in self._accepted:
            if accepted_at >= since:
                result.update({key: values[key] for key in values if key in result})
        return result

    async def _async_update_data(self) -> dict[str, Any]:
        """Récupère les données depuis l'API.

        Raises:
            ConfigEntryAuthFailed: Identifiants refusés, à ressaisir.
            UpdateFailed: Données indispensables indisponibles.
        """
        _LOGGER.debug("Appel de mise à jour de données depuis Vivreco API")
        try:
            data = await self._fetch_data()
        except VivrecoAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except VivrecoApiError as err:
            raise UpdateFailed(str(err)) from err
        self._first_load = False
        return data

    async def _fetch_optional(
        self,
        name: str,
        method: Callable[[], Awaitable[dict]],
        *,
        needed_at_first_load: bool = False,
    ) -> dict | None:
        """Appelle un endpoint dont la panne ne doit pas bloquer les autres.

        Args:
            name: Nom de l'endpoint, pour les logs.
            method: Méthode du client API à appeler.
            needed_at_first_load: Au premier chargement, propage une panne
                passagère, pour que Home Assistant réessaie plus tard.

        Returns:
            Réponse de l'API, ou None si l'endpoint est en échec.
        """
        try:
            response = await method()
        except VivrecoAuthError:
            raise
        except VivrecoApiError as err:
            if needed_at_first_load and self._first_load and err.transient:
                raise
            # Un seul avertissement par panne, pas un par cycle
            if name not in self._failing_endpoints:
                self._failing_endpoints.add(name)
                _LOGGER.warning("Données %s indisponibles : %s", name, err)
            return None
        if name in self._failing_endpoints:
            self._failing_endpoints.remove(name)
            _LOGGER.info("Données %s de nouveau disponibles", name)
        return response

    def _optional_data_is_recent(self) -> bool:
        """Indique si les endpoints facultatifs ont été lus depuis moins d'un cycle.

        Chaque relecture repousse le cycle suivant : sans cette limite, des
        commandes fréquentes empêcheraient de les relire.
        """
        return (
            self._full_read_at is not None
            and self.last_update_success
            and time.monotonic() - self._full_read_at
            < self.update_interval.total_seconds()
        )

    async def _fetch_optional_data(self) -> dict[str, Any]:
        """Lit en parallèle les endpoints facultatifs.

        Seules les entités concernées perdent leur valeur en cas de panne.

        Returns:
            Valeurs des clés OPTIONAL_DATA ; une clé absente garde sa valeur vide.
        """
        api = self.api
        # L'énergie sert aussi à reconnaître l'ancienne régulation, donc à
        # choisir les capteurs créés au premier chargement.
        results = await asyncio.gather(
            self._fetch_optional("since1h", api.get_chart_data_since1h),
            self._fetch_optional("usage", api.get_usage_data),
            self._fetch_optional(
                "energy", api.get_energy_data, needed_at_first_load=True
            ),
            self._fetch_optional("heatpump", api.get_heatpump_data),
            return_exceptions=True,
        )
        # Attendre tous les appels avant de signaler une erreur
        for result in results:
            if isinstance(result, BaseException):
                raise result
        chart_data_since1h, usage_data, energy_data, heatpump_data = results

        data: dict[str, Any] = {
            "status": parse_heatpump_status(heatpump_data),
            "usage": parse_usage(usage_data),
        }

        energy_values = _section(energy_data, "values", "values")

        # Consommation énergétique
        data["energy"] = _section(energy_values, "energyValues").get("total", [])

        # Durées de fonctionnement (en heures)
        data["time_values"] = _section(energy_values, "timeValues").get("total", [])

        gene_data = _section(energy_values, "tableValues").get("gene") or []

        # Ancienne régulation (type Comfile, écran bleu) : l'API ne renvoie que
        # tableValues.gene, sans energyValues ni timeValues, et sans COP.
        # gene = [Durée, Conso HP, Conso HC, Démarrages] (cf. issue #8)
        if energy_data is None:
            data["legacy"] = self.data["legacy"]
        else:
            data["legacy"] = is_legacy_energy_format(energy_values)

        # COP (Coefficient de Performance)
        # Régulation récente : le COP est toujours la dernière ligne de
        # tableValues.gene (3 lignes : Durée, Conso, COP ; 4 lignes avec HC/HP :
        # Durée, Conso HP, Conso HC, COP). L'ancienne régulation ne fournit pas
        # de COP : sa dernière ligne est le nombre de démarrages.
        if data["legacy"]:
            data["legacy_energy"] = parse_legacy_gene(gene_data)
        elif isinstance(cop := _last_value(gene_data), dict):
            data["cop"] = cop

        since1h_values = _section(chart_data_since1h, "values")

        # Humidité intérieure
        data["humidity"] = _last_value(since1h_values.get("hyg"))

        data["resistances"] = {
            key: bool(_last_value(since1h_values[key]))
            for key in RESISTANCE_KEYS
            if since1h_values.get(key)
        }

        return data

    async def _fetch_data(self) -> dict[str, Any]:
        """Appelle l'API et construit un nouveau dictionnaire complet."""
        api = self.api
        # Consommé même en cas d'échec : le prochain cycle doit être complet
        after_command, self._after_command = self._after_command, False
        # Si le token n'est pas encore récupéré, essayer de se connecter
        if not api.api_token:
            await api.login()

        # Si l'identifiant de la PAC n'est pas encore récupéré, essayer de le récupérer
        if not api.hp_id:
            await api.fetch_hp_id()
            if len(api.hp_ids) > 1 and not self._several_hp_reported:
                self._several_hp_reported = True
                _LOGGER.warning(
                    "Ce compte a %d PAC : la première est utilisée. Pour en choisir "
                    "une autre, supprimez puis rajoutez l'intégration",
                    len(api.hp_ids),
                )

        # Indispensables : états et températures, réglages et fonctionnalités
        chart_data = await api.get_chart_data()
        settings_read_at = time.monotonic()
        settings_data = await api.get_settings_data()

        elements = _section(chart_data, "elements")
        settings = _section(settings_data, "values", "values")

        if after_command and elements and settings and self._optional_data_is_recent():
            optional = {key: self.data[key] for key in OPTIONAL_DATA}
        else:
            optional = await self._fetch_optional_data()
            self._full_read_at = time.monotonic()

        # Réponse valide mais vide : normal seulement si la PAC est déconnectée
        # (les entités sont alors indisponibles, sauf le diagnostic)
        if not (elements and settings) and (
            self._first_load or optional["status"] != "disconnected"
        ):
            raise UpdateFailed("Réponse incomplète de l'API Vivreco")

        data = {**_empty_data(), **elements, **optional}
        data["values"] = _section(elements, "values")

        # Après le dernier appel : une commande a pu être acceptée entre-temps
        settings = self._with_accepted(settings, settings_read_at)
        data["settings"] = settings

        # Détection des fonctionnalités disponibles
        data["config"] = {
            "app_elec": "auth_p/etat_glob/aut_app_elec" in settings,
            "ch": "auth_p/etat_glob/aut_ch" in settings,
            "ecs": "auth_p/etat_glob/aut_ecs" in settings,
            "raf": "auth_p/etat_glob/aut_raf" in settings,
            "zones": detect_zones(data["values"], settings),
        }

        return data


VivrecoConfigEntry = ConfigEntry[VivrecoDataUpdateCoordinator]
