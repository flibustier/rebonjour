# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Les radios : les jouer, à la voix ou depuis la page, et en ajouter.

La liste de départ est dans ../radios.json, ou dans `radios` de config.json. Celles qu'on ajoute sur la page
sont communes à tous les réveils de la maison.
"""
import base64
import ipaddress
import json
import os
import random
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from noyau.francais import simplifier
from noyau.outils import Refus, ecrire, lire

from . import Fonction

MAXIMUM = 30
AGENT = {"User-Agent": "rebonjour"}
VERBE = re.compile(r"\b(mets?|mettre|mettez|lance|lancer|joue|jouer|ecoute|ecouter|passe|passer|allume|allumer|radio|station)\b")


# Vérifier une adresse donnée sur la page. Elle n'a pas de mot de passe : elle ne doit pas devenir un moyen
# d'explorer le réseau de la maison.

def publique(url):
    p = urllib.parse.urlsplit(url)
    if (p.scheme not in ("http", "https") or not p.hostname or p.username or len(url) > 500
            or re.search(r"[\s\x00-\x1f]", url)):
        raise Refus("Cette adresse n’est pas valable : elle doit commencer par https:// ou http://")
    try:
        trouvees = {x[4][0] for x in socket.getaddrinfo(p.hostname, p.port or 80, proto=socket.IPPROTO_TCP)}
    except (OSError, UnicodeError, ValueError):
        raise Refus("Ce site est introuvable. Vérifiez l’adresse.")
    if not all(ipaddress.ip_address(i.split("%")[0]).is_global for i in trouvees):
        raise Refus("Les adresses de la maison ne sont pas acceptées.")
    return url


class Redirections(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        publique(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OUVRIR = urllib.request.build_opener(Redirections)


def telecharger(url, delai=8):
    return OUVRIR.open(urllib.request.Request(publique(url), headers=AGENT), timeout=delai)


def expliquer(erreur, quoi):
    if isinstance(erreur, urllib.error.HTTPError):
        return Refus(f"Le site {quoi} refuse la demande (code {erreur.code}).")
    return Refus(f"Le site {quoi} ne répond pas.")


def flux(url, profondeur=0):
    """Suit les listes jusqu'à un flux MP3 ou AAC en direct : {"url", "format"}."""
    if profondeur > 2:
        raise Refus("Cette adresse renvoie d’une liste à l’autre, sans jamais arriver à un flux.")
    try:
        with telecharger(url) as r:
            genre = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            debit = (r.headers.get("icy-br") or "").split(",")[0]
            taille = r.headers.get("Content-Length")
            b, limite = b"", time.time() + 8
            while len(b) < 6000 and time.time() < limite:
                suite = r.read1(6000)
                if not suite:
                    break
                b += suite
    except (OSError, ValueError) as erreur:
        raise expliquer(erreur, "de la radio")
    texte = b[:6000].decode("latin1")
    debut = texte.lstrip().lower()
    if "#EXT-X-" in texte:
        raise Refus("C’est un flux HLS (.m3u8), pas encore géré ici. Cherchez l’adresse MP3 ou AAC de cette radio.")
    if (debut.startswith(("[playlist]", "#extm3u"))
            or genre in ("audio/x-scpls", "audio/x-mpegurl", "audio/mpegurl", "application/pls+xml")):
        m = re.search(r"https?://[^\s\"'<>]+", texte)
        if not m:
            raise Refus("Cette liste ne contient aucune adresse de radio.")
        return flux(m[0], profondeur + 1)
    if "html" in genre or debut[:1] == "<":
        raise Refus("C’est une page web, pas un flux audio. Il faut l’adresse directe du son.")
    # Le son lui-même doit y ressembler, pas seulement l'étiquette : chaque trame MP3 ou AAC commence par une marque.
    marques = [b[i + 1] for i in range(min(len(b) - 1, 5000)) if b[i] == 0xFF]
    trouve = None
    if genre.startswith(("audio/aac", "audio/x-aac")) and any(x & 0xF6 == 0xF0 for x in marques):
        trouve = "AAC"
    elif genre in ("audio/mpeg", "audio/mp3", "application/octet-stream") and (
            b[:3] == b"ID3" or any(x & 0xE0 == 0xE0 and x & 6 for x in marques)):
        trouve = "MP3"
    if not trouve:
        raise Refus(f"Format non reconnu ({genre or 'inconnu'}). Le réveil lit les flux MP3 et AAC.")
    if taille and int(taille) < 50_000_000:
        raise Refus("C’est un fichier audio, pas une radio en direct : il s’arrêterait au bout de quelques minutes.")
    return {"url": url, "format": trouve + (f" {debit} kb/s" if debit.isdigit() and debit != "0" else "")}


def image(url):
    """(contenu, type). La page la redessine en petit JPEG, et seul ce JPEG est gardé."""
    try:
        with telecharger(url) as r:
            b = r.read(3_000_001)
    except (OSError, ValueError) as erreur:
        raise expliquer(erreur, "du logo")
    if len(b) > 3_000_000:
        raise Refus("Ce logo est trop lourd (3 Mo au maximum).")
    genre = ("image/png" if b[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if b[:3] == b"\xff\xd8\xff"
             else "image/gif" if b[:4] == b"GIF8" else "image/webp" if b[:4] == b"RIFF" and b[8:12] == b"WEBP"
             else "image/x-icon" if b[:4] == b"\0\0\1\0" else "image/svg+xml" if b"<svg" in b[:2000].lower() else None)
    if not genre:
        raise Refus("Ce lien ne mène pas à une image.")
    return b, genre


def annuaire(texte):
    """radio-browser.info, un annuaire libre. Il ne reçoit que le texte cherché."""
    q = urllib.parse.urlencode({"name": texte, "limit": 60, "order": "votes", "reverse": "true", "hidebroken": "true"})
    try:
        with telecharger("https://de1.api.radio-browser.info/json/stations/search?" + q) as r:
            trouvees = json.loads(r.read(3_000_000))
    except (OSError, ValueError):
        raise Refus("L’annuaire des radios ne répond pas. Vous pouvez coller l’adresse vous-même.")
    vues, liste = set(), []
    for s in sorted(trouvees, key=lambda s: s.get("countrycode") not in ("FR", "CH", "BE")):  # puis par votes
        url = s.get("url_resolved") or s.get("url") or ""
        if (s.get("hls") or not str(s.get("codec")).startswith(("MP3", "AAC"))
                or not url.startswith(("http://", "https://")) or url.split("?")[0] in vues):
            continue
        vues.add(url.split("?")[0])
        detail = [s.get("countrycode"), s["codec"], f"{s['bitrate']} kb/s" if s.get("bitrate") else ""]
        liste.append({"nom": str(s.get("name", "")).strip()[:40], "url": url, "logo": s.get("favicon") or "",
                      "detail": " · ".join(x for x in detail if x)})
    return liste[:8]


class Ajoutees:
    """Les radios ajoutées sur la page, pour toute la maison."""

    def __init__(self, serveur):
        self.serveur, self.chemin = serveur, serveur.fichier("radios.json")
        self.liste = lire(self.chemin, {})
        serveur.stations.update(self.liste)

    def garder(self):
        ecrire(self.chemin, self.liste)

    def enregistrer(self, d):
        nom = re.sub(r"\s+", " ", str(d.get("nom", ""))).strip()
        if not 2 <= len(nom) <= 30 or not re.search(r"[^\W_]{2}", nom):
            raise Refus("Le nom doit faire de 2 à 30 caractères.")
        images = {}
        for champ, genre in (("logos", "logo"), ("ecrans", "ecran")):
            if d.get(champ):
                images[genre] = base64.b64decode(d[champ].split(",", 1)[-1], validate=True)
                if images[genre][:3] != b"\xff\xd8\xff" or len(images[genre]) > 250_000:
                    raise Refus("Logo illisible.")
        ident = d.get("id")
        if ident and ident not in self.liste:
            raise Refus("Cette radio n’existe plus.")
        if not ident:
            if len(self.liste) >= MAXIMUM:
                raise Refus(f"{MAXIMUM} radios au maximum.")
            if len(images) != 2:
                raise Refus("Logo manquant.")
        trouve = flux(str(d.get("url", "")).strip())
        # Des lettres seulement : le réveil ignore une adresse qui contient « 400 ».
        ident = ident or "".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=8))
        for genre, contenu in images.items():
            ecrire(self.serveur.fichier("images", f"{ident}.{genre}.jpg"), contenu, 0o644)
        self.liste[ident] = self.serveur.stations[ident] = {"name": nom, "url": trouve["url"], "v": int(time.time())}
        self.garder()
        return {"id": ident, "format": trouve["format"]}

    def supprimer(self, d):
        """Pas tant qu'une alarme en a besoin : elle sonnerait sans elle."""
        ident = str(d["id"])
        if ident not in self.liste:
            raise Refus("Cette radio n’existe plus.")
        for reveil in self.serveur.reveils.values():
            alarme = next((a for a in reveil.config["reveils"] if a.get("radio") == ident), None)
            if alarme:
                raise Refus(f"L’alarme de {alarme['heure']} du réveil {reveil.nom} utilise cette radio. "
                            "Changez d’abord sa sonnerie.")
            routine = next((r for r in reveil.config.get("routines", [])
                            if r.get("radio") and r.get("station") == ident), None)
            if routine:
                raise Refus(f"La routine « {routine['nom']} » du réveil {reveil.nom} utilise cette radio. "
                            "Changez d’abord sa station.")
            if reveil.config.get("radio", {}).get("station") == ident:
                raise Refus(f"C’est la radio par défaut du réveil {reveil.nom}. Choisissez-en une autre d’abord, "
                            "dans Réglages.")
        del self.liste[ident], self.serveur.stations[ident]
        self.garder()
        for genre in ("logo", "ecran"):
            chemin = self.serveur.fichier("images", f"{ident}.{genre}.jpg")
            if os.path.exists(chemin):
                os.remove(chemin)
        return {"ok": True}


class Radios(Fonction):
    nom = "radios"

    def __init__(self, reveil):
        super().__init__(reveil)
        self.ajoutees = self.serveur.partage("radios", lambda: Ajoutees(self.serveur))

    def capacites(self):
        return ["ajout-radio"]

    def etat(self, maintenant):
        return {"mes_radios": {i: {"nom": r["name"], "url": r["url"], "v": r["v"]} for i, r in list(self.ajoutees.liste.items())}}

    # Voix

    def phrases(self):
        return [(53, self.nommee), (56, self.demander)]

    def nommee(self, t, phrase, maintenant):
        """« Mets France Inter ». Le nom le plus long d'abord : « Option Musique » avant « musique »."""
        noms = sorted(((mot, i) for i, s in list(self.serveur.stations.items())
                       for mot in [simplifier(s["name"]), *s.get("words", [])]), key=lambda x: -len(x[0]))
        for mot, station in noms:
            if mot and f" {mot} " in f" {t} " and (VERBE.search(t) or t.startswith(mot)):
                return "", None, lambda: self.reveil.son.jouer(station)
        return None

    def demander(self, t, phrase, maintenant):
        if re.search(r"\b(radio|musique)\b", t):
            return "", None, self.reveil.son.jouer
        return None

    # Page

    def commandes(self):
        return {"radio": self.commander, "radio/chercher": self.chercher, "radio/logo": self.logo,
                "radio/enregistrer": self.ajoutees.enregistrer, "radio/supprimer": self.ajoutees.supprimer}

    def commander(self, donnees):
        son = self.reveil.son
        self.reveil.exiger_connexion()
        if donnees["jouer"] is not True:
            son.arreter()
        elif donnees.get("journal") is True:
            son.commander(self.reveil.f.journal.jouer)
        elif donnees.get("station") not in (None, *self.serveur.stations):
            raise ValueError("station inconnue")
        else:
            son.commander(son.jouer, donnees.get("station"))

    def chercher(self, donnees):
        texte = str(donnees["q"]).strip()[:60]
        return {"radios": annuaire(texte) if len(texte) > 1 else []}

    def logo(self, donnees):
        contenu, genre = image(str(donnees["url"]).strip())
        return {"image": f"data:{genre};base64," + base64.b64encode(contenu).decode()}
