# Un serveur et une page de réglage pour le Holî Bonjour, en français

Ce serveur remplace le service Holî, fermé en 2019, pour le système d'origine du réveil (essayé avec le firmware `20181025`). Il fournit aussi une page de réglage pour téléphone et ordinateur.

Il s'appuie sur le protocole documenté par [rebonjour](../../README.md). Commencez par là : vous y trouverez le fonctionnement du réveil et la façon de le diriger vers votre serveur.

*English version: [README.md](README.md)*

![La page de réglage](page.png)

## Ce qu'il fait

- **Alarmes :** répétées ou pour une seule date, huit sonneries, report, « ne pas sonner cette fois ».
- **Selon la météo :** s'il pleut, neige ou gèle, sonner plus tôt, plus tard ou pas du tout.
- **Trajet :** une alarme peut suivre un trajet en transports publics en Suisse, avec changements, ou en voiture. Premier train supprimé : l'alarme se déplace selon le trajet suivant. Route chargée : elle sonne plus tôt, de 45 minutes au plus. Les retards arrivent sur le téléphone.
- **Vacances scolaires :** une alarme répétée peut se taire pendant les vacances. Calendriers officiels : canton de Vaud, France zones A, B et C.
- **Le matin :** l'heure, la météo et les rendez-vous lus à voix haute, la météo à l'écran, le journal horaire de la RTS, puis la radio. Les « matins silencieux » que vous choisissez, le réveil sonne et ne dit rien de plus.
- **Commandes vocales :** alarmes, météo, agenda, radio et volume. La phrase est analysée sur votre machine ; la reconnaissance de la voix est faite par le réveil.
- **La maison à la voix (facultatif) :** chauffages, déshumidificateurs et prises de Home Assistant. Les ordres simples sont compris sur votre machine, les autres passent par une API d'IA qui ne peut que choisir dans votre liste d'appareils.
- **Radio :** dix stations suisses et françaises, relayées par le serveur.
- **Réglages du réveil :** volumes de l'alarme, de la voix et de la radio (celui de l'alarme est remis 2 minutes avant chaque sonnerie, au cas où quelqu'un aurait touché aux boutons), cadran et luminosité de jour, mode nuit automatique (autre cadran, écran estompé, retour à l'affichage de jour juste avant l'alarme), mot clé personnalisé.

Le réveil reçoit à l'avance les alarmes des 7 prochains jours. Il sonne même si le serveur est arrêté.

## Installer

Il faut Python 3.9 ou plus récent et `openssl`, sur une machine Linux toujours allumée. Il n'y a pas d'autre dépendance, sauf pour les ordres à la maison.

```bash
cd community/bonjour-pichto
sudo useradd --system --no-create-home reveil
sudo mkdir /opt/reveil
sudo cp bonjour_* /opt/reveil/
sudo cp ../../web/index.html /opt/reveil/bonjour_web.html
sudo cp reveil.service /etc/systemd/system/
sudo install -d -o reveil -g reveil /var/lib/reveil
sudo install -o reveil -g reveil -m 644 reveils.exemple.json /var/lib/reveil/reveils.json
sudo systemctl enable --now reveil
```

Ensuite :

1. [Dirigez le réveil vers votre serveur](../../docs/connect.md) (en anglais).
2. Si un pare-feu les sépare, autorisez le réveil à joindre les ports TCP 443 (serveur) et 8081 (radio).
3. Ouvrez `http://<adresse du serveur>:8080/`.

Le serveur utilise le fuseau horaire de la machine où il tourne.

## Options

Tout fonctionne sans elles.

- **Vacances scolaires :** choisissez votre calendrier sur la page, dans « Réglages ». Il est vérifié chaque semaine. Les calendriers français contiennent les vacances scolaires, pas tous les jours fériés.
- **Trajet en voiture :** demande une clé Google Maps avec Routes API. Sans elle, l'alarme sonne à l'heure normale. `sudo python3 /opt/reveil/bonjour_voiture.py --cle`. Indiquez le code postal ou le pays dans les adresses : beaucoup de communes portent le même nom. Dans le doute, Google préfère la France si vous avez choisi un calendrier de vacances français, sinon la Suisse.
- **Alertes sur le téléphone :** demandent Home Assistant et son application. Copiez `maison.exemple.json` vers `/var/lib/reveil/maison.json`, puis saisissez un jeton d'accès : `sudo python3 /opt/reveil/bonjour_maison.py --cles`. Laissez la clé d'IA vide si vous ne voulez que les alertes. Redémarrez ensuite le service : `sudo systemctl restart reveil`.
- **La maison à la voix :** décrivez aussi vos appareils dans `maison.json`, indiquez le nom du modèle d'IA dans `modele`, puis installez la bibliothèque pour le service et saisissez la clé de l'API d'IA :

```bash
sudo python3 -m venv /opt/reveil/venv
sudo /opt/reveil/venv/bin/pip install anthropic
sudo /opt/reveil/venv/bin/python /opt/reveil/bonjour_maison.py --cles
sudo sed -i 's|/usr/bin/python3|/opt/reveil/venv/bin/python|' /etc/systemd/system/reveil.service
sudo systemctl daemon-reload && sudo systemctl restart reveil
```

`min`, `max` et `arret_minutes` (éteint un chauffage après un moment) sont vérifiés par le serveur, quelle que soit la réponse de l'IA.

## Vie privée et sécurité

- **La page n'a pas de mot de passe.** Toute personne sur votre réseau peut changer les alarmes. N'ouvrez jamais le port 8080 sur Internet.
- Le journal contient le numéro de série du réveil, le nom de votre Wi-Fi et les phrases que vous dites. Retirez-les avant de le partager.
- Les liens d'agenda sont secrets. Ils restent dans `agenda.json`, lisible par le service seul.
- Le serveur contacte Open-Meteo (météo et communes), l'hébergeur de votre agenda, le podcast de la RTS et la radio choisie. Si vous les utilisez : search.ch ou Google Maps (départ, arrivée et heure du trajet), et le site du calendrier des vacances.
- Avec les ordres à la maison, une phrase qui nomme un appareil ou qui n'est pas comprise est envoyée à l'API d'IA, avec la liste et l'état de vos appareils.

## Fichiers facultatifs

Ils ne sont pas fournis, car ils appartiennent à leurs auteurs. Placez-les dans `/opt/reveil` :

- `bonjour_logo_<station>.jpg` : une image carrée, montrée sur l'écran rond et sur la page. Les noms de stations sont les clés de `STATIONS` dans `bonjour_radio.py`. Sans image, le réveil affiche une couleur unie.

## Surprises d'origine

Leur son est dans le réveil, découvert par flibustier : « C'est une bonne situation, ça, scribe ? » lance la tirade d'Otis (`42001`). Quand une phrase n'est pas comprise, HAL répond (`42000`, en anglais).

## Ce qui a été essayé

Sur un vrai réveil, firmware `20181025`, avec le serveur sur un Raspberry Pi 5 :

- alarmes, report, arrêt, et alarmes qui sonnent serveur arrêté, même après avoir débranché le réveil
- annonce parlée avec météo et agenda, météo à l'écran, radio, journal horaire
- commandes vocales, avec le bouton et avec un mot clé personnalisé
- volumes, deux cadrans, luminosité, passage au mode nuit le soir et retour
- ordres à la maison pour un chauffage et une prise, et une alerte d'essai sur le téléphone

Seulement avec un réveil simulé pour l'instant :

- alarmes déplacées ou annulées selon la météo
- alarmes déplacées par un train supprimé ou une route chargée, et alertes de retard. L'horaire, les durées de trajet et les quatre calendriers de vacances ont été lus pour de vrai
- volume remis avant une alarme

Pas encore connu : la tenue sur plusieurs semaines.

## Tests

```bash
python3 test_bonjour.py
```

## Limites

- Un seul réveil par serveur.
- Le mode nuit d'origine (appui long) coupe le Wi-Fi, selon rebonjour. Avec lui, une alarme avancée de 30 minutes ou plus risque de sonner à l'heure normale. Le mode nuit automatique de ce serveur garde le Wi-Fi.

## Licence

[AGPL-3.0](../../LICENSE), comme rebonjour. Ce projet n'est pas lié à Holî.
