# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Luminosite et cadran du reveil, de jour et de nuit (action 79001).

Le message contient toujours tous les champs : le reveil remet ses valeurs par defaut
(anglais, aiguilles, 100 %) pour ceux qui manquent.

Le mode nuit d'origine (appui long, action 79030) coupe le Wi-Fi : le serveur ne pourrait plus
modifier une alarme ni remettre l'affichage de jour. Il n'est donc pas utilise ici.
"""
import datetime as dt
import os
import re

import bonjour_vacances

DEFAUT = {"cadran": 1, "jour": 100, "auto": True, "cadran_nuit": 2, "nuit": 20,
          "debut": "22:00", "fin": "07:00", "fin_weekend": "08:00"}
AVANT_SONNERIE = 20  # secondes : l'affichage de jour est en place quand l'alarme sonne


def reglages(config):
    """Reglages complets, ou None si rien n'a encore ete choisi sur la page."""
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


def periode(choix, instant, sonneries=()):
    """(debut, fin) de la nuit en cours, ou de la derniere. La nuit finit juste avant la premiere
    sonnerie de la matinee ; sans alarme, a l'heure choisie pour la semaine, ou pour le week-end et les vacances."""
    def moment(jour, heure):
        return dt.datetime.combine(jour, dt.time.fromisoformat(heure)).timestamp()

    def heure_de_fin(jour):
        return choix["fin_weekend" if jour.weekday() >= 5 or bonjour_vacances.conge(jour) else "fin"]
    soir = dt.date.fromtimestamp(instant)
    if moment(soir, choix["debut"]) > instant:
        soir -= dt.timedelta(days=1)
    matin = soir if choix["debut"] < heure_de_fin(soir) else soir + dt.timedelta(days=1)
    debut, fin = moment(soir, choix["debut"]), moment(matin, heure_de_fin(matin))
    matinales = [s for s in sonneries
                 if s > debut and moment(matin, "03:00") <= s <= moment(matin, "12:00")]
    return debut, min(matinales) - AVANT_SONNERIE if matinales else fin


def message(config, nuit):
    choix = reglages(config)
    if choix is None:
        return None
    nuit = nuit and choix["auto"]
    return {"action": 79001, "language": "fr_FR",
            "clock": choix["cadran_nuit" if nuit else "cadran"],
            "measurement": "metric", "timezone": fuseau(),
            "luminosity": choix["nuit" if nuit else "jour"]}
