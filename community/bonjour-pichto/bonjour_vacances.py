# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Vacances et conges, lus dans `vacances.ics` a cote de reveils.json (journees entieres).

Le fichier vient du calendrier officiel de la region choisie sur la page, et lui est compare chaque
semaine. Dans le doute, l'ancien fichier est garde.
"""
import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.request

import bonjour_agenda
from bonjour_voix import simplifier

DOSSIER = os.path.dirname(os.environ.get("REVEILS_JSON") or os.path.abspath(__file__))
FICHIER = os.path.join(DOSSIER, "vacances.ics")
SUIVI = os.path.join(DOSSIER, "vacances.json")
SITE = "https://www.vd.ch/formation/jours-feries-et-vacances-scolaires"
# Calendrier du ministere francais de l'Education nationale, par zone.
FRANCE = "https://fr.ftp.opendatasoft.com/openscol/fr-en-calendrier-scolaire/Zone-{}.ics"
REGIONS = {"vaud": "Canton de Vaud", "france-a": "France, zone A", "france-b": "France, zone B",
           "france-c": "France, zone C"}
SEMAINE = 7 * 86400
# Ces calendriers annoncent aussi la rentree ou les semaines d'ecole : l'alarme doit alors sonner.
CONGES = re.compile(r"\b(vacances|relaches?|pont|jeune|pentecote|ascension|paques|noel|feries?|conges?)\b")
ECOLE = re.compile(r"^(rentree|reprise|semaine|fin|debut|dernier|derniere|premier|premiere)\b")
_lu = {"date": None, "periodes": []}


def extraire(texte):
    """[(premier jour, jour de reprise, nom)]"""
    trouvees = []
    for r in bonjour_agenda.lire(texte)[1]:
        nom = r.get("titre", "").split(" - ")[0].strip()
        cle = simplifier(nom)
        if (r.get("annule") or isinstance(r["debut"], dt.datetime) or not CONGES.search(cle)
                or ECOLE.search(cle)):
            continue
        # Un jour seul finit parfois le jour meme (pont de l'Ascension 2027, calendrier francais).
        trouvees.append((r["debut"], max(r.get("fin") or r["debut"], r["debut"] + dt.timedelta(days=1)), nom))
    return sorted(trouvees)


def periodes():
    """Rien si le fichier manque ou ne se lit pas : l'alarme sonne."""
    try:
        date = os.stat(FICHIER).st_mtime_ns
        if date != _lu["date"]:
            with open(FICHIER, encoding="utf-8-sig") as handle:
                _lu["periodes"] = extraire(handle.read())
            _lu["date"] = date
    except (OSError, ValueError, TypeError, KeyError):
        _lu["date"], _lu["periodes"] = None, []
    return _lu["periodes"]


def conge(jour):
    return any(debut <= jour < reprise for debut, reprise, _ in periodes())


def a_venir(aujourdhui):
    """Pour la page : periodes en cours et suivantes."""
    return [[d.isoformat(), r.isoformat(), nom] for d, r, nom in periodes() if r > aujourdhui]


# Mise a jour

def suivi():
    try:
        with open(SUIVI, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def region():
    """Region du calendrier utilise, ou "" s'il n'y en a pas. Un fichier pose a la main est celui de Vaud."""
    return suivi().get("region", "vaud") if os.path.exists(FICHIER) else ""


def ecrire(chemin, texte):
    with open(chemin + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(texte)
    os.replace(chemin + ".tmp", chemin)


def telecharger(adresse):
    requete = urllib.request.Request(adresse, headers={"User-Agent": "Mozilla/5.0 (bonjour-reveil)"})
    with urllib.request.urlopen(requete, timeout=20) as reponse:
        return reponse.read(3_000_000).decode("utf-8-sig")


def trouver(voulue="vaud"):
    """Texte du calendrier officiel."""
    return trouver_vaud() if voulue == "vaud" else telecharger(FRANCE.format(voulue[-1].upper()))


def trouver_vaud():
    """Le nom du fichier change a chaque edition : on suit les liens."""
    pages = [SITE]
    for lien in re.findall(r'href="([^"]*toutes-les-vacances[^"]*)"', telecharger(SITE)):
        pages.append(urllib.parse.urljoin(SITE, lien))
    for page in dict.fromkeys(pages[1:6]):
        for lien in re.findall(r'href="([^"]*\.ics)"', telecharger(page)):
            adresse = urllib.parse.urljoin(page, lien)
            if urllib.parse.urlsplit(adresse).hostname != "www.vd.ch":
                continue
            return telecharger(adresse)
    raise ValueError("lien du calendrier introuvable sur vd.ch")


def jours_libres(liste, debut, fin):
    """Jours de semaine sans ecole : seuls ceux-la comptent pour comparer deux calendriers."""
    return {jour for d, r, _ in liste for n in range((min(r, fin) - max(d, debut)).days)
            for jour in [max(d, debut) + dt.timedelta(days=n)] if jour.weekday() < 5}


def controler(liste, aujourdhui):
    """Un calendrier faux ferait taire l'alarme un jour d'ecole. Leve ValueError."""
    if any(not 0 < (r - d).days <= 70 for d, r, _ in liste):
        raise ValueError("une période dure plus de 70 jours")
    if not liste or max(r for _, r, _ in liste) <= aujourdhui:
        raise ValueError("aucune période à venir")
    # La derniere annee connue, si le calendrier s'arrete dans moins d'un an.
    debut = min(aujourdhui, max(r for _, r, _ in liste) - dt.timedelta(days=365))
    libres = len(jours_libres(liste, debut, debut + dt.timedelta(days=365)))
    if not 50 <= libres <= 100:
        raise ValueError(f"{libres} jours de congé sur un an")


def en_clair(jours):
    jours = sorted(jours)
    return ", ".join(j.strftime("%d.%m.%Y") for j in jours[:4]) + (" …" if len(jours) > 4 else "")


def choisir(voulue, maintenant, journal):
    """Change de region. Si le nouveau calendrier est injoignable ou douteux, rien ne change."""
    if voulue and voulue not in REGIONS:
        raise ValueError("région inconnue")
    if voulue == region():
        return
    if not voulue:
        for chemin in (FICHIER, SUIVI):
            if os.path.exists(chemin):
                os.remove(chemin)
        journal("Vacances : plus de calendrier")
        return
    try:
        texte = trouver(voulue)
        liste = extraire(texte)
        controler(liste, dt.date.fromtimestamp(maintenant))
    except (OSError, ValueError, KeyError, TypeError) as error:
        journal(f"Vacances : calendrier {voulue} refuse ({error!r})")
        raise ConnectionError("Ce calendrier ne se lit pas pour le moment, rien n'a changé")
    ecrire(FICHIER, texte)
    ecrire(SUIVI, json.dumps({"region": voulue, "verifie": int(maintenant), "echecs": 0}))
    journal(f"Vacances : {REGIONS[voulue]}, jusqu'au {max(r for _, r, _ in liste):%d.%m.%Y}")


def actualiser(maintenant, journal, prevenir):
    """Compare avec le calendrier officiel. `prevenir(titre, texte)` est appele si des dates changent."""
    aujourdhui = dt.date.fromtimestamp(maintenant)
    origine = region()
    texte = trouver(origine or "vaud")
    nouvelles, anciennes = extraire(texte), periodes()
    controler(nouvelles, aujourdhui)
    fin = max(r for _, r, _ in nouvelles)
    if region() != origine:
        return  # la region vient de changer sur la page
    connues = min(fin, max((r for _, r, _ in anciennes), default=aujourdhui))
    avant, apres = (jours_libres(liste, aujourdhui, connues) for liste in (anciennes, nouvelles))
    if nouvelles != anciennes:
        ecrire(FICHIER, texte)
        journal(f"Vacances : calendrier mis a jour, jusqu'au {fin:%d.%m.%Y}")
    garde = {**suivi(), "verifie": int(maintenant), "echecs": 0}
    if avant != apres:
        details = [f"{nom} : {en_clair(jours)}." for nom, jours in
                   (("Nouveaux congés", apres - avant), ("Congés supprimés", avant - apres)) if jours]
        journal("Vacances : dates changees. " + " ".join(details))
        prevenir("Vacances scolaires : dates modifiées", " ".join(details))
    if (fin - aujourdhui).days < 200 and garde.get("bientot") != fin.isoformat():
        garde["bientot"] = fin.isoformat()
        prevenir("Vacances scolaires : fin du calendrier",
                 f"Le calendrier officiel s'arrête le {fin:%d.%m.%Y}. Ensuite, le réveil sonnera tous les jours prévus.")
    ecrire(SUIVI, json.dumps(garde))


def surveiller(journal, prevenir):
    """Une verification par semaine ; apres un echec, le lendemain. Alerte apres un mois d'echecs."""
    time.sleep(60)
    while True:
        etat = suivi()
        if os.path.exists(FICHIER) and time.time() - etat.get("essai", 0) >= 86400 \
                and time.time() - etat.get("verifie", 0) >= SEMAINE:
            etat["essai"] = int(time.time())
            try:
                ecrire(SUIVI, json.dumps(etat))
                actualiser(time.time(), journal, prevenir)
            except Exception as error:  # l'ancien calendrier reste en service
                journal(f"Vacances : verification impossible ({error})")
                etat["echecs"] = etat.get("echecs", 0) + 1
                try:
                    ecrire(SUIVI, json.dumps(etat))
                except OSError:
                    pass
                if etat["echecs"] == 30:
                    prevenir("Vacances scolaires : à vérifier",
                             "Le calendrier officiel ne se lit plus depuis un mois. Les dates connues restent utilisées.")
        time.sleep(3600)
