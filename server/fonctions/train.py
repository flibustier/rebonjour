# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Suit le train du matin (horaire public de search.ch, sans cle) : retard ou suppression.

Un trajet peut comporter des changements. Seule la suppression du premier train decale l'alarme :
un retard peut diminuer, et une correspondance perdue est seulement signalee. Sans reponse, rien ne change.
"""
import datetime as dt
import json
import re
import time
import urllib.parse
import urllib.request

from noyau.francais import SEMAINE as NOMS, dite, ecrite, minutes
from noyau.outils import lancer

from .trajets import Trajets, depart_prevu

ADRESSE = "https://search.ch/fahrplan/api/route.json"
DECALAGE_MAX = 120 * 60
SEUIL = 5  # minutes de retard a partir desquelles on previent
MARGE = 2 * 60  # en dessous, une correspondance est menacee


def verifier(reveil):
    """Controle le train d'une alarme. Leve ValueError."""
    train = reveil["train"]
    if not str(train.get("gare", "")).strip() or not str(train.get("destination", "")).strip():
        raise ValueError("indiquez la gare de départ et la destination du train")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(train.get("heure", ""))):
        raise ValueError("choisissez un train")
    if train["heure"] <= reveil["heure"]:
        raise ValueError("ce train part avant l'alarme")


def seconde(texte):
    return int(dt.datetime.fromisoformat(texte).timestamp())


def retard_lu(brut):
    """Minutes de retard, ou None si rien n'est annonce (ou si le train est supprime)."""
    return max(0, int(brut)) if re.fullmatch(r"[+-]?\d+", str(brut or "")) else None


def lire_trajet(c):
    """Un trajet : depart, arrivee, premier, retard, supprime, changements, rupture, serre, dernier.

    `depart` et `arrivee` comprennent la marche depuis ou vers une adresse. `nom` : « train » ou
    « trajet » (bus, marche au debut), None si tout se fait a pied. `arret`, `marche` : dernier arret et
    minutes a pied ensuite. `premier` : depart du premier train ou bus. `rupture` = (cause, gare, heure de la correspondance) si le trajet prevu ne tient plus.
    """
    trajet = {"depart": seconde(c["departure"]), "arrivee": seconde(c["arrival"]), "retard": None,
              "supprime": False, "changements": [], "rupture": None, "serre": False,
              "nom": None, "arret": None, "marche": 0, "a_pied": False}
    trajet["dernier"] = trajet["premier"] = trajet["depart"]
    trajet["gare"], trajet["destination"] = c["legs"][0]["name"], c["legs"][-1]["name"]
    prevue = reelle = None  # arrivee du troncon precedent
    for troncon in c["legs"]:
        sortie = troncon.get("exit")
        if not troncon.get("departure") or not sortie:
            continue
        if troncon.get("type") == "walk":
            if prevue is not None:
                duree = int(troncon.get("runningtime") or 0)
                prevue, reelle = prevue + duree, reelle + duree
                trajet["marche"] += duree // 60
            else:
                trajet["nom"], trajet["a_pied"] = "trajet", True
            continue
        depart, gare = seconde(troncon["departure"]), troncon["name"]
        retard = retard_lu(troncon.get("dep_delay"))
        annule = str(troncon.get("dep_delay") or "").upper() == "X"
        partiel = bool(troncon.get("cancelled")) or str(sortie.get("arr_delay") or "").upper() == "X"
        rupture = None
        if prevue is None:
            trajet["retard"], trajet["supprime"], trajet["premier"] = retard, annule, depart
            train = str(troncon.get("type")).endswith("train")
            trajet["nom"] = trajet["nom"] or ("train" if train else "trajet")
            if partiel and not annule:
                rupture = ("partiel", gare, depart)
        else:
            trajet["changements"].append(gare)
            trajet["dernier"] = depart
            marge, normale = depart + 60 * (retard or 0) - reelle, depart - prevue
            trajet["serre"] = trajet["serre"] or marge < min(2 * MARGE, normale)
            if annule or partiel:
                rupture = ("supprimee", gare, depart)
            elif marge < min(MARGE, normale):
                rupture = ("menacee", gare, depart)
        trajet["rupture"] = trajet["rupture"] or rupture
        trajet["arret"], trajet["marche"] = sortie["name"], 0
        prevue = seconde(sortie["arrival"])
        reelle = prevue + 60 * (retard_lu(sortie.get("arr_delay")) or 0)
    return trajet


def lire_trajets(donnees):
    trajets = [t for t in map(lire_trajet, donnees.get("connections", [])) if t["arret"]]
    return sorted(trajets, key=lambda t: (t["depart"], t["arrivee"]))


def horaire(choix, jour, nombre=8):
    """Leve OSError ou ValueError si le service ne repond pas correctement."""
    parametres = urllib.parse.urlencode({
        "from": choix["gare"], "to": choix["destination"], "date": jour.strftime("%m/%d/%Y"),
        "time": choix["heure"], "num": nombre, "show_delays": 1})
    requete = urllib.request.Request(f"{ADRESSE}?{parametres}", headers={"User-Agent": "bonjour-reveil"})
    with urllib.request.urlopen(requete, timeout=10) as reponse:
        donnees = json.load(reponse)
    inconnue = re.search(r"Haltestelle (.+) nicht gefunden", " ".join(map(str, donnees.get("messages") or [])))
    if inconnue:
        raise ValueError(f"lieu introuvable : {inconnue[1]}")
    return lire_trajets(donnees)


def trouver(trajets, prevu, premier=None):
    """Le trajet prevu, ou None. `premier` : depart de son premier train, si celui de la maison a bouge."""
    memes = ([t for t in trajets if t["depart"] == prevu]
             or [t for t in trajets if premier and t["premier"] == premier])
    return min(memes, key=lambda t: t["arrivee"], default=None)


def reference(train, jour):
    """(arrivee, depart du premier train) du meme trajet une semaine plus tard, ramenes a ce jour.

    (None, None) s'il n'y circule pas.
    """
    plus_tard = jour + dt.timedelta(days=7)
    prevu = depart_prevu(train, plus_tard)
    trajet = trouver(horaire(train, plus_tard), prevu)
    if not trajet:
        return None, None
    ecart = depart_prevu(train, jour) - prevu
    return trajet["arrivee"] + ecart, trajet["premier"] + ecart


def situer(trajets, prevu, arrivee=None, premier=None):
    """Ce qu'il faut savoir du trajet prevu, ou None s'il n'est pas a l'horaire.

    `retard` vaut None tant que rien n'est annonce. `suivant` et `arrivee` decrivent l'autre trajet a
    prendre si le premier train est supprime ou si une correspondance ne tient plus.
    `arrivee` (argument) : arrivee normale deja vue, au cas ou l'horaire remplace le trajet d'origine.
    """
    trajet = trouver(trajets, prevu, premier)
    if not trajet:
        return None
    rupture = trajet["rupture"]
    if not rupture and arrivee and trajet["arrivee"] > arrivee:
        rupture = ("changee", None, None)
    situation = {"supprime": trajet["supprime"], "retard": trajet["retard"], "suivant": None, "arrivee": None,
                 "rupture": None if trajet["supprime"] else rupture, "serre": trajet["serre"],
                 "nom": trajet["nom"], "part": prevu + 60 * (trajet["retard"] or 0)}
    if trajet["supprime"] or rupture:
        # Le premier a arriver : certains partent avant, mais font un long detour.
        suivant = min((t for t in trajets if t["depart"] >= prevu and not t["supprime"] and not t["rupture"]),
                      key=lambda t: (t["arrivee"], t["depart"]), default=None)
        if suivant:
            situation.update(suivant=suivant["depart"], arrivee=suivant["arrivee"])
        if trajet["supprime"]:
            situation["retard"] = suivant["retard"] if suivant else None
            situation["part"] = suivant["depart"] + 60 * (suivant["retard"] or 0) if suivant else prevu
    return situation


NORMAL = {"supprime": False, "retard": 0, "suivant": None, "arrivee": None, "rupture": None, "serre": False,
          "nom": "train"}


def a_signaler(avant, apres, parti=False):
    """Faut-il prevenir, sachant ce qui a deja ete dit ? Un retard qui diminue est toujours signale.

    Une fois `parti`, seules les correspondances comptent.
    """
    if avant["supprime"] != apres["supprime"]:
        return not parti
    if apres["supprime"] and avant["suivant"] != apres["suivant"]:
        return not parti
    if avant["rupture"] != apres["rupture"] or (apres["rupture"] and avant["arrivee"] != apres["arrivee"]):
        # Menace levee de justesse : attendre d'en etre sur, sinon les messages s'enchainent.
        if apres["rupture"] or avant["rupture"][0] != "menacee" or not apres["serre"]:
            return True
    if parti or apres["retard"] is None:
        return False
    ancien, nouveau = avant["retard"] or 0, apres["retard"]
    if ancien < SEUIL:
        return nouveau >= SEUIL
    return nouveau >= ancien + 3 or nouveau <= ancien - 2


def decalage(situation, prevu):
    """Secondes a ajouter a l'alarme : l'ecart avec le train suivant, si le train est supprime."""
    if not situation["supprime"] or not situation["suivant"]:
        return 0
    ecart = situation["suivant"] - prevu
    return ecart if ecart <= DECALAGE_MAX else 0


def autre_trajet(situation, prevu, heure, parti=False):
    """Comment arriver quand meme, si une correspondance ne tient plus."""
    if not situation["suivant"]:
        return "Aucun autre trajet trouvé pour l'instant."
    if parti or situation["suivant"] == prevu:
        return f"Arrivée vers {heure(situation['arrivee'])}."
    return f"Autre trajet : départ à {heure(situation['suivant'])}, arrivée à {heure(situation['arrivee'])}."


def phrase_rupture(situation, prevu):
    cause, gare, quand = situation["rupture"]
    debut = {"partiel": "Attention, il est supprimé sur une partie du parcours.",
             "changee": "Attention, votre correspondance habituelle ne tient plus."}.get(cause)
    if not debut:
        suite = "est supprimée" if cause == "supprimee" else "risque d'être manquée"
        debut = f"Attention, à {gare}, votre correspondance de {dite(quand)} {suite}."
    return f"{debut} {autre_trajet(situation, prevu, dite)}"


def phrase(situation, prevu):
    """Pour la voix."""
    if situation and situation["rupture"]:
        train = phrase({**situation, "rupture": None}, prevu) if situation["retard"] else ""
        if situation["rupture"][0] == "partiel" and not train:
            train = f"Votre {situation['nom']} de {dite(prevu)} part."
        return f"{train} {phrase_rupture(situation, prevu)}".strip()
    nom = f"votre {situation['nom'] if situation else 'train'} de {dite(prevu)}"
    if situation is None:
        return f"Je ne trouve pas {nom} à l'horaire."
    if situation["supprime"]:
        if not situation["suivant"]:
            return f"Attention, {nom} est supprimé."
        retard = f", avec {minutes(situation['retard'])} de retard" if situation["retard"] else ""
        return f"Attention, {nom} est supprimé. Le suivant part à {dite(situation['suivant'])}{retard}."
    if situation["retard"] is None:
        return f"Aucun retard annoncé pour {nom}."
    if situation["retard"] == 0:
        return f"V{nom[1:]} est à l'heure."
    return (f"V{nom[1:]} a {minutes(situation['retard'])} de retard. "
            f"Départ à {dite(situation['part'])}.")


def notification(situation, prevu, avant=NORMAL, parti=False):
    """(titre, texte) pour le telephone."""
    nom = f"{situation['nom'].capitalize()} de {ecrite(prevu)}"
    if situation["rupture"]:
        cause, gare, quand = situation["rupture"]
        titre = {"partiel": f"{nom} supprimé en partie", "changee": "Correspondance modifiée",
                 "supprimee": f"Correspondance supprimée à {gare}",
                 "menacee": f"Correspondance menacée à {gare}"}[cause]
        textes = [f"Celle de {ecrite(quand)}."] if cause in ("supprimee", "menacee") else []
        if situation["retard"] and not parti:
            textes.append(f"{nom} : {situation['retard']} min de retard.")
        return titre, " ".join(textes + [autre_trajet(situation, prevu, ecrite, parti)])
    if avant["rupture"] and not situation["supprime"]:
        retard = f" Départ à {ecrite(situation['part'])}." if situation["retard"] and not parti else ""
        return "Correspondance rétablie", f"Le trajet prévu tient de nouveau.{retard}"
    if situation["supprime"]:
        if not situation["suivant"]:
            return f"{nom} supprimé", "Aucun autre train trouvé pour l'instant."
        retard = f" (+{situation['retard']} min)" if situation["retard"] else ""
        return f"{nom} supprimé", f"Prochain départ à {ecrite(situation['suivant'])}{retard}."
    retard = situation["retard"] or 0
    if avant["supprime"]:
        return f"{nom} rétabli", f"Il part finalement à {ecrite(situation['part'])}. Ne traîne pas !"
    if retard == 0:
        return f"{nom} de nouveau à l'heure", "Pose ce café, il part comme prévu !"
    if retard < (avant["retard"] or 0):
        return (f"{nom} : plus que {retard} min de retard",
                f"Il se rattrape : départ à {ecrite(situation['part'])}.")
    return f"{nom} : {retard} min de retard", f"Départ à {ecrite(situation['part'])}. Finis ton café."


def proposer(gare, destination, jour, heure):
    """Trajets apres cette heure, pour les choisir sur la page."""
    if not gare.strip() or not destination.strip():
        raise ValueError("indiquez la gare de départ et la gare d'arrivée")
    dt.time.fromisoformat(heure)
    choix = {}  # le plus rapide pour chaque heure de depart
    for t in horaire({"gare": gare, "destination": destination, "heure": heure}, jour, 12):
        if dt.date.fromtimestamp(t["depart"]) == jour:
            choix.setdefault(t["depart"], t)
    return [{"depart": time.strftime("%H:%M", time.localtime(t["depart"])),
             "arrivee": time.strftime("%H:%M", time.localtime(t["arrivee"])),
             **{cle: t[cle] for cle in ("changements", "gare", "destination", "arret", "marche", "a_pied")}} for t in choix.values()]


class Etat:
    """Ce que l'on sait d'un train un matin donne, et ce qui a deja ete dit."""

    def __init__(self):
        self.situation, self.lu, self.erreur, self.sans_telephone = None, 0, False, False
        self.telephone = self.voix = NORMAL
        self.sonne = False
        self.arrivee = None  # arrivee normale du trajet prevu
        self.premier, self.compare = None, False  # depart du premier train ; reference deja lue
        self.dernier = 0  # derniere correspondance


class Train(Trajets):
    """Surveille le trajet d'une alarme, de 10 minutes avant sa sonnerie jusqu'a la derniere correspondance.

    Une alarme qui ne sonne pas ce jour-la (conge, vacances) ne declenche aucun suivi.
    """
    nom, RANG_MATIN = "train", 30
    AVANCE = 10 * 60
    ATTENTE = 60  # secondes entre deux lectures de l'horaire

    def verifier_alarme(self, alarme):
        if alarme.get("train"):
            verifier(alarme)

    def passer(self, maintenant):
        jour = dt.date.fromtimestamp(maintenant)
        self.etats = {c: e for c, e in self.etats.items() if c[0] == jour}
        for cle, (train, alarmes) in self.trajets_du_jour(jour).items():
            self.suivre(self.etats.setdefault(cle, Etat()), cle, train, alarmes, maintenant)

    def suivre(self, etat, cle, train, alarmes, maintenant):
        prevu = depart_prevu(train, cle[0])
        premiere = min(a.instant for a in alarmes)
        fin = max(prevu, etat.situation["part"] if etat.situation else 0, etat.dernier) + 60
        if not premiere - self.AVANCE <= maintenant <= fin or maintenant - etat.lu < self.ATTENTE:
            return
        etat.lu = maintenant
        try:
            trajets = horaire(train, cle[0])
            trajet = trouver(trajets, prevu, etat.premier)
            if not etat.compare and (not trajet or trajet["changements"] or trajet["a_pied"]):
                self.comparer(etat, train, cle[0])
                trajet = trouver(trajets, prevu, etat.premier)
            situation = situer(trajets, prevu, etat.arrivee, etat.premier)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if not etat.erreur:
                self.reveil.journal(f"Train : horaire indisponible, rien ne change ({error!r})")
            etat.erreur = True
            return
        etat.erreur = False
        if situation is None:
            self.reveil.journal(f"Train de {train['heure']} absent de l'horaire")
            etat.lu = maintenant + 300
            return
        if etat.arrivee is None or trajet["arrivee"] < etat.arrivee:
            etat.arrivee = trajet["arrivee"]
        etat.dernier = max(etat.dernier, trajet["dernier"] if trajet["changements"] else 0)
        if situation != etat.situation:
            self.reveil.journal(f"Train : {phrase(situation, prevu)}")
        etat.situation = situation
        ajout = self.ajuster_alarme(etat, cle, prevu, premiere, alarmes, maintenant)
        etat.sonne = maintenant >= premiere + ajout
        if not etat.sonne:
            return
        parti = maintenant > situation["part"] + 60
        if a_signaler(etat.telephone, situation, parti):
            self.prevenir(etat, prevu, parti=parti)
        if (not parti and not self.matin_silencieux(premiere) and a_signaler(etat.voix, situation)
                and self.reveil.leve_depuis(premiere + ajout) > 60):
            etat.voix = situation
            lancer(self.reveil.dire, phrase(situation, prevu))

    def comparer(self, etat, train, jour):
        """L'horaire a pu changer dans la nuit : retenir l'arrivee normale, a quelques minutes pres."""
        try:
            arrivee, etat.premier = reference(train, jour)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return  # nouvel essai a la lecture suivante
        etat.compare = True
        if arrivee:
            etat.arrivee = arrivee + 60 * (SEUIL - 1)

    def ajuster_alarme(self, etat, cle, prevu, premiere, alarmes, maintenant):
        """Decale les alarmes de ce train tant qu'aucune n'a sonne. Donne le decalage en vigueur."""
        nom = "train-" + "-".join(map(str, cle))
        actuel = self.decalage(nom)
        if maintenant > premiere + actuel - 30 or not self.reveil.connecte():
            return actuel
        voulu = decalage(etat.situation, prevu)
        if voulu < actuel and premiere + voulu < maintenant + 60:  # train retabli : sonner vite
            voulu = int(maintenant + 60 - premiere)
        if voulu == actuel:
            return actuel
        sonnerie = ecrite(premiere + voulu)
        self.decaler(nom, prevu, alarmes, voulu, f"Alarme à {sonnerie} : {phrase(etat.situation, prevu)}")
        self.prevenir(etat, prevu, f"Réveil à {sonnerie}.")
        return voulu

    def prevenir(self, etat, prevu, ajout="", parti=False):
        """Notification sur le telephone, discrete tant que l'alarme n'a pas sonne (`ajout`)."""
        titre, texte = notification(etat.situation, prevu, etat.telephone, parti)
        try:
            self.reveil.prevenir(titre, f"{texte} {ajout}".strip(), discret=bool(ajout), sujet="Train")
        except Exception as error:  # nouvel essai au passage suivant
            if not etat.sans_telephone:
                self.reveil.journal(f"Train : telephone non prevenu ({error})")
            etat.sans_telephone = True
            return
        etat.sans_telephone, etat.telephone = False, etat.situation

    def au_matin(self, maintenant, ecran):
        """Phrases a ajouter a la routine du matin."""
        dites = []
        for cle, etat in list(self.etats.items()):
            if etat.situation and cle[0] == dt.date.today() and time.time() < etat.situation["part"]:
                etat.voix = etat.situation
                dites.append({"speech": phrase(etat.situation, depart_prevu({"heure": cle[3]}, cle[0]))})
        return dites

    def repondre(self, maintenant):
        """« Mon train est-il a l'heure ? » : le prochain depart suivi par une alarme."""
        aujourdhui = dt.date.fromtimestamp(maintenant)
        for n in range(8):
            jour = aujourdhui + dt.timedelta(days=n)
            for cle, (train, _) in sorted(self.trajets_du_jour(jour).items(),
                                          key=lambda x: x[1][0]["heure"]):
                prevu = depart_prevu(train, jour)
                if prevu < maintenant - 3600:
                    continue
                try:
                    etat = self.etats.get(cle) or Etat()
                    situation = situer(horaire(train, jour), prevu, etat.arrivee, etat.premier)
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    return "L'horaire des trains ne répond pas."
                if situation and situation["part"] < maintenant:
                    continue
                quand = {0: "Aujourd'hui", 1: "Demain"}.get(n, NOMS[jour.weekday()].capitalize())
                return f"{quand} : {phrase(situation, prevu)}"
        return "Aucune alarme ne suit un train ces prochains jours."

    def phrases(self):
        return [(50, self.question)]

    def question(self, t, phrase, maintenant):
        if (re.search(r"\b(mon|le|prochain) train\b", t)
                and any(a.get("train") for a in self.reveil.config["reveils"])):
            return self.repondre(maintenant), None, None
        return None

    def capacites(self):
        return ["train"]

    def commandes(self):
        return {"trains": self.chercher}

    def chercher(self, donnees):
        try:
            return {"trains": proposer(str(donnees["gare"])[:100], str(donnees["destination"])[:100],
                                       dt.date.fromisoformat(donnees["jour"]), donnees["heure"])}
        except OSError:
            raise ConnectionError("L'horaire des trains ne répond pas")
