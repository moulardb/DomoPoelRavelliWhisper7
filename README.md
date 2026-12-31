# DomoPoelRavelliWhisper7

Domotisation locale d’un poêle à granulés Ravelli Whisper 7 avec module Smart Wi‑Fi/WiNET **model 8 — KTR-AIR BLDC**, firmware 0.51.

Le projet fournit un collecteur Docker, une base SQLite, une API authentifiée, une interface web responsive, des plages de chauffage et des alertes Android via ntfy. **Le pilotage est désactivé par défaut.**

## Architecture

- `collector` : interroge le module selon l’intervalle configuré dans SQLite (**30 s par défaut**, de **1 à 60 s**), enregistre les mesures et détecte les alarmes.
- `api` : expose l’interface web, l’état, l’historique, les alarmes, les commandes et les programmes.
- `ntfy` : serveur de notifications privé pour l’application Android.
- SQLite en mode WAL, partagé par `collector` et `api` sur le volume `domopoel-data`.

Le collecteur est le seul composant qui communique avec le poêle. L’API dépose les consignes dans SQLite ; le collecteur les exécute lors d’un passage suivant.

## Démarrage en lecture seule

```bash
cp .env.example .env
python3 -c 'import secrets; print("API_TOKEN=" + secrets.token_urlsafe(32)); print("WEB_PASSWORD=" + secrets.token_urlsafe(32))'
```

Dans `.env`, renseigner :

- `STOVE_HOST` avec l’adresse IP du module ;
- `API_TOKEN` et `WEB_PASSWORD` avec les deux secrets générés ;
- `NTFY_TOPIC` avec un nom de topic long et non devinable.

Puis :

```bash
docker compose up -d --build
docker compose ps
```

Ouvrir `http://127.0.0.1:8080/` avec l’utilisateur `admin` et le mot de passe `WEB_PASSWORD`.

L’API, l’interface web et ntfy sont publiés sur `127.0.0.1` par défaut. Ne pas les exposer directement sur Internet.

Vérifier la collecte :

```bash
curl -sS -H "Authorization: Bearer VOTRE_TOKEN" \
  http://127.0.0.1:8080/api/v1/state
```

Pour une collecte ponctuelle sans Docker :

```bash
DOMOPOEL_MODE=once \
STOVE_HOST=192.168.1.XX \
DB_PATH=/tmp/domopoel.db \
API_TOKEN=local-test \
python3 -m app
```

## Configuration

| Variable | Défaut | Rôle |
|---|---:|---|
| `STOVE_HOST` | `127.0.0.1` | IP ou nom d’hôte du module, sans schéma ni chemin |
| `REQUEST_TIMEOUT` | `5` | Timeout HTTP en secondes |
| `API_TOKEN` | obligatoire | Token Bearer de l’API |
| `WEB_PASSWORD` | obligatoire | Mot de passe Basic de l’interface web, utilisateur `admin` |
| `ALLOW_WRITES` | `false` | Autorise les écritures de consigne et ON/OFF |
| `SCHEDULER_ENABLED` | `false` | Active l’application des plages horaires |
| `TZ` | `Europe/Paris` | Fuseau des programmes et des périodes |
| `BIND_ADDRESS` | `127.0.0.1` | Adresse hôte sur laquelle publier API et ntfy |
| `NTFY_TOKEN` | vide | Token de publication du collecteur |

L’intervalle d’actualisation n’est **plus une variable Docker**. Il est stocké dans SQLite (table `settings`, clé `poll_interval_seconds`) : **30 s par défaut**, avec des bornes **1–60 s**. Il se modifie dans l’onglet **Configuration** ; le collecteur le relit à chaque cycle et l’interface reprogramme son minuteur. La valeur est affichée dans le pied de page. L’ancienne variable `POLL_INTERVAL` est ignorée.

Les consignes sont fixées par les constantes Python `SETPOINT_MIN = 5` et `SETPOINT_MAX = 28` dans [`app/config.py`](app/config.py). Il n’existe **plus de variables Docker correspondantes**. Les anciennes variables d’environnement `SETPOINT_MIN` et `SETPOINT_MAX` sont ignorées : elles ne peuvent ni élargir ni réduire cette plage de sécurité.

Le delta ON/OFF n’est **pas une variable Docker** : il est lu dans le **registre 9 du poêle**, confirmé comme delta en °C sur l’installation de référence. Une valeur absente ou hors **0,5–10 °C** désactive ON, sans empêcher OFF. L’ancienne variable `THERMOSTAT_DELTA` est ignorée.

## API

Toutes les routes API sauf `/api/v1/health` acceptent au choix le token Bearer existant ou l’authentification Basic (`admin` / `WEB_PASSWORD`) :

```text
Authorization: Bearer VOTRE_TOKEN
```

L’interface `/` et ses ressources statiques exigent exclusivement l’authentification Basic.

Les POST `/api/v1` exigent `Content-Type: application/json`. Les écritures Basic exigent une origine identique à l’interface (`Origin` correspondant à `Host`, ou `Sec-Fetch-Site: same-origin`) ; les origines croisées sont refusées avec `403 cross_origin_write_refused`. Les clients Bearer sans en-tête `Origin` restent compatibles pour les scripts. `POST /api/v1/config` ne commande pas le poêle : il modifie uniquement le réglage SQLite et reste disponible avec `ALLOW_WRITES=false`, sous les mêmes contrôles d’authentification et d’origine.

| Méthode | Route | Rôle |
|---|---|---|
| `GET` | `/api/v1/state` | Dernière mesure |
| `GET` | `/api/v1/measurements?limit=100` | Dernières mesures, format historique compatible |
| `GET` | `/api/v1/measurements?period=day` | Mesures de la période `day`, `week`, `month` ou `year`, sans `raw_json` |
| `GET` | `/api/v1/measurements.csv?period=day` | Export CSV chronologique de la période sélectionnée |
| `GET` | `/api/v1/pellet-usage?season=2026` | Estimation des kg et sacs par mois et pour la saison 2026-2027 |
| `GET` | `/api/v1/thermostat` | Automatisme, état du poêle et code du registre 2, delta, seuil et dernière commande |
| `POST` | `/api/v1/thermostat` | Arme ON ou désactive et arrête OFF avec `{ "enabled": true/false }` |
| `GET` | `/api/v1/stove-config` | Paramètres du poêle documentés, en consultation seule |
| `GET` | `/api/v1/alarms?active=true` | Alarmes actives ou historique |
| `GET` | `/api/v1/commands?limit=100` | Commandes et leur résultat |
| `POST` | `/api/v1/setpoint` | Dépose une consigne |
| `GET` | `/api/v1/schedules` | Liste les programmes |
| `POST` | `/api/v1/schedules` | Crée un programme |
| `DELETE` | `/api/v1/schedules/ID` | Supprime un programme |
| `GET` | `/api/v1/config` | Bornes, sécurités et intervalle d’actualisation |
| `POST` | `/api/v1/config` | Modifie `poll_interval_seconds` dans SQLite, avec validation 1–60 |

Avec `period`, la borne `start` est incluse et `end` exclue, toutes les mesures de la période sont retournées et `limit` est ignoré. Sans `period`, le comportement historique par `limit` est conservé.

### Export CSV

Le bouton **Exporter CSV** de l’onglet **Historique** télécharge `/api/v1/measurements.csv?period=day` avec la période sélectionnée (`day`, `week`, `month` ou `year`, `day` par défaut). Le fichier est encodé en UTF-8 avec BOM pour Excel, utilise des virgules et présente les mesures dans l’ordre chronologique. Il contient `id`, `captured_at`, `ambient_temperature`, `setpoint`, `status_code`, `status`, `power`, `alarm_code`, `alarm_text` et `flame`, sans `raw_json`. Une période vide produit un fichier avec les seuls en-têtes. La route est authentifiée comme les autres routes API.

Exemple de consigne, uniquement si `ALLOW_WRITES=true` :

```bash
curl -sS -X POST \
  -H "Authorization: Bearer VOTRE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"temperature":21}' \
  http://127.0.0.1:8080/api/v1/setpoint
```

La réponse `202` signifie que la commande est en attente, pas que le poêle l’a déjà appliquée. Consulter `/api/v1/commands` pour connaître le résultat.

## Interface web

La page `/` affiche un état global (`OK` si la mesure et les alarmes sont accessibles et qu’aucune alarme n’est active, `KO` sinon), la température ambiante, la consigne, la dernière mesure et les alarmes actives. Une flamme indique le fonctionnement du poêle ; une icône d’alarme la remplace et reste prioritaire lorsqu’une alarme est active. Elle s’actualise selon l’intervalle configuré dans SQLite et affiche cet intervalle dans le pied de page. Le bloc de commande suit le bouton **Actualiser** et précède les températures ; l’état du poêle n’y est présenté qu’une fois. Sur petit écran, le titre, le statut et la déconnexion restent alignés sur une ligne, avec un bouton de déconnexion compact.

L’onglet **Historique** trace la température ambiante et la consigne avec un filtre calendaire : **journée par défaut**, semaine ISO, mois ou année, dans le fuseau `TZ`. L’onglet **Nombre de sacs** présente une estimation mensuelle et le total d’une saison de chauffe, du 1er septembre au 31 août. L’onglet **Configuration** règle l’actualisation et consulte les paramètres documentés du poêle sans les modifier. L’onglet **Planifications** permet de créer, consulter et supprimer des plages de consigne.

Dans la page **Tableau de bord uniquement**, l’interface affiche séparément **« État du poêle : … (code) »**, issu du dernier enregistrement du registre 2, et **« Automatisme : armé / non armé »**, issu de SQLite. Sans mesure, l’état du poêle est « indisponible » ; il n’est jamais déduit de la dernière commande. Le bouton dynamique propose **« Armer le démarrage auto »** uniquement si le poêle est `off`, l’automatisme est désarmé et les sécurités sont valides. Dans tous les autres cas, il propose **« Arrêter le poêle »**, y compris pendant une alarme ou sans delta, tant que `ALLOW_WRITES=true`. ON arme seulement l’automatisme avec le delta du registre 9, sans ordre d’allumage direct ; OFF désarme et demande l’arrêt. Ce contrôle est masqué avec les autres onglets.

Lorsque `ALLOW_WRITES=true`, les boutons `+` et `−` préparent une nouvelle consigne. Un clic sur **« Demander cette consigne »** la transmet immédiatement à l’API, **sans modale ni délai supplémentaire**, puis l’interface suit la commande dans `/api/v1/commands` : une réponse `202` est seulement une demande en attente, un envoi n’est annoncé qu’au statut `sending` et une application qu’au statut `applied`. Les commandes restent désactivées en cas d’alarme ou de mesure invalide, en plus des sécurités du collecteur.

L’utilisateur est toujours `admin` ; le mot de passe est lu depuis `WEB_PASSWORD`. Le bouton **Déconnexion** change le realm Basic pour demander une nouvelle authentification et affiche `/logged-out`. Selon le navigateur, fermer l’onglet reste nécessaire pour effacer les identifiants Basic mis en cache. L’interface utilise uniquement des fichiers locaux, sans CDN ni dépendance JavaScript, et adapte son affichage aux écrans mobiles.

Basic ne chiffre pas les identifiants : utiliser l’interface uniquement en local ou dans un tunnel privé chiffré comme Tailscale. Ne pas ouvrir de redirection de port sur la box. Le détail de l’audit et les risques résiduels sont documentés dans [docs/security-audit.md](docs/security-audit.md).

## Rétention de l’historique

**Sauvegarder le volume `domopoel-data` avant la première consolidation** : les anciens points non conservés sont supprimés définitivement.

Après une collecte réussie, le collecteur exécute au maximum une consolidation par jour local :

- le **jour courant conserve toutes les mesures** ;
- pour chaque jour terminé, seule la **dernière mesure de chaque tranche de 5 minutes** est conservée, dans le fuseau `TZ` ;
- les alarmes, commandes et planifications ne sont pas purgées ;
- avec la collecte par défaut toutes les 30 secondes, les jours terminés utilisent environ **10 fois moins de points**.

Il s’agit du dernier point de la tranche, pas d’une moyenne : de brèves variations peuvent donc disparaître des mesures anciennes, tandis que les événements d’alarme restent dans leur table dédiée. Le mode `api` seul ne consolide rien ; le service `collector` doit tourner.

SQLite utilise `auto_vacuum=FULL` et un `wal_checkpoint(TRUNCATE)` après chaque consolidation pour compacter le fichier et vider le WAL. Une base existante est migrée une fois au démarrage : cette opération peut prendre du temps, verrouiller brièvement la base et nécessite de l’espace libre temporaire. Les démarrages suivants ne répètent pas cette migration.

## Estimation théorique des sacs

L’onglet **Nombre de sacs** et `GET /api/v1/pellet-usage?season=2026` estiment la consommation à partir des mesures SQLite, sans écrire dans le poêle. Il ne s’agit **pas d’une mesure de granulés** : les sacs réellement ajoutés sont notés manuellement et ne sont ni détectés ni déduits automatiquement. L’interface affiche cet avertissement.

Hypothèses fixées dans [`app/pellets.py`](app/pellets.py) :

- un sac théorique pèse **15 kg** ;
- une saison commence le **1er septembre** et se termine le **31 août** ; `season=2026` désigne donc la saison **2026-2027** ;
- les mois sont calculés dans le fuseau `TZ` et un intervalle traversant minuit est réparti entre les deux mois ;
- seuls les états `ignition`, `flame_present` et `working` sont comptés, sans alarme active ; arrêt, attente, éco-stop, nettoyage final et états inconnus sont exclus ;
- la consommation suit une **interpolation linéaire théorique**, et non une courbe constructeur par niveau :

| Niveau de puissance | 1 | 2 | 3 | 4 | 5 |
|---|---:|---:|---:|---:|---:|
| kg/h estimés | 0,94 | 1,0775 | 1,215 | 1,3525 | 1,49 |

Ces bornes de 0,94 à 1,49 kg/h viennent de la [fiche officielle du Whisper 7](https://fra.ravelligroup.it/produit/whisper-7/) et de son [manuel](https://fra.ravelligroup.it/wp-content/uploads/01_product_documents/Whisper%207%20(10004CR01)/5.1-Manuale_Whisper_7_FR.pdf). Ravelli précise que les valeurs sont indicatives et varient notamment avec les granulés utilisés.

Chaque mesure est appliquée jusqu’à la suivante, avec un intervalle limité au mois, à la saison et à l’instant présent. L’intervalle compté est plafonné à **5 minutes**, ou à deux fois l’intervalle d’actualisation configuré si cette valeur est plus grande. Au-delà, l’excédent est placé dans `unestimated_seconds` au lieu d’être inventé. Une puissance absente ou hors niveaux 1–5 est également signalée dans `unestimated_seconds` et exclue des kg et sacs estimés.

La rétention quotidienne conserve un point toutes les 5 minutes pour les jours terminés : le calcul reste compatible avec ces points, mais l’estimation des jours anciens est moins précise que celle du jour courant. Les valeurs affichées sont arrondies ; l’API conserve aussi les secondes estimées et non estimées pour rendre les limites visibles.

## Thermostat ON/OFF et configuration du poêle

**`key=022&status=1` est une commande de démarrage physique**, pas seulement un drapeau logiciel. La commande ON de l’API ne l’envoie **jamais**, même si le seuil est déjà franchi : elle arme seulement un automatisme persistant dans SQLite. Seul un cycle automatique ultérieur peut demander le démarrage, si toutes les conditions suivantes sont réunies lors d’une nouvelle lecture :

- `ALLOW_WRITES=true` et delta du **registre 9** lisible entre **0,5 et 10 °C** ;
- température ambiante strictement inférieure à **consigne − delta du registre 9** ;
- état du poêle exactement `off` (`0`), registre d’alarme lisible et aucune alarme active ;
- température et consigne disponibles, avec une consigne dans la plage de sécurité **5–28 °C**.

L’état armé est enregistré dans SQLite dès l’acceptation de la commande ON. Le passage qui traite cet ON se termine sans écriture au poêle ; au passage suivant, la régulation évalue le seuil et gère elle-même l’allumage si nécessaire. Après un démarrage automatique confirmé, un **verrou persistant anti-double-démarrage** empêche toute nouvelle commande tant que le module reste dans l’état `off` : une confirmation HTTP ne prouve pas que le poêle a déjà changé d’état. Ce verrou est levé lorsque l’état lu n’est plus `off`, puis OFF ou une nouvelle activation ON après OFF le réinitialise. Le delta est lu dans le **registre 9**, dont le rôle a été confirmé sur l’installation de référence ; cette correspondance doit être revérifiée après un changement de module ou de firmware.

OFF désactive d’abord l’automatisme dans la même transaction SQLite que la création de la commande, puis envoie **`key=022&status=0` dans tous les cas** : poêle déjà arrêté ou en fonctionnement, sous le seuil ou pendant une alarme, y compris si la relecture précédant l’écriture échoue. OFF annule un ON encore en attente et reste accepté même si un démarrage automatique est en cours ; la fin de cette écriture ne peut pas réactiver l’automatisme. L’arrêt physique est traité par le collecteur au passage suivant. Une alarme, une lecture invalide, une coupure de collecte ou une écriture non confirmée **désarme l’automatisme** ; aucune répétition automatique n’est faite après un résultat incertain. Une commande interrompue pendant `sending` désarme également l’automatisme au redémarrage.

L’interface utilise un bouton dynamique unique dans le seul onglet **Tableau de bord**, sans dialogue de confirmation. L’état physique affiché provient de la dernière mesure collectée, actualisée selon l’intervalle configuré, et ne sert pas à armer implicitement l’automatisme. Le libellé et la commande envoyée sont synchronisés : « Armer le démarrage auto » n’est proposé que depuis l’état `off` avec un automatisme désarmé et des lectures valides ; tous les autres cas laissent **OFF** disponible. Les validations de l’API et du collecteur restent applicables, y compris pendant une alarme.

L’onglet **Configuration** contient le réglage d’actualisation modifiable et les registres du poêle en **lecture seule**. `GET /api/v1/stove-config` reste en lecture seule. Le collecteur enregistre des instantanés assainis des catégories **2** et **6** dans SQLite ; l’API ne contacte pas le poêle. Sont notamment affichés l’état, l’alarme, la température, le **delta du registre 9**, la consigne, la puissance, l’extracteur brut, l’horloge si présente, la configuration `175` et les ventilateurs documentés. Le rôle de `187`/`188` dépend de `175` et est affiché avec cette réserve. Les registres inconnus restent des valeurs brutes pour la rétro-ingénierie.

La **vitesse de descente des granulés / vis sans fin** n’est pas documentée pour ce modèle 8 : l’interface le signale au lieu d’inventer une valeur. Le registre `74` / catégorie 11 n’est pas utilisé. Les instantanés excluent SSID, noms, identifiants réseau et autres champs non nécessaires.

## Plan de chauffage

Exemple : 21 °C du lundi au vendredi, de 06:30 à 08:00 :

```bash
curl -sS -X POST \
  -H "Authorization: Bearer VOTRE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Matin","weekdays":[1,2,3,4,5],"start":"06:30","end":"08:00","temperature":21,"priority":10}' \
  http://127.0.0.1:8080/api/v1/schedules
```

Règles :

- jours ISO : `1` = lundi, `7` = dimanche ;
- heure de fin exclue et obligatoirement postérieure à l’heure de début ;
- pas de plage traversant minuit dans ce MVP ;
- en cas de chevauchement, la priorité la plus élevée gagne ;
- une plage n’est appliquée qu’à son activation ou si sa consigne change ;
- hors plage, aucune commande n’est envoyée ;
- le planificateur ne commande ni allumage ni extinction ; seul le thermostat ON/OFF dédié peut le faire selon les règles ci-dessus.

Les programmes peuvent être créés en lecture seule. Leur application exige à la fois `ALLOW_WRITES=true` et `SCHEDULER_ENABLED=true`.

## Activer le pilotage

Après validation de la collecte et des valeurs affichées :

```text
ALLOW_WRITES=true
SCHEDULER_ENABLED=false
```

Redémarrer le collecteur, tester une seule consigne manuelle, puis activer le planificateur si nécessaire :

```bash
docker compose up -d --force-recreate collector
```

Sécurités implémentées :

- écritures et planificateur désactivés par défaut ;
- registre de consigne limité à `50` ; commande marche/arrêt limitée à `key=022` avec une valeur booléenne ;
- ON arme sans ordre d’allumage direct ; ON est refusé si le delta du registre 9 est absent ou invalide, sans seuil valide ou pendant une alarme ; OFF envoie l’arrêt dans tous les cas ;
- plage logicielle imposée de 5 à 28 °C, vérifiée dans l’API et dans le collecteur ;
- relecture de l’état immédiatement avant chaque écriture ;
- refus de ON si le registre d’alarme est absent, si une alarme est présente ou si l’état est inconnu ;
- désarmement de l’automatisme après erreur, coupure ou résultat incertain ;
- pas de redirection HTTP ;
- aucune répétition automatique après un échec ou une interruption ;
- statut `unknown` lorsqu’une écriture n’a pas été confirmée.

Un poêle à granulés est un appareil de combustion. Ne pas l’allumer à distance sans vérifier que la pièce et l’installation sont sûres. Les sécurités propres au poêle restent prioritaires.

## Notifications Android

Le serveur ntfy est configuré avec `deny-all` : il faut créer des utilisateurs et leurs droits avant usage.

```bash
docker compose exec -it ntfy ntfy user add --role=admin admin
docker compose exec -it ntfy ntfy user add collector
docker compose exec ntfy ntfy access collector domopoel-alerts write-only
docker compose exec ntfy ntfy token add collector
```

Copier le token affiché dans `NTFY_TOKEN` du fichier `.env`, puis :

```bash
docker compose up -d --force-recreate collector
```

Pour le téléphone :

```bash
docker compose exec -it ntfy ntfy user add android
docker compose exec ntfy ntfy access android domopoel-alerts read-only
```

Dans l’application Android ntfy, ajouter le serveur `http://ADRESSE_DU_SERVEUR:8081`, se connecter avec l’utilisateur `android`, puis s’abonner au topic `domopoel-alerts`.

Pour un accès hors domicile, utiliser Tailscale sur le serveur et le téléphone. Renseigner `BIND_ADDRESS` avec l’adresse Tailscale du serveur et `NTFY_EXTERNAL_URL` avec l’URL Tailscale correspondante. Ne pas ouvrir de redirection de port sur la box.

## CI et Docker Hub

`.github/workflows/ci.yml` exécute les tests et build les images `linux/amd64` et `linux/arm64`.

La publication utilise :

- le secret GitHub `DOCKERHUB_TOKEN` ;
- la variable GitHub `DOCKERHUB_USERNAME` ;
- le dépôt Docker Hub `USERNAME/domopoel`.

Les pull requests build sans publier. La publication a lieu sur `main` et sur les tags `v*`.

Pour utiliser l’image publiée au lieu du build local, définir `DOMOPOEL_IMAGE=USERNAME/domopoel:main` dans `.env`, puis exécuter `docker compose pull` avant `docker compose up -d`.

## Tests

Aucun package Python tiers n’est nécessaire :

```bash
python3 -m unittest discover -s tests -v
```

Les tests utilisent les réponses anonymisées du module et un faux serveur HTTP. Ils ne contactent pas le poêle.

## Limites du MVP

- compatible uniquement avec `model 8` ;
- estimation des sacs théorique, sans mesure du niveau de trémie ni comptage automatique des sacs réels ;
- pas d’écriture des six programmes internes du module ;
- registres non documentés ignorés ;
- alarme et flamme à considérer avec les réserves indiquées dans [docs/module-model8.md](docs/module-model8.md).
