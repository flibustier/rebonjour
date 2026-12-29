# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Page web de reglage du reveil, lancee par bonjour_alarmes.py.

Pas de mot de passe : a garder sur le reseau de la maison, jamais sur Internet.
"""
import datetime as dt
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import bonjour_maison
import bonjour_meteo
import bonjour_radio
import bonjour_train
import bonjour_vacances
import bonjour_voiture

ICI = os.path.dirname(os.path.abspath(__file__))
# La page est commune au depot (dossier web/). Une fois installe, elle est copiee a cote des programmes.
PAGE = next((p for p in (os.path.join(ICI, "bonjour_web.html"), os.path.join(ICI, "..", "..", "web", "index.html"))
             if os.path.exists(p)), "bonjour_web.html")
# Adresse IP, nom simple ou nom .local : bloque les sites qui viseraient cette page.
HOTE = re.compile(r"^(\d+\.\d+\.\d+\.\d+|[A-Za-z0-9-]+(\.(local|lan|home\.arpa|internal))?)(:\d+)?$")

NOMS = set()  # autres noms permis, donnes par --nom


def nom_permis(hote):
    """Un site exterieur ne doit pas atteindre la page en faisant pointer son nom vers ce serveur."""
    return bool(HOTE.match(hote)) or re.sub(r":\d+$", "", hote).lower() in NOMS


def demarrer(reveils, adresse, port, journal):
    class Handler(BaseHTTPRequestHandler):
        timeout = 15

        def log_message(self, *args):
            pass

        def repondre(self, code, corps, genre="application/json"):
            if not isinstance(corps, bytes):
                corps = json.dumps(corps, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", genre + ("" if genre.startswith("image/")
                                                      else "; charset=utf-8"))
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "max-age=86400" if genre.startswith("image/")
                             else "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(corps)

        def hote_permis(self):
            if nom_permis(self.headers.get("Host", "")):
                return True
            self.repondre(403, {"erreur": "Adresse non autorisée"})
            return False

        def do_GET(self):
            if not self.hote_permis():
                return
            if self.path == "/":
                with open(PAGE, "rb") as handle:
                    self.repondre(200, handle.read(), "text/html")
            elif self.path.startswith("/logo/"):
                nom = self.path[len("/logo/"):]
                logo = bonjour_radio.lire_logo(nom) if nom in bonjour_radio.STATIONS else None
                if logo:
                    self.repondre(200, logo, "image/jpeg")
                else:
                    self.repondre(404, {"erreur": "Pas de logo"})
            elif self.path == "/api/etat":
                self.repondre(200, reveils.etat())
            elif self.path.startswith("/api/lieux?"):
                nom = parse_qs(urlsplit(self.path).query).get("q", [""])[0].strip()[:80]
                try:
                    self.repondre(200, bonjour_meteo.chercher_lieux(nom) if len(nom) > 1 else [])
                except (OSError, ValueError, KeyError):
                    self.repondre(502, {"erreur": "Recherche de commune indisponible"})
            else:
                self.repondre(404, {"erreur": "Page inconnue"})

        def do_POST(self):
            if not self.hote_permis():
                return
            # Un autre site ne peut pas envoyer cet en-tete sans autorisation.
            if self.headers.get("X-Reveil") != "1":
                self.repondre(403, {"erreur": "Requête refusée"})
                return
            try:
                taille = int(self.headers.get("Content-Length") or 0)
                if not 0 < taille <= 100_000:
                    raise ValueError("taille incorrecte")
                donnees = json.loads(self.rfile.read(taille).decode("utf-8"))
                if self.path == "/api/config":
                    attendue = self.headers.get("X-Version")
                    if attendue and attendue != reveils.version():
                        self.repondre(409, {**reveils.etat(),
                                            "erreur": "Réglages modifiés ailleurs, page actualisée"})
                        return
                    journal(f"Reglages modifies depuis {self.client_address[0]}")
                    reveils.enregistrer_config(donnees)
                elif self.path == "/api/parler":
                    texte = str(donnees["texte"]).strip()[:500]
                    if not texte:
                        raise ValueError("texte vide")
                    reveils.parler(texte)
                elif self.path == "/api/essai":
                    son = donnees.get("son")
                    reveils.essayer(20 if son else 60, int(son or 1))
                elif self.path == "/api/mot":
                    reveils.commander_mot(donnees["commencer"] is True)
                elif self.path == "/api/voix":
                    reveils.exiger_connexion()
                    reveils.lancer(reveils.ecouter, str(donnees["texte"])[:300])
                elif self.path == "/api/oublier":
                    reveils.maison.oublier_phrase(str(donnees["phrase"]))
                elif self.path == "/api/meteo":
                    reveils.montrer_meteo()
                elif self.path == "/api/radio":
                    reveils.commander_radio(donnees["jouer"] is True, donnees.get("journal") is True,
                                            donnees.get("station"))
                elif self.path == "/api/agenda":
                    reveils.agendas.ajouter(donnees["lien"])
                elif self.path == "/api/agenda/retirer":
                    reveils.agendas.retirer(donnees["id"])
                elif self.path == "/api/condition":
                    self.repondre(200, {**reveils.etat(),
                                        "message": reveils.essayer_condition(donnees["nom"])})
                    return
                elif self.path == "/api/voiture":
                    trajet = {"gare": str(donnees["gare"])[:100], "destination": str(donnees["destination"])[:100],
                              "heure": donnees["heure"]}
                    bonjour_voiture.verifier({"heure": "", "voiture": trajet})
                    try:
                        duree = bonjour_voiture.comparer(trajet, dt.date.fromisoformat(donnees["jour"]), time.time())
                    except OSError as error:
                        raise ConnectionError(f"Google Maps ne répond pas : {error}")
                    self.repondre(200, duree)
                    return
                elif self.path == "/api/trains":
                    try:
                        trains = bonjour_train.proposer(str(donnees["gare"])[:100], str(donnees["destination"])[:100],
                                                        dt.date.fromisoformat(donnees["jour"]), donnees["heure"])
                    except OSError:
                        raise ConnectionError("L'horaire des trains ne répond pas")
                    self.repondre(200, {"trains": trains})
                    return
                elif self.path == "/api/vacances":
                    bonjour_vacances.choisir(str(donnees["region"]), time.time(), journal)
                    reveils.actualiser_vacances()
                elif self.path == "/api/telephone":
                    try:
                        reveils.maison.notifier("Essai du réveil", "Les alertes de trajet arriveront ici.")
                    except bonjour_maison.Injoignable as error:
                        raise ConnectionError(f"Notification impossible : {error}")
                elif self.path == "/api/annonce":
                    reveils.annoncer()
                else:
                    self.repondre(404, {"erreur": "Commande inconnue"})
                    return
                self.repondre(200, reveils.etat())
            except ConnectionError as error:
                self.repondre(503, {"erreur": str(error)})
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
                self.repondre(400, {"erreur": f"Réglage refusé : {error}"})

    class Serveur(ThreadingHTTPServer):
        request_queue_size = 64  # la page demande tous les logos a la fois

    serveur = Serveur((adresse, port), Handler)
    serveur.daemon_threads = True
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    journal(f"Page de reglage : http://{adresse}:{port}/")
