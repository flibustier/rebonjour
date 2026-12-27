# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Rendez-vous du jour, lus par lien de partage Nextcloud en lecture seule.

Les liens donnent acces a tout l'agenda : gardes dans agenda.json, lisible par le seul
service, jamais renvoyes a la page ni ecrits dans le journal.
"""
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import urllib.request
from zoneinfo import ZoneInfo

from bonjour_meteo import heure_parlee

LIEN = re.compile(r"^(?:https|webcals?)://([A-Za-z0-9.-]+(?::\d+)?)((?:/[\w.-]+)*?)(?:/index\.php)?"
                  r"/(?:apps/calendar/(?:p|embed)|remote\.php/dav/public-calendars)/([A-Za-z0-9-]+)")
MAXIMUM = 5


class SansRedirection(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


OUVRIR = urllib.request.build_opener(SansRedirection).open


def adresses(lien):
    trouve = LIEN.match(lien.strip())
    if not trouve:
        raise ValueError("ce n'est pas un lien de partage d'agenda Nextcloud")
    hote, dossier, jetons = trouve.groups()
    return [f"https://{hote}{dossier}/remote.php/dav/public-calendars/{j}"
            for j in jetons.split("-") if j]


def telecharger(adresse, jour):
    debut = dt.datetime.combine(jour, dt.time())
    fin = debut + dt.timedelta(days=1)
    # Nextcloud deploie lui-meme les rendez-vous repetes (expand).
    url = (f"{adresse}?export&componentType=VEVENT&expand=1"
           f"&start={int(debut.timestamp())}&end={int(fin.timestamp())}")
    with OUVRIR(url, timeout=6) as reponse:
        texte = reponse.read(5_000_000).decode("utf-8", "replace")
    if "BEGIN:VCALENDAR" not in texte:
        raise ValueError("réponse sans agenda")
    return texte


def lire_moment(parametres, valeur):
    """Date seule pour une journee entiere, sinon date et heure locales."""
    if len(valeur) == 8:
        return dt.datetime.strptime(valeur, "%Y%m%d").date()
    moment = dt.datetime.strptime(valeur.rstrip("Z"), "%Y%m%dT%H%M%S")
    if valeur.endswith("Z"):
        moment = moment.replace(tzinfo=dt.timezone.utc)
    else:
        zone = re.search(r"TZID=\"?([^;\":]+)", parametres)
        try:
            moment = moment.replace(tzinfo=ZoneInfo(zone.group(1))) if zone else moment
        except (OSError, ValueError, KeyError):
            pass  # fuseau inconnu : heure locale
    return moment.astimezone()


def lire(texte):
    """(nom de l'agenda, liste de rendez-vous) d'un fichier iCalendar."""
    nom, trouves, pile, courant = "", [], [], None
    for ligne in re.sub(r"\r?\n[ \t]", "", texte).splitlines():
        champ = re.match(r'([A-Za-z0-9-]+)((?:;[^:"]*(?:"[^"]*"[^:"]*)*)?):(.*)', ligne)
        if not champ:
            continue
        cle, parametres, valeur = champ.group(1).upper(), champ.group(2), champ.group(3)
        if cle == "BEGIN":
            pile.append(valeur)
            if valeur == "VEVENT":
                courant = {}
        elif cle == "END":
            if valeur == "VEVENT" and courant and "debut" in courant:
                trouves.append(courant)
            if pile:
                pile.pop()
        elif pile and pile[-1] == "VEVENT":  # ignore les rappels imbriques
            if cle == "SUMMARY":
                propre = re.sub(r"\\[nN]", " ", valeur)
                courant["titre"] = re.sub(r"\\(.)", r"\1", propre).strip()[:80]
            elif cle == "STATUS":
                courant["annule"] = valeur.upper() == "CANCELLED"
            elif cle in ("DTSTART", "DTEND"):
                courant["debut" if cle == "DTSTART" else "fin"] = lire_moment(parametres, valeur)
        elif cle in ("X-WR-CALNAME", "NAME") and len(pile) == 1:
            nom = re.sub(r"\\(.)", r"\1", valeur).strip()[:60]
    return nom, trouves


def du_jour(rendez_vous, maintenant):
    """Rendez-vous encore a venir aujourd'hui, et journees entieres."""
    jour, heures, entieres = maintenant.date(), set(), set()
    for r in rendez_vous:
        titre = r.get("titre") or "sans titre"
        if r.get("annule"):
            continue
        if isinstance(r["debut"], dt.datetime):
            if r["debut"].date() == jour and r["debut"] >= maintenant:
                heures.add((r["debut"], titre))
        else:
            fin = r.get("fin") or r["debut"] + dt.timedelta(days=1)
            if r["debut"] <= jour < max(fin, r["debut"] + dt.timedelta(days=1)):
                entieres.add(titre)
    return sorted(heures), sorted(entieres)


def composer(heures, entieres, complet, maintenant, jour="aujourd'hui", toujours=False):
    morceaux = []
    if heures:
        moment, titre = heures[0]
        quand = f"à {heure_parlee(moment.hour, moment.minute)} : {titre}."
        morceaux.append(f"Vous avez un rendez-vous {jour}, {quand}" if len(heures) == 1 else
                        f"Vous avez {len(heures)} rendez-vous {jour}. Le premier, {quand}")
    if entieres:
        liste = ", ".join(entieres[:3])
        morceaux.append(f"Toute la journée : {liste}.")
    if not morceaux and complet and (toujours or maintenant.hour < 18):
        morceaux.append(f"Aucun rendez-vous {jour}.")
    return " ".join(morceaux)


class Agendas:
    def __init__(self, fichier):
        self.fichier = fichier
        self.liste = []
        try:
            with open(fichier, encoding="utf-8") as handle:
                self.liste = json.load(handle)
        except (OSError, ValueError):
            pass

    def ecrire(self, liste):
        provisoire = self.fichier + ".tmp"
        with open(os.open(provisoire, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                  encoding="utf-8") as handle:
            json.dump(liste, handle, ensure_ascii=False)
        os.replace(provisoire, self.fichier)
        self.liste = liste

    def noms(self):
        return [{"id": a["id"], "nom": a["nom"]} for a in self.liste]

    def ajouter(self, lien):
        nouvelle = list(self.liste)
        for adresse in adresses(str(lien)[:1000]):
            ident = hashlib.sha256(adresse.encode()).hexdigest()[:12]
            if any(a["id"] == ident for a in nouvelle):
                continue
            if len(nouvelle) >= MAXIMUM:
                raise ValueError(f"{MAXIMUM} agendas au plus")
            try:
                nom, _ = lire(telecharger(adresse, dt.date.today()))
            except (OSError, ValueError):
                raise ValueError("agenda introuvable, vérifiez que le partage est actif")
            nouvelle.append({"id": ident, "nom": nom or "Agenda", "url": adresse})
        self.ecrire(nouvelle)

    def retirer(self, ident):
        self.ecrire([a for a in self.liste if a["id"] != ident])

    def phrase(self, journal, demain=False, toujours=False):
        if not self.liste:
            return ""
        maintenant = dt.datetime.now().astimezone()
        if demain:  # toute la journee de demain, depuis minuit
            maintenant = dt.datetime.combine(maintenant.date() + dt.timedelta(days=1),
                                             dt.time()).astimezone()
        tout, complet = [], True

        def charger(agenda):
            return lire(telecharger(agenda["url"], maintenant.date()))[1]
        with concurrent.futures.ThreadPoolExecutor(MAXIMUM) as groupe:
            for travail in [groupe.submit(charger, a) for a in self.liste]:
                try:
                    tout += travail.result()
                except Exception as error:  # l'annonce continue sans cet agenda
                    complet = False
                    journal(f"Agenda indisponible : {type(error).__name__}")
        return composer(*du_jour(tout, maintenant), complet, maintenant,
                        "demain" if demain else "aujourd'hui", toujours)
