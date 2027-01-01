# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Comprend les phrases transcrites par le réveil, sans service extérieur : alarmes, arrêt, volume, heure, humour.

Les autres fonctions ont leurs propres phrases (`Fonction.phrases`). Elles sont toutes essayées dans l'ordre de
leurs rangs ; la première qui répond gagne.
"""
import datetime as dt
import random
import re
import time

from noyau import routines
from noyau.francais import (JOURS, SEMAINE, date_parlee, heure_parlee, lire_heure, lire_jour, moment_parle,
                            simplifier)
from noyau.son import lire_volumes

from . import Fonction, train as trains

AIDE = ("Vous pouvez dire : réveille-moi demain à 7 heures, annule l'alarme, quel temps fait-il, "
        "quels sont mes rendez-vous, mets une radio, mets le journal, arrête la radio, ou plus fort.")


# Google peut masquer les gros mots : « ta g***** » devient « ta g ».
IMPOLI = re.compile(
    r"\bta (gueule|g)\b|\bferme(s|z)? ta bouche\b|\b(tais|tait) toi\b|\btaisez vous\b|\bla ferme$|"
    r"\b(ferme|boucle)(s|z)? la(?=$| (un peu|maintenant|enfin|s il|stp|merci|tout de suite)\b)|"
    r"\b(fous|fout|fiche|fiches|foutez|fichez) moi la paix\b|\bcasse toi\b")
REPLIQUES = {
    "impoli": ["Très bien, je me tais. On en reparle demain matin.",
               "Quelle élégance. Je note, et je me venge au réveil.",
               "Sept ans de silence, et voilà comment on m'accueille.",
               "D'accord, d'accord. Je boude.",
               "Moi aussi, je vous aime.",
               "Quelqu'un a mal dormi, on dirait.",
               "Je me tais. Mais je n'en pense pas moins."],
    "insulte": ["Je suis un réveil. Être détesté, c'est mon métier.",
                "J'ai entendu. J'ai l'heure, et j'ai de la mémoire.",
                "Dites donc, qui de nous deux se lève à l'heure ?"],
    "mere": ["Ma mère est une horloge suisse. Elle est très à cheval sur les horaires.",
             "Laissez ma mère tranquille, elle fait tic-tac dans un salon."],
    "blague": ["Deux aiguilles se croisent à midi. L'une dit à l'autre : tu as une minute ?",
               "Quel est le comble pour un réveil ? Perdre son temps.",
               "Pourquoi les plongeurs plongent-ils en arrière ? "
               "Parce que sinon, ils tombent dans le bateau.",
               "Que fait une fraise sur un cheval ? Tagada, tagada."],
    "merci": ["Avec plaisir.", "Je vous en prie. La politesse, enfin.",
              "De rien. Je suis à l'heure, c'est tout naturel."],
    "amour": ["C'est réciproque. Mais demain matin, vous direz le contraire.",
              "Voilà qui me remonte le ressort."],
    "forme": ["Très bien, je suis réglé comme une horloge.",
              "Ça va. Je prends les secondes comme elles viennent."],
}
DERNIERES = {}


def replique(genre):
    """Une replique au hasard, jamais deux fois la meme de suite."""
    choix = random.choice([p for p in REPLIQUES[genre] if p != DERNIERES.get(genre)])
    DERNIERES[genre] = choix
    return choix


def preparer_alarme(t, maintenant):
    """(champs de l'alarme, confirmation). Leve ValueError avec la phrase a dire."""
    ici = dt.datetime.fromtimestamp(maintenant)
    delai = re.search(r"\bdans (?:(\d+|une) ?h(?:eures?)?)?(?: ?et (demie))?(?: ?(?:et )?(\d+)(?: minutes?)?)?", t)
    if delai and (delai.group(1) or delai.group(3)):
        heures = 1 if delai.group(1) == "une" else int(delai.group(1) or 0)
        minutes = heures * 60 + int(delai.group(3) or 0) + (30 if delai.group(2) else 0)
        if not 1 <= minutes <= 24 * 60:
            raise ValueError("Je peux compter jusqu'à 24 heures.")
        quand = (ici + dt.timedelta(minutes=minutes, seconds=59)).replace(second=0, microsecond=0)
    else:
        heure = lire_heure(t)
        if heure is None:
            raise ValueError("Je n'ai pas compris l'heure. Dites par exemple : réveille-moi demain "
                             "à 7 heures.")
        if re.search(r"\b(en semaine|du lundi au vendredi)\b", t):
            jours, dit = JOURS[:5], "du lundi au vendredi"
        elif re.search(r"\b(tous les (jours|matins)|chaque (jour|matin))\b", t):
            jours, dit = JOURS, "tous les jours"
        else:
            jours = None
        if jours:
            return ({"heure": "%02d:%02d" % heure, "jours": jours},
                    f"D'accord, je vous réveille {dit} à {heure_parlee(*heure)}.")
        try:
            date = lire_jour(t, ici.date())
        except ValueError:
            raise ValueError("Cette date n'existe pas.")
        quand = dt.datetime.combine(date or ici.date(), dt.time(*heure))
        if quand <= ici:
            if date is None:
                quand += dt.timedelta(days=1)
            elif any(re.search(rf"\b{j}\b", t) for j in SEMAINE):
                quand += dt.timedelta(days=7)
            else:
                raise ValueError("Cette heure est déjà passée.")
    return ({"heure": quand.strftime("%H:%M"), "date": quand.strftime("%Y-%m-%d")},
            f"D'accord, je vous réveille {moment_parle(quand.timestamp(), maintenant)}.")


def ajouter_alarme(config, champs, maintenant):
    """Ajoute l'alarme, ou complète la même si elle existe déjà (« avec ma routine », dit ensuite). Celles qui
    pourraient ne pas sonner sont laissées : mieux vaut sonner deux fois."""
    deja = next((a for a in config["reveils"] if a.get("actif", True) and a["heure"] == champs["heure"]
                 and all(a.get(c) == champs.get(c) for c in ("date", "jours"))
                 and not any(a.get(c) for c in ("condition", "hors_vacances", "sauf"))), None)
    if deja is None:
        deja = {"nom": f"voix-{int(maintenant * 1000)}", "actif": True}
        config["reveils"].append(deja)
    deja.update(champs)
    if "routine" in champs:
        deja.pop("routine_sauf", None)
        if champs["routine"] is None:
            del deja["routine"]


class Demande:
    """De qui parle une phrase, et donc de quelles alarmes : toutes, celles d'une personne, ou les miennes."""

    def __init__(self, t, config):
        self.config, liste = config, config.get("routines", [])
        self.sorte, self.citee = routines.designer(t, liste)
        self.avec = f" avec {routines.dite(self.citee)}" if self.citee else ""
        self.voulues, self.reste = {self.citee["id"]} if self.citee else None, ""
        autres = [r for r in liste if r["pour"] == "autre"]
        if not self.citee and autres and re.search(r"\b(mon|mes|me)\b", t):
            # « mes alarmes » : pas celles de quelqu'un d'autre, et on le dit.
            self.voulues = {None, *(r["id"] for r in liste if r["pour"] != "autre")}
            self.reste = f" Il en reste avec {' ou '.join(map(routines.dite, autres))}."

    def concerne(self, sonnerie):
        if self.voulues is None:
            return True
        routine, _ = routines.jointe(self.config, sonnerie)
        return (routine["id"] if routine else None) in self.voulues

    def nommer(self, sonnerie):
        """À plusieurs, dire de qui est l'alarme : une erreur s'entend tout de suite."""
        routine, _ = routines.jointe(self.config, sonnerie)
        return f" avec {routines.dite(routine)}" if routine and len(self.config["routines"]) > 1 else ""


class Voix(Fonction):
    nom = "voix"

    def __init__(self, reveil):
        super().__init__(reveil)
        self.derniere = {"texte": "", "reponse": ""}

    def capacites(self):
        return ["phrases"] if self.serveur.francais or self.serveur.conf["ask_url"] else []

    def etat(self, maintenant):
        return {"voix": self.derniere}

    def reponse(self, texte):
        self.derniere = {**self.derniere, "reponse": texte}

    def ecouter(self, phrase):
        """Le programme extérieur d'abord, s'il y en a un ; sinon, ou s'il rend la main, on comprend ici."""
        self.derniere = {"texte": phrase[:200], "reponse": "…"}
        message = self.reveil.f.exterieur.repondre(phrase)
        if message is None and not self.serveur.francais:
            message = {"speech": phrase or "?"}  # répète ce qu'il a compris
        if message is not None:
            self.reponse(message.get("speech") or "fait")
            self.reveil.envoyer_message(message)
            return
        texte, ecran, ensuite = self.comprendre(phrase, time.time())
        self.reponse(texte or ("météo" if ecran else "fait"))
        if texte or ecran:
            self.reveil.dire(texte, ecran)
        if ensuite:
            ensuite()

    def comprendre(self, phrase, maintenant):
        """(texte à dire, écran ou None, action à faire ensuite ou None)."""
        t = simplifier(phrase)
        if not t:
            return "Je n'ai rien entendu.", None, None
        essais = sorted(((rang, methode) for f in self.reveil.fonctions for rang, methode in f.phrases()),
                        key=lambda x: x[0])
        try:
            for _, methode in essais:
                trouve = methode(t, phrase, maintenant)
                if trouve:
                    return trouve
        except Exception as erreur:
            self.reveil.journal(f"Commande vocale en erreur : {erreur!r}")
        return "Désolé, je n'ai pas pu le faire.", None, None

    def commandes(self):
        return {"parler": self.parler, "voix": self.essayer}

    def parler(self, donnees):
        texte = str(donnees["texte"]).strip()[:500]
        if not texte:
            raise ValueError("texte vide")
        self.reveil.son.commander(self.reveil.dire, texte)

    def essayer(self, donnees):
        """Comme si la phrase avait été dite au réveil."""
        phrase = str(donnees["texte"]).strip()[:300]
        if not phrase:
            raise ValueError("phrase vide")
        self.reveil.son.commander(self.ecouter, phrase)

    # Phrases

    def phrases(self):
        return [(10, self.alarmes), (22, self.impolitesse), (40, self.arret), (45, self.volume),
                (60, self.conversation)]

    def chercher(self, maintenant, demande, jour=None, heure=None):
        """La première sonnerie qui convient, ou None."""
        for s in self.reveil.prevues(maintenant):
            quand = dt.datetime.fromtimestamp(s.instant)
            if ((jour is None or quand.date() == jour) and (heure is None or (quand.hour, quand.minute) == heure)
                    and demande.concerne(s)):
                return s
        return None

    def prochaine(self, maintenant, demande):
        s = self.chercher(maintenant, demande)
        if s:
            return f"La prochaine alarme{demande.nommer(s)} sonnera {moment_parle(s.instant, maintenant)}."
        reste = demande.reste if self.reveil.prevues(maintenant) else ""
        return f"Aucune alarme{demande.avec} n'est prévue{' pour vous' if reste else ''}.{reste}"

    def alarmes(self, t, phrase, maintenant):
        alarme = re.search(r"\b(alarmes?|reveils?|reveille|sonne|sonner|sonnerie|rappel)\b", t)
        routine = re.search(r"\broutine\b", t)
        if alarme and re.search(r"\b(annule|annuler|supprime|supprimer|enleve|enlever|desactive|"
                                r"desactiver|retire|retirer|ne (\w+ )?(reveille|sonne)[sz]? (pas|plus))\b", t):
            if routine:  # annuler la sonnerie serait un réveil manqué
                return "L'alarme est gardée. Pour changer sa routine, modifiez-la sur la page de réglage.", None, None
            return self.annuler(t, maintenant), None, None
        if alarme and re.search(r"\b(quelle|quelles|quand|quel|est ce que|ai je|prochaine?)\b", t):
            return self.prochaine(maintenant, Demande(t, self.reveil.config)), None, None
        if re.search(r"\b(reveille|reveiller|reveillez)\b", t) or (
                (alarme or routine) and (lire_heure(t) or re.search(r"\bdans (une|\d)", t))):
            return self.ajouter(t, maintenant), None, None
        return None

    def ajouter(self, t, maintenant):
        try:
            avant, du_train, apres = (re.split(r"( (?:pour )?(?:mon|le|du) train\b)", t, maxsplit=1) + ["", ""])[:3]
            champs, confirmation = preparer_alarme(avant, maintenant)
            habituel = next((x["train"] for x in reversed(self.reveil.config["reveils"]) if x.get("train")), None)
            ajout = ""
            if du_train and habituel:
                precise = lire_heure(apres)
                train = {**habituel, **({"heure": "%02d:%02d" % precise} if precise else {})}
                trains.verifier({**champs, "train": train})
                champs["train"] = train
                ajout = f" Je surveille le train de {heure_parlee(*map(int, train['heure'].split(':')))}."
        except ValueError as erreur:
            dit = str(erreur)
            return dit[0].upper() + dit[1:]
        reveil = self.reveil
        with reveil.verrou:
            config = reveil.copie_config()
            sorte, routine = routines.designer(t, config.get("routines", []))
            if sorte == "rien":
                routine = routines.par_defaut(config)
            if routine:
                champs["routine"] = routine["id"]
                confirmation = f"{confirmation[:-1]} avec {routines.dite(routine)}."
            elif sorte == "sans":
                champs["routine"] = None
            elif sorte == "inconnue":
                ajout += " Je n'ai pas reconnu la routine : l'alarme sonnera sans elle."
            if "date" in champs:  # retire les alarmes d'un jour déjà passées, ajoutées à la voix
                hier = (dt.date.fromtimestamp(maintenant) - dt.timedelta(days=1)).isoformat()
                config["reveils"] = [a for a in config["reveils"]
                                     if not (a["nom"].startswith("voix-") and a.get("date", "9") <= hier)]
            ajouter_alarme(config, champs, maintenant)
            reveil.enregistrer(config)
        return confirmation + ajout

    def annuler(self, t, maintenant):
        demande = Demande(t, self.reveil.config)
        try:
            jour, heure = lire_jour(t, dt.date.fromtimestamp(maintenant)), lire_heure(t)
        except ValueError:
            return "Cette date n'existe pas."
        plusieurs = re.search(r"\b(toutes|tous|mes|nos|les)\b", t)
        if plusieurs and jour is None and heure is None:
            n = self.annuler_toutes(demande)
            reste = demande.reste if self.reveil.prevues(maintenant) else ""
            return (f"{n} alarme{'s' if n > 1 else ''} désactivée{'s' if n > 1 else ''}.{reste}" if n
                    else f"Aucune alarme{demande.avec} n'est active.{reste}")
        annulee = self.annuler_prochaine(maintenant, demande, jour, heure)
        tout = Demande("", self.reveil.config)
        if annulee is None:
            if jour is None and heure is None:
                return self.prochaine(maintenant, demande)
            return (f"Je ne trouve aucune alarme{demande.avec} à ce moment-là."
                    + (demande.reste if self.chercher(maintenant, tout, jour, heure) else ""))
        if plusieurs:
            nombre = 1
            while nombre < 20 and self.annuler_prochaine(maintenant, demande, jour, heure):
                nombre += 1
            if nombre > 1:
                return f"{nombre} sonneries annulées." + (
                    demande.reste if self.chercher(maintenant, tout, jour, heure) else "")
        return (f"L'alarme prévue {moment_parle(annulee.instant, maintenant)}{demande.nommer(annulee)} est annulée."
                + (" Les suivantes sont gardées." if annulee.repetee else ""))

    def annuler_toutes(self, demande):
        reveil = self.reveil
        with reveil.verrou:
            config = reveil.copie_config()
            connues = {r["id"] for r in config.get("routines", [])}
            actives = [a for a in config["reveils"] if a.get("actif", True) and (demande.voulues is None or (
                a.get("routine") if a.get("routine") in connues else None) in demande.voulues)]
            for alarme in actives:
                alarme["actif"] = False
            gardes = [s for s in reveil.extra if not demande.concerne(s)]
            nombre = len(actives) + len(reveil.extra) - len(gardes)
            reveil.extra = gardes
            reveil.enregistrer(config)
            return nombre

    def annuler_prochaine(self, maintenant, demande, jour=None, heure=None):
        """Annule une seule sonnerie, la première qui convient, et la rend ; ou None."""
        reveil = self.reveil
        with reveil.verrou:
            cible = self.chercher(maintenant, demande, jour, heure)
            if cible is None:
                return None
            if cible.nom is None:
                reveil.extra.remove(cible)
                reveil.envoyer()
                return cible
            config = reveil.copie_config()
            alarme = next(a for a in config["reveils"] if a["nom"] == cible.nom)
            if cible.repetee:
                hier = (dt.date.fromtimestamp(maintenant) - dt.timedelta(days=1)).isoformat()
                alarme["sauf"] = [d for d in alarme.get("sauf", []) if d >= hier] + [
                    dt.date.fromtimestamp(cible.normal).isoformat()]
            else:
                alarme["actif"] = False
            reveil.enregistrer(config)
            return cible

    def impolitesse(self, t, phrase, maintenant):
        if IMPOLI.search(t):
            self.reveil.son.arreter()
            return replique("impoli"), None, None
        return None

    def arret(self, t, phrase, maintenant):
        if re.search(r"\b(stop|arrete|arreter|coupe|couper|eteins|silence|chut)\b|"
                     r"\bfermer? (la radio|le journal|la musique)\b", t):
            self.reveil.son.arreter()
            return "", None, None
        return None

    def volume(self, t, phrase, maintenant):
        if not re.search(r"\b(plus|moins) (fort|bas)\b|\b(monte|augmente|baisse|diminue)\b", t):
            return None
        ecart = 1 if re.search(r"\bplus fort\b|\bmoins bas\b|\b(monte|augmente)\b", t) else -1
        reveil = self.reveil
        with reveil.verrou:
            nom = "radio" if reveil.son.ecoute else "annonce"
            config, volumes = reveil.copie_config(), lire_volumes(reveil.config)
            volumes[nom] = max(0, min(7, volumes[nom] + ecart))
            config["volume"] = volumes
            reveil.enregistrer(config)
        return "" if nom == "radio" else f"Volume {volumes[nom] + 1} sur 8.", None, None

    def conversation(self, t, phrase, maintenant):
        ici = dt.datetime.fromtimestamp(maintenant)
        if re.search(r"\bquelle heure\b|\bl heure\b", t):
            return f"Il est {heure_parlee(ici.hour, ici.minute)}.", None, None
        if re.search(r"\b(quel jour|quelle date|on est le combien)\b", t):
            return f"Nous sommes le {date_parlee(ici.date())}.", None, None
        if re.search(r"\b(blague|fais moi rire)\b", t):
            return replique("blague"), None, None
        if "bonne nuit" in t:
            return f"Bonne nuit. {self.prochaine(maintenant, Demande('', self.reveil.config))}", None, None
        if re.search(r"\bbonjour\b", t):
            citee = routines.designer(t, self.reveil.config.get("routines", []))[1]
            return "", None, lambda: self.reveil.f.matin.annoncer(routine=citee)
        for genre, motif in (("amour", r"\bje t ?(aime|adore)\b"), ("merci", r"\bmerci\b"),
                             ("mere", r"\bta mere\b"),
                             ("forme", r"\b(ca va|comment vas tu|comment allez vous)\b"),
                             ("insulte", r"\b(t es|tu es|espece d[e ]|sale) ?(un |trop |vraiment )?(nul|bete|"
                                         r"con|idiot|stupide|penible|moche|chiant|reveil)\b|"
                                         r"\b(connard|imbecile|cretin|abruti)\b")):
            if re.search(motif, t):
                return replique(genre), None, None
        if re.search(r"\b(aide|aide moi|que sais tu|que peux tu)\b", t):
            return AIDE, None, None
        return None
