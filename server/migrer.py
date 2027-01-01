#!/usr/bin/env python3
# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Reprend les réglages d'un ancien serveur. L'ancien dossier n'est que lu.

    python3 migrer.py /var/lib/reveil [numéro de série]      depuis community/bonjour-pichto
    python3 migrer.py ancien/data [numéro de série]          depuis l'ancien server/ (alarms.json et page.json)

À lancer dans ce dossier, serveur arrêté, une fois config.json écrit. Le numéro de série n'est utile qu'avec
plusieurs réveils. Rien n'est écrasé : s'il y a déjà des réglages, le programme s'arrête.
"""
import datetime as dt
import json
import os
import shutil
import sys

from noyau.francais import JOURS
from noyau.outils import ecrire, lire
from noyau.routines import convertir as convertir_matin
from rebonjour import lire_config

PARTAGES = ("vacances.ics", "vacances.json", "maison.json", "maison_cles.json", "maison_minuteries.json",
            "maison_phrases.json", "voiture_cle.json")


def convertir(alarmes, page):
    """Les réglages de l'ancien server/, au format de la page."""
    reveils = []
    for a in alarmes.get("alarms", []):
        if a.get("kind"):  # rappel ou essai
            continue
        r = {"nom": a.get("name", a["id"]), "actif": not a.get("off"), "son": int(a["sound"][-1])}
        if a.get("radio"):
            r["radio"] = a["radio"]
        if "timestamp" in a:
            quand = dt.datetime.fromtimestamp(a["timestamp"])
            r.update(heure=f"{quand:%H:%M}", date=quand.date().isoformat())
        else:
            r.update(heure=a["time"], jours=[JOURS[j] for j in a["days"]])
            if a.get("skip"):
                r["sauf"] = a["skip"]
        reveils.append(r)
    config = {"reveils": reveils, "routines": []}
    if page.get("snooze"):
        config["rappel_minutes"] = page["snooze"]
    if page.get("volume") is not None:
        config["volume"] = dict.fromkeys(("alarme", "annonce", "radio"), page["volume"])
    if page.get("settings"):
        # Pas de nuit automatique : l'ancien serveur n'en avait pas.
        config["affichage"] = {"cadran": page["settings"]["clock"], "jour": page["settings"]["luminosity"], "auto": False}
    return config


def migrer(ancien, dossier, serie):
    """Donne la liste de ce qui a été repris."""
    a = lambda nom: os.path.join(ancien, nom)  # noqa: E731
    d = lambda nom: os.path.join(dossier, nom)  # noqa: E731
    if os.path.exists(d(f"{serie}/reveils.json")):
        sys.exit(f"{d(serie)} contient déjà des réglages : rien n'a été changé")
    os.makedirs(d(serie), exist_ok=True)
    faits = []
    if os.path.exists(a("reveils.json")):
        for nom, vers in [("reveils.json", f"{serie}/reveils.json"), ("agenda.json", f"{serie}/agenda.json"),
                          *((n, n) for n in PARTAGES)]:
            if os.path.exists(a(nom)) and not os.path.exists(d(vers)):
                shutil.copyfile(a(nom), d(vers))
                os.chmod(d(vers), 0o600)
                faits.append(nom)
        try:
            with open(d(f"{serie}/reveils.json"), encoding="utf-8") as f:
                config = json.load(f)
        except ValueError:  # le serveur le dira, et ne touchera pas aux alarmes du réveil
            return faits
        neuve = convertir_matin(config, [x["id"] for x in lire(d(f"{serie}/agenda.json"), [])])
        if neuve is not config:
            ecrire(d(f"{serie}/reveils.json"), neuve)
            faits.append("réglages du matin convertis en routine")
    elif os.path.exists(a("alarms.json")):
        page = lire(a("page.json"), {})
        ecrire(d(f"{serie}/reveils.json"), convertir(lire(a("alarms.json"), {}), page))
        faits.append("alarmes et réglages")
        if page.get("wake_word"):
            ecrire(d(f"{serie}/mot.json"), True)
        if page.get("radios"):
            ecrire(d("radios.json"), {**lire(d("radios.json"), {}), **{
                i: {"name": r["name"], "url": r["url"], "v": r["v"]} for i, r in page["radios"].items()}})
            os.makedirs(d("images"), exist_ok=True)
            for i in page["radios"]:
                for genre, vers in (("logo", "logo"), ("screen", "ecran")):
                    if os.path.exists(a(f"pictures/{i}.{genre}.jpg")):
                        shutil.copyfile(a(f"pictures/{i}.{genre}.jpg"), d(f"images/{i}.{vers}.jpg"))
            faits.append(f"{len(page['radios'])} radios ajoutées")
    else:
        sys.exit(f"Ni reveils.json ni alarms.json dans {ancien}")
    return faits


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    conf = lire_config("config.json")
    serie = sys.argv[2] if len(sys.argv) == 3 else next(iter(conf["clocks"]), None)
    if serie not in conf["clocks"]:
        sys.exit("Écrivez d'abord le numéro de série du réveil dans config.json")
    print("Repris :", ", ".join(migrer(sys.argv[1], conf["data"], serie)))


if __name__ == "__main__":
    main()
