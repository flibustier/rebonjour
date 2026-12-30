# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Trajet en voiture : avance l'alarme si la route est chargee (Google Maps, Routes API).

Une cle est necessaire :
    python3 cles.py google

La duree habituelle est celle que Google prevoit pour le meme jour et la meme heure, une semaine plus
tard. Sa `staticDuration` ne convient pas : selon les pages, elle ignore le trafic. Sans reponse, rien
ne change. L'alarme n'est jamais retardee, et un ralentissement doit etre lu deux fois avant d'agir.
"""
import datetime as dt
import json
import re
import time
import urllib.error
import urllib.request

from noyau.francais import dite, ecrite, minutes
from noyau.outils import lancer, lire

from .affichage import fuseau
from .trajets import Trajets, depart_prevu

ADRESSE = "https://routes.googleapis.com/directions/v2:computeRoutes"
CHAMPS = "routes.duration,routes.distanceMeters,routes.description,geocodingResults"
SEUIL = 10  # minutes de plus que d'habitude a partir desquelles l'alarme avance
MAXIMUM = 45  # avance maximale, en minutes
ECART = 5  # changement, en minutes, qui merite un nouveau message
PLAFOND = 150  # calculs par jour : reste sous les 5000 gratuits par mois


class Compteur:
    jour, nombre = None, 0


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


def pays(region, fuseau):
    """Pays prefere par Google quand un nom de lieu existe des deux cotes de la frontiere."""
    code = "CH" if region == "vaud" or (not region and fuseau == "Europe/Zurich") else "FR"
    return {"languageCode": f"fr-{code}", "regionCode": code}


def itineraire(trajet, instant=None, secret="", region="", heure_locale=""):
    """Itineraire pour un depart a cet instant, ou maintenant. Leve OSError ou ValueError."""
    aujourdhui = dt.date.today()
    if Compteur.jour != aujourdhui:
        Compteur.jour, Compteur.nombre = aujourdhui, 0
    if Compteur.nombre >= PLAFOND:
        raise OSError("plafond quotidien de calculs atteint")
    if not secret:
        raise OSError("la clé Google n'est pas enregistrée")
    Compteur.nombre += 1
    demande = {"origin": {"address": trajet["gare"]}, "destination": {"address": trajet["destination"]},
               "travelMode": "DRIVE", "routingPreference": "TRAFFIC_AWARE_OPTIMAL",
               **pays(region, heure_locale)}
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


class Voiture(Trajets):
    """Surveille la route, de 10 minutes avant l'alarme la plus avancee possible jusqu'au depart."""
    nom, RANG_MATIN = "voiture", 31
    AVANCE = (MAXIMUM + 10) * 60
    ATTENTE = 5 * 60  # secondes entre deux lectures
    CONFIRMER = 60

    def cle(self):
        return lire(self.serveur.fichier("voiture_cle.json"), {}).get("google", "")

    def itineraire(self, trajet, instant=None):
        return itineraire(trajet, instant, self.cle(), self.reveil.f.vacances.region(),
                          self.serveur.conf["settings"]["timezone"] or fuseau())

    def habituelle(self, trajet, jour):
        """Le meme trajet, au meme moment, une semaine plus tard : prevision tiree des habitudes."""
        return self.itineraire(trajet, depart_prevu(trajet, jour + dt.timedelta(days=7)))

    def verifier_alarme(self, alarme):
        if alarme.get("voiture"):
            verifier(alarme)

    def capacites(self):
        return ["voiture"]

    def etat(self, maintenant):
        return {"voiture": bool(self.cle())}

    def commandes(self):
        return {"voiture": self.comparer}

    def comparer(self, donnees):
        """Pour la page : duree habituelle, et duree avec le trafic d'un depart a l'heure prevue."""
        trajet = {"gare": str(donnees["gare"])[:100], "destination": str(donnees["destination"])[:100],
                  "heure": donnees["heure"]}
        verifier({"heure": "", "voiture": trajet})
        jour = dt.date.fromisoformat(donnees["jour"])
        try:
            normal, prevu = self.habituelle(trajet, jour), depart_prevu(trajet, jour)
            actuel = self.itineraire(trajet, prevu if prevu > time.time() else None)
        except OSError as error:
            raise ConnectionError(f"Google Maps ne répond pas : {error}")
        return {**actuel, "minutes": round(actuel["minutes"]), "habituelle": round(normal["minutes"])}

    def phrases(self):
        return [(51, self.question)]

    def question(self, t, phrase, maintenant):
        if (re.search(r"\b(bouchons?|trafic|circulation|embouteillages?|route)\b", t)
                and any(a.get("voiture") for a in self.reveil.config["reveils"])):
            return self.repondre(maintenant), None, None
        return None

    def passer(self, maintenant):
        jour = dt.date.fromtimestamp(maintenant)
        self.etats = {c: e for c, e in self.etats.items() if c[0] == jour}
        for cle_trajet, (trajet, alarmes) in self.trajets_du_jour(jour).items():
            self.suivre(self.etats.setdefault(cle_trajet, Etat()), cle_trajet, trajet, alarmes, maintenant)

    def suivre(self, etat, cle_trajet, trajet, alarmes, maintenant):
        prevu = depart_prevu(trajet, cle_trajet[0])
        premiere = min(a.instant for a in alarmes)
        if not premiere - self.AVANCE <= maintenant <= prevu or maintenant - etat.lu < etat.pause:
            return
        etat.lu, etat.pause = maintenant, self.ATTENTE
        try:
            if etat.normal is None:
                etat.normal = self.habituelle(trajet, cle_trajet[0])["minutes"]
            duree = self.itineraire(trajet, prevu)["minutes"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if not etat.erreur:
                self.reveil.journal(f"Route : duree indisponible, rien ne change ({error})")
            etat.erreur = True
            return
        etat.erreur = False
        plus = max(0, round(duree - etat.normal))
        situation = {"plus": plus, "duree": round(duree)}
        if etat.situation is None or abs(plus - etat.situation["plus"]) >= 3:
            self.reveil.journal(f"Route : {round(duree)} min, {plus} de plus que d'habitude")
            if plus >= SEUIL or etat.situation:
                etat.pause = self.CONFIRMER
        etat.precedent, etat.situation = (etat.situation or {}).get("plus"), situation
        ajout = self.avancer_alarme(etat, cle_trajet, prevu, premiere, alarmes, maintenant)
        if maintenant < premiere + ajout or etat.precedent is None:
            return
        if a_signaler(etat.telephone, confirme(etat.telephone, plus, etat.precedent)):
            self.prevenir(etat, prevu)
        if (not self.matin_silencieux(premiere)
                and a_signaler(etat.voix, confirme(etat.voix, plus, etat.precedent))
                and self.reveil.leve_depuis(premiere + ajout) > 60):
            etat.voix = plus if plus >= ECART else 0
            lancer(self.reveil.dire, phrase(situation, prevu))

    def avancer_alarme(self, etat, cle_trajet, prevu, premiere, alarmes, maintenant):
        """Avance les alarmes de ce trajet tant qu'aucune n'a sonne. Donne le decalage, en secondes."""
        nom = "voiture-" + "-".join(map(str, cle_trajet))
        actuel = self.decalage(nom)
        if maintenant > premiere + actuel - 30 or not self.reveil.connecte():
            return actuel
        voulu = -60 * avance_voulue(-actuel // 60, etat.situation["plus"], etat.precedent)
        if voulu == actuel:
            return actuel
        voulu = min(0, max(voulu, int(maintenant + 60 - premiere)))  # trop tard : sonner vite
        sonnerie = ecrite(premiere + voulu)
        self.decaler(nom, prevu, alarmes, voulu, f"Alarme à {sonnerie} : {phrase(etat.situation, prevu)}")
        self.prevenir(etat, prevu, f"Réveil à {sonnerie}.")
        return voulu

    def prevenir(self, etat, prevu, ajout=""):
        """Notification sur le telephone, discrete tant que l'alarme n'a pas sonne (`ajout`)."""
        titre, texte = notification(etat.situation, prevu)
        try:
            self.reveil.prevenir(titre, f"{texte} {ajout}".strip(), discret=bool(ajout), sujet="Route")
        except Exception as error:  # nouvel essai au passage suivant
            if not etat.sans_telephone:
                self.reveil.journal(f"Route : telephone non prevenu ({error})")
            etat.sans_telephone = True
            return
        etat.sans_telephone = False
        etat.telephone = etat.situation["plus"] if etat.situation["plus"] >= ECART else 0

    def au_matin(self, maintenant, ecran):
        dites = []
        for cle_trajet, etat in list(self.etats.items()):
            prevu = depart_prevu({"heure": cle_trajet[3]}, cle_trajet[0])
            if etat.situation and cle_trajet[0] == dt.date.today() and time.time() < prevu:
                etat.voix = etat.situation["plus"] if etat.situation["plus"] >= ECART else 0
                dites.append({"speech": phrase(etat.situation, prevu)})
        return dites

    def repondre(self, maintenant):
        """« Y a-t-il des bouchons ? » : la route en ce moment, pour le prochain trajet."""
        aujourdhui = dt.date.fromtimestamp(maintenant)
        for n in range(8):
            jour = aujourdhui + dt.timedelta(days=n)
            for _, (trajet, _) in sorted(self.trajets_du_jour(jour).items(),
                                         key=lambda x: x[1][0]["heure"]):
                if depart_prevu(trajet, jour) < maintenant - 3600:  # on peut partir en retard
                    continue
                try:
                    duree = round(self.itineraire(trajet)["minutes"])
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                    self.reveil.journal(f"Route : {error}")
                    return "Google Maps ne répond pas."
                return f"En partant maintenant, comptez {minutes(duree)} de route."
        return "Aucune alarme ne suit un trajet en voiture ces prochains jours."
