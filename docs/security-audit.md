# Audit de sécurité — DomoPoel

## Périmètre

Revue du serveur HTTP, de l’interface web, du collecteur, du client Ravelli, de SQLite, des notifications et de la configuration Docker. Aucun essai d’écriture n’a été envoyé à un poêle réel pendant cette revue.

## Corrections apportées

### Plage de consigne

- La configuration autorisait auparavant des consignes jusqu’à 40 °C.
- La plage logicielle est définie par les constantes Python **`SETPOINT_MIN = 5`** et **`SETPOINT_MAX = 28`** dans `app/config.py`. Elle n’est plus configurable par des variables Docker.
- L’API refuse toute température hors de cette plage avant de créer une commande.
- Le collecteur revérifie la plage avant toute écriture, y compris pour une commande ou une ancienne planification déjà présente dans SQLite.
- Le client Ravelli refuse également tout registre autre que 50 et toute valeur hors de 5..28 °C avant d’émettre une requête HTTP.
- Le minimum de 5 °C est volontairement plus strict que la demande initiale de bloquer uniquement les valeurs négatives.
- Les anciennes variables d’environnement `SETPOINT_MIN` et `SETPOINT_MAX` sont ignorées. Elles ne peuvent ni élargir ni réduire la plage définie dans le programme.

### Requêtes navigateur et API

- Les écritures authentifiées en Basic exigent désormais une origine identique à l’interface : `Origin` correspondant à `Host`, ou `Sec-Fetch-Site: same-origin`.
- Les requêtes `cross-site` et `same-site` sont refusées, y compris avec un token Bearer.
- Les POST `/api/v1` exigent `Content-Type: application/json`, ce qui bloque les soumissions de formulaires HTML simples.
- Les erreurs d’origine renvoient `403 cross_origin_write_refused` sans créer de commande.

## Protections existantes confirmées

### Authentification et interface

- Utilisateur Basic imposé à `admin`, mot de passe fourni par `WEB_PASSWORD`.
- Token Bearer distinct fourni par `API_TOKEN`.
- Comparaisons de secrets avec `hmac.compare_digest`.
- Écritures et planificateur désactivés par défaut.
- `Cache-Control: no-store`, CSP restrictive, `X-Frame-Options: DENY`, `nosniff` et `Referrer-Policy: no-referrer`.
- Aucune ressource tierce ou CDN dans l’interface.
- Les valeurs issues de SQLite sont insérées avec `textContent`, pas avec du HTML dynamique.
- Corps des requêtes limité à 64 Kio et réponses du module limitées à 1 Mio.

### Protection du poêle

- Le registre de consigne ambiante **50** reste la seule écriture acceptée par `set_register`, avec une plage de 5 à 28 °C.
- La commande marche/arrêt est limitée à `set_power(bool)` et à **`key=022&status=0/1`** ; aucun registre arbitraire n’est exposé.
- `status=1` peut provoquer un **démarrage physique**. La commande ON `api` ne l’envoie jamais, même sous le seuil : elle arme seulement l’automatisme et exige `ALLOW_WRITES=true`, un delta lisible dans le **registre 9** entre 0,5 et 10 °C, un seuil valide et l’absence d’alarme. Seule une commande `automation` ultérieure peut envoyer `status=1`.
- Le démarrage automatique exige une nouvelle lecture, une température strictement inférieure à `consigne − delta du registre 9`, une consigne dans la plage 5–28 °C, l’état exact `off`, un registre d’alarme lisible et aucune alarme.
- Après un démarrage confirmé, un verrou SQLite persistant bloque tout nouveau démarrage tant que l’état reste `off`. Il est levé seulement lorsque l’état lu change, par OFF ou par une nouvelle activation ON après OFF.
- ON enregistre l’état armé dans la même transaction que sa commande et termine ce passage sans écriture de puissance. OFF désactive cet état avant l’arrêt, annule un ON en attente et reste accepté pendant un démarrage automatique ; la fin de celui-ci ne peut pas réactiver l’automatisme.
- OFF envoie `key=022&status=0` dans tous les cas, y compris si le poêle est déjà `off`, si une alarme est active, si le delta du registre 9 est absent ou si la relecture précédant l’écriture échoue. ON est refusé pendant une alarme ou sans delta valide.
- Relecture de l’état immédiatement avant chaque écriture et vérification transactionnelle qu’un démarrage automatique ou un armement ON n’a pas été supplanté par OFF avant sa finalisation.
- Une alarme, une lecture invalide, une coupure ou une écriture non confirmée désarme l’automatisme. Aucune répétition automatique après un échec ou une interruption.
- Une commande thermostat interrompue pendant `sending` désarme l’automatisme au redémarrage.
- Statut `unknown` lorsqu’une écriture n’a pas été confirmée, avec notification à vérifier physiquement.
- Hors plage horaire, le planificateur n’envoie aucune commande et ne démarre jamais le poêle.
- Timeouts HTTP et refus des redirections dans le client Ravelli.

### Docker, données et notifications

- Conteneur applicatif non root, système de fichiers en lecture seule, `cap_drop: ALL` et `no-new-privileges`.
- Publication Compose sur `127.0.0.1` par défaut.
- Requêtes SQLite paramétrées et mode WAL.
- `.env` exclu de Git et du contexte Docker.
- ntfy configuré en `deny-all` par défaut.
- Journaux limités aux chemins et événements, sans journalisation des en-têtes d’autorisation.

## Rétention et diagnostic

- Sauvegarder `domopoel-data` avant la première consolidation : les anciens points non conservés sont supprimés définitivement.
- Les jours terminés sont consolidés une fois par jour local en conservant le dernier point de chaque tranche de 5 minutes ; le jour courant n’est pas modifié.
- Les tables d’alarmes, de commandes et de planifications ne sont pas purgées.
- `auto_vacuum=FULL` et un `wal_checkpoint(TRUNCATE)` quotidien compactent SQLite et vident le WAL. La migration d’une base existante utilise un `VACUUM` unique qui peut verrouiller brièvement la base et demande de l’espace libre temporaire.
- La consolidation réduit le détail des mesures anciennes : une variation brève peut ne plus être visible dans le graphique, même si l’événement d’alarme reste enregistré séparément.

## Risques résiduels et recommandations

- **HTTP Basic ne chiffre pas les identifiants.** Utiliser uniquement un accès local ou un VPN chiffré comme Tailscale. Ne pas exposer le port sur Internet et ne pas ouvrir de redirection sur la box.
- **Aucune limitation de débit d’authentification n’est implémentée.** Conserver le service sur un réseau de confiance ; si une exposition supplémentaire est inévitable, placer un reverse proxy avec limitation de débit et TLS.
- **Le clic sur « Demander cette consigne » est la confirmation graphique retenue, sans modale supplémentaire.** L’API reste soumise à l’authentification, aux origines, aux bornes 5–28 °C, aux alarmes et aux contrôles du collecteur.
- **L’application ne détecte pas indépendamment la fumée, le monoxyde de carbone ou un départ de feu.** Elle ne remplace ni les détecteurs, ni la ventilation, ni l’entretien, ni les sécurités constructeurs.
- **ON peut demander physiquement le démarrage du poêle lors d’un cycle automatique ultérieur**, lorsque le seuil est franchi, et l’état armé est persistant. Le bouton dynamique « Armer le démarrage auto » n’a pas de confirmation graphique ; il n’est proposé que si le poêle est `off`, l’automatisme est désarmé et les lectures de sécurité sont valides. Dans tous les autres cas, le bouton propose « Arrêter le poêle » afin de garder OFF accessible. L’état réel du registre 2 et son code sont affichés séparément, sans initialiser ni modifier l’état armé SQLite. Le delta est lu dans le registre 9 ; sa correspondance, confirmée sur l’installation de référence, doit être revérifiée après un changement de module ou de firmware. Vérifier physiquement l’installation avant chaque activation et utiliser OFF en cas de doute.
- Si OFF arrive après le départ d’un démarrage automatique, le module peut commencer son allumage avant que l’arrêt soit traité au passage suivant du collecteur. OFF empêche toute réactivation persistante, mais ne remplace pas une vérification physique immédiate.
- Les registres de l’onglet Configuration restent en lecture seule ; seul le réglage d’actualisation SQLite est modifiable via `POST /api/v1/config`, avec authentification, validation 1–60 s et protection d’origine. Les registres inconnus et les rôles de ventilation dépendant de `175` ne doivent pas être utilisés pour des écritures sans rétro-ingénierie validée.
- L’export CSV est authentifié, limité aux périodes validées et exclut `raw_json` ainsi que les données réseau du module.
- Ne jamais allumer ou modifier un poêle à distance sans vérifier physiquement la pièce, le conduit, le réservoir de granulés et l’installation. Garder `ALLOW_WRITES=false` pendant les tests et n’activez `SCHEDULER_ENABLED` qu’après validation manuelle.
- Les images de base et les actions CI utilisent des tags plutôt que des empreintes immuables. Pour un durcissement supply-chain supplémentaire, épingler leurs digests et analyser régulièrement les images.
