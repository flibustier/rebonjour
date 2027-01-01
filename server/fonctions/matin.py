# Copyright (C) 2026 pichto et flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Après l'alarme : bonjour, météo, rendez-vous, trajet, journal, puis une radio, selon la routine de l'alarme.

Les routines sont décrites dans ../noyau/routines.py. Les autres fonctions donnent leurs étapes avec `au_matin`.
Le réveil les enchaîne tout seul, chacune à la fin de la précédente (action 80100) : pas besoin de deviner
combien de temps il parle. Voir « Morning routine » dans ../../docs/actions.md.
"""
import datetime as dt
import re
import time
from concurrent.futures import ThreadPoolExecutor

from noyau import routines
from noyau.francais import heure_parlee
from noyau.outils import lancer

from . import Fonction

PATIENCE = 8  # secondes : au-delà, on parle sans attendre les retardataires
LANCER = re.compile(r"\b(lance|demarre|joue|mets?|met|commence|fais|dis)r?\b|^(la |ma |notre )?routine\b")


class Matin(Fonction):
    nom = "matin"

    def __init__(self, reveil):
        super().__init__(reveil)
        self.derniere = None, 0  # (alarme, moment) de la dernière routine lancée

    def ailleurs(self):
        """Un autre programme écrit la routine (`routine_url`)."""
        return bool(self.serveur.conf["routine_url"])

    def capacites(self):
        return [] if self.ailleurs() or not self.serveur.francais else ["matin", "routines", "routine-defaut"]

    def composer(self, maintenant, routine):
        """Le message 80100. Une fonction en panne est sautée : l'heure et la radio passent avant tout."""
        ici = dt.datetime.fromtimestamp(maintenant)
        prenom = str(routine.get("prenom", "")).strip()
        salut = ("Bonjour" if 4 <= ici.hour < 18 else "Bonsoir") + (f" {prenom}" if prenom else "")
        fonctions = sorted(self.reveil.fonctions, key=lambda f: f.RANG_MATIN)
        etapes, groupe, limite = [], ThreadPoolExecutor(len(fonctions)), time.monotonic() + PATIENCE
        for f, travail in [(f, groupe.submit(lambda f=f: f.au_matin(maintenant, routine))) for f in fonctions]:
            try:
                etapes += travail.result(max(0, limite - time.monotonic()))
            except Exception as erreur:
                self.reveil.journal(f"Matin sans {f.nom} : {type(erreur).__name__}")
        groupe.shutdown(wait=False)
        return {"action": 80100, "speech": f"{salut}. Il est {heure_parlee(ici.hour, ici.minute)}.", "routine": etapes}

    def alarme_arretee(self):
        """Une seule fois par minute pour la même alarme."""
        if self.ailleurs() or not self.serveur.francais:
            return
        maintenant = time.time()
        config, sonnerie = self.reveil.config, self.reveil.derniere_sonnerie(maintenant)
        routine = routines.routine_de(config, sonnerie) if sonnerie else routines.par_defaut(config)
        if not routine:
            self.reveil.journal("Alarme sans routine : rien ne suit")
            return
        alarme = sonnerie and (sonnerie.nom or sonnerie.origine or sonnerie.id)
        if self.derniere[0] == alarme and maintenant - self.derniere[1] < 60:
            return
        self.derniere = alarme, maintenant
        lancer(self.jouer, routine, self.reveil.son.coupures, 2)  # le réveil revient d'abord à son cadran

    def jouer(self, routine, coupures, delai=0):
        son, debut = self.reveil.son, time.time()
        self.reveil.journal(f"Routine lancée : {routine.get('id', 'aucune')}")
        radio = None
        if routine.get("radio"):
            radio = routine.get("station")
            if radio not in self.serveur.stations:  # jamais choisie, ou retirée depuis
                radio = son.choix()["station"]
        message = self.composer(debut, routine) if routine.get("annonce") else None
        time.sleep(max(0, debut + delai - time.time()))
        if son.coupures == coupures and message:
            # Le journal est un fichier préparé à part : il suit la routine au lieu d'en faire partie.
            son.routine(message, None if routine.get("journal") else radio)
            radio = radio if routine.get("journal") else None
        if son.coupures != coupures:
            self.reveil.journal("Suite de l'alarme annulée")
        elif routine.get("journal"):
            self.reveil.f.journal.jouer(puis_radio=radio)
        elif radio:
            son.jouer(radio)

    def demarrer(self, routine):
        """À la demande : ce qui jouait s'arrête."""
        son = self.reveil.son
        if son.ecoute:
            son.arreter()
        self.jouer(routine, son.coupures)

    # Page

    def commandes(self):
        return {"routine": self.choisie, "annonce": self.annoncer}

    def choisie(self, donnees):
        routine = routines.trouver(self.reveil.config, donnees["id"])
        if routine is None:
            raise ValueError("cette routine n'existe plus")
        self.reveil.son.commander(self.demarrer, routine)

    def annoncer(self, donnees=None, routine=None):
        """Sans journal ni radio. Sans routine : l'heure et la météo."""
        routine = routine or routines.par_defaut(self.reveil.config) or {}
        self.reveil.son.commander(self.demarrer, {**routine, "annonce": True, "journal": False, "radio": False})

    # Voix

    def phrases(self):
        return [(41, self.demandee)]  # après « arrête la routine »

    def demandee(self, t, phrase, maintenant):
        """« Lance ma routine », « mets la routine de Camille »."""
        if not re.search(r"\broutine\b", t) or not LANCER.search(t):
            return None
        _, routine = routines.designer(t, self.reveil.config.get("routines", []))
        if routine is None:
            return "Je n'ai pas reconnu la routine.", None, None
        return "", None, lambda: self.demarrer(routine)
