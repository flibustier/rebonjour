# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Un autre programme peut répondre aux phrases (`ask_url`) et écrire la routine du matin (`routine_url`).

Il reçoit du JSON et rend la réponse du réveil, en JSON : voir ../README.md et ../../home-assistant.
"""
import json
import time
import urllib.request

from noyau.liaison import verifier
from noyau.outils import lancer

from . import Fonction


class Exterieur(Fonction):
    nom = "exterieur"

    def appeler(self, adresse, contenu):
        demande = urllib.request.Request(adresse, json.dumps({**contenu, "clock": self.reveil.nom}).encode(),
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(demande, timeout=20) as reponse:
            recu = json.load(reponse)
        if recu:
            verifier(recu)
        return self.completer(recu)

    def completer(self, message):
        """{"action": 78010, "radio": "fip"} suffit : l'adresse et l'image sont ajoutées ici."""
        if message.get("action") == 78010 and "player" not in message:
            if message.get("radio") not in self.serveur.stations:
                raise ValueError("radio inconnue")
            return {"action": 78010, "player": self.reveil.son.lecteur(message["radio"])}
        if message.get("routine"):
            return {**message, "routine": [self.completer(e) for e in message["routine"]]}
        return message

    def repondre(self, phrase):
        """Le message pour le réveil, ou None : aucun programme n'est branché, ou il rend la main avec {}."""
        adresse = self.serveur.conf["ask_url"]
        if not adresse:
            return None
        try:
            return self.appeler(adresse, {"text": phrase}) or None
        except Exception as erreur:
            self.reveil.journal(f"ask_url en erreur : {erreur!r}")
            return {"speech": "Désolé, je n'ai pas pu répondre." if self.serveur.francais else "Sorry, I could not answer."}

    def alarme_arretee(self):
        if self.serveur.conf["routine_url"]:
            lancer(self.routine)

    def routine(self):
        """En cas de panne, ne rien dire : l'alarme a fait son travail."""
        debut, session = time.time(), self.reveil.session
        try:
            message = self.appeler(self.serveur.conf["routine_url"], {"event": "alarm_stopped"})
        except Exception as erreur:
            self.reveil.journal(f"routine_url en erreur : {erreur!r}")
            return
        time.sleep(max(0, debut + 2 - time.time()))
        if message and self.reveil.session is session:
            self.reveil.envoyer_message(message)
