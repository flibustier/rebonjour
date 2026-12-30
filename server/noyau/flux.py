# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Le son des radios, relayé au réveil en HTTP simple.

/radio/<réveil>/<station>.txt   la première ligne est l'adresse du son ; le réveil lit toujours ceci d'abord
/radio/<réveil>/<station>.mp3   le son : MP3 ou AAC
/radio/<réveil>/<station>.jpg   l'image ronde de l'écran

<réveil> est une lettre. Le réveil ignore toute adresse qui contient « 400 », et ça arrive dans un numéro de série.
"""
import array
import math
import re
import socket
import struct
import sys
import threading
import time
import urllib.request
import zlib
from urllib.parse import urlsplit

from .liaison import Requete
from .outils import journal


class Ecoute:
    """Ce que joue un réveil : une station en direct, ou un fichier (journal) envoyé à la vitesse de lecture."""

    def __init__(self, station, fin=None, fichier=None, alarme=False):
        self.station, self.fin, self.fichier, self.alarme = station, fin, fichier, alarme
        self.debut = self.vue = time.time()  # vue : dernière fois que le réveil a pris du son
        self.entendue = self.relancee = False
        self.arret = threading.Event()


def bips():
    """WAV sans fin : trois bips, une pause. Une alarme n'est jamais muette, même si sa radio est en panne."""
    debit, son = 16000, array.array("h")
    for allume in (1, 1, 1, 0, 0, 0):
        son.extend(int(allume * 9000 * math.sin(2 * math.pi * 880 * n / debit)) if n < 2400 else 0 for n in range(4800))
    if sys.byteorder == "big":
        son.byteswap()
    taille = 2 ** 31 - 2 ** 12
    yield (b"RIFF" + struct.pack("<I", taille + 36) + b"WAVEfmt "
           + struct.pack("<IHHIIHH", 16, 1, 1, debit, debit * 2, 2, 16) + b"data" + struct.pack("<I", taille))
    while True:
        yield son.tobytes()


def image_unie(cote=320):
    """PNG d'une seule couleur, pour une station sans image."""
    def bloc(nom, donnees):
        return struct.pack(">I", len(donnees)) + nom + donnees + struct.pack(">I", zlib.crc32(nom + donnees))
    ligne = b"\0" + bytes((180, 73, 15)) * cote
    return (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", cote, cote, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(ligne * cote)) + bloc(b"IEND", b""))


def relayer(ecoute, url, sortie):
    """Transmet la radio et se reconnecte si elle coupe : le réveil, lui, resterait muet."""
    essais = 0
    while not ecoute.arret.is_set():
        try:
            demande = urllib.request.Request(url, headers={"User-Agent": "rebonjour"})
            with urllib.request.urlopen(demande, timeout=8) as flux:
                while not ecoute.arret.is_set():
                    morceau = flux.read1(16384)
                    if not morceau:
                        break
                    try:
                        sortie.write(morceau)
                    except OSError:
                        return  # le réveil n'écoute plus
                    ecoute.vue, ecoute.entendue = time.time(), True
        except (OSError, ValueError) as erreur:
            journal(f"Radio {ecoute.station} : {erreur!r}")
        essais += 1
        if essais >= 2 and ecoute.alarme and not ecoute.entendue:
            journal(f"Radio {ecoute.station} : pas de réponse, l'alarme joue des bips")
            for morceau in bips():
                if ecoute.arret.is_set():
                    return
                try:
                    sortie.write(morceau)
                except OSError:
                    return
                ecoute.vue = time.time()
        ecoute.arret.wait(1)


def lire_fichier(ecoute, sortie):
    """Envoie le fichier à la vitesse de lecture, avec 8 s d'avance, puis garde la liaison ouverte.

    Le réveil redemande le son à chaque changement de volume et à chaque parole : on reprend alors à
    l'endroit entendu, gardé dans `fichier["entendu"]` (secondes)."""
    fichier = ecoute.fichier
    audio, debit = fichier["audio"], len(fichier["audio"]) / fichier["duree"]
    reprise = fichier.get("entendu", 0)
    reprise = 0 if reprise < 3 else reprise
    depart, place = time.time(), int(reprise * debit)
    ecoute.fin = depart + fichier["duree"] - reprise + 4
    while not ecoute.arret.is_set():
        ecoule = time.time() - depart
        jusque = min(len(audio), int((reprise + ecoule + 8) * debit))
        if jusque > place:
            try:
                sortie.write(audio[place:jusque])
            except OSError:
                return
            place = jusque
        # Le son commence environ une seconde après la demande.
        fichier["entendu"] = min(fichier["duree"], reprise + max(0, ecoule - 1))
        ecoute.vue, ecoute.entendue = time.time(), True
        ecoute.arret.wait(0.5)


def requete_radio(serveur):
    class Radio(Requete):
        def do_GET(self):
            m = re.fullmatch(r"/radio/([a-z])/([\w-]+)\.(txt|mp3|jpg)", urlsplit(self.path).path)
            reveil = m and next((r for r in serveur.reveils.values() if r.lettre == m[1]), None)
            if not reveil:
                self.repondre(404)
            elif m[3] == "jpg":
                image = serveur.image(m[2], "ecran")
                self.repondre(200, *(image or (image_unie(), "image/png")))
            elif not reveil.son.connait(m[2]):
                self.repondre(404)
            elif m[3] == "txt":
                reveil.son.demandee(m[2])
                self.repondre(200, f"{serveur.adresse}/radio/{m[1]}/{m[2]}.mp3\n".encode())
            else:
                ecoute = reveil.son.reprendre(m[2])
                if ecoute:
                    self.envoyer(ecoute)
                else:
                    self.repondre(404)

        def envoyer(self, ecoute):
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Connection", "close")
            self.end_headers()
            # Sinon le système garde des minutes de son que personne n'entend.
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
            if ecoute.fichier:
                lire_fichier(ecoute, self.wfile)
            else:
                relayer(ecoute, serveur.stations[ecoute.station]["url"], self.wfile)

    return Radio
