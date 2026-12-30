# Copyright (C) 2026 pichto et flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""La page web et ses commandes (/api/…), décrites dans ../../web/README.md.

Pas de mot de passe : à garder sur le réseau de la maison, jamais sur Internet.
"""
import json
import os
import re
from urllib.parse import parse_qsl, urlsplit

from .liaison import Requete
from .outils import Refus, journal

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "web", "index.html")
# Adresse IP, nom simple ou nom local. Un site extérieur pourrait sinon faire pointer son nom vers cette page,
# et s'en servir à travers votre navigateur.
HOTE = re.compile(r"(\d+\.\d+\.\d+\.\d+|[a-z0-9-]+(\.(local|lan|home\.arpa|internal))?)")
ENTETES = {
    "Content_Security_Policy": ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                                "frame-ancestors 'none'"),
    "X_Content_Type_Options": "nosniff", "Referrer_Policy": "no-referrer"}


def nom_permis(hote, permis=()):
    nom = re.sub(r":\d+$", "", hote).lower()
    return bool(HOTE.fullmatch(nom)) or nom in permis


def requete_page(serveur):
    permis = {h.lower() for h in serveur.conf["hosts"]}

    class Page(Requete):
        timeout = 20

        def rendre(self, code, contenu):
            self.repondre(code, json.dumps(contenu, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                          Cache_Control="no-store", **ENTETES)

        def do_GET(self):
            self.traiter(self.lire)

        def do_POST(self):
            self.traiter(self.commander)

        def traiter(self, methode):
            if not nom_permis(self.headers.get("Host", ""), permis):
                self.close_connection = True
                self.rendre(403, {"erreur": "Adresse non autorisée"})
                return
            url = urlsplit(self.path)
            try:
                methode(url.path, dict(parse_qsl(url.query)))
            except Refus as erreur:
                self.rendre(erreur.code, {"erreur": str(erreur)})
            except ConnectionError as erreur:
                self.rendre(503, {"erreur": str(erreur)})
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as erreur:
                self.rendre(400, {"erreur": f"Réglage refusé : {erreur}"})

        def etat(self, reveil):
            """`reveils` : la page montre un sélecteur s'il y en a plusieurs."""
            return {**reveil.etat(), "reveil": reveil.nom,
                    "reveils": [{"id": r.nom, "nom": r.nom, "connecte": r.connecte()} for r in serveur.reveils.values()]}

        def lire(self, chemin, parametres):
            if chemin == "/":
                with open(PAGE, "rb") as f:
                    self.repondre(200, f.read(), "text/html; charset=utf-8", Cache_Control="no-store", **ENTETES)
                return
            if chemin.startswith("/logo/"):
                contenu, genre = serveur.image(chemin[6:]) or (None, None)
                if not contenu:
                    raise Refus("Pas de logo", 404)
                self.repondre(200, contenu, genre, Cache_Control="max-age=86400", **ENTETES)
                return
            reveil = serveur.trouver(parametres.get("reveil"))
            if chemin == "/api/etat":
                self.rendre(200, self.etat(reveil))
                return
            for f in reveil.fonctions:
                methode = f.lectures().get(chemin[5:]) if chemin.startswith("/api/") else None
                if methode:
                    self.rendre(200, methode(parametres))
                    return
            raise Refus("Page inconnue", 404)

        def commander(self, chemin, parametres):
            donnees = self.corps(900_000)  # un logo ajouté, au plus
            # Un autre site ne peut pas envoyer cet en-tête sans autorisation.
            if self.headers.get("X-Reveil") != "1":
                raise Refus("Requête refusée", 403)
            donnees = json.loads(donnees)
            if not isinstance(donnees, dict):
                raise ValueError("demande illisible")
            reveil = serveur.trouver(parametres.get("reveil"))
            nom = chemin[5:] if chemin.startswith("/api/") else ""
            if nom == "config":
                attendue = self.headers.get("X-Version")
                if attendue and attendue != reveil.version():
                    self.rendre(409, {**self.etat(reveil), "erreur": "Réglages modifiés ailleurs, page actualisée"})
                    return
                reveil.enregistrer(donnees)
                resultat = None
            elif nom == "essai":
                resultat = reveil.essayer(donnees.get("son"))
            else:
                methode = next((f.commandes()[nom] for f in reveil.fonctions if nom in f.commandes()), None)
                if methode is None:
                    raise Refus("Commande inconnue", 404)
                resultat = methode(donnees)
            self.rendre(200, self.etat(reveil) if resultat is None else resultat)

    if not os.path.exists(PAGE):
        journal(f"ATTENTION : la page {PAGE} est introuvable")
    return Page
