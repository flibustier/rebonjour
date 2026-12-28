# Un serveur et une page de réglage pour le Holî Bonjour, en français

Ce serveur remplace le service Holî, fermé en 2019, pour le système d'origine du réveil (essayé avec le firmware `20181025`). Il fournit aussi une page de réglage pour téléphone et ordinateur.

Il s'appuie sur le protocole documenté par [rebonjour](../../README.md). Commencez par là : vous y trouverez le fonctionnement du réveil et la façon de le diriger vers votre serveur.

*English version: [README.md](README.md)*

![La page de réglage](page.png)

## Ce qu'il fait

- **Alarmes :** répétées ou pour une seule date, huit sonneries, report, « ne pas sonner cette fois ».
- **Selon la météo :** s'il pleut, neige ou gèle, sonner plus tôt, plus tard ou pas du tout.
- **Le matin :** l'heure, la météo et les rendez-vous lus à voix haute, la météo à l'écran, le journal horaire de la RTS, puis la radio.
- **Commandes vocales :** alarmes, météo, agenda, radio et volume. La phrase est analysée sur votre machine ; la reconnaissance de la voix est faite par le réveil.
- **Radio :** dix stations suisses et françaises, relayées par le serveur.
- **Réglages du réveil :** volumes de l'alarme, de la voix et de la radio, cadran et luminosité de jour, mode nuit automatique (autre cadran, écran estompé, retour à l'affichage de jour juste avant l'alarme), mot clé personnalisé.

Le réveil reçoit à l'avance les alarmes des 7 prochains jours. Il sonne même si le serveur est arrêté.

## Installer

Il faut Python 3.9 ou plus récent et `openssl`, sur une machine Linux toujours allumée. Il n'y a pas d'autre dépendance.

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

## Vie privée et sécurité

- **La page n'a pas de mot de passe.** Toute personne sur votre réseau peut changer les alarmes. N'ouvrez jamais le port 8080 sur Internet.
- Le journal contient le numéro de série du réveil, le nom de votre Wi-Fi et les phrases que vous dites. Retirez-les avant de le partager.
- Les liens d'agenda sont secrets. Ils restent dans `agenda.json`, lisible par le service seul.
- Le serveur contacte Open-Meteo (météo et communes), l'hébergeur de votre agenda, le podcast de la RTS et la radio choisie.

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
- volumes, deux cadrans, luminosité

Seulement avec un réveil simulé pour l'instant :

- alarmes déplacées ou annulées selon la météo
- passage automatique au mode nuit et retour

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
