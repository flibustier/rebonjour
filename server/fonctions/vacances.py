# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Vacances scolaires et jours feries : les alarmes choisies ne sonnent pas ces jours-la.

Le calendrier est le meme pour toute la maison (`vacances.ics`, journees entieres). Le fichier vient du calendrier officiel de la region choisie sur la page, et lui est compare chaque
semaine. Dans le doute, l'ancien fichier est garde. Le calendrier francais ne contient pas les jours feries :
ils viennent de calendrier.api.gouv.fr (`feries.json`).
"""
import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.request

from noyau.francais import simplifier
from noyau.outils import ecrire, journal, lire

from . import Fonction
from .agenda import lire as lire_ics

SITE = "https://www.vd.ch/formation/jours-feries-et-vacances-scolaires"
# Calendrier du ministere francais de l'Education nationale, par zone.
FRANCE = "https://fr.ftp.opendatasoft.com/openscol/fr-en-calendrier-scolaire/Zone-{}.ics"
REGIONS = {"vaud": "Canton de Vaud", "france-a": "France, zone A", "france-b": "France, zone B",
           "france-c": "France, zone C"}
FERIES = "https://calendrier.api.gouv.fr/jours-feries/metropole.json"
SEMAINE = 7 * 86400
# Ces calendriers annoncent aussi la rentree ou les semaines d'ecole : l'alarme doit alors sonner.
CONGES = re.compile(r"\b(vacances|relaches?|pont|jeune|pentecote|ascension|paques|noel|feries?|conges?)\b")
ECOLE = re.compile(r"^(rentree|reprise|semaine|fin|debut|dernier|derniere|premier|premiere)\b")


def extraire(texte):
    """[(premier jour, jour de reprise, nom)]"""
    trouvees = []
    for r in lire_ics(texte)[1]:
        nom = r.get("titre", "").split(" - ")[0].strip()
        cle = simplifier(nom)
        if (r.get("annule") or isinstance(r["debut"], dt.datetime) or not CONGES.search(cle)
                or ECOLE.search(cle)):
            continue
        # Un jour seul finit parfois le jour meme (pont de l'Ascension 2027, calendrier francais).
        trouvees.append((r["debut"], max(r.get("fin") or r["debut"], r["debut"] + dt.timedelta(days=1)), nom))
    return sorted(trouvees)


def telecharger(adresse):
    requete = urllib.request.Request(adresse, headers={"User-Agent": "Mozilla/5.0 (rebonjour)"})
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


def lire_feries(texte, aujourdhui):
    """[(jour, lendemain, nom)], des jours feries a venir. Leve ValueError si la liste est douteuse."""
    jours = sorted((dt.date.fromisoformat(j), str(nom)) for j, nom in json.loads(texte).items())
    jours = [(j, nom) for j, nom in jours if j >= aujourdhui]
    if not 8 <= len([j for j, _ in jours if j < aujourdhui + dt.timedelta(days=365)]) <= 15:
        raise ValueError("liste des jours fériés incomplète")
    return [(j, j + dt.timedelta(days=1), nom) for j, nom in jours]


class Calendrier:
    """Un seul pour la maison."""

    def __init__(self, dossier):
        self.ics, self.suivi_json, self.feries_json = (
            os.path.join(dossier, nom) for nom in ("vacances.ics", "vacances.json", "feries.json"))
        self.lu = {}  # fichier -> (date, periodes)

    def _periodes(self, chemin, extraire_):
        """Rien si le fichier manque ou ne se lit pas : l'alarme sonne."""
        try:
            date = os.stat(chemin).st_mtime_ns
            if self.lu.get(chemin, (None,))[0] != date:
                with open(chemin, encoding="utf-8-sig") as handle:
                    self.lu[chemin] = date, extraire_(handle.read())
            return self.lu[chemin][1]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return []

    def vacances(self):
        return self._periodes(self.ics, extraire)

    def feries(self):
        return self._periodes(self.feries_json, lambda texte: [
            (dt.date.fromisoformat(j), dt.date.fromisoformat(r), nom) for j, r, nom in json.loads(texte)])

    def periodes(self):
        """Vacances, et jours feries qui tombent en dehors."""
        vacances = self.vacances()
        return sorted(vacances + [f for f in self.feries() if not any(d <= f[0] < r for d, r, _ in vacances)])

    def conge(self, jour):
        return any(debut <= jour < reprise for debut, reprise, _ in self.periodes())

    def suivi(self):
        return lire(self.suivi_json, {})

    def region(self):
        """Region du calendrier utilise, ou "" s'il n'y en a pas. Un fichier pose a la main est celui de Vaud."""
        return self.suivi().get("region", "vaud") if os.path.exists(self.ics) else ""

    def garder_feries(self, region, aujourdhui):
        """Le calendrier de Vaud les contient deja. En cas d'echec, les anciens restent."""
        if not region.startswith("france"):
            if os.path.exists(self.feries_json):
                os.remove(self.feries_json)
            return
        try:
            feries = lire_feries(telecharger(FERIES), aujourdhui)
            ecrire(self.feries_json, [[j.isoformat(), r.isoformat(), nom] for j, r, nom in feries])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            journal(f"Jours fériés : liste indisponible ({error!r})")

    def choisir(self, voulue, maintenant):
        """Change de region. Si le nouveau calendrier est injoignable ou douteux, rien ne change."""
        if voulue and voulue not in REGIONS:
            raise ValueError("région inconnue")
        if voulue == self.region():
            return
        if not voulue:
            for chemin in (self.ics, self.suivi_json, self.feries_json):
                if os.path.exists(chemin):
                    os.remove(chemin)
            journal("Vacances : plus de calendrier")
            return
        aujourdhui = dt.date.fromtimestamp(maintenant)
        try:
            texte = trouver(voulue)
            liste = extraire(texte)
            controler(liste, aujourdhui)
        except (OSError, ValueError, KeyError, TypeError) as error:
            journal(f"Vacances : calendrier {voulue} refusé ({error!r})")
            raise ConnectionError("Ce calendrier ne se lit pas pour le moment, rien n'a changé")
        ecrire(self.ics, texte)
        ecrire(self.suivi_json, {"region": voulue, "verifie": int(maintenant), "echecs": 0})
        self.garder_feries(voulue, aujourdhui)
        journal(f"Vacances : {REGIONS[voulue]}, jusqu'au {max(r for _, r, _ in liste):%d.%m.%Y}")

    def actualiser(self, maintenant, prevenir):
        """Compare avec le calendrier officiel. `prevenir(titre, texte)` est appele si des dates changent."""
        aujourdhui = dt.date.fromtimestamp(maintenant)
        origine = self.region()
        texte = trouver(origine or "vaud")
        nouvelles, anciennes = extraire(texte), self.vacances()
        controler(nouvelles, aujourdhui)
        fin = max(r for _, r, _ in nouvelles)
        if self.region() != origine:
            return  # la region vient de changer sur la page
        connues = min(fin, max((r for _, r, _ in anciennes), default=aujourdhui))
        avant, apres = (jours_libres(liste, aujourdhui, connues) for liste in (anciennes, nouvelles))
        if nouvelles != anciennes:
            ecrire(self.ics, texte)
            journal(f"Vacances : calendrier mis à jour, jusqu'au {fin:%d.%m.%Y}")
        self.garder_feries(origine, aujourdhui)
        garde = {**self.suivi(), "verifie": int(maintenant), "echecs": 0}
        if avant != apres:
            details = [f"{nom} : {en_clair(jours)}." for nom, jours in
                       (("Nouveaux congés", apres - avant), ("Congés supprimés", avant - apres)) if jours]
            journal("Vacances : dates changées. " + " ".join(details))
            prevenir("Vacances scolaires : dates modifiées", " ".join(details))
        if (fin - aujourdhui).days < 200 and garde.get("bientot") != fin.isoformat():
            garde["bientot"] = fin.isoformat()
            prevenir("Vacances scolaires : fin du calendrier",
                     f"Le calendrier officiel s'arrête le {fin:%d.%m.%Y}. Ensuite, le réveil sonnera tous les jours prévus.")
        ecrire(self.suivi_json, garde)

    def verifier(self, maintenant, prevenir):
        """Une verification par semaine ; apres un echec, le lendemain. Alerte apres un mois d'echecs."""
        etat = self.suivi()
        if not (os.path.exists(self.ics) and maintenant - etat.get("essai", 0) >= 86400
                and maintenant - etat.get("verifie", 0) >= SEMAINE):
            return
        etat["essai"] = int(maintenant)
        ecrire(self.suivi_json, etat)
        try:
            self.actualiser(maintenant, prevenir)
        except Exception as error:  # l'ancien calendrier reste en service
            journal(f"Vacances : vérification impossible ({error})")
            etat["echecs"] = etat.get("echecs", 0) + 1
            ecrire(self.suivi_json, etat)
            if etat["echecs"] == 30:
                prevenir("Vacances scolaires : à vérifier",
                         "Le calendrier officiel ne se lit plus depuis un mois. Les dates connues restent utilisées.")


class Vacances(Fonction):
    nom, PAUSE = "vacances", 3600

    def __init__(self, reveil):
        super().__init__(reveil)
        self.calendrier = self.serveur.partage("vacances", lambda: Calendrier(self.serveur.dossier))

    def conge(self, jour):
        return self.calendrier.conge(jour)

    jour_de_conge = conge

    def region(self):
        return self.calendrier.region()

    def muette(self, alarme, jour):
        return bool(alarme.get("hors_vacances")) and self.conge(jour)

    def passer(self, maintenant):
        if self.serveur.trouver() is self.reveil:  # un seul s'en occupe
            self.calendrier.verifier(maintenant, self.annoncer)

    def annoncer(self, titre, texte):
        try:
            self.reveil.prevenir(titre, texte, discret=True, sujet="Vacances")
        except Exception as error:
            journal(f"Vacances : téléphone non prévenu ({error})")

    def capacites(self):
        return ["vacances"]

    def etat(self, maintenant):
        """Pour la page : periodes en cours et suivantes."""
        aujourdhui = dt.date.fromtimestamp(maintenant)
        return {"vacances": [[d.isoformat(), r.isoformat(), nom] for d, r, nom in self.calendrier.periodes()
                             if r > aujourdhui],
                "vacances_verifiees": self.calendrier.suivi().get("verifie"), "vacances_region": self.region(),
                "vacances_regions": list(REGIONS.items())}

    def commandes(self):
        return {"vacances": self.choisir}

    def choisir(self, donnees):
        """Le calendrier change : les sonneries et la fin de la nuit aussi, sur tous les reveils."""
        self.calendrier.choisir(str(donnees["region"]), time.time())
        for reveil in self.serveur.reveils.values():
            reveil.envoyer()
            reveil.f.affichage.envoyer(time.time(), tout_de_suite=True)
