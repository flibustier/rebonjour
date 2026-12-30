#!/usr/bin/env python3
# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Serveur pour le réveil Holi Bonjour. Python 3.9 ou plus récent, sans rien installer.

    python3 rebonjour.py [config.json]

    noyau/       la liaison avec le réveil, les alarmes, le son, la page
    fonctions/   tout le reste, un fichier par fonction : météo, agenda, trains, voix…
"""
import json
import os
import sys
import threading

from noyau.api import requete_api
from noyau.flux import requete_radio
from noyau.liaison import certificat, ecouter, requete_reveil
from noyau.outils import journal
from noyau.page import requete_page
from noyau.serveur import Serveur, lire_radios

ICI = os.path.dirname(os.path.abspath(__file__))
DEFAUTS = {
    "clocks": [],                 # numéros de série permis : ["0123…"], ou avec un nom : {"0123…": "Chambre"}
    "page": "127.0.0.1:8088",     # la page. Pour la maison entière : "0.0.0.0:8088". Vide : pas de page
    "hosts": [],                  # noms permis pour ouvrir la page, par exemple "reveil.example.org"
    "api": "127.0.0.1:8099",      # API locale, sans mot de passe : à garder sur cette machine
    "https_port": 443,            # le réveil se connecte toujours au port 443
    "http_port": 8080,            # les radios, lues par le réveil
    "public_url": "",             # adresse de http_port vue du réveil ; vide : trouvée toute seule
    "data": "data",               # alarmes, clés, certificat
    "settings": {"language": "fr_FR", "clock": 1, "measurement": "metric", "timezone": "", "luminosity": 100},
    "radios": {},                 # {"fip": {"name": "FIP", "url": "https://…"}} ; vide : la liste de radios.json
    "ask_url": "",                # un autre programme répond à ce que vous dites
    "routine_url": "",            # un autre programme écrit la routine du matin
}


def lire_config(chemin):
    with open(chemin, encoding="utf-8") as f:
        donnee = json.load(f)
    inconnus = set(donnee) - set(DEFAUTS)
    if inconnus:
        sys.exit(f"Réglages inconnus dans {chemin} : {', '.join(sorted(inconnus))}")
    conf = {**DEFAUTS, **donnee}
    # Le réveil remet à zéro chaque réglage absent.
    conf["settings"] = {**DEFAUTS["settings"], **conf["settings"]}
    if not isinstance(conf["clocks"], dict):
        conf["clocks"] = {serie: "Réveil" + (f" {n + 1}" if n else "") for n, serie in enumerate(conf["clocks"])}
    if len(set(conf["clocks"].values())) != len(conf["clocks"]) or len(conf["clocks"]) > 26:
        sys.exit("Chaque réveil doit avoir son propre nom")
    if any(not serie.isalnum() for serie in conf["clocks"]):
        sys.exit("Un numéro de série ne contient que des lettres et des chiffres")
    conf["radios"] = conf["radios"] or lire_radios(os.path.join(ICI, "radios.json"))
    if any("400" in x for x in (conf["public_url"], str(conf["http_port"]), *conf["radios"])):
        sys.exit("Le réveil ignore les adresses qui contiennent 400 : changez public_url, http_port ou la radio")
    return conf


def main():
    conf = lire_config(sys.argv[1] if len(sys.argv) > 1 else "config.json")
    os.makedirs(conf["data"], exist_ok=True)
    serveur = Serveur(conf)
    ecouter("0.0.0.0", conf["https_port"], requete_reveil(serveur), certificat(conf["data"]))
    ecouter("0.0.0.0", conf["http_port"], requete_radio(serveur))
    for nom, requete in (("api", requete_api), ("page", requete_page)):
        if conf[nom] and serveur.reveils:
            hote, port = conf[nom].rsplit(":", 1)
            ecouter(hote, int(port), requete(serveur))
            journal(f"{nom} : http://{conf[nom]}/")
    serveur.demarrer()
    journal(f"Prêt : réveils sur le port {conf['https_port']}, radios sur {conf['http_port']}")
    threading.Event().wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
