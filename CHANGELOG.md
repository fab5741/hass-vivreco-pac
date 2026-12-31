# Changelog

Toutes les modifications notables de ce projet seront documentées dans ce fichier.

Le format est basé sur [Keep a Changelog](https://keepachangelog.com/fr/1.0.0/),
et ce projet adhère au [Semantic Versioning](https://semver.org/lang/fr/).

## [2.5.0] - 2026-12-31

### Ajouté
- Zones de chauffage secondaires (« Zone 1 », etc.), détectées automatiquement : thermostat avec marche/arrêt, température mesurée, consigne en cours, consignes Normal et Réduit. Le sélecteur de mode, en double avec le thermostat, est désactivé par défaut. (#26)
- Thermostat principal : action en cours (chauffe, rafraîchit, dégivre, au repos), et services `climate.turn_on` / `climate.turn_off`. Rallumer reprend le dernier mode utilisé
- Capteur « COP du mois »
- Bouton « Télécharger les diagnostics », sans donnée sensible, à joindre à une issue
- Compte avec plusieurs PAC : le choix est proposé à l'ajout de l'intégration. Une installation existante garde la première et le signale dans les logs

### Modifié
- ⚠️ Home Assistant 2026.2 ou plus récent est demandé par HACS
- ⚠️ **Le capteur COP n'affiche plus que celui du jour** : il est « Inconnu » tant que la PAC n'a pas de COP du jour. Il affichait alors celui du mois, sans le dire
- Les données facultatives sont lues en même temps, et une commande ne relit que les états et les réglages
- Un appel à Vivreco est abandonné après 30 secondes, au lieu de 5 minutes
- Thermostat principal : le mode « auto » peut être choisi, comme dans le sélecteur de mode. Y changer la consigne affiche maintenant une erreur, au lieu d'être ignoré : la PAC la choisit selon son programme

### Corrigé
- Scènes Home Assistant : la consigne d'un thermostat est rétablie dans le mode de la scène. Auparavant, celle du mode alors actif était modifiée, et une scène enregistrée en mode « auto » échouait
- Changer de mode puis de consigne en quelques secondes, dans un script par exemple, ne modifie plus la consigne de l'ancien mode (thermostat et chauffe-eau)
- Mot de passe refusé par Vivreco (réponse 403) : Home Assistant le signale et propose de le ressaisir, au lieu d'annoncer une panne
- Allumer un interrupteur (chauffage, ECS, source d'énergie…) n'envoie que ce réglage. Auparavant, tous les réglages étaient renvoyés, ce qui pouvait annuler un changement fait sur le site ou l'application Vivreco
- PAC sans rafraîchissement : le réglage du rafraîchissement, qu'elle ne connaît pas, ne lui est plus envoyé. C'est une cause possible de l'erreur 400 à l'activation du chauffage (#13)
- Thermostat principal : `hvac_mode` donné avec la consigne (`climate.set_temperature`) n'est plus ignoré
- Consommations et durées : changer l'unité convertit maintenant la valeur
- Les consignes ECS passent en « Indisponible » comme les autres quand la PAC est déconnectée ou l'API en panne
- Une ligne incomplète dans la répartition d'usage ne rend plus toutes les entités indisponibles
- Un état de PAC inconnu affiche « Inconnu » et est signalé dans les logs, au lieu de figer le capteur

## [2.4.0] - 2026-12-22

### Modifié
- ⚠️ **L'état du chauffe-eau est maintenant le mode ECS** (`hg`, `reduit`, `normal`, `auto`), ou `off` si l'ECS est désactivée. Il valait `on`, `idle` ou `off`. Adaptez les automatisations qui testent `on` ou `idle` : la chauffe en cours est visible dans le capteur « État » (valeur `ecs`)
- Chauffe-eau en mode « auto » : la consigne affichée est celle qu'applique la PAC. Elle n'est plus modifiable dans ce mode ; auparavant, celle du mode « normal » était modifiée sans le dire
- **Une commande qui échoue affiche maintenant une erreur** dans Home Assistant, au lieu d'être ignorée. Dans un script ou une automatisation, cette erreur arrête les actions suivantes, sauf avec `continue_on_error: true`
- Quand l'API Vivreco est en panne, les entités passent en « Indisponible ». Si seuls l'énergie, l'usage, l'historique d'une heure ou le statut manquent, les autres entités continuent de fonctionner

### Ajouté
- Si Vivreco refuse le mot de passe, Home Assistant propose de le ressaisir, sans supprimer l'intégration
- Une commande refusée par Vivreco est expliquée dans les logs : réponse du serveur, version et ancienneté des paramètres, clés inconnues de la PAC (#13)

### Corrigé
- Token expiré : l'intégration se reconnecte et réessaie aussitôt. Auparavant, un cycle de données ou une commande était perdu
- À la configuration, une panne du serveur Vivreco n'est plus présentée comme une erreur d'identifiants
- Plusieurs entités (dont le climate) plantaient quand les paramètres n'avaient pas pu être lus
- Chauffe-eau : traductions anglaises manquantes
- Chauffe-eau : choisir le mode « auto » ne provoque plus d'erreur (`KeyError`)
- Chauffe-eau : la consigne et ses limites suivent le mode ECS actif. Auparavant, l'entité affichait et modifiait toujours la consigne du mode « normal »
- Chauffe-eau : changer de mode n'envoie plus de consigne. Si celle du mode choisi était absente des paramètres, la valeur minimale était envoyée à sa place
- `aiohttp` n'est plus déclaré dans le manifest : il est fourni par Home Assistant, et hassfest refuse désormais cette déclaration

### Sécurité
- Le token de connexion n'est plus écrit dans les logs de débogage. L'email, le mot de passe et l'identifiant de la PAC y sont masqués. Si vous avez publié des logs de débogage d'une version antérieure, supprimez-les

### Tests & CI
- Les validations hassfest et HACS ne sont plus exposées à la désactivation automatique de GitHub : leur exécution planifiée est dans un workflow séparé
- Les tests utilisent les contraintes de dépendances de Home Assistant (`habluetooth` 10 faisait échouer tous les tests sur Python 3.14)

## [2.3.5] - 2026-12-18

### Ajouté
- Capteurs binaires « Marche résistance chauffage » et « Marche résistance ECS », alimentés par la dernière valeur de `res_ch` / `res_ecs` de l'endpoint `/charts/{hp_id}/data/since1h`
- Sources d'énergie par circuit (chauffage et ECS : PAC et appoint électrique), en switch et en capteur binaire, alimentées par les clés `source/…` de `customer_settings`. Les deux sources d'un même circuit peuvent être actives en même temps, comme sur Vivreco WebControl

### Tests & CI
- Tests des résistances (extraction de la dernière valeur, réponses vides ou incomplètes) et des sources d'énergie (création des entités, état, commandes)

## [2.3.4] - 2026-12-15

### Ajouté
- Capteur de diagnostic « Statut » (connecté, déconnecté, alarme non-bloquante, alarme bloquante) avec icônes par état, alimenté par l'endpoint `/sveith/heatpump/{hp_id}`
- Capteurs binaires de diagnostic « Connexion » et « Alarme »

### Modifié
- Les entités passent en « Indisponible » quand la PAC est déconnectée du cloud Vivreco, au lieu d'afficher des valeurs périmées (sauf les entités de diagnostic de connexion)

### Corrigé
- Avertissements de dépréciation de Home Assistant 2026.11+ sur le climate et le chauffe-eau (`_attr_temperature_unit`, `current_temperature`, `target_temperature`, fin de support en 2027.11) : passage aux propriétés `native_*`, les anciens noms restant disponibles pour les versions antérieures de Home Assistant

## [2.3.3] - 2026-11-29

### Ajouté
- Prise en charge de l'ancienne régulation Comfile (écran bleu) : consommation totale (compatible tableau de bord Énergie), heures pleines, heures creuses, durée de fonctionnement et nombre de démarrages (#8, #17)

### Corrigé
- Sur l'ancienne régulation, le nombre de démarrages n'est plus affiché comme COP (#15)
- Les capteurs par usage et le COP, toujours « Inconnu » sur l'ancienne régulation, ne sont plus créés et les entités orphelines sont supprimées

### Tests & CI
- Tests compatibles avec les versions récentes de Home Assistant (2026.x) ; CI sur Python 3.13 et 3.14 (#18)

Merci à @jvatry pour ces contributions !

## [2.3] - 2026-02-03

- Récupération du capteur d'humidité intérieure
- Récupération du taux d'utilisation de la PAC
- Récupération du taux de connexion

## [2.2] - 2026-02-03

- Correction sur la récupération du COP

## [2.0.0] - 2026-01-31

### 🎉 Release majeure - Refactor complet "AI-Ready"

Cette version marque un refactor complet du plugin avec des standards professionnels,
une documentation exhaustive, et des outils modernes pour le développement.

### Ajouté

**Fonctionnalités:**
- Capteur COP (Coefficient de Performance) avec historique par période
- 4 capteurs de durée de fonctionnement (chauffage, ECS, rafraîchissement, autre)
- Validation des credentials lors de la configuration initiale
- Options Flow pour modifier les paramètres après installation
- Session aiohttp réutilisable (bonnes pratiques Home Assistant)

**Tests & Qualité:**
- 26 tests unitaires (API, Coordinateur, Config Flow)
- GitHub Actions pour tests automatiques (Python 3.11 & 3.12)
- GitHub Actions pour linting (Ruff, Black, isort)
- Pre-commit hooks pour validation automatique du code
- Configuration pytest centralisée dans pyproject.toml
- Couverture de code avec Codecov

**Documentation:**
- CHANGELOG.md complet avec historique des versions
- README.md enrichi avec badges, exemples Lovelace, guide développement
- CONTRIBUTING.md avec guide complet pour contributeurs
- CLAUDE.md pour développement assisté par IA
- Templates GitHub (Bug Report, Feature Request, Pull Request)
- Documentation de la structure du projet

**Configuration:**
- pyproject.toml pour Black, Ruff, isort, pytest
- .pre-commit-config.yaml avec hooks de validation
- requirements_test.txt avec dépendances de test

### Changé
- Amélioration majeure de la gestion d'erreurs (aiohttp.ClientError)
- Détection automatique des tokens expirés (HTTP 401)
- Logs optimisés (formatage %s au lieu de f-strings)
- Type hints complets sur switch.py et select.py

### Corrigé
- Issue #8: Parsing des capteurs d'énergie (tableau au lieu de dictionnaire)
- Bug ligne dupliquée dans VivrecoEcsConsignesNumber
- Valeurs par défaut config.get() (False au lieu de True)

### Infrastructure
- CI/CD complet avec 3 workflows GitHub Actions
- Standards de code appliqués (PEP 8, Black, Ruff)
- Documentation complète pour contributeurs
- Templates standardisés pour issues et PR

**Migration depuis 1.x:**
Aucune action requise. La migration est transparente.
Tous les capteurs existants continueront de fonctionner.
Les nouveaux capteurs (COP, durées) seront ajoutés automatiquement.

## [1.10] - 2026-01-31

### Ajouté
- Suite complète de 26 tests unitaires (API, Coordinateur, Config Flow)
- Fixtures pour mocker les réponses API
- Configuration pytest
- Documentation des tests dans tests/README.md

## [1.9] - 2026-01-31

### Ajouté
- Capteur COP (Coefficient de Performance) montrant l'efficacité de la PAC
- Attributs par période (jour, semaine, mois, année) pour le COP
- Device class POWER_FACTOR pour le capteur COP

### Changé
- Bump version manifest 1.8 → 1.9

## [1.8] - 2026-01-31

### Ajouté
- Options Flow permettant de modifier scan_interval sans reconfigurer
- Interface UI pour modifier les paramètres de l'intégration
- Traductions FR/EN pour le flux d'options

## [1.7] - 2026-01-31

### Corrigé
- Suppression de ligne dupliquée dans VivrecoEcsConsignesNumber (has_entity_name)

### Ajouté
- Validation des credentials lors de la configuration initiale
- Tentative de connexion API avant création de l'entrée
- Message d'erreur clair si identifiants invalides
- Traductions du message d'erreur (FR/EN)

## [1.6] - 2026-01-31

### Ajouté
- 4 nouveaux capteurs de durée de fonctionnement (ch, ecs, raf, other)
- Device class DURATION avec unité HOURS
- State class TOTAL_INCREASING pour cumul
- Récupération des timeValues depuis l'API

### Changé
- Utilisation d'une session aiohttp réutilisable (bonnes pratiques Home Assistant)
- Amélioration de la gestion d'erreurs (aiohttp.ClientError au lieu de Exception)
- Détection automatique des tokens expirés (code 401)
- Correction des logs (remplacement f-strings par formatage %s)

### Corrigé
- **Issue #8** : Capteurs d'énergie retournant N/A
  - Correction du parsing energyValues.total (tableau au lieu de dictionnaire)
  - Ajout de vérifications de type pour energy_data
  - Retour de None au lieu de "N/A" pour valeurs manquantes
  - Correction config.get() avec False par défaut

### Documentation
- Ajout de CLAUDE.md pour guider le développement avec Claude Code
- Documentation de l'architecture et des patterns
- Documentation des endpoints API

## [1.5 et antérieurs]

### Fonctionnalités existantes
- Intégration Home Assistant pour PAC Vivreco
- Entité Climate pour chauffage/rafraîchissement
- Entité Water Heater pour ballon ECS
- Capteurs de température (extérieure, intérieure, ECS)
- Binary sensors pour états (compresseur, modes)
- Switches pour activer/désactiver modes
- Numbers pour régler consignes de température
- Selects pour choisir modes (ambiance, ECS)
- Configuration via UI avec scan_interval personnalisable
- Support HACS
- Traductions FR/EN

---

## Types de changements

- `Ajouté` pour les nouvelles fonctionnalités
- `Changé` pour les modifications de fonctionnalités existantes
- `Déprécié` pour les fonctionnalités bientôt supprimées
- `Supprimé` pour les fonctionnalités supprimées
- `Corrigé` pour les corrections de bugs
- `Sécurité` pour les failles de sécurité
