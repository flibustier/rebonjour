# Copyright (C) 2026 pichto et flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Après l'alarme : bonjour, météo, rendez-vous, trajet, journal, puis une radio.

Les autres fonctions donnent leurs étapes avec `au_matin`. Le réveil les enchaîne tout seul, chacune à la fin
de la précédente (action 80100) : pas besoin de deviner combien de temps il parle. Voir « Morning routine »
dans ../../docs/actions.md.
"""
import datetime as dt
import time
from concurrent.futures import ThreadPoolExecutor

from noyau.francais import JOURS, heure_parlee
from noyau.outils import lancer

from . import Fonction

PATIENCE = 8  # secondes : au-delà, on parle sans attendre les retardataires


class Matin(Fonction):
    nom = "matin"

    def __init__(self, reveil):
        super().__init__(reveil)
        self.derniere = 0

    def reglages(self):
        return self.reveil.config.get("annonce", {})

    def verifier(self, config):
        if len(str(config.get("annonce", {}).get("prenom", ""))) > 40:
            raise ValueError("prénom trop long")
        if any(j not in JOURS for j in config.get("silence", [])):
            raise ValueError("jour inconnu")

    def ailleurs(self):
        """Un autre programme écrit la routine (`routine_url`)."""
        return bool(self.serveur.conf["routine_url"])

    def capacites(self):
        return [] if self.ailleurs() or not self.serveur.francais else ["matin", "silence"]

    def silencieux(self, instant):
        """Matins où le réveil ne dit rien après l'alarme (réglage `silence`)."""
        quand = dt.datetime.fromtimestamp(instant)
        return quand.hour < 12 and JOURS[quand.weekday()] in self.reveil.config.get("silence", [])

    def composer(self, maintenant):
        """Le message 80100. Une fonction en panne est sautée : l'heure et la radio passent avant tout."""
        choix = self.reglages()
        en_ecran = bool(choix.get("ecran"))
        ici = dt.datetime.fromtimestamp(maintenant)
        prenom = str(choix.get("prenom", "")).strip()
        salut = ("Bonjour" if 4 <= ici.hour < 18 else "Bonsoir") + (f" {prenom}" if prenom else "")
        fonctions = sorted(self.reveil.fonctions, key=lambda f: f.RANG_MATIN)
        etapes, groupe, limite = [], ThreadPoolExecutor(len(fonctions)), time.monotonic() + PATIENCE
        for f, travail in [(f, groupe.submit(lambda f=f: f.au_matin(maintenant, en_ecran))) for f in fonctions]:
            try:
                etapes += travail.result(max(0, limite - time.monotonic()))
            except Exception as erreur:
                self.reveil.journal(f"Matin sans {f.nom} : {type(erreur).__name__}")
        groupe.shutdown(wait=False)
        return {"action": 80100, "speech": f"{salut}. Il est {heure_parlee(ici.hour, ici.minute)}.", "routine": etapes}

    def alarme_arretee(self):
        """Une seule fois par minute."""
        if self.ailleurs() or not self.serveur.francais:
            return
        maintenant = time.time()
        sonnerie = self.reveil.derniere_sonnerie(maintenant)
        if sonnerie and sonnerie.id.startswith("api-") and sonnerie.nom is None:
            return  # un minuteur
        if self.silencieux(maintenant):
            self.reveil.journal("Matin silencieux : rien après l'alarme")
            return
        choix = self.reveil.son.choix()
        parle = bool(self.reglages().get("active"))
        if not (parle or choix["apres"] or choix["journal"]) or maintenant - self.derniere < 60:
            return
        self.derniere = maintenant
        lancer(self.jouer, parle, choix, self.reveil.son.coupures)

    def jouer(self, parle, choix, coupures):
        son, debut = self.reveil.son, time.time()
        radio = choix["station"] if choix["apres"] else None
        message = self.composer(debut) if parle else None
        time.sleep(max(0, debut + 2 - time.time()))  # le réveil revient à son cadran
        if son.coupures == coupures and message:
            # Le journal est un fichier préparé à part : il suit la routine au lieu d'en faire partie.
            son.routine(message, None if choix["journal"] else radio)
            radio = radio if choix["journal"] else None
        if son.coupures != coupures:
            self.reveil.journal("Suite de l'alarme annulée")
        elif choix["journal"]:
            self.reveil.f.journal.jouer(puis_radio=bool(radio))
        elif radio:
            son.jouer(radio)

    def annoncer(self, donnees=None):
        """Depuis la page : la routine, sans la radio."""
        self.reveil.exiger_connexion()
        lancer(lambda: self.reveil.son.routine(self.composer(time.time())))

    def commandes(self):
        return {"annonce": self.annoncer}
