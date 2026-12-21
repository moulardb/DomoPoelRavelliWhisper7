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

Les registres `0`, `7`, `8`, `9`, `10` et `37` ne sont pas interprétés par ce MVP. Leur présence dans le JSON ne suffit pas à déterminer leur signification.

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

La réponse doit contenir `result: true`. Ce MVP limite cette écriture au registre `50`, la désactive par défaut et ne l’envoie qu’après une nouvelle lecture de l’état.

## Confidentialité

`/ajax/get-status` peut contenir le SSID, les adresses IP, le masque, la passerelle et d’autres informations du réseau. Ces champs ne sont ni journalisés ni stockés dans SQLite.

Le JSON brut conservé avec chaque mesure est reconstruit uniquement avec :

- le modèle ;
- les registres ;
- `flame` ;
- `chrono` ;
- `alr`.

Ne pas committer les réponses brutes de `/ajax/get-status` dans ce dépôt public.
