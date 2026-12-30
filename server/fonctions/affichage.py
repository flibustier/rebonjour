# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Cadran et luminosité, de jour et de nuit (action 79001).

Le message contient toujours tous les champs : le réveil remet ses valeurs par défaut (anglais, aiguilles,
100 %) pour ceux qui manquent.

Le mode nuit d'origine (appui long, action 79030) coupe le Wi-Fi : le serveur ne pourrait plus modifier une
alarme ni remettre l'affichage de jour. Il n'est donc pas utilisé ici.
"""
import datetime as dt
import os
import re
import time

from . import Fonction

DEFAUT = {"cadran": 1, "jour": 100, "auto": True, "cadran_nuit": 2, "nuit": 20,
          "debut": "22:00", "fin": "07:00", "fin_weekend": "08:00"}
AVANT_SONNERIE = 20  # secondes : l'affichage de jour est en place quand l'alarme sonne


def reglages(config):
    """Réglages complets, ou None si rien n'a encore été choisi sur la page."""
    if "affichage" not in config:
        return None
    choix = {**DEFAUT, **config["affichage"]}
    for nom in ("jour", "nuit"):
        if type(choix[nom]) is not int or not 1 <= choix[nom] <= 100:
            raise ValueError("luminosité de 1 à 100")
    if any(choix[nom] not in (1, 2) for nom in ("cadran", "cadran_nuit")) or type(choix["auto"]) is not bool:
        raise ValueError("cadran inconnu")
    for nom in ("debut", "fin", "fin_weekend"):
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(choix[nom])):
            raise ValueError("heure de nuit incorrecte")
    return choix


def fuseau():
    """Fuseau de cette machine, par exemple Europe/Zurich."""
    chemin = os.path.realpath("/etc/localtime")
    return chemin.split("zoneinfo/")[-1] if "zoneinfo/" in chemin else "Europe/Paris"


def periode(choix, instant, sonneries=(), conge=lambda jour: False):
    """(début, fin) de la nuit en cours, ou de la dernière. La nuit finit juste avant la première sonnerie de
    la matinée ; sans alarme, à l'heure choisie pour la semaine, ou pour le week-end et les vacances."""
    def moment(jour, heure):
        return dt.datetime.combine(jour, dt.time.fromisoformat(heure)).timestamp()

    def heure_de_fin(jour):
        return choix["fin_weekend" if jour.weekday() >= 5 or conge(jour) else "fin"]
    soir = dt.date.fromtimestamp(instant)
    if moment(soir, choix["debut"]) > instant:
        soir -= dt.timedelta(days=1)
    matin = soir if choix["debut"] < heure_de_fin(soir) else soir + dt.timedelta(days=1)
    debut, fin = moment(soir, choix["debut"]), moment(matin, heure_de_fin(matin))
    matinales = [s for s in sonneries
                 if s > debut and moment(matin, "03:00") <= s <= moment(matin, "12:00")]
    return debut, min(matinales) - AVANT_SONNERIE if matinales else fin


class Affichage(Fonction):
    nom = "affichage"
    PAUSE = 5

    def __init__(self, reveil):
        super().__init__(reveil)
        self.envoye = None      # dernier message envoyé
        self.nuit_finie = None  # début de la dernière nuit terminée

    def verifier(self, config):
        reglages(config)

    def capacites(self):
        return ["nuit"]

    def nuit(self, maintenant):
        choix = reglages(self.reveil.config)
        if choix is None or not choix["auto"]:
            return False
        # Les sonneries déjà passées ce matin comptent aussi.
        sonneries = [s.instant for s in self.reveil.calculer(maintenant - 86400)]
        debut, fin = periode(choix, maintenant, sonneries, self.conge)
        if maintenant >= fin:
            self.nuit_finie = debut
        # Une alarme ajoutée dans la matinée ne doit pas ramener l'affichage de nuit.
        return debut != self.nuit_finie

    def conge(self, jour):
        return any(self.reveil.partout("jour_de_conge", jour))

    def message(self, nuit):
        base = self.serveur.conf["settings"]
        choix = reglages(self.reveil.config) or {**DEFAUT, "cadran": base["clock"], "jour": base["luminosity"]}
        return {"action": 79001, "language": base["language"], "measurement": base["measurement"],
                "timezone": base["timezone"] or fuseau(),
                "clock": choix["cadran_nuit" if nuit else "cadran"], "luminosity": choix["nuit" if nuit else "jour"]}

    def envoyer(self, maintenant, tout_de_suite=False):
        """Attend la fin d'une sonnerie, d'une parole ou de la radio, sauf si on vient de changer le réglage."""
        reveil = self.reveil
        with reveil.verrou:
            message = self.message(self.nuit(maintenant))
            if message == self.envoye or not reveil.connecte() or reveil.son.en_routine():
                return
            if not tout_de_suite and (reveil.sonnerie_en_cours(maintenant) or reveil.son.ecoute
                                      or reveil.son.verrou.locked()):
                return
            reveil.repondre(message)
            self.envoye = message
            reveil.journal(f"Affichage : luminosité {message['luminosity']}, cadran {message['clock']}")

    def connexion(self):
        self.envoye = self.message(self.nuit(time.time()))
        self.reveil.repondre(self.envoye)

    def reglages_changes(self, anciens):
        if anciens.get("affichage") != self.reveil.config.get("affichage"):
            self.nuit_finie = None
        self.envoyer(time.time(), tout_de_suite=True)

    def passer(self, maintenant):
        self.envoyer(maintenant)
