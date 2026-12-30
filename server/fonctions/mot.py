# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Le mot clé. Le réveil fait répéter quatre fois une phrase et calcule lui-même l'empreinte."""
import threading
import time

from noyau.outils import ecrire, lancer, lire

from . import Fonction

APPRENDRE, ANNULER = 79010, 79011


class Mot(Fonction):
    nom = "mot"

    def __init__(self, reveil):
        super().__init__(reveil)
        self.connu = lire(reveil.fichier("mot.json"))  # empreinte enregistrée dans le réveil ? None : on ne sait pas
        self.fini = threading.Event()

    def etat(self, maintenant):
        return {"mot": self.connu}

    def noter(self, connu):
        if connu != self.connu:
            self.connu = connu
            ecrire(self.reveil.fichier("mot.json"), connu)

    def evenement(self, action, details):
        if action == "BIOMETRY":
            if details.get("SET") is not None:
                self.noter(str(details["SET"]).lower() == "true")
            self.fini.set()
        elif str(action).startswith("TRIGGER_WORD_DETECT") and "BUTTON" not in action:
            self.noter(True)

    def commandes(self):
        return {"mot": self.commander}

    def commander(self, donnees):
        self.reveil.exiger_connexion()
        if donnees["commencer"] is not True:
            self.reveil.repondre({"action": ANNULER})
            self.fini.set()
            return
        if self.reveil.sonnerie_recente(time.time()):
            raise ValueError("attendez 10 minutes après une sonnerie")
        if self.reveil.son.ecoute:
            self.reveil.son.arreter()
        lancer(self.apprendre)

    def apprendre(self):
        with self.reveil.son.verrou:  # aucun autre son ni réglage pendant l'enregistrement
            self.fini.clear()
            self.reveil.repondre({"action": APPRENDRE})
            self.fini.wait(90)
