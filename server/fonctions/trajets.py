# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Ce que partagent les trajets en train et en voiture : quelles alarmes ils suivent, et comment les décaler."""
import datetime as dt

from noyau.sonneries import decision

from . import Fonction


def depart_prevu(trajet, jour):
    return int(dt.datetime.combine(jour, dt.time.fromisoformat(trajet["heure"])).timestamp())


class Trajets(Fonction):
    """`nom` est aussi le champ de l'alarme qui décrit le trajet : gare, destination, heure."""

    def __init__(self, reveil):
        super().__init__(reveil)
        self.etats = {}  # (jour, gare, destination, heure) -> ce qu'on sait, et ce qui a déjà été dit

    def trajets_du_jour(self, jour):
        """{(jour, gare, destination, heure): (trajet, sonneries)}, sans le décalage dû au trajet."""
        debut, trouves = dt.datetime.combine(jour, dt.time()).timestamp(), {}
        with self.reveil.verrou:
            autres = {c: d for c, d in self.reveil.decisions.items() if d["champ"] != self.nom}
            for alarme in self.reveil.config["reveils"]:
                trajet = alarme.get(self.nom)
                if not trajet:
                    continue
                sonneries = [s for s in self.reveil.calculer(debut - 1, autres, [alarme])
                             if debut <= s.instant < depart_prevu(trajet, jour)]
                if sonneries:
                    cle = (jour, trajet["gare"], trajet["destination"], trajet["heure"])
                    trouves.setdefault(cle, (trajet, []))[1].extend(sonneries)
        return trouves

    def decalage(self, cle):
        return self.reveil.decisions.get(cle, {}).get("decalage", 0)

    def decaler(self, cle, prevu, sonneries, secondes, texte):
        noms = {s.nom for s in sonneries}
        alarme = next(a for a in self.reveil.config["reveils"] if a["nom"] in noms)
        self.reveil.decider(cle, decision(alarme, self.nom, [s.base for s in sonneries], prevu, secondes, texte))

    def matin_silencieux(self, instant):
        return self.reveil.f.matin.silencieux(instant)
