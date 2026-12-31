# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Vue d'ensemble du projet

Intégration Home Assistant pour les pompes à chaleur Vivreco. Cette intégration permet de superviser et contrôler les PAC Vivreco via leur API cloud (vivrecocontrol.com).

## Architecture

### Structure des composants

L'intégration suit l'architecture standard Home Assistant avec un pattern coordinator :

- **api.py** : Client API (`VivrecoApiClient`) gérant l'authentification Basic Auth et les appels REST vers l'API Vivreco
- **coordinator.py** : `VivrecoDataUpdateCoordinator` centralise la récupération des données (chart, usage, energy, settings, heatpump) avec rafraîchissement périodique. Les fonctions pures de parsing (`parse_legacy_gene`, `parse_heatpump_status`, …) sont au niveau module pour être testables
- **entity.py** : `VivrecoBaseEntity` fournit `device_info` et la gestion de `available` (voir plus bas)
- **Entités platformes** : Chaque plateforme (climate, sensor, binary_sensor, switch, number, select, water_heater) hérite de `VivrecoBaseEntity`

### Flux de données

1. **Authentification** : Login avec Basic Auth → récupération token Bearer → récupération hp_id
2. **Coordinateur** : Appels périodiques vers les endpoints chart (dashboard + since1h), usage, energy, settings et heatpump, fusionnés dans `coordinator.data` (clés `values`, `energy`, `cop`, `usage`, `humidity`, `resistances`, `settings`, `config`, `legacy`, `legacy_energy`, `status`)
3. **Entités** : Lisent `coordinator.data` et envoient des commandes via `_send_command()`

### Points clés

- Les fonctionnalités disponibles sont détectées dynamiquement dans `coordinator.data["config"]` en vérifiant la présence des clés dans settings (ch, raf, ecs, app_elec)
- Les entités ne sont créées que si la fonctionnalité est supportée par la PAC
- La version des settings est automatiquement récupérée et incluse dans les commandes pour éviter les conflits
- **Erreurs API** : `api.py` lève `VivrecoApiError` (réseau, HTTP) ou `VivrecoAuthError` (401 ou 403 au login ; Vivreco répond 403 à de mauvais identifiants, vérifié le 31/12/2026), jamais de retour `{}`. Un 401 sur un appel déclenche une reconnexion et un seul nouvel essai. Les deux héritent de `HomeAssistantError` : une commande en échec s'affiche chez l'utilisateur. Le coordinateur les convertit en `UpdateFailed` ou `ConfigEntryAuthFailed` (réauthentification)
- **Endpoints** : dashboard et customer_settings sont indispensables ; since1h, usage, energy et heatpump sont facultatifs, lus en parallèle (`_fetch_optional_data`). Exception : au premier chargement, une panne passagère de energy fait réessayer, car elle sert à reconnaître l'ancienne régulation. `_async_update_data` construit un dictionnaire neuf à chaque cycle (`_empty_data`)
- **Logs** : jamais de token, d'identifiants ni d'identifiant de PAC, même en debug. Passer les réponses et les URL par `VivrecoApiClient._redact()`
- **Statut / disponibilité** : `coordinator.data["status"]` vaut `disconnected`, `connected`, `non_blocking_alarm`, `blocking_alarm` (mapping `HEATPUMP_STATUS` depuis le code `data.status`, renvoyé en chaîne par l'API) ou `None`. Quand il vaut `disconnected`, toutes les entités deviennent indisponibles, sauf celles qui définissent `_available_when_disconnected = True` (statut, connexion, taux de connexion). Une entité qui surcharge `available` doit appeler `super().available`
- **Séries since1h** : l'endpoint renvoie des listes (une valeur par minute sur la dernière heure). Seule la dernière valeur est gardée : `hyg` → `coordinator.data["humidity"]`, `res_ch` / `res_ecs` (`RESISTANCE_KEYS`) → `coordinator.data["resistances"]` (booléens, clé absente si la série est absente ou vide)
- **Sources d'énergie** : les clés `source/source_bt/{pac,res}` et `source/source_ecs/{pac,res}` de settings (`SOURCE`) donnent un switch et un binary_sensor chacune, créés seulement si la clé est présente. Pas d'exclusion entre elles : PAC et appoint peuvent être actifs ensemble
- **Zones secondaires** (`zone.py`) : `coordinator.data["config"]["zones"]` liste les zones (`z1` à `z10`) ayant à la fois `t_int_zN` (dashboard) et `consigne_zN/cons_normal_zN` (settings). Le mode est réparti sur trois booléens `mode_zone/{automatique,normal,reduit}_zone/zN`, à envoyer ensemble, tous vrais en automatique. Marche/arrêt : `auth_zone/aut_ch_zone/zN`, envoyé avec le mode (zone arrêtée = trois booléens faux et `cons_dir_zN` à 0). Clés confirmées par les logs de l'issue #26, sauf `auth_zone/aut_raf_zone/zN`, déduite et utilisée seulement si elle est présente. Les entités passent par `async_add_zone_entities()`, qui ajoute aussi les zones détectées après le démarrage
- **Scènes** (`scene_restore.py`) : une scène envoie marche/arrêt, consigne puis mode, et rétablit tous les thermostats en parallèle. `SceneMixin` lit le contenu de la scène, reconnue à son contexte, et attribue chaque commande à la scène une seule fois (un script garde le même contexte après la scène). La consigne va ainsi directement au mode de la scène ; une zone attend que le thermostat principal ait mis son circuit en marche, et n'est pas arrêtée si elle était « off » faute d'alimentation. Tout thermostat dont la consigne dépend du mode doit l'utiliser
- **Commandes** : les entités passent par `VivrecoBaseEntity._send_command()`, qui applique aussitôt les valeurs acceptées (`coordinator.apply_accepted()`, la relecture peut être différée de 10 s), puis demande une relecture allégée (`async_refresh_after_command()` : dashboard et réglages seuls, sauf si la dernière lecture complète date de plus d'un cycle). Une lecture commencée avant la commande ne les annule pas (`_with_accepted`). N'envoyer que ce qui change, jamais tous les réglages ; les clés qui accompagnent la clé principale passent par `_known_values()`, qui retire celles que la PAC n'expose pas (cf. #13)
- **Accès au coordinateur** : `entry.runtime_data` (type `VivrecoConfigEntry`), et le client par `coordinator.api`
- **Diagnostics** (`diagnostics.py`) : `coordinator.data` passé par `api.redact_data()`. Toute nouvelle donnée ajoutée doit y passer
- **Plusieurs PAC** : le config flow enregistre le choix dans `entry.data["hp_id"]` ; clé absente = première PAC du compte
- **Ancienne régulation Comfile (écran bleu)** : détectée via `is_legacy_energy_format()` (seul `tableValues.gene` est renvoyé) → `coordinator.data["legacy"] = True`, capteurs dédiés et suppression des entités orphelines (usage, COP)
- **Compatibilité HA** : climate et water_heater implémentent `native_current_temperature` / `native_target_temperature` / `_attr_native_temperature_unit` (HA 2026.11+) et gardent des alias vers les anciens noms pour les versions antérieures

## Commandes de développement

### Validation

```bash
# Validation HACS (GitHub Action)
# Voir .github/workflows/validate.yml

# Validation hassfest (GitHub Action)
# Voir .github/workflows/hassfest.yaml
```

### Tests

```bash
venv/bin/python -m pytest -q
```

Les mocks d'API sont dans `tests/conftest.py`, `tests/test_coordinator.py` et `tests/test_legacy.py` : toute nouvelle méthode appelée par le coordinateur doit y être ajoutée (sinon `MagicMock can't be used in 'await' expression`).

### Test manuel

```bash
# Installation dans Home Assistant
cp -r custom_components/hass_vivreco_pac /path/to/homeassistant/custom_components/

# Redémarrer Home Assistant pour charger l'intégration
```

## API Vivreco

### Endpoints utilisés

- **Login** : `POST /api/v1/herja/login` (Basic Auth)
- **User info** : `GET /api/v1/herja/user/me` (récupère hp_id)
- **Chart data** : `GET /api/v1/charts/{hp_id}/dashboard` (températures, états)
- **Chart since1h** : `GET /api/v1/charts/{hp_id}/data/since1h` (humidité, résistances `res_ch` / `res_ecs`)
- **Usage** : `GET /api/v1/charts/{hp_id}/usage` (répartition d'usage, taux de connexion)
- **Energy data** : `GET /api/v1/commands/{hp_id}/values/energy_meters` (consommation)
- **Settings** : `GET /api/v1/commands/{hp_id}/values/customer_settings` (configuration, modes, consignes, sources d'énergie, version)
- **Heatpump** : `GET /api/v1/sveith/heatpump/{hp_id}` (statut connexion/alarmes dans `data.status`)
- **Command** : `POST /api/v1/commands/{hp_id}/command` (envoi de commandes)

### Format des commandes

```python
{
    "group": "customer_settings",
    "values": {
        "auth_p/etat_glob/aut_ch": True,
        "mode_zone_p/ambiance": "confort"
    },
    "version": "1.2.3"  # Version récupérée depuis settings
}
```

## Constantes importantes

- **SENSORS** : Définit les capteurs de température avec leurs dépendances (requires: "ch", "ecs", etc.)
- **MODE** : Mapping des clés API vers les modes de fonctionnement (mode_ch, mode_ecs, etc.)
- **SOURCE** : Mapping des clés `source/…` de settings vers les sources d'énergie (source_bt_pac, source_bt_res, source_ecs_pac, source_ecs_res)
- **RESISTANCE_KEYS** : Séries since1h des résistances électriques (res_ch, res_ecs)
- **CHAUFFAGE_SETPOINTS** : Consignes de température pour chaque preset (confort, normal, réduit, hg)
- **ECS_SETPOINTS** : Consignes pour l'eau chaude sanitaire
- **MODE_AMBIANCE_ZONE_PRINCIPALE** : Presets disponibles pour le chauffage
- **MODE_AMBIANCE_ECS** : Presets disponibles pour l'ECS
- **HEATPUMP_STATUS** : Codes de statut de l'endpoint heatpump → options du capteur de statut

## Traductions

Les fichiers de traduction se trouvent dans `custom_components/hass_vivreco_pac/translations/` :
- fr.json (français)
- en.json (anglais)

Utiliser `translation_key` dans les entités pour référencer les traductions.

Les icônes par état sont déclarées dans `icons.json` (par `translation_key`), à préférer à une propriété `icon` dans le code.

## Platformes disponibles

1. **climate** : Contrôle chauffage/rafraîchissement avec presets
2. **water_heater** : Contrôle du ballon d'eau chaude
3. **sensor** : Températures (t_ext, t_int, t_ecs, consignes), énergie, COP, usage, humidité, taux de connexion, statut (diagnostic)
4. **binary_sensor** : États on/off (compresseur, résistances chauffage/ECS, modes actifs, sources d'énergie) + diagnostic connexion et alarme
5. **switch** : Activation/désactivation des modes (ch, raf, ecs, app_elec) et des sources d'énergie (PAC / appoint, par circuit)
6. **number** : Réglage des consignes de température
7. **select** : Sélection des presets (ambiance zone principale, mode ECS)
