#!/usr/bin/env python3
# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Enregistre les clés facultatives : Home Assistant, API d'IA, Google Maps. Rien ne s'affiche.

    python3 cles.py [config.json]

Lancez-le avec le même compte que le serveur, puis redémarrez le serveur.
"""
import getpass
import json
import os
import sys

from noyau.outils import ecrire, lire

QUESTIONS = (("maison_cles.json", "home_assistant", "Jeton Home Assistant (alertes sur le téléphone, ordres pour la maison)"),
             ("maison_cles.json", "claude", "Clé de l'API d'IA, Anthropic (ordres pour la maison)"),
             ("voiture_cle.json", "google", "Clé Google Maps, Routes API (trajets en voiture)"))


def main():
    chemin = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    with open(chemin, encoding="utf-8") as f:
        dossier = json.load(f).get("data", "data")
    for fichier, nom, question in QUESTIONS:
        fichier = os.path.join(dossier, fichier)
        cles = lire(fichier, {})
        garder = " (Entrée : garder l'actuelle)" if cles.get(nom) else " (Entrée : aucune)"
        reponse = getpass.getpass(f"{question}{garder} : ").strip()
        if reponse:
            ecrire(fichier, {**cles, nom: reponse})
    print("Redémarrez le serveur pour utiliser ces clés.")


if __name__ == "__main__":
    main()
