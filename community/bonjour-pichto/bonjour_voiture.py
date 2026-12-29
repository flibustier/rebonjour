# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Trajet en voiture : avance l'alarme si la route est chargee (Google Maps, Routes API).

Une cle est necessaire :
    sudo /opt/reveil/venv/bin/python /opt/reveil/bonjour_voiture.py --cle

La duree habituelle est celle que Google prevoit pour le meme jour et la meme heure, une semaine plus
tard. Sa `staticDuration` ne convient pas : selon les pages, elle ignore le trafic. Sans reponse, rien
ne change. L'alarme n'est jamais retardee, et un ralentissement doit etre lu deux fois avant d'agir.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

import bonjour_train
import bonjour_vacances
from bonjour_maison import DOSSIER, ecrire, lire
from bonjour_train import depart_prevu, dite, ecrite, minutes

ADRESSE = "https://routes.googleapis.com/directions/v2:computeRoutes"
CHAMPS = "routes.duration,routes.distanceMeters,routes.description,geocodingResults"
CLE = "voiture_cle.json"
SEUIL = 10  # minutes de plus que d'habitude a partir desquelles l'alarme avance
MAXIMUM = 45  # avance maximale, en minutes
ECART = 5  # changement, en minutes, qui merite un nouveau message
PLAFOND = 150  # calculs par jour : reste sous les 5000 gratuits par mois


class Compteur:
    jour, nombre = None, 0


def cle():
    return lire(CLE, {}).get("google", "")


def verifier(reveil):
    """Controle le trajet en voiture d'une alarme. Leve ValueError."""
    trajet = reveil["voiture"]
    if reveil.get("train"):
        raise ValueError("choisissez les transports publics ou la voiture")
    if not str(trajet.get("gare", "")).strip() or not str(trajet.get("destination", "")).strip():
        raise ValueError("indiquez le départ et l'arrivée du trajet")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(trajet.get("heure", ""))):
        raise ValueError("indiquez l'heure de départ en voiture")
    if trajet["heure"] <= reveil["heure"]:
        raise ValueError("ce départ est avant l'alarme")


def lire_reponse(donnees):
    """{minutes, km, via, douteux}. Leve ValueError sans itineraire."""
    if not donnees.get("routes"):
        raise ValueError("aucun itinéraire trouvé entre ces deux adresses")
    route, lieux = donnees["routes"][0], donnees.get("geocodingResults") or {}
    return {"minutes": float(route["duration"].rstrip("s")) / 60,
            "km": round(route.get("distanceMeters", 0) / 1000), "via": route.get("description", ""),
            "douteux": [champ for champ, nom in (("gare", "origin"), ("destination", "destination"))
                        if (lieux.get(nom) or {}).get("partialMatch")]}


def pays():
    """Pays prefere par Google quand un nom de lieu existe des deux cotes de la frontiere."""
    code = "FR" if bonjour_vacances.region().startswith("france") else "CH"
    return {"languageCode": f"fr-{code}", "regionCode": code}


def itineraire(trajet, instant=None):
    """Itineraire pour un depart a cet instant, ou maintenant. Leve OSError ou ValueError."""
    aujourdhui = dt.date.today()
    if Compteur.jour != aujourdhui:
        Compteur.jour, Compteur.nombre = aujourdhui, 0
    if Compteur.nombre >= PLAFOND:
        raise OSError("plafond quotidien de calculs atteint")
    secret = cle()
    if not secret:
        raise OSError("la clé Google n'est pas enregistrée")
    Compteur.nombre += 1
    demande = {"origin": {"address": trajet["gare"]}, "destination": {"address": trajet["destination"]},
               "travelMode": "DRIVE", "routingPreference": "TRAFFIC_AWARE_OPTIMAL",
               **pays()}
    if instant and instant > time.time() + 60:
        demande["departureTime"] = dt.datetime.fromtimestamp(instant, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    requete = urllib.request.Request(ADRESSE, json.dumps(demande).encode(), {
        "Content-Type": "application/json", "X-Goog-Api-Key": secret, "X-Goog-FieldMask": CHAMPS})
    try:
        with urllib.request.urlopen(requete, timeout=15) as reponse:
            return lire_reponse(json.load(reponse))
    except urllib.error.HTTPError as error:
        try:
            detail = json.load(error)["error"]
            detail = f"{detail.get('status', '')} {detail.get('message', '')}".strip()[:200]
        except (ValueError, KeyError, TypeError, AttributeError):
            detail = ""
        if error.code in (400, 404) and "api key" not in detail.lower():
            raise ValueError(f"itinéraire refusé par Google, adresse à vérifier ({detail})")
        raise OSError(f"Google refuse la demande ({error.code}) : {detail}")


def habituelle(trajet, jour):
    """Le meme trajet, au meme moment, une semaine plus tard : prevision tiree des habitudes."""
    return itineraire(trajet, depart_prevu(trajet, jour + dt.timedelta(days=7)))


def comparer(trajet, jour, maintenant):
    """Pour la page : duree habituelle, et duree avec le trafic d'un depart a l'heure prevue."""
    normal, prevu = habituelle(trajet, jour), depart_prevu(trajet, jour)
    actuel = itineraire(trajet, prevu if prevu > maintenant else None)
    return {**actuel, "minutes": round(actuel["minutes"]), "habituelle": round(normal["minutes"])}


def phrase(situation, prevu):
    """Pour la voix."""
    if situation["plus"] >= ECART:
        return (f"Attention, comptez {minutes(situation['plus'])} de plus que d'habitude sur la route. "
                f"Départ conseillé à {dite(prevu - 60 * situation['plus'])}.")
    return f"La route est normale, comptez {minutes(situation['duree'])}."


def notification(situation, prevu):
    """(titre, texte) pour le telephone."""
    if situation["plus"] >= ECART:
        return (f"Route : {situation['plus']} min de plus que d'habitude",
                f"Départ conseillé à {ecrite(prevu - 60 * situation['plus'])} (trajet : {situation['duree']} min).")
    return "Route dégagée", f"Trajet : {situation['duree']} min. Départ à {ecrite(prevu)}, comme d'habitude."


def a_signaler(dit, plus):
    """`dit` : supplement deja annonce, 0 si rien ne l'a ete."""
    if not dit:
        return plus >= SEUIL
    return plus < ECART or abs(plus - dit) >= ECART


def confirme(dit, plus, precedent):
    """La plus prudente des deux dernieres lectures, par rapport a ce qui a deja ete dit."""
    return min(plus, precedent) if plus >= dit else max(plus, precedent)


def avance_voulue(avance, plus, precedent):
    """Minutes d'avance a donner a l'alarme, d'apres les deux dernieres lectures."""
    if precedent is None:
        return avance
    bas, haut = sorted((plus, precedent))
    if bas >= SEUIL and min(bas, MAXIMUM) >= avance + 3:
        return min(bas, MAXIMUM)
    if haut <= avance - 3:
        return haut if haut >= SEUIL else 0
    return avance


class Etat:
    def __init__(self):
        self.normal = self.precedent = self.situation = None
        self.lu, self.pause = 0, 0
        self.erreur = self.sans_telephone = False
        self.telephone = self.voix = 0  # supplement deja annonce, en minutes


class Suivi(bonjour_train.Suivi):
    """Surveille la route, de 10 minutes avant l'alarme la plus avancee possible jusqu'au depart."""
    AVANCE = (MAXIMUM + 10) * 60
    PAUSE = 5 * 60
    CONFIRMER = 60

    def passer(self, maintenant):
        jour = dt.date.fromtimestamp(maintenant)
        self.etats = {c: e for c, e in self.etats.items() if c[0] == jour}
        for cle_trajet, (trajet, alarmes) in self.reveils.trajets_du_jour(jour, "voiture").items():
            self.suivre(self.etats.setdefault(cle_trajet, Etat()), cle_trajet, trajet, alarmes, maintenant)

    def suivre(self, etat, cle_trajet, trajet, alarmes, maintenant):
        prevu = depart_prevu(trajet, cle_trajet[0])
        premiere = min(a["timestamp"] for a in alarmes)
        if not premiere - self.AVANCE <= maintenant <= prevu or maintenant - etat.lu < etat.pause:
            return
        etat.lu, etat.pause = maintenant, self.PAUSE
        try:
            if etat.normal is None:
                etat.normal = habituelle(trajet, cle_trajet[0])["minutes"]
            duree = itineraire(trajet, prevu)["minutes"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if not etat.erreur:
                self.journal(f"Route : duree indisponible, rien ne change ({error})")
            etat.erreur = True
            return
        etat.erreur = False
        plus = max(0, round(duree - etat.normal))
        situation = {"plus": plus, "duree": round(duree)}
        if etat.situation is None or abs(plus - etat.situation["plus"]) >= 3:
            self.journal(f"Route : {round(duree)} min, {plus} de plus que d'habitude")
            if plus >= SEUIL or etat.situation:
                etat.pause = self.CONFIRMER
        etat.precedent, etat.situation = (etat.situation or {}).get("plus"), situation
        ajout = self.avancer_alarme(etat, cle_trajet, prevu, premiere, alarmes, maintenant)
        if maintenant < premiere + ajout or etat.precedent is None:
            return
        if a_signaler(etat.telephone, confirme(etat.telephone, plus, etat.precedent)):
            self.prevenir(etat, prevu)
        if (not self.reveils.matin_silencieux(premiere)
                and a_signaler(etat.voix, confirme(etat.voix, plus, etat.precedent))
                and self.reveils.leve_depuis(premiere + ajout) > 60):
            etat.voix = plus if plus >= ECART else 0
            self.reveils.lancer(self.reveils.dire, phrase(situation, prevu))

    def avancer_alarme(self, etat, cle_trajet, prevu, premiere, alarmes, maintenant):
        """Avance les alarmes de ce trajet tant qu'aucune n'a sonne. Donne le decalage, en secondes."""
        nom = "voiture-" + "-".join(map(str, cle_trajet))
        actuel = self.reveils.decalage_train(nom)
        if maintenant > premiere + actuel - 30 or not self.reveils.connecte():
            return actuel
        voulu = -60 * avance_voulue(-actuel // 60, etat.situation["plus"], etat.precedent)
        if voulu == actuel:
            return actuel
        voulu = min(0, max(voulu, int(maintenant + 60 - premiere)))  # trop tard : sonner vite
        sonnerie = ecrite(premiere + voulu)
        self.reveils.decaler_train(nom, prevu, [a["id"] for a in alarmes], voulu,
                                   f"Alarme à {sonnerie} : {phrase(etat.situation, prevu)}")
        self.prevenir(etat, prevu, f"Réveil à {sonnerie}.")
        return voulu

    def prevenir(self, etat, prevu, ajout=""):
        """Notification sur le telephone, discrete tant que l'alarme n'a pas sonne (`ajout`)."""
        titre, texte = notification(etat.situation, prevu)
        try:
            self.reveils.maison.notifier(titre, f"{texte} {ajout}".strip(), discret=bool(ajout), sujet="Route")
        except Exception as error:  # nouvel essai au passage suivant
            if not etat.sans_telephone:
                self.journal(f"Route : telephone non prevenu ({error})")
            etat.sans_telephone = True
            return
        etat.sans_telephone = False
        etat.telephone = etat.situation["plus"] if etat.situation["plus"] >= ECART else 0

    def pour_annonce(self):
        dites = []
        for cle_trajet, etat in list(self.etats.items()):
            prevu = depart_prevu({"heure": cle_trajet[3]}, cle_trajet[0])
            if etat.situation and cle_trajet[0] == dt.date.today() and time.time() < prevu:
                etat.voix = etat.situation["plus"] if etat.situation["plus"] >= ECART else 0
                dites.append(phrase(etat.situation, prevu))
        return " ".join(dites)

    def repondre(self, maintenant):
        """« Y a-t-il des bouchons ? » : la route en ce moment, pour le prochain trajet."""
        aujourdhui = dt.date.fromtimestamp(maintenant)
        for n in range(8):
            jour = aujourdhui + dt.timedelta(days=n)
            for _, (trajet, _) in sorted(self.reveils.trajets_du_jour(jour, "voiture").items(),
                                         key=lambda x: x[1][0]["heure"]):
                if depart_prevu(trajet, jour) < maintenant - 3600:  # on peut partir en retard
                    continue
                try:
                    duree = round(itineraire(trajet)["minutes"])
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                    self.journal(f"Route : {error}")
                    return "Google Maps ne répond pas."
                return f"En partant maintenant, comptez {minutes(duree)} de route."
        return "Aucune alarme ne suit un trajet en voiture ces prochains jours."


def saisir_cle():
    import getpass
    import pwd
    secret = getpass.getpass("Clé Google (Routes API), rien ne s'affiche : ").strip()
    if not secret:
        sys.exit("Rien n'a été changé.")
    ecrire(CLE, {"google": secret})
    if os.geteuid() == 0:
        compte = pwd.getpwnam("reveil")
        os.chown(os.path.join(DOSSIER, CLE), compte.pw_uid, compte.pw_gid)
    try:
        trajet = itineraire({"gare": "Lausanne, gare", "destination": "Genève, gare"})
        print(f"Clé acceptée. Essai : Lausanne - Genève, {round(trajet['minutes'])} min, {trajet['km']} km.")
    except (OSError, ValueError) as error:
        print(f"Clé enregistrée, mais l'essai a échoué : {error}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--cle"]:
        saisir_cle()
    else:
        sys.exit(__doc__)
