# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Relais de radios pour le reveil, en HTTP simple sur un port separe de la page de reglage.

Le reveil lit d'abord un petit fichier texte dont la premiere ligne est l'adresse du flux.
Il ignore toute ligne contenant `400` : les adresses n'en contiennent jamais.
"""
import os
import random
import re
import socket
import struct
import threading
import time
import urllib.request
import xml.etree.ElementTree as ElementTree
import zlib
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RTS = "http://stream.srg-ssr.ch/m/{}/mp3_128"
FRANCE = "https://icecast.radiofrance.fr/{}-midfi.mp3"
NOVA = "https://novazz.ice.infomaniak.ch/novazz-128.mp3"
STATIONS = {
    "la-1ere": ("RTS La Première", RTS), "couleur3": ("Couleur 3", RTS),
    "espace-2": ("RTS Espace 2", RTS), "option-musique": ("Option Musique", RTS),
    "fip": ("FIP", FRANCE), "franceinter": ("France Inter", FRANCE),
    "franceinfo": ("franceinfo", FRANCE), "francemusique": ("France Musique", FRANCE),
    "franceculture": ("France Culture", FRANCE), "nova": ("Radio Nova", NOVA),
}
JOURNAL = "journal"  # source a part : un fichier lu une seule fois
JOURNAL_RTS = "https://www.rts.ch/la-1ere/programmes/le-journal-horaire/podcast/?flux=rss"
DUREES = (15, 30, 60, 120)
DEFAUT = {"station": "la-1ere", "apres": False, "journal": False, "minutes": 30}


def reglages(config):
    """Reglages complets. Leve ValueError s'ils sont incorrects."""
    choix = {**DEFAUT, **config.get("radio", {})}
    if choix["station"] not in STATIONS or choix["minutes"] not in DUREES:
        raise ValueError("station ou durée de radio inconnue")
    return choix


def telecharger(url, maximum):
    if not url.startswith("https://"):
        raise ValueError("adresse refusee")
    with urllib.request.urlopen(url, timeout=8) as reponse:
        corps = reponse.read(maximum + 1)
    if len(corps) > maximum:
        raise ValueError("fichier trop gros")
    return corps


def dernier_journal():
    """Derniere edition du Journal horaire de la RTS, telechargee en entier."""
    racine = ElementTree.fromstring(telecharger(JOURNAL_RTS, 1_000_000))
    editions = [(parsedate_to_datetime(e.findtext("pubDate")), e.find("enclosure").get("url"), e)
                for e in racine.iter("item")
                if e.findtext("pubDate") and e.find("enclosure") is not None]
    if not editions:
        raise ValueError("aucune edition")
    date, url, edition = max(editions, key=lambda e: e[0])
    audio = telecharger(url, 30_000_000)
    champs = (edition.findtext("{http://www.itunes.com/dtds/podcast-1.0.dtd}duration") or "").split(":")
    duree = 0
    if all(c.isdigit() for c in champs):
        for champ in champs:
            duree = duree * 60 + int(champ)
    # Le debit normal est de 128 kb/s : une duree invraisemblable est recalculee.
    if not duree or not 6000 < len(audio) / duree < 50000:
        duree = len(audio) / 16000
    return {"titre": f"Journal de {date.astimezone().hour} h", "audio": audio, "duree": duree}


def duree_mp3(audio):
    """Duree en secondes, en comptant les trames MPEG couche III. 0 si ce n'est pas un MP3."""
    place, duree = 0, 0
    if audio[:3] == b"ID3" and len(audio) > 10:
        place = 10 + sum(o << d for o, d in zip(audio[6:10], (21, 14, 7, 0)))
    debits = {3: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
              2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}
    while place + 4 <= len(audio):
        a, b, c = audio[place:place + 3]
        version, debit, frequence = b >> 3 & 3, c >> 4, c >> 2 & 3
        if a != 255 or b & 0xE6 != 0xE2 or version == 1 or debit in (0, 15) or frequence == 3:
            place += 1
            continue
        hertz = (44100, 48000, 32000)[frequence] // {3: 1, 2: 2, 0: 4}[version]
        echantillons = 1152 if version == 3 else 576
        kilobits = debits[3 if version == 3 else 2][debit]
        place += echantillons * kilobits * 125 // hertz + (c >> 1 & 1)
        duree += echantillons / hertz
    return duree


def adresse_locale():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as prise:
        prise.connect(("192.0.2.1", 9))  # n'envoie rien, choisit seulement l'interface
        return prise.getsockname()[0]


def image(cote=320):
    """Vignette PNG unie : le reveil n'accepte pas une adresse d'image vide."""
    def bloc(nom, donnees):
        return (struct.pack(">I", len(donnees)) + nom + donnees
                + struct.pack(">I", zlib.crc32(nom + donnees)))
    ligne = b"\0" + bytes((180, 73, 15)) * cote
    return (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", cote, cote, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(ligne * cote)) + bloc(b"IEND", b""))


def lire_logo(nom):
    """Image bonjour_logo_<nom>.jpg, ou None. `nom` vient toujours de ce programme."""
    ici = os.path.dirname(os.path.abspath(__file__))
    for dossier in (ici, os.path.join(ici, "logos")):
        try:
            with open(os.path.join(dossier, f"bonjour_logo_{nom}.jpg"), "rb") as handle:
                return handle.read()
        except OSError:
            pass
    return None


class Radio:
    def __init__(self, journal):
        self.journal = journal
        self.port = None
        # Une adresse deja utilisee avant un redemarrage peut etre ignoree par le reveil.
        self.numero = random.randint(1, 99)
        self.relancee = False
        self.station = None
        self.fin = self.vue = self.debut = 0
        self.entendue = False
        self.fichier = None

    def demarrer(self, port):
        radio = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 30

            def log_message(self, *args):
                pass

            def envoyer(self, genre, corps):
                self.send_response(200)
                self.send_header("Content-Type", genre)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def do_GET(self):
                radio.journal(f"Radio, demande de {self.client_address[0]} : {self.path[:60]} "
                              f"({self.headers.get('User-Agent', '')[:80]})")
                vignette = re.fullmatch(r"/i(\d+)\.jpg", self.path)
                if vignette and radio.valide(int(vignette.group(1))):
                    self.envoyer(*radio.vignette())
                    return
                demande = re.fullmatch(r"/r(\d+)\.(txt|mp3)", self.path)
                if not demande or not radio.valide(int(demande.group(1))):
                    self.send_error(404)
                elif demande.group(2) == "txt":
                    radio.vue = time.time()
                    corps = f"{radio.base()}/r{demande.group(1)}.mp3\n".encode()
                    self.envoyer("text/plain", corps)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.end_headers()
                    radio.relayer(int(demande.group(1)), self.wfile)

        serveur = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        serveur.daemon_threads = True
        self.port = port
        threading.Thread(target=serveur.serve_forever, daemon=True).start()

    def base(self):
        return f"http://{adresse_locale()}:{self.port}"

    def valide(self, numero):
        return self.station is not None and numero == self.numero

    def nom(self):
        fichier = self.fichier  # l'arret peut venir d'un autre fil au meme moment
        return fichier["titre"] if fichier else STATIONS.get(self.station, ("",))[0]

    def ouvrir(self, station, minutes, fichier=None):
        """Prepare une ecoute et donne le message a envoyer au reveil."""
        if self.port is None:
            raise ConnectionError("Relais radio indisponible")
        self.numero = self.numero % 99 + 1  # les anciennes ecoutes s'arretent
        self.fichier = fichier
        self.station, self.entendue, self.relancee = station, False, False
        self.debut = self.vue = time.time()
        self.fin = self.debut + (fichier["duree"] + 60 if fichier else minutes * 60)
        return {"action": 78010, "player": {
            "type": "webradio", "uri": f"{self.base()}/r{self.numero}.txt",
            "metadata": {"type": "radio", "stationName": self.nom(),
                         "imageUrl": f"{self.base()}/i{self.numero}.jpg"}}}

    def vignette(self):
        """Logo de la station s'il existe, sinon une vignette unie."""
        logo = self.fichier.get("logo", "la-1ere") if self.fichier else self.station
        fichier = lire_logo(logo)
        return ("image/jpeg", fichier) if fichier else ("image/png", image())

    def fermer(self):
        self.station = self.fichier = None

    def relayer(self, numero, sortie):
        """Transmet le flux, et se reconnecte s'il coupe : le reveil ne le ferait pas."""
        station, fichier = self.station, self.fichier
        if station is None:
            return
        if fichier:
            self.lire_fichier(numero, fichier, sortie)
            return
        url = STATIONS[station][1].format(station)
        while self.valide(numero):
            try:
                with urllib.request.urlopen(url, timeout=8) as flux:
                    while self.valide(numero):
                        morceau = flux.read1(16384)
                        if not morceau:
                            break
                        try:
                            sortie.write(morceau)
                        except OSError:
                            return  # le reveil n'ecoute plus
                        self.vue, self.entendue = time.time(), True
            except (OSError, ValueError) as error:
                self.journal(f"Radio {station} : {type(error).__name__}, nouvel essai")
            time.sleep(1)

    def lire_fichier(self, numero, fichier, sortie):
        """Envoie le fichier a la vitesse de lecture, avec 8 s d'avance, puis garde la liaison
        ouverte : l'arret vient de `fin`, comme pour une radio.

        Le reveil redemande le son a chaque changement de volume ou parole : on reprend alors
        a l'endroit entendu, garde dans `fichier["entendu"]` (secondes)."""
        audio, debit = fichier["audio"], len(fichier["audio"]) / fichier["duree"]
        reprise = fichier.get("entendu", 0)
        reprise = 0 if reprise < 3 else reprise
        depart, place = time.time(), int(reprise * debit)
        self.fin = depart + fichier["duree"] - reprise + 4
        while self.valide(numero):
            ecoule = time.time() - depart
            jusque = min(len(audio), int((reprise + ecoule + 8) * debit))
            if jusque > place:
                try:
                    sortie.write(audio[place:jusque])
                except OSError:
                    return  # le reveil n'ecoute plus
                place = jusque
            # Le son commence environ une seconde apres la demande.
            fichier["entendu"] = min(fichier["duree"], reprise + max(0, ecoule - 1))
            self.vue, self.entendue = time.time(), True
            time.sleep(0.5)

    def lecture(self):
        """Ce qui joue, pour la page, ou None."""
        if self.station is None:
            return None
        return {"station": self.station, "nom": self.nom(), "entendue": self.entendue,
                "fin": int(self.fin)}

    def etat(self):
        if self.station is None:
            return ""
        nom = self.nom()
        if self.entendue:
            return f"{nom} en cours, arrêt à {time.strftime('%H:%M', time.localtime(self.fin))}"
        if time.time() - self.debut < 12:
            return f"{nom} : démarrage…"
        return f"{nom} : le réveil ne demande pas le son. Vérifiez la règle du pare-feu."
