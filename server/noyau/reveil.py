# Copyright (C) 2026 pichto et flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Un réveil : ses réglages, ses alarmes, sa connexion. Le reste est dans ../fonctions.

Ce serveur garde la liste de référence. Le réveil en a une copie et sonne sans nous.
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import threading
import time
from types import SimpleNamespace

from . import routines, sonneries
from .outils import ecrire, journal, lancer, lire
from .son import Son, duree, lire_radio, lire_volumes

AJOUTER, REMPLACER, ANNULER, RAPPEL = 99, 100, 103, 120
RECENTE = 600     # secondes : après une sonnerie, un rappel peut n'exister que dans le réveil
CALME = 15 * 60   # pas de mise à jour automatique juste après une sonnerie


class Reveil:
    def __init__(self, serveur, serie, nom, numero):
        self.serveur, self.serie, self.nom = serveur, serie, nom
        self.lettre = chr(ord("a") + numero)
        self.dossier = os.path.join(serveur.dossier, serie)
        self.verrou = threading.RLock()
        self.session = None
        self.capteur = None           # température et humidité, quand le réveil les donne
        self.a_synchroniser = self.attendue = False  # attendue : quelqu'un vient de changer une alarme
        self.config, self.date_config = {"reveils": []}, None
        self.lisible = True           # faux si aucun réglage n'a pu être lu alors que le réveil en garde
        garde = lire(self.fichier("sonneries.json"), {})
        self.dernier_arret = garde.get("arret", 0)  # dernière alarme arrêtée pour de bon
        self.envoyees = [sonneries.Sonnerie(*s) for s in garde.get("envoyees", [])]  # ce que le réveil connaît
        self.extra = [sonneries.Sonnerie(*s) for s in garde.get("extra", [])]        # rappels et essais
        self.decisions = lire(self.fichier("decisions.json"), {})
        self.son = Son(self)
        self.fonctions = []
        self.f = SimpleNamespace()    # chaque fonction par son nom : self.f.meteo
        for classe in serveur.classes:
            try:
                fonction = classe(self)
            except Exception as erreur:
                self.journal(f"ERREUR : pas de fonction {classe.nom} ({erreur!r})")
                continue
            self.fonctions.append(fonction)
            setattr(self.f, fonction.nom, fonction)
        self.premiere_lecture()

    def fichier(self, nom):
        return os.path.join(self.dossier, nom)

    def garder(self, nom, contenu):
        """Un disque plein ne doit pas empêcher de sonner, ni de s'arrêter."""
        try:
            ecrire(self.fichier(nom), contenu)
        except OSError as erreur:
            self.journal(f"ERREUR : {nom} n'est pas enregistré ({erreur})")

    def journal(self, message):
        journal(f"{self.nom} : {message}" if len(self.serveur.reveils) > 1 else message)

    def demarrer(self):
        lancer(self._boucle, 1, self.surveiller)
        for f in self.fonctions:
            if f.surveille():
                lancer(self._boucle, f.PAUSE, f.passer)

    def _boucle(self, pause, fonction):
        while True:
            time.sleep(pause)
            try:
                fonction(time.time())
            except Exception as erreur:  # la surveillance ne doit jamais s'arrêter
                self.journal(f"ERREUR dans {fonction.__qualname__} : {erreur!r}")

    def partout(self, methode, *arguments):
        """Prévient toutes les fonctions, et donne leurs réponses. Une panne ne gêne ni les autres, ni les alarmes."""
        reponses = []
        for f in self.fonctions:
            try:
                reponses.append(getattr(f, methode)(*arguments))
            except Exception as erreur:
                self.journal(f"ERREUR dans {f.nom}.{methode} : {erreur!r}")
        return reponses

    # Réglages : exactement ce que la page envoie, dans reveils.json. Le fichier peut aussi se modifier à la main.

    def verifier(self, config):
        """Tout est vérifié avant de changer quoi que ce soit, alarmes désactivées comprises."""
        rappel = config.get("rappel_minutes", 9)
        if type(rappel) not in (int, float) or not 1 <= rappel <= 60 or len(config["reveils"]) > 50:
            raise ValueError("rappel de 1 à 60 minutes, 50 alarmes au plus")
        if len({a["nom"] for a in config["reveils"]}) != len(config["reveils"]):
            raise ValueError("deux alarmes ont le même nom")
        for alarme in config["reveils"]:
            sonneries.verifier(alarme, self.serveur.stations)
        lire_volumes(config)
        lire_radio(config, self.serveur.stations)
        routines.verifier(config)
        for f in self.fonctions:
            f.verifier(config)
            for alarme in config["reveils"]:
                f.verifier_alarme(alarme)

    def lire_config(self, nom):
        """Les réglages d'un fichier, ou None s'ils sont absents ou mauvais. D'anciens réglages sont convertis, et
        gardés dans reveils.json.avant-routines."""
        try:
            with open(self.fichier(nom), encoding="utf-8") as f:
                ancienne = json.load(f)
            config = routines.convertir(ancienne, [a["id"] for a in lire(self.fichier("agenda.json"), [])])
            self.verifier(config)
            if config is not ancienne:
                self.garder("reveils.json.avant-routines", ancienne)
                self.garder(nom, config)
                self.journal("Réglages du matin convertis en routine")
            return config
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as erreur:
            self.journal(f"ATTENTION : {nom} ignoré ({erreur!r})")
            return None

    def premiere_lecture(self):
        """Un fichier abîmé ou absent est remplacé par la copie du dernier bon. Sans elle, on ne touche pas aux
        alarmes que le réveil garde encore : une liste vide les effacerait."""
        if self.relire():
            return
        chemin = self.fichier("reveils.json")
        abime = os.path.exists(chemin)
        copie = self.lire_config("reveils.json.bon")
        if copie is None:
            maintenant = time.time()
            self.lisible = not abime and not any(s.nom and s.instant > maintenant for s in self.envoyees)
            if not self.lisible:
                self.journal("ATTENTION : aucun réglage lu, les alarmes du réveil ne sont pas touchées")
            return
        self.config = copie
        self.journal("ATTENTION : derniers bons réglages repris")
        if abime:  # la page va le remplacer : il contient peut-être une modification faite à la main
            shutil.copyfile(chemin, chemin + ".illisible")

    def relire(self):
        """Recharge le fichier s'il a changé. En cas d'erreur, garde les anciens réglages."""
        chemin = self.fichier("reveils.json")
        try:
            date = os.stat(chemin).st_mtime_ns
        except OSError:
            return False
        if date == self.date_config:
            return False
        self.date_config = date
        config = self.lire_config("reveils.json")
        if config is None:
            return False
        self.config, self.lisible = config, True
        self.garder("reveils.json.bon", config)
        return True

    def version(self):
        return hashlib.sha256(json.dumps(self.config, sort_keys=True).encode()).hexdigest()[:16]

    def copie_config(self):
        return json.loads(json.dumps(self.config))

    def enregistrer(self, config):
        self.verifier(config)
        with self.verrou:
            ancienne = self.config
            maintenant = dt.datetime.fromtimestamp(time.time()).isoformat()
            if any(a not in ancienne["reveils"] and a.get("actif", True) and "date" in a
                   and f"{a['date']}T{a['heure']}" <= maintenant for a in config["reveils"]):
                raise ValueError("cette date et cette heure sont déjà passées")
            connues = {r["id"] for r in config.setdefault("routines", [])}  # sans elles : un ancien fichier, à convertir
            if any(a.get("routine") and a["routine"] not in connues for a in config["reveils"]):
                raise ValueError("cette routine n'existe plus")
            if not self.lisible:
                if os.path.exists(self.fichier("reveils.json")):  # à réparer à la main, si besoin
                    os.replace(self.fichier("reveils.json"), self.fichier("reveils.json.illisible"))
                self.lisible = self.a_synchroniser = True  # et on renvoie tout
            ecrire(self.fichier("reveils.json"), config)
            self.garder("reveils.json.bon", config)
            self.config, self.date_config = config, os.stat(self.fichier("reveils.json")).st_mtime_ns
            self.envoyer()
            self.son.volumes_changes(lire_volumes(ancienne))
        self.partout("reglages_changes", ancienne)

    # Sonneries

    def muette(self, alarme, jour):
        return any(self.partout("muette", alarme, jour))

    def calculer(self, maintenant, decisions=None, alarmes=None):
        config = self.config if alarmes is None else {"reveils": alarmes}
        return sonneries.calculer(config, maintenant, self.decisions if decisions is None else decisions, self.muette)

    def prevues(self, maintenant):
        return sorted(self.calculer(maintenant) + [s for s in self.extra if s.instant > maintenant],
                      key=lambda s: s.instant)

    def pour_le_reveil(self, s):
        message = {"id": s.id, "timestamp": s.instant, "hasCondition": False, "default_sound": f"sound_{s.son}"}
        if s.radio in self.serveur.stations:
            message["player"] = self.son.lecteur(s.radio)
        return message

    def envoyer(self, auto=False):
        """Envoie toute la liste. `auto` : personne ne vient de la changer, on choisit le bon moment."""
        with self.verrou:
            maintenant = time.time()
            a_refaire, self.a_synchroniser = self.a_synchroniser, True  # jusqu'à preuve du contraire
            if not self.connecte() or self.son.en_routine():
                self.attendue = self.attendue or not auto
                return
            self.extra = [s for s in self.extra if s.instant > maintenant]
            if not self.lisible:  # seulement ajouter : un essai, un minuteur
                neuves = [s for s in self.extra if s not in self.envoyees]
                if neuves:
                    self.repondre({"action": AJOUTER, "alarms": [self.pour_le_reveil(s) for s in neuves]})
                    self.envoyees += neuves
                    self.garder_sonneries()
                self.a_synchroniser = self.attendue = False
                return
            liste = self.prevues(maintenant)
            if auto and liste and liste[0].instant - maintenant < 10:
                return  # ça va sonner : on ne touche à rien
            gardees = {s.id for s in liste}
            if not a_refaire and gardees == {s.id for s in self.envoyees if s.instant > maintenant}:
                self.a_synchroniser = self.attendue = False
                return  # le volume ou l'écran a changé, pas les alarmes
            retirees = [s for s in self.envoyees if s.id not in gardees and s.instant > maintenant]
            if retirees:  # nommées une par une, avant la nouvelle liste
                self.repondre({"action": ANNULER, "alarms": [self.pour_le_reveil(s) for s in retirees]})
            if not liste:
                self.repondre({"action": ANNULER, "alarms": []})  # une liste vide annule tout
            # Même vide : cela redessine l'écran et efface le nuage barré.
            self.repondre({"action": REMPLACER, "alarms": [self.pour_le_reveil(s) for s in liste]})
            self.a_synchroniser = self.attendue = False
            derniere = self.derniere_sonnerie(maintenant)  # elle sonne peut-être encore : sa routine l'attend
            self.envoyees = [s for s in self.envoyees if maintenant - CALME < s.instant <= maintenant or s == derniere] + liste
            self.garder_sonneries()
            self.journal(f"Alarmes envoyées : {len(liste)}")

    def garder_sonneries(self):
        self.garder("sonneries.json", {"envoyees": self.envoyees, "extra": self.extra, "arret": self.dernier_arret})

    def ajouter_extra(self, sonnerie):
        with self.verrou:
            self.extra.append(sonnerie)
            self.envoyer()

    def sonnerie_recente(self, maintenant):
        return any(0 <= maintenant - s.instant < RECENTE for s in self.envoyees)

    def sonnerie_en_cours(self, maintenant):
        """Une alarme a sonné et n'a pas été arrêtée : elle sonne ou attend son rappel."""
        return any(0 <= maintenant - s.instant < RECENTE and s.instant > self.dernier_arret for s in self.envoyees)

    def derniere_sonnerie(self, maintenant):
        """Celle qu'on vient d'arrêter : STOP_ALARM ne la nomme pas. À la même heure, celle qui a une routine."""
        passees = [s for s in self.envoyees if s.instant <= maintenant]
        return max(passees, key=lambda s: (s.instant, bool(routines.routine_de(self.config, s))), default=None)

    def rappeler(self, session, ident):
        """Le réveil sonne jusqu'à recevoir cette réponse."""
        with self.verrou:
            instant = int(time.time() + float(self.config.get("rappel_minutes", 9)) * 60)
            de = next((s for s in self.envoyees if s.id == ident), None) or self.derniere_sonnerie(time.time())
            rappel = sonneries.unique("rappel", instant, de.son if de else 1)
            if de:  # même après plusieurs rappels, et si l'alarme est à cheval sur minuit
                rappel = rappel._replace(origine=de.nom or de.origine, normal=de.normal)
            session.repondre({"action": RAPPEL, "alarms": [self.pour_le_reveil(rappel)]})
            self.extra.append(rappel)
            self.envoyees.append(rappel)
            self.garder_sonneries()
            self.journal(f"Rappel à {time.strftime('%H:%M:%S', time.localtime(instant))}")

    # Décisions : une fonction déplace ou annule une sonnerie (météo, train, route)

    def decider(self, cle, decision):
        with self.verrou:
            limite = time.time() - 2 * 86400
            self.decisions = {c: d for c, d in self.decisions.items() if d["normal"] > limite}
            self.decisions[cle] = decision
            self.garder("decisions.json", self.decisions)
            self.journal(decision["texte"])
            self.envoyer()

    def derniere_decision(self, maintenant):
        recentes = [d for d in self.decisions.values() if d["normal"] > maintenant - 43200]
        return max(recentes, key=lambda d: d["normal"])["texte"] if recentes else ""

    # Liaison

    def connecte(self):
        return self.session is not None and time.time() - self.session.vu < 20

    def exiger_connexion(self):
        if not self.connecte():
            raise ConnectionError("Le réveil n'est pas connecté")

    def repondre(self, contenu):
        """Tout ce qui part vers le réveil passe ici. Faux s'il n'est pas là."""
        session = self.session
        if session is None:
            return False
        session.repondre(contenu)
        if contenu.get("action") == 102:
            self.son.coupures += 1
            self.son.couper()
        return True

    def envoyer_message(self, message):
        """Un message écrit ailleurs (programme extérieur, API locale), tel quel."""
        self.son.routine_jusqu = time.time() + duree(message) if message.get("action") == 80100 else 0
        return self.repondre(message)

    def deconnecter(self, session):
        with self.verrou:
            if self.session is session:
                self.session = None

    def recevoir(self, session, nom, contenu):
        """Un évènement du réveil. Voir ../../docs/protocol.md."""
        try:
            if nom == "REGISTER:":
                self.enregistrer_session(session)
            elif nom == "ASR:":
                self.son.routine_coupee(par_une_phrase=True)
                self.ecouter(str((contenu or {}).get("ASR") or ""))
            elif nom == "INTERNAL:":
                self.interne(session, contenu.get("ACTION"), contenu.get("INTERNAL") or {})
        except Exception as erreur:
            self.journal(f"Évènement {nom} en erreur : {erreur!r}")

    def enregistrer_session(self, session):
        time.sleep(1)
        with self.verrou:
            self.session = session
            self.journal("Réveil connecté")
            # Hors connexion, le réveil gère seul son rappel : la liste l'effacerait juste après une sonnerie.
            self.a_synchroniser, self.attendue = True, False
            self.partout("connexion")

    def interne(self, session, action, details):
        if action in ("SNOOZE", "STOP_ALARM"):
            # Une radio encore en chargement partirait après coup, et jouerait toute seule.
            self.son.couper()
        if action == "SNOOZE":
            self.rappeler(session, details.get("uuid"))
        elif action == "STOP_ALARM":
            self.dernier_arret = time.time()
            self.garder_sonneries()
            self.partout("alarme_arretee")
        elif action == "TRIGGER_WORD_TIMEOUT":
            self.son.routine_coupee(par_une_phrase=False)
        elif action == "SENSOR":
            self.capteur = lire_capteur(details)
        self.partout("evenement", action, details)

    def leve_depuis(self, sonnerie):
        """Secondes depuis l'arrêt de l'alarme du matin, ou -1 si elle n'est pas arrêtée."""
        maintenant = time.time()
        if self.dernier_arret < sonnerie or self.sonnerie_en_cours(maintenant):
            return -1
        return maintenant - self.dernier_arret

    # Services rendus aux fonctions

    def dire(self, texte, ecran=None):
        self.son.dire(texte, ecran)

    def prevenir(self, titre, texte, discret=False, sujet="Réveil"):
        """Notification sur le téléphone. Lève ConnectionError si personne ne peut la porter."""
        porteuses = [f for f in self.fonctions if f.telephone()]
        if not porteuses:
            raise ConnectionError("aucun téléphone n'est relié")
        for f in porteuses:
            f.prevenir(titre, texte, discret, sujet)

    def ecouter(self, phrase):
        """Phrase entendue par le réveil, ou écrite sur la page. Les fonctions l'essaient par rang."""
        self.f.voix.ecouter(phrase)

    # Page

    def capacites(self):
        noms = ["volumes", "alarme-radio", "radio-defaut", "radio-minutes"]
        return noms + [c for liste in self.partout("capacites") for c in liste]

    def etat(self):
        with self.verrou:
            maintenant = time.time()
            recues = {s.id for s in self.envoyees}
            etat = {
                "version": self.version(), "config": self.config, "connecte": self.connecte(),
                "capacites": self.capacites(), "lecture": self.son.lecture(),
                "decision": self.derniere_decision(maintenant), "capteur": self.capteur,
                "stations": [[i, s["name"]] for i, s in list(self.serveur.stations.items())],
                "sonneries": [{"nom": s.nom, "instant": s.instant, "envoyee": s.id in recues,
                               "date": dt.date.fromtimestamp(s.normal).isoformat() if s.nom else None}
                              for s in self.prevues(maintenant)],
                "agendas": [], "mot": None, "voix": {"texte": "", "reponse": ""}}
        for ajout in self.partout("etat", maintenant):
            etat.update(ajout)
        return etat

    def essayer(self, son=None):
        """Sonne dans 20 s avec ce son, ou dans une minute pour essayer aussi la suite de l'alarme."""
        if son is not None and (type(son) is not int or not 1 <= son <= 8):
            raise ValueError("sonnerie de 1 à 8")
        self.exiger_connexion()
        genre, delai = ("son", 20) if son else ("essai", 60)  # seul « essai » est suivi d'une routine
        self.ajouter_extra(sonneries.unique(genre, int(time.time() + delai), son or 1))

    # Surveillance, chaque seconde

    def surveiller(self, maintenant):
        self.son.surveiller(maintenant)
        with self.verrou:
            if self.relire():
                self.envoyer()
                return
            if self.son.en_routine() or not self.connecte():
                return
            if self.a_synchroniser:
                if self.attendue or not self.sonnerie_recente(maintenant):
                    self.envoyer(auto=True)
                return
            if any(0 <= maintenant - s.instant < CALME for s in self.envoyees):
                return
            connues = {s.id for s in self.envoyees}
            if any(s.id not in connues for s in self.calculer(maintenant)):
                self.envoyer(auto=True)


def lire_capteur(details):
    """« 24.77 » veut dire 24 + 77/1000 : le réveil perd les zéros. Certains envoient des valeurs vides."""
    def valeur(texte):
        entier, _, reste = str(texte).partition(".")
        return int(entier) + int(reste or 0) / 1000
    try:
        return {"temperature": valeur(details["TEMPERATUR"]), "humidity": valeur(details["HUMIDITY"]),
                "at": int(time.time())}
    except (KeyError, ValueError):
        return None
