# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Le Journal horaire de la RTS, le matin ou à la demande."""
import re
import urllib.request
import xml.etree.ElementTree as ElementTree
from email.utils import parsedate_to_datetime

from . import Fonction

PODCAST = "https://www.rts.ch/la-1ere/programmes/le-journal-horaire/podcast/?flux=rss"
STATION = "la-1ere"  # son logo sert aussi au journal


def telecharger(url, maximum):
    if not url.startswith("https://"):
        raise ValueError("adresse refusée")
    with urllib.request.urlopen(url, timeout=8) as reponse:
        corps = reponse.read(maximum + 1)
    if len(corps) > maximum:
        raise ValueError("fichier trop gros")
    return corps


def dernier():
    """Dernière édition, téléchargée en entier."""
    racine = ElementTree.fromstring(telecharger(PODCAST, 1_000_000))
    editions = [(parsedate_to_datetime(e.findtext("pubDate")), e.find("enclosure").get("url"), e)
                for e in racine.iter("item")
                if e.findtext("pubDate") and e.find("enclosure") is not None]
    if not editions:
        raise ValueError("aucune édition")
    date, url, edition = max(editions, key=lambda e: e[0])
    audio = telecharger(url, 30_000_000)
    champs = (edition.findtext("{http://www.itunes.com/dtds/podcast-1.0.dtd}duration") or "").split(":")
    duree = 0
    if all(c.isdigit() for c in champs):
        for champ in champs:
            duree = duree * 60 + int(champ)
    # Le débit normal est de 128 kb/s : une durée invraisemblable est recalculée.
    if not duree or not 6000 < len(audio) / duree < 50000:
        duree = len(audio) / 16000
    return {"titre": f"Journal de {date.astimezone().hour} h", "audio": audio, "duree": duree}


class Journal(Fonction):
    nom = "journal"

    def capacites(self):
        return ["journal"]

    def phrases(self):
        return [(55, self.repondre)]

    def repondre(self, t, phrase, maintenant):
        if re.search(r"\b(journal|infos?|informations?|actualites?|actus?|les nouvelles|flash)\b", t):
            return "", None, self.jouer
        return None

    def jouer(self, puis_radio=None):
        """`puis_radio` : la station à mettre ensuite."""
        son = self.reveil.son
        coupures = son.coupures
        try:
            fichier = dernier()
        except Exception as erreur:
            self.reveil.journal(f"Journal horaire indisponible : {erreur!r}")
            self.reveil.dire("Le journal de la RTS n'est pas disponible.")
            if puis_radio and son.coupures == coupures:
                son.jouer(puis_radio)
            return
        if son.coupures == coupures:
            image = f"{self.serveur.adresse}/radio/{self.reveil.lettre}/{STATION}.jpg"
            son.jouer_fichier({**fichier, "image": image, "suite": (lambda: son.jouer(puis_radio)) if puis_radio else None})
