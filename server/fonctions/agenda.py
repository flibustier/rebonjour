# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Rendez-vous du jour, lus par lien de partage Nextcloud en lecture seule.

Les liens donnent acces a tout l'agenda : gardes dans agenda.json, lisible par le seul
service, jamais renvoyes a la page ni ecrits dans le journal.
"""
import concurrent.futures
import datetime as dt
import hashlib
import re
import urllib.request
from zoneinfo import ZoneInfo

from noyau.francais import SEMAINE, heure_parlee
from noyau.outils import ecrire, lire as lire_json
from noyau.routines import designer, dite, lecteurs

from . import Fonction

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


def composer(heures, entieres, complet, maintenant, jour="aujourd'hui", toujours=False, qui=""):
    """`qui` : la personne concernée, sinon « vous »."""
    morceaux, a = [], f"{qui} a" if qui else "Vous avez"
    if heures:
        moment, titre = heures[0]
        quand = f"à {heure_parlee(moment.hour, moment.minute)} : {titre}."
        morceaux.append(f"{a} un rendez-vous {jour}, {quand}" if len(heures) == 1 else
                        f"{a} {len(heures)} rendez-vous {jour}. Le premier, {quand}")
    if entieres:
        liste = ", ".join(entieres[:3])
        morceaux.append(f"Pour {qui}, toute la journée : {liste}." if qui else f"Toute la journée : {liste}.")
    if not morceaux and complet and (toujours or maintenant.hour < 18):
        morceaux.append(f"{qui} n'a aucun rendez-vous {jour}." if qui else f"Aucun rendez-vous {jour}.")
    return " ".join(morceaux)


def ecran(heures, entieres, maintenant):
    """L'ecran calendrier d'origine (action 280), qui dit les rendez-vous un par un, puis des etapes vides :
    chaque phrase fait avancer la routine, il en faut donc une de moins que de rendez-vous."""
    tous = [(None, titre) for titre in entieres] + heures
    montres = [{"event_name": titre, "time": f"{h:%H:%M}" if h else "Journée",
                "day": SEMAINE[maintenant.weekday()].capitalize(), "date": str(maintenant.day),
                "speech": (f"À {heure_parlee(h.hour, h.minute)}, " if h else "Toute la journée, ") + titre + "."}
               for h, titre in tous[:MAXIMUM]]
    etapes = [{"action": 280, "events": montres}] + [{"action": 1}] * (len(montres) - 1)
    reste = len(tous) - MAXIMUM
    if reste > 0:
        etapes.append({"speech": f"Et {reste} autre{'s' if reste > 1 else ''} rendez-vous."})
    return etapes


class Agenda(Fonction):
    nom, RANG_MATIN = "agenda", 20

    def __init__(self, reveil):
        super().__init__(reveil)
        self.liste = lire_json(reveil.fichier("agenda.json"), [])

    def garder(self, liste):
        ecrire(self.reveil.fichier("agenda.json"), liste)
        self.liste = liste

    def capacites(self):
        return ["agenda-liens"]

    def etat(self, maintenant):
        return {"agendas": [{"id": a["id"], "nom": a["nom"]} for a in self.liste]}

    def commandes(self):
        return {"agenda": self.ajouter, "agenda/retirer": self.retirer}

    def ajouter(self, donnees):
        nouvelle = list(self.liste)
        for adresse in adresses(str(donnees["lien"])[:1000]):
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
        self.garder(nouvelle)

    def retirer(self, donnees):
        self.garder([a for a in self.liste if a["id"] != donnees["id"]])

    def rendez_vous(self, groupes, demain=False):
        """([(personne ou "", avec une heure, journées entières, tous les agendas ont-ils répondu ?)], moment).
        `groupes` : [(personne ou "", identifiants des agendas)]."""
        maintenant = dt.datetime.now().astimezone()
        if demain:  # toute la journee de demain, depuis minuit
            maintenant = dt.datetime.combine(maintenant.date() + dt.timedelta(days=1),
                                             dt.time()).astimezone()
        voulus, lus = {i for _, idents in groupes for i in idents}, {}  # None : l'agenda ne répond pas

        def charger(agenda):
            return lire(telecharger(agenda["url"], maintenant.date()))[1]
        with concurrent.futures.ThreadPoolExecutor(MAXIMUM) as groupe:
            for ident, travail in [(a["id"], groupe.submit(charger, a)) for a in self.liste if a["id"] in voulus]:
                try:
                    lus[ident] = travail.result()
                except Exception as error:  # la suite continue sans cet agenda
                    lus[ident] = None
                    self.reveil.journal(f"Agenda indisponible : {type(error).__name__}")
        trouves = []
        for qui, idents in groupes:
            siens = [lus[i] for i in idents if i in lus]
            if siens:
                trouves.append((qui, *du_jour([r for a in siens for r in a or []], maintenant), None not in siens))
        return trouves, maintenant

    def au_matin(self, maintenant, routine):
        trouves, moment = self.rendez_vous(lecteurs(routine, self.reveil.config.get("routines", [])))
        if routine.get("ecran"):
            def titres(qui, titre):
                return f"{qui} : {titre}" if qui else titre
            heures = sorted((h, titres(qui, t)) for qui, avec_heure, _, _ in trouves for h, t in avec_heure)
            entieres = sorted(titres(qui, t) for qui, _, journees, _ in trouves for t in journees)
            if heures or entieres:
                return ecran(heures, entieres, moment)
        dits = [composer(*rendez_vous, moment, qui=qui) for qui, *rendez_vous in trouves]
        return [{"speech": dit} for dit in dits if dit]

    def phrases(self):
        return [(52, self.repondre)]

    def repondre(self, t, phrase, maintenant):
        """Ceux de la personne nommée, sinon les miens, sinon tous."""
        if not re.search(r"\b(rendez vous|agenda|programme|calendrier|qu ai je|quoi de prevu)\b", t):
            return None
        if not self.liste:
            return "Aucun agenda n'est relié. Ajoutez-le sur la page de réglage.", None, None
        relies, liste = {a["id"] for a in self.liste}, self.reveil.config.get("routines", [])
        citee = designer(t, liste)[1]
        if citee and not relies.intersection(citee.get("agendas", [])):
            return f"Aucun agenda n'est relié à {dite(citee)}.", None, None
        routine = citee or next((r for r in liste if r["pour"] == "moi" and relies.intersection(r.get("agendas", []))), None)
        demain = bool(re.search(r"(?<!apres )\bdemain\b", t))
        trouves, moment = self.rendez_vous(lecteurs(routine, liste) if routine else [("", sorted(relies))], demain)
        dits = [composer(*rendez_vous, moment, "demain" if demain else "aujourd'hui", toujours=True, qui=qui)
                for qui, *rendez_vous in trouves]
        return " ".join(filter(None, dits)) or "L'agenda ne répond pas.", None, None
