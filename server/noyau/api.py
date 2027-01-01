# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""L'API locale, pour vos propres programmes : voir « Use » dans ../README.md.

GET /state, GET /alarms, POST /alarms, DELETE /alarms/<id>, POST /say {"text"}, POST /response {…}.
Avec plusieurs réveils : ?clock=<nom>. Sans ce choix, c'est le premier.
"""
import datetime as dt
import json
import time
from urllib.parse import parse_qsl, unquote, urlsplit

from .francais import JOURS
from .liaison import Requete, verifier
from .outils import Refus
from .routines import par_defaut
from .sonneries import heure, unique


def en_anglais(alarme):
    """Une alarme des réglages, telle que l'API la montre."""
    d = {"id": alarme["nom"], "time": alarme["heure"], "sound": f"sound_{alarme.get('son', 1)}",
         "radio": alarme.get("radio"), "routine": alarme.get("routine"), "on": alarme.get("actif", True)}
    return {**d, "date": alarme["date"]} if "date" in alarme else {
        **d, "days": [JOURS.index(j) for j in alarme["jours"]]}


def lister(reveil):
    return [en_anglais(a) for a in reveil.config["reveils"]] + [
        {"id": s.id, "timestamp": s.instant, "sound": f"sound_{s.son}", "radio": s.radio}
        for s in reveil.extra if s.instant > time.time()]


def ajouter(reveil, d):
    sons = [f"sound_{n}" for n in range(1, 9)]
    if d.get("sound", "sound_1") not in sons:
        raise ValueError("sound must be sound_1 to sound_8")
    son = sons.index(d.get("sound", "sound_1")) + 1
    if d.get("radio") and d["radio"] not in reveil.serveur.stations:
        raise ValueError("unknown radio")
    if "timestamp" in d:  # à la seconde près : un minuteur, par exemple
        instant = int(d["timestamp"])
        if instant <= time.time():
            raise ValueError("this time is in the past")
        sonnerie = unique("api", instant, son, d.get("radio"))
        reveil.ajouter_extra(sonnerie)
        return next(a for a in lister(reveil) if a["id"] == sonnerie.id)
    try:
        moment = heure(str(d.get("time")).zfill(5))
    except ValueError:
        raise ValueError('expected "timestamp" (seconds) or "time" (HH:MM)')
    jours = d.get("days") or []
    if not all(type(j) is int and 0 <= j <= 6 for j in jours):
        raise ValueError("days are numbers from 0 (Monday) to 6")
    alarme = {"nom": f"api-{int(time.time() * 1000)}", "actif": True, "heure": f"{moment:%H:%M}", "son": son}
    if d.get("radio"):
        alarme["radio"] = d["radio"]
    if jours:
        alarme["jours"] = [JOURS[j] for j in sorted(set(jours))]
    else:
        maintenant = dt.datetime.now()
        demain = dt.datetime.combine(maintenant.date(), moment) <= maintenant
        alarme["date"] = (maintenant.date() + dt.timedelta(days=demain)).isoformat()
    with reveil.verrou:
        config = reveil.copie_config()
        routine = d["routine"] if "routine" in d else (par_defaut(config) or {}).get("id")
        if routine:
            alarme["routine"] = routine
        config["reveils"].append(alarme)
        reveil.enregistrer(config)
    return en_anglais(alarme)


def retirer(reveil, ident):
    with reveil.verrou:
        extra = [s for s in reveil.extra if s.id != ident]
        if len(extra) < len(reveil.extra):
            reveil.extra = extra
            reveil.envoyer()
            return True
        config = reveil.copie_config()
        restantes = [a for a in config["reveils"] if a["nom"] != ident]
        if len(restantes) == len(config["reveils"]):
            return False
        reveil.enregistrer({**config, "reveils": restantes})
        return True


def requete_api(serveur):
    class Api(Requete):
        def rendre(self, code, contenu):
            self.repondre(code, (json.dumps(contenu, ensure_ascii=False) + "\n").encode(), "application/json")

        def traiter(self, methode):
            url = urlsplit(self.path)
            try:
                methode(url.path, serveur.trouver(dict(parse_qsl(url.query)).get("clock")))
            except Refus as erreur:
                self.rendre(erreur.code, {"error": str(erreur)})
            except (ValueError, KeyError, TypeError) as erreur:
                self.rendre(400, {"error": str(erreur)})

        def do_GET(self):
            self.traiter(self.lire)

        def do_POST(self):
            self.traiter(self.commander)

        def do_DELETE(self):
            self.traiter(self.supprimer)

        def lire(self, chemin, reveil):
            if chemin == "/state":
                self.rendre(200, {"connected": reveil.connecte(), "sensor": reveil.capteur})
            elif chemin == "/alarms":
                self.rendre(200, lister(reveil))
            else:
                self.rendre(404, {"error": "unknown address"})

        def commander(self, chemin, reveil):
            corps = self.corps()
            # Une page web ne peut pas envoyer ce type dans votre dos.
            if "json" not in (self.headers.get("Content-Type") or ""):
                raise ValueError("send Content-Type: application/json")
            d = json.loads(corps)
            if chemin == "/alarms":
                self.rendre(200, ajouter(reveil, d))
                return
            if chemin == "/say":
                d = {"speech": str(d["text"])}
            elif chemin != "/response":
                self.rendre(404, {"error": "unknown address"})
                return
            verifier(d)
            d = reveil.f.exterieur.completer(d)
            if reveil.connecte() and reveil.envoyer_message(d):
                self.rendre(200, {"sent": d})
            else:
                self.rendre(503, {"error": "the clock is not connected"})

        def supprimer(self, chemin, reveil):
            trouvee = chemin.startswith("/alarms/") and retirer(reveil, unquote(chemin[8:]))
            self.rendre(200 if trouvee else 404, {"removed": bool(trouvee)})

    return Api
