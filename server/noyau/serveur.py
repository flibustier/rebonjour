# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Ce qui est commun à tous les réveils de la maison : radios, fichiers partagés, adresse."""
import os
import socket
import urllib.request

import fonctions

from .outils import Refus, lire
from .reveil import Reveil

IMAGES = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"GIF8": "image/gif", b"RIFF": "image/webp",
          b"\0\0\1\0": "image/x-icon"}


def adresse_locale():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as prise:
        prise.connect(("192.0.2.1", 9))  # n'envoie rien, choisit seulement l'interface
        return prise.getsockname()[0]


class Serveur:
    def __init__(self, conf):
        self.conf, self.dossier = conf, conf["data"]
        self.adresse = (conf["public_url"] or f"http://{adresse_locale()}:{conf['http_port']}").rstrip("/")
        self.francais = conf["settings"]["language"].startswith("fr")
        self.stations = {}   # identifiant : name, url, image, words
        self.partages, self.images = {}, {}
        self.classes = fonctions.charger()
        self.stations.update(conf["radios"])
        self.reveils = {}
        for numero, (serie, nom) in enumerate(conf["clocks"].items()):
            self.reveils[serie] = Reveil(self, serie, nom, numero)

    def partage(self, nom, fabrique):
        """Un objet pour toute la maison, créé une seule fois, même avec plusieurs réveils."""
        if nom not in self.partages:
            self.partages[nom] = fabrique()
        return self.partages[nom]

    def fichier(self, *nom):
        return os.path.join(self.dossier, *nom)

    def trouver(self, choix=None):
        """Réveil choisi par son numéro de série ou son nom ; sans choix, le premier."""
        if not choix:
            return next(iter(self.reveils.values()))
        reveil = self.reveils.get(choix) or next((r for r in self.reveils.values() if r.nom == choix), None)
        if reveil is None:
            raise Refus("Réveil inconnu", 404)
        return reveil

    def image(self, station, genre="logo"):
        """(contenu, type) de l'image d'une station, pour la page (logo) ou l'écran rond (ecran)."""
        if station not in self.stations:
            return None
        for nom in (f"{station}.{genre}.jpg", f"{station}.jpg"):  # la seconde : posée à la main
            try:
                with open(self.fichier("images", nom), "rb") as f:
                    return f.read(), "image/jpeg"
            except OSError:
                pass
        adresse = self.stations[station].get("image")
        if adresse and station not in self.images:
            self.images[station] = None
            try:
                demande = urllib.request.Request(adresse, headers={"User-Agent": "rebonjour"})
                with urllib.request.urlopen(demande, timeout=8) as reponse:
                    contenu = reponse.read(3_000_000)
                self.images[station] = next(((contenu, t) for debut, t in IMAGES.items() if contenu.startswith(debut)), None)
            except (OSError, ValueError):
                pass
        return self.images.get(station)

    def demarrer(self):
        for reveil in self.reveils.values():
            reveil.demarrer()


def lire_radios(chemin):
    return lire(chemin, {}).get("radios", {})
