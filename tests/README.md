# Tests Vivreco PAC

Tests unitaires pour l'intégration Home Assistant Vivreco PAC.

## Installation des dépendances

```bash
pip install -r requirements_test.txt
```

## Lancer les tests

### Tous les tests
```bash
pytest
```

### Tests spécifiques
```bash
# Tests de l'API
pytest tests/test_api.py

# Tests du coordinateur
pytest tests/test_coordinator.py

# Tests du config flow
pytest tests/test_config_flow.py

# Tests du chauffe-eau (ballon ECS)
pytest tests/test_water_heater.py

# Tests des résistances et des sources d'énergie
pytest tests/test_resistances_sources.py
```

### Avec couverture
```bash
pytest --cov=custom_components.hass_vivreco_pac --cov-report=html
```

### Mode verbose
```bash
pytest -v
```

## Structure des tests

- `conftest.py` : Fixtures communes (hass, mocks API, etc.)
- `test_api.py` : Tests du client API (login, fetch_hp_id, get_data, send_command)
- `test_coordinator.py` : Tests du coordinateur (update_data, parsing, config detection)
- `test_config_flow.py` : Tests du flux de configuration et d'options
- `test_commands.py` : Commandes enchaînées sans attendre la relecture
- `test_scenes.py` : Thermostats rétablis par les scènes Home Assistant
- `test_zones.py` : Zones de chauffage secondaires (détection, états, commandes)
- `test_integration.py` : Tests de bout en bout (vrai Home Assistant, faux serveur Vivreco) : token expiré, pannes, réauthentification, logs sans secret
- `test_water_heater.py` : Tests du chauffe-eau (modes ECS et consignes)
- `test_legacy.py` : Tests de l'ancienne régulation Comfile (écran bleu)
- `test_resistances_sources.py` : Tests des résistances électriques (since1h) et des sources d'énergie (settings : switches, binary sensors, commandes)

## Coverage

Les tests couvrent :
- ✅ Client API (login, erreurs réseau, 401, commandes)
- ✅ Coordinateur (parsing des données, détection config, gestion erreurs)
- ✅ Config flow (validation credentials, options flow)
- ✅ Résistances électriques et sources d'énergie (entités, états, commandes)
- ✅ Gestion des erreurs et cas limites
