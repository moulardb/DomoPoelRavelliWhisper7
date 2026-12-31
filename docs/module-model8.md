# Module Ravelli model 8

## Identification

Les lectures fournies pour le Whisper 7 indiquent :

- `model: 8` ;
- `board: [8, 0, 0, 0]` ;
- `fwVer: "0.51"`.

Dans le projet tiers [ha-ravelli-smart-wifi](https://github.com/Greite/ha-ravelli-smart-wifi), ce couple correspond à **KTR-AIR BLDC**. Le projet indique que le support dépend de la carte électronique, pas du nom commercial du poêle.

Sources consultées :

- [client HTTP et clés du module](https://github.com/Greite/ha-ravelli-smart-wifi/blob/main/custom_components/ravelli_smart_wifi/api.py) ;
- [tables de registres et décodage](https://github.com/Greite/ha-ravelli-smart-wifi/blob/main/custom_components/ravelli_smart_wifi/models.py) ;
- [README, limites et vérifications matérielles](https://github.com/Greite/ha-ravelli-smart-wifi) ;
- [FAQ officielle Ravelli Smart Wi‑Fi](https://usa.ravelligroup.it/innovations/technology/smart-wifi/).

Ces sources tierces ne constituent pas une spécification officielle Ravelli.

## Valeurs observées et décodage retenu

| Donnée | Valeur observée | Interprétation |
|---|---:|---|
| Registre `2` | `5` | `working` pour KTR-AIR BLDC |
| Registre `3` | `0` | Aucun code d’alarme signalé |
| Champ `alr` | vide | Aucun texte d’alarme signalé |
| Registre `6` | `18` | Température ambiante : 18 °C |
| Registre `50` | `21` | Consigne ambiante : 21 °C |
| Registre `51` | `2` | Niveau de puissance : 2 |
| Registre `5` | `100` | Vitesse extracteur brute ; conversion non validée sur model 8 |
| Registre `175` | `3` | Configuration de ventilation/ducting ; lecture catégorie 6 nécessaire pour les ventilateurs |
| Champ `chrono` | `1` | Indicateur de programmation ; programmes à lire avec `key=033` |
| Champ `flame` | `1` | Non utilisé comme preuve de flamme sur ce modèle |

Le champ `status` de `/ajax/get-status` décrit le système du module. Il ne faut pas le confondre avec le registre `2`, qui décrit l’état du poêle.

## Codes d’état du registre 2

| Code | État |
|---:|---|
| `0` | Arrêt |
| `1` | Attente de démarrage |
| `2` | Allumage |
| `4` | Flamme présente |
| `5` | Fonctionnement |
| `7` | Nettoyage final |
| `8` | Eco-stop |
| autre | `unknown`, écriture refusée |

## Registres volontairement ignorés

Les registres `0`, `7`, `8`, `10` et `37` ne sont pas interprétés par ce MVP. Leur présence dans le JSON ne suffit pas à déterminer leur signification.

## Delta de fonctionnement — registre 9

Le propriétaire de l’installation de référence a confirmé que le **registre `9` est le delta en °C**, avec une valeur actuelle de `2`. DomoPoel utilise donc cette lecture pour le seuil `consigne − delta`, avec une plage acceptée de **0,5 à 10 °C**. Une valeur absente ou hors plage refuse ON sans empêcher OFF. Cette correspondance propre à l’installation doit être revérifiée après un changement de module ou de firmware ; elle ne constitue pas une spécification constructeur générale.

Le projet tiers signale également que, sur KTR-AIR BLDC :

- le champ `flame` peut rester à `1` même lorsque le poêle est arrêté ;
- la correspondance des alarmes n’est pas complètement vérifiée ;
- certaines anciennes valeurs de température ou de puissance peuvent rester visibles plusieurs minutes.

## Écriture de la consigne

Le client tiers utilise `/ajax/set-register` avec les champs :

```text
key=002
memory=1
regId=50
value=21
result=false
```

La réponse doit contenir `result: true`. `set_register` limite cette écriture au registre `50`, la désactive par défaut et ne l’envoie qu’après une nouvelle lecture de l’état.

## Commande ON/OFF du thermostat

Le projet tiers utilise une autre route pour la marche/arrêt :

```text
POST /ajax/get-registers
key=022&status=0   # arrêt
key=022&status=1   # démarrage physique
```

La réponse doit contenir `result: true`. Dans DomoPoel, la commande ON `api` arme seulement la régulation et n’envoie aucun ordre de puissance, même sous le seuil. Seul un cycle `automation` ultérieur peut demander le démarrage, depuis l’état `0`, sans alarme, avec une consigne dans la plage 5–28 °C et si la température est strictement inférieure à `consigne − delta du registre 9`. Un verrou persistant évite de répéter le démarrage tant que l’état reste `0`. OFF désactive l’automatisme puis envoie l’arrêt dans tous les cas, y compris si le poêle est déjà arrêté, si le delta est absent, sous le seuil ou pendant une alarme, et supplante tout ON en attente. Dans l’interface, le registre `2` alimente uniquement l’affichage de l’état réel et de son code ; il n’initialise pas et ne modifie pas l’état armé enregistré dans SQLite.

## Lecture de la configuration

Le collecteur enregistre dans SQLite des instantanés assainis des catégories suivantes :

- catégorie `2` : état `2`, alarme `3`, extracteur brut `5`, température `6`, **delta `9`**, consigne `50`, puissance `51`, configuration `175`, horloge `59` à `64` si présente, ainsi que `chrono` et `flame` ;
- catégorie `6` : configuration de canalisation et ventilation. Le rôle de `187`/`188` dépend de `175` : `187` est le ventilateur avant pour `175=3`, `187` est le ventilateur arrière gauche pour `175=4`, et `188` est le ventilateur arrière gauche pour `175=2`. Les autres affectations restent non confirmées.

Les registres `184`/`185` sont documentés comme consignes de canalisation, avec les valeurs spéciales `5=OFF` et `6=externe`. Les correspondances de `189` (direction) et `190` (répartition) proviennent de retours matériels tiers ; leur effet physique n’est pas garanti. Les autres registres sont conservés comme valeurs brutes non documentées.

La vitesse de descente des granulés / vis sans fin n’est **pas documentée pour ce modèle 8**. Elle n’est ni interrogée ni estimée. Le registre `74` / catégorie 11 n’est pas utilisé. Les instantanés excluent les champs réseau et d’identité.

## Confidentialité

`/ajax/get-status` peut contenir le SSID, les adresses IP, le masque, la passerelle et d’autres informations du réseau. Ces champs ne sont ni journalisés ni stockés dans SQLite.

Le JSON brut conservé avec chaque mesure est reconstruit uniquement avec :

- le modèle ;
- les registres ;
- `flame` ;
- `chrono` ;
- `alr`.

Ne pas committer les réponses brutes de `/ajax/get-status` dans ce dépôt public.
