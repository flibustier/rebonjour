#!/usr/bin/env python3
# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Serveur du reveil Holi Bonjour avec alarmes (complete bonjour_serveur.py).

Protocole communique par flibustier le 26.12.2026. Les alarmes se reglent dans
reveils.json, relu automatiquement a chaque modification.

  python3 bonjour_alarmes.py              serveur normal
  python3 bonjour_alarmes.py --web 0.0.0.0   page de reglage ouverte au reseau (port 8080)
  python3 bonjour_alarmes.py --essai 2    ajoute une alarme unique dans 2 minutes
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import queue
import re
import shutil
import sys
import threading
import time

import bonjour_affichage
import bonjour_agenda
import bonjour_maison
import bonjour_meteo
import bonjour_radio
import bonjour_serveur as base
import bonjour_train
import bonjour_voiture
import bonjour_vacances
import bonjour_voix
import bonjour_web

base.HIDDEN.add("token")
# Le reveil coupe apres 10 s sans reponse : on lui demande un ping toutes les 5 s.
base.PING_INTERVAL = 5
JOURS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
FICHIER = os.environ.get("REVEILS_JSON") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "reveils.json")
HORIZON = 7        # jours d'alarmes envoyes d'avance
CALME = 15 * 60    # pas de mise a jour automatique juste apres une sonnerie
AJOUTER, REMPLACER, ANNULER, RAPPEL = 99, 100, 103, 120
# Le reveil n'a qu'un volume : minimum (1 sur 15), puis des crans de 2. Niveaux de 0 a 7.
VOLUME_MINIMUM, VOLUME_PLUS = 78024, 78020
VOLUME_AVANCE = 120  # secondes : laisse le temps de recommencer apres une coupure du Wi-Fi
VOLUMES = {"alarme": 4, "annonce": 2, "radio": 2}
TOUT_ARRETER = 102  # sonnerie, radio et parole


def lire_volumes(config):
    volumes = {**VOLUMES, **config.get("volume", {})}
    for nom in VOLUMES:
        if type(volumes[nom]) is not int or not 0 <= volumes[nom] <= 7:
            raise ValueError("volume de 0 à 7")
    return volumes


ENVOYEES = os.path.join(os.path.dirname(FICHIER), "envoyees.json")
CAPACITES = ["matin", "condition", "meteo", "journal", "commune", "agenda-liens", "phrases", "volumes", "nuit",
             "radio-minutes", "train", "voiture", "vacances", "silence", "ordres"]
DECISIONS = os.path.join(os.path.dirname(FICHIER), "decisions.json")
AVANCE = 10 * 60   # la meteo est consultee 10 minutes avant l'heure la plus proche


def occurrences(config, maintenant):
    """Donne (reveil, son, instant normal) pour chaque sonnerie de la veille a HORIZON."""
    aujourdhui = dt.datetime.fromtimestamp(maintenant).date()
    for reveil in config["reveils"]:
        if not reveil.get("actif", True):
            continue
        heure = dt.datetime.strptime(reveil["heure"], "%H:%M").time()
        son = int(reveil.get("son", 1))
        if not 1 <= son <= 8:
            raise ValueError("sonnerie de 1 à 8")
        if reveil.get("condition"):
            bonjour_meteo.verifier_condition(reveil["condition"])
        if reveil.get("train"):
            bonjour_train.verifier(reveil)
        if reveil.get("voiture"):
            bonjour_voiture.verifier(reveil)
        if "date" in reveil:
            dates = [dt.date.fromisoformat(reveil["date"])]
        else:
            voulus = {JOURS.index(j) for j in reveil["jours"]}
            dates = [aujourdhui + dt.timedelta(days=n) for n in range(-1, HORIZON + 1)]
            dates = [d for d in dates if d.weekday() in voulus]
        for date in dates:
            if date.isoformat() in reveil.get("sauf", []):
                continue  # une seule sonnerie annulee a la voix
            if reveil.get("hors_vacances") and "date" not in reveil and bonjour_vacances.conge(date):
                continue
            yield reveil, son, int(dt.datetime.combine(date, heure).timestamp())


def cle_decision(reveil, instant):
    condition = reveil["condition"]
    return f"{reveil['nom']}-{instant}-{condition['si']}-{condition['effet']}"


# <nom>-<instant normal>-<sonnerie>, puis ce qui a deplace l'alarme. Le nom peut contenir des tirets.
IDENT = re.compile(r"(.+)-(\d+)-(\d+)(?:-meteo)?(?:-train-?\d+)?")


def calculer(config, maintenant, decisions=None):
    """Liste triee des prochaines sonneries. Leve ValueError si un reveil est mal ecrit."""
    trouve = {}
    for reveil, son, normal in occurrences(config, maintenant):
        instant, ident = normal, f"{reveil['nom']}-{normal}-{son}"
        connus = {ident, f"{ident}-meteo"}  # la meteo a pu changer d'avis apres le train
        if reveil.get("condition"):
            decision = (decisions or {}).get(cle_decision(reveil, normal))
            if decision and decision["remplie"]:
                if reveil["condition"]["effet"] == "annuler":
                    continue
                instant += reveil["condition"]["effet"] * 60
                ident += "-meteo"
        for decision in (decisions or {}).values():
            if connus.intersection(decision.get("alarmes", ())):  # train supprime ou route chargee ; un identifiant neuf a chaque fois
                instant += decision["decalage"]
                ident += f"-train{decision['decalage']}"
                break
        if instant > maintenant:
            trouve[ident] = alarme(ident, instant, son)
    return sorted(trouve.values(), key=lambda a: a["timestamp"])


def ecrire(chemin, texte):
    """En entier ou pas du tout, meme si le courant est coupe pendant l'ecriture."""
    with open(chemin + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(texte)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(chemin + ".tmp", chemin)


def alarme(ident, instant, son=1):
    return {"id": ident, "timestamp": instant, "hasCondition": False,
            "default_sound": f"sound_{son}"}


class Reveils:
    def __init__(self):
        self.verrou = threading.RLock()
        self.verrou_son = threading.Lock()
        self.a_synchroniser = False
        self.affichage_envoye = None
        self.volume_remis = None  # derniere alarme preparee : (instant, id)
        self.nuit_finie = None  # debut de la derniere nuit terminee
        self.journal = base.log
        self.mot = None  # empreinte vocale enregistree dans le reveil ?
        self.fin_mot = threading.Event()
        self.voix = {"texte": "", "reponse": ""}
        self.radio = bonjour_radio.Radio(base.log)
        self.maison = bonjour_maison.Maison(base.log)
        self.train = bonjour_train.Suivi(self, base.log)
        self.voiture = bonjour_voiture.Suivi(self, base.log)
        self.coupures = 0  # un arret demande annule aussi la suite prevue
        self.dernier_arret = 0  # derniere alarme arretee pour de bon
        self.config = {"reveils": []}
        self.date_fichier = None
        self.charge = False  # tant qu'aucun reglage n'a ete lu, on n'efface rien dans le reveil
        self.extra = []      # essai et rappels
        self.envoyees = []
        self.derniere_annonce = 0
        self.agendas = bonjour_agenda.Agendas(
            os.path.join(os.path.dirname(FICHIER), "agenda.json"))
        self.prochain_essai_meteo = 0
        self.decisions = {}
        try:
            with open(DECISIONS, encoding="utf-8") as handle:
                self.decisions = json.load(handle)
        except (OSError, ValueError):
            pass
        try:  # alarmes que le reveil connait, meme apres un redemarrage du serveur
            with open(ENVOYEES, encoding="utf-8") as handle:
                self.envoyees = json.load(handle)
        except (OSError, ValueError):
            pass
        self.session = None  # derniere session enregistree

    def relire(self):
        """Recharge le fichier s'il a change. En cas d'erreur, garde les anciens reglages.
        Au demarrage, un fichier abime ou absent est remplace par la copie du dernier bon."""
        try:
            date_fichier = os.stat(FICHIER).st_mtime_ns
            if date_fichier == self.date_fichier:
                return False
            self.date_fichier = date_fichier
        except OSError:
            if self.charge or self.date_fichier == 0:
                return False
            self.date_fichier = 0  # absent : la copie n'est essayee qu'une fois
        if self.lire_fichier(FICHIER):
            return True
        if self.charge or not self.lire_fichier(FICHIER + ".bon"):
            return False
        base.log("ATTENTION derniers bons reglages repris")
        try:  # la page va remplacer le fichier abime : il peut contenir une modification faite a la main
            shutil.copyfile(FICHIER, FICHIER + ".illisible")
        except OSError:
            pass
        return True

    def lire_fichier(self, chemin):
        try:
            with open(chemin, encoding="utf-8") as handle:
                texte = handle.read()
            config = json.loads(texte)
            calculer(config, time.time())
            float(config.get("rappel_minutes", 9))
            bonjour_meteo.verifier(config.get("annonce", {}))
            lire_volumes(config)
            bonjour_radio.reglages(config)
            bonjour_affichage.reglages(config)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            base.log(f"ATTENTION {os.path.basename(chemin)} ignore, anciens reglages gardes : {error!r}")
            return False
        if config.get("affichage") != self.config.get("affichage"):
            self.nuit_finie = None
        self.config, self.charge = config, True
        base.log(f"{os.path.basename(chemin)} charge")
        if chemin == FICHIER:
            try:
                ecrire(FICHIER + ".bon", texte)
            except OSError as error:
                base.log(f"Copie des reglages impossible : {error!r}")
        return True

    def envoyer(self):
        with self.verrou:
            if self.session is None:
                return
            maintenant = time.time()
            self.extra = [a for a in self.extra if a["timestamp"] > maintenant]
            if not self.charge:
                # Une liste vide effacerait les alarmes que le reveil garde encore : on ajoute seulement.
                neuves = [a for a in self.extra if a not in self.envoyees]
                if neuves:
                    self.session.repondre({"action": AJOUTER, "alarms": neuves})
                    self.envoyees = self.envoyees + neuves
                    self.garder_envoyees()
                self.a_synchroniser = False
                base.log("Aucun reglage lu : les alarmes du reveil ne sont pas touchees")
                return
            liste = sorted(calculer(self.config, maintenant, self.decisions) + self.extra,
                           key=lambda a: a["timestamp"])
            # Annule d'abord nommement les alarmes retirees ou deplacees.
            gardees = {a["id"] for a in liste}
            retirees = [a for a in self.envoyees
                        if a["id"] not in gardees and a["timestamp"] > maintenant]
            if retirees:
                self.session.repondre({"action": ANNULER, "alarms": retirees})
                base.log(f"Alarmes annulees : {len(retirees)}")
            if not liste:  # une liste vide avec 103 annule tout
                self.session.repondre({"action": ANNULER, "alarms": []})
            # Envoye meme vide : cela redessine l'ecran et efface le nuage barre.
            self.session.repondre({"action": REMPLACER, "alarms": liste})
            self.a_synchroniser = False
            self.envoyees = liste
            self.garder_envoyees()
            resume = ", ".join(time.strftime("%d.%m %H:%M", time.localtime(a["timestamp"]))
                               for a in liste)
            base.log(f"Alarmes envoyees : {resume or 'aucune'}")

    def garder_envoyees(self):
        try:
            ecrire(ENVOYEES, json.dumps(self.envoyees))
        except OSError as error:
            base.log(f"envoyees.json non ecrit : {error!r}")

    def enregistrer(self, session):
        with self.verrou:
            self.session = session
            self.affichage_envoye = None
            self.relire()
            if self.sonnerie_recente():
                # Hors connexion, le reveil gere seul son rappel : la liste l'effacerait.
                self.a_synchroniser = True
                base.log("Alarme recente : synchronisation reportee")
            else:
                self.synchroniser()

    def sonnerie_recente(self):
        return any(0 <= time.time() - a["timestamp"] < 600 for a in self.envoyees)

    def sonnerie_en_cours(self):
        """Une alarme a sonne et n'a pas ete arretee : elle sonne ou attend son rappel."""
        return any(0 <= time.time() - a["timestamp"] < 600 and a["timestamp"] > self.dernier_arret
                   for a in self.envoyees)

    def synchroniser(self):
        self.envoyer()
        self.lancer(self.volume_repos)

    # Son

    @staticmethod
    def lancer(fonction, *arguments):
        threading.Thread(target=fonction, args=arguments, daemon=True).start()

    def regler_volume(self, niveau):
        session = self.session
        if session is None:
            return
        session.repondre({"action": VOLUME_MINIMUM})
        for _ in range(niveau):
            time.sleep(0.2)
            session.repondre({"action": VOLUME_PLUS})

    def volume_repos(self):
        """Niveau de la radio si elle joue, sinon celui de l'alarme."""
        with self.verrou_son:
            self.regler_volume(self.niveau_repos())

    def preparer_volume(self, prochaine):
        with self.verrou_son:
            session = self.session
            if self.radio.station:
                return
            self.regler_volume(self.niveau_repos())
            # Apres une coupure en route, on recommence au passage suivant.
            if self.session is session and self.connecte():
                self.volume_remis = prochaine
                base.log("Volume remis avant l'alarme")

    def surveiller_volume(self):
        """Les boutons du reveil changent le volume sans prevenir : on le remet avant chaque alarme."""
        maintenant = time.time()
        prochaine = min(((a["timestamp"], a["id"]) for a in list(self.envoyees)
                         if a["timestamp"] > maintenant), default=None)
        # Trop pres de l'heure, une coupure laisserait l'alarme presque muette.
        if (prochaine is None or not 10 < prochaine[0] - maintenant <= VOLUME_AVANCE
                or prochaine == self.volume_remis or not self.connecte() or self.sonnerie_recente()
                or self.radio.station or self.verrou_son.locked()):
            return
        self.lancer(self.preparer_volume, prochaine)

    def niveau_repos(self):
        return lire_volumes(self.config)["radio" if self.radio.station else "alarme"]

    def jouer_journal(self, puis_radio=False):
        coupures = self.coupures
        try:
            fichier = {**bonjour_radio.dernier_journal(), "suite": puis_radio}
        except Exception as error:
            base.log(f"Journal horaire indisponible : {error!r}")
            self.dire("Le journal de la RTS n'est pas disponible.")
            if puis_radio and self.coupures == coupures:
                self.jouer_radio()
            return
        if self.coupures == coupures:
            self.jouer_radio(bonjour_radio.JOURNAL, fichier)

    def jouer_radio(self, station=None, fichier=None):
        with self.verrou_son:
            session = self.session
            if session is None:
                return
            choix = bonjour_radio.reglages(self.config)
            message = self.radio.ouvrir(station or choix["station"], choix["minutes"], fichier)
            self.regler_volume(self.niveau_repos())
            session.repondre(message)
            base.log(f"Radio lancee : {self.radio.station}")

    def relancer_radio(self, numero):
        with self.verrou_son:
            session = self.session
            if session is None or not self.radio.valide(numero):
                return
            session.repondre({"action": TOUT_ARRETER})
            time.sleep(2)
            if self.radio.valide(numero):  # l'utilisateur a pu l'arreter entre-temps
                fin = self.radio.fin
                message = self.radio.ouvrir(self.radio.station, 1, self.radio.fichier)
                self.radio.fin, self.radio.relancee = fin, True
                session.repondre(message)

    def arreter_radio(self, tout=True):
        """`tout` arrete aussi une sonnerie : a eviter pour un arret automatique."""
        self.coupures += 1
        self.radio.fermer()
        session = self.session
        if tout and session is not None:
            session.repondre({"action": TOUT_ARRETER})
        base.log("Radio arretee")
        self.lancer(self.volume_repos)

    def nuit(self, maintenant):
        choix = bonjour_affichage.reglages(self.config)
        if choix is None:
            return False
        # Les sonneries deja passees ce matin comptent aussi.
        sonneries = [a["timestamp"] for a in
                     calculer(self.config, maintenant - 86400, self.decisions)]
        debut, fin = bonjour_affichage.periode(choix, maintenant, sonneries)
        if maintenant >= fin:
            self.nuit_finie = debut
        # Une alarme ajoutee dans la matinee ne doit pas ramener l'affichage de nuit.
        return debut != self.nuit_finie

    def surveiller_affichage(self, tout_de_suite=False):
        """Envoie cadran et luminosite quand ils changent. Attend la fin d'une sonnerie ou de la radio."""
        with self.verrou:
            message = bonjour_affichage.message(self.config, self.nuit(time.time()))
            if message is None or message == self.affichage_envoye or not self.connecte():
                return
            if not tout_de_suite and (self.sonnerie_recente() or self.radio.station
                                      or self.verrou_son.locked()):
                return
            self.session.repondre(message)
            self.affichage_envoye = message
            base.log(f"Affichage : luminosite {message['luminosity']}, cadran {message['clock']}")

    def surveiller_radio(self):
        if self.radio.station is None:
            return
        maintenant = time.time()
        # Le volume et le haut-parleur doivent etre libres avant une alarme.
        alarme_proche = any(0 < a["timestamp"] - maintenant <= 20 for a in self.envoyees)
        fichier = self.radio.fichier
        if not alarme_proche and maintenant > self.radio.fin and fichier and fichier.get("suite"):
            self.radio.fin = maintenant + 60  # laisse le temps au changement
            self.lancer(self.jouer_radio)
        elif alarme_proche or maintenant > self.radio.fin:
            self.arreter_radio(tout=not self.sonnerie_en_cours())
        elif (not self.radio.entendue and not self.radio.relancee
              and maintenant - self.radio.debut > 8 and not self.sonnerie_en_cours()):
            base.log("Radio : pas de son demande, relance")
            self.lancer(self.relancer_radio, self.radio.numero)
            self.radio.relancee = True
        elif maintenant - self.radio.vue > 45:
            base.log("Radio : le reveil n'ecoute pas ou plus")
            self.arreter_radio(tout=False)

    def commander_radio(self, jouer, journal=False, station=None):
        if station is not None and station not in bonjour_radio.STATIONS:
            raise ValueError("station inconnue")
        with self.verrou:
            self.exiger_connexion()
        if not jouer:
            self.arreter_radio()
        elif self.radio.port is None:
            raise ConnectionError("Relais radio indisponible")
        else:
            if self.verrou_son.locked():  # le reveil parle : la demande la plus recente l'emporte
                self.coupures += 1
                self.session.repondre({"action": TOUT_ARRETER})
            self.lancer(*([self.jouer_journal] if journal else [self.jouer_radio, station]))

    def patienter(self, duree, coupures):
        """Attend, sauf si un arret est demande. Vrai si l'attente est allee au bout."""
        fin = time.time() + duree
        while time.time() < fin and self.coupures == coupures:
            time.sleep(0.2)
        return self.coupures == coupures

    def dire(self, texte, ecran=None):
        """Baisse le volume, parle, montre la meteo si demande, puis remet le volume."""
        with self.verrou_son:
            volumes, coupures = lire_volumes(self.config), self.coupures
            session = self.session
            if session is None:
                return
            try:
                self.regler_volume(volumes["annonce"])
                time.sleep(0.3)
                if texte:
                    session.repondre({"speech": texte})
                    base.log("Texte a dire envoye")
                    # Duree estimee, le reveil ne la donne pas.
                    self.patienter((2 if ecran else 5) + len(texte) / 10, coupures)
                if ecran and self.coupures == coupures:
                    session.repondre(ecran)
                    base.log("Meteo a l'ecran envoyee")
                    self.patienter(5 + sum(3 + len(j["speech"]) / 10 for j in ecran["data"]),
                                   coupures)
            finally:
                self.regler_volume(self.niveau_repos())

    def jouer_surprise(self, action, volume, duree):
        """Lance un son du reveil et evite tout autre reglage pendant sa duree estimee."""
        if self.radio.station:
            self.arreter_radio()
        with self.verrou_son:
            session, coupures = self.session, self.coupures
            if session is None:
                return
            try:
                self.regler_volume(lire_volumes(self.config)[volume])
                time.sleep(0.3)
                session.repondre({"action": action})
                base.log(f"Surprise {action} envoyee")
                self.patienter(duree, coupures)
            finally:
                self.regler_volume(self.niveau_repos())

    def jouer_otis(self):
        """La tirade d'Asterix et Obelix : Mission Cleopatre."""
        self.jouer_surprise(42001, "radio", 65)

    def jouer_hal(self):
        """« I'm sorry Dave, I'm afraid I can't do that », de 2001."""
        self.jouer_surprise(42000, "annonce", 8)

    def pas_compris(self):
        self.voix = {**self.voix, "reponse": "pas compris"}
        base.log("Phrase non comprise")
        self.jouer_hal()

    def demander_maison(self, phrase):
        """Ordre en langage naturel. Ce qui est impossible ou interdit recoit la reponse de HAL."""
        self.voix = {**self.voix, "reponse": "…"}
        try:
            dit = self.maison.demander(phrase)
        except bonjour_maison.Refus as refus:
            self.voix = {**self.voix, "reponse": f"impossible ({refus})"}
            base.log(f"Maison : refus, {refus}")
            return self.jouer_hal()
        except bonjour_maison.Injoignable as error:
            base.log(f"Maison : {error}")
            dit = "Je n'arrive pas à joindre la maison."
        except Exception as error:
            base.log(f"Maison en erreur : {error!r}")
            dit = "Désolé, je n'ai pas pu le faire."
        self.voix = {**self.voix, "reponse": dit}
        self.dire(dit)

    def rappeler(self, session, ident):
        with self.verrou:
            instant = int(time.time() + float(self.config.get("rappel_minutes", 9)) * 60)
            suivante = alarme(f"rappel-{instant}", instant)
            for precedente in self.envoyees:  # garde la meme sonnerie
                if precedente["id"] == ident:
                    suivante["default_sound"] = precedente["default_sound"]
            self.extra.append(suivante)
            self.envoyees.append(suivante)
            self.garder_envoyees()
            session.repondre({"action": RAPPEL, "alarms": [suivante]})
            base.log(f"Rappel a {time.strftime('%H:%M:%S', time.localtime(instant))}")

    # Commandes de la page web

    def connecte(self):
        return self.session is not None and time.time() - self.session.vu < 20

    def capacites(self):
        """Ce que ce serveur sait faire : la page commune de rebonjour cache le reste."""
        return CAPACITES + (["telephone"] if self.maison.jeton else [])

    def etat(self):
        with self.verrou:
            maintenant = time.time()
            liste = calculer(self.config, maintenant, self.decisions) + [
                a for a in self.extra if a["timestamp"] > maintenant]
            recentes = [d for d in self.decisions.values() if d["normal"] > maintenant - 43200]
            return {"version": self.version(), "voix": self.voix, "mot": self.mot,
                    "capacites": self.capacites(), "ordres": self.maison.phrases_connues(),
                    "radio": self.radio.etat(), "lecture": self.radio.lecture(),
                    "decision": max(recentes, key=lambda d: d["normal"])["texte"] if recentes else "",
                    "vacances": bonjour_vacances.a_venir(dt.date.fromtimestamp(maintenant)),
                    "vacances_verifiees": bonjour_vacances.suivi().get("verifie"),
                    "vacances_region": bonjour_vacances.region(),
                    "vacances_regions": list(bonjour_vacances.REGIONS.items()),
                    "voiture": bool(bonjour_voiture.cle()),
                    "agendas": self.agendas.noms(), "connecte": self.connecte(), "config": self.config,
                    "stations": [[cle, s[0]] for cle, s in bonjour_radio.STATIONS.items()],
                    "sonneries": [self.decrire(a) for a in sorted(liste, key=lambda a: a["timestamp"])],
                    "prochaines": sorted(a["timestamp"] for a in liste)}

    def decrire(self, a):
        """Une sonnerie prevue, pour la page : son alarme, sa date normale, et si le reveil l'a recue."""
        m = IDENT.fullmatch(a["id"])
        connue = bool(m) and any(r["nom"] == m.group(1) for r in self.config["reveils"])
        return {"nom": m.group(1) if connue else None, "instant": a["timestamp"],
                "date": dt.date.fromtimestamp(int(m.group(2))).isoformat() if connue else None,
                "envoyee": any(e["id"] == a["id"] for e in self.envoyees)}

    def version(self):
        return hashlib.sha256(json.dumps(self.config, sort_keys=True).encode()).hexdigest()[:16]

    def enregistrer_config(self, config):
        rappel = float(config.get("rappel_minutes", 9))
        if not 1 <= rappel <= 60 or len(config["reveils"]) > 50:
            raise ValueError("rappel de 1 à 60 minutes, 50 alarmes au plus")
        if any("date" not in r and not r["jours"] for r in config["reveils"]):
            raise ValueError("choisissez au moins un jour pour chaque alarme répétée")
        # Verifie aussi les alarmes desactivees.
        calculer({"reveils": [dict(r, actif=True) for r in config["reveils"]]}, time.time())
        bonjour_meteo.verifier(config.get("annonce", {}))
        bonjour_radio.reglages(config)
        bonjour_affichage.reglages(config)
        if any(j not in JOURS for j in config.get("silence", [])):
            raise ValueError("jour inconnu")
        volume = lire_volumes(config)
        with self.verrou:
            ancien = lire_volumes(self.config)
            ecrire(FICHIER, json.dumps(config, ensure_ascii=False, indent=2) + "\n")
            if self.relire():
                self.envoyer()
                if volume != ancien:
                    self.lancer(self.volume_repos)
                self.surveiller_affichage(tout_de_suite=True)

    def actualiser_vacances(self):
        """Le calendrier a change sur la page : les sonneries et la fin de la nuit aussi."""
        with self.verrou:
            self.envoyer()
            self.surveiller_affichage(tout_de_suite=True)

    def exiger_connexion(self):
        if not self.connecte():
            raise ConnectionError("Le réveil n'est pas connecté")

    def parler(self, texte):
        with self.verrou:
            self.exiger_connexion()
        self.lancer(self.dire, texte)

    def annoncer(self):
        with self.verrou:
            self.exiger_connexion()
        self.lancer(self.dire, *self.composer_annonce())

    def montrer_meteo(self):
        with self.verrou:
            self.exiger_connexion()
            reglages = dict(self.config.get("annonce", {}))
        try:
            ecran = bonjour_meteo.ecran(reglages, 3)
        except (OSError, KeyError, IndexError, TypeError):
            raise ConnectionError("Météo indisponible")
        self.lancer(self.dire, "", ecran)

    def composer_annonce(self):
        """(texte, ecran meteo ou None)"""
        with self.verrou:
            reglages = dict(self.config.get("annonce", {}))
        ecran = None
        if reglages.get("ecran") and reglages.get("lieu"):
            try:
                ecran = bonjour_meteo.ecran(reglages)
            except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
                base.log(f"Meteo indisponible : {error!r}")
        texte = bonjour_meteo.annonce(reglages, base.log, meteo=not reglages.get("ecran"))
        try:
            texte = f"{texte} {self.agendas.phrase(base.log)}".strip()
        except Exception as error:  # l'heure et la meteo passent avant tout
            base.log(f"Agenda ignore : {type(error).__name__}")
        return f"{texte} {self.train.pour_annonce()} {self.voiture.pour_annonce()}".strip(), ecran

    def apres_arret(self):
        """Annonce, journal puis radio apres l'arret d'une alarme, une seule fois par minute."""
        if self.matin_silencieux(time.time()):
            base.log("Matin silencieux : rien apres l'alarme")
            return
        with self.verrou:
            annonce = self.config.get("annonce", {}).get("active")
            choix = bonjour_radio.reglages(self.config)
            radio, journal = choix["apres"], choix["journal"]
            if (not (annonce or radio or journal)
                    or time.time() - self.derniere_annonce < 60):
                return
            self.derniere_annonce = time.time()
            coupures = self.coupures

        def dire():
            time.sleep(2)
            try:
                if annonce:
                    contenu = self.composer_annonce()
                    if self.coupures == coupures:
                        self.dire(*contenu)
                if self.coupures != coupures:
                    base.log("Suite de l'alarme annulee")
                elif journal:
                    self.jouer_journal(puis_radio=radio)
                elif radio:
                    self.jouer_radio()
            except Exception as error:
                base.log(f"Annonce impossible : {error!r}")
        threading.Thread(target=dire, daemon=True).start()

    def essayer(self, secondes, son=1):
        if not 1 <= son <= 8:
            raise ValueError("sonnerie de 1 à 8")
        with self.verrou:
            self.exiger_connexion()
            instant = int(time.time() + secondes)
            self.extra.append(alarme(f"essai-{instant}", instant, son))
            self.envoyer()

    # Commandes vocales

    def ecouter(self, phrase):
        try:
            texte, ecran, ensuite = bonjour_voix.traiter(phrase, self)
        except Exception as error:
            base.log(f"Commande vocale en erreur : {error!r}")
            texte, ecran, ensuite = "Désolé, je n'ai pas pu le faire.", None, None
        self.voix = {"texte": phrase[:200], "reponse": texte or ("météo" if ecran else "fait")}
        base.log(f"Commande vocale : {phrase[:200]!r} -> {self.voix['reponse']!r}")
        if texte or ecran:
            self.dire(texte, ecran)
        if ensuite:
            ensuite()

    def copie_config(self):
        return json.loads(json.dumps(self.config))

    def prochaine_sonnerie(self):
        prochaines = self.etat()["prochaines"]
        return prochaines[0] if prochaines else None

    def ajouter_alarme(self, champs):
        with self.verrou:
            config, maintenant = self.copie_config(), time.time()
            if "date" in champs:  # retire les alarmes d'un jour deja passees, ajoutees a la voix
                hier = dt.date.today().isoformat()
                config["reveils"] = [r for r in config["reveils"]
                                     if not (r["nom"].startswith("voix-") and r.get("date", "9") < hier)]
            config["reveils"].append({"nom": f"voix-{int(maintenant * 1000)}", "actif": True,
                                      **champs})
            self.enregistrer_config(config)

    def annuler_toutes(self):
        with self.verrou:
            config = self.copie_config()
            actifs = [r for r in config["reveils"] if r.get("actif", True)]
            for reveil in actifs:
                reveil["actif"] = False
            nombre = len(actifs) + len(self.extra)
            self.extra = []
            self.enregistrer_config(config)
            return nombre

    def annuler_prochaine(self, jour=None, heure=None):
        """Annule une seule sonnerie, la premiere qui convient au jour et a l'heure donnes.
        Donne (instant, alarme repetee ?), ou (None, False)."""
        with self.verrou:
            maintenant = time.time()

            def convient(a):
                quand = dt.datetime.fromtimestamp(a["timestamp"])
                return (a["timestamp"] > maintenant and (jour is None or quand.date() == jour)
                        and (heure is None or (quand.hour, quand.minute) == heure))
            candidates = [a for a in calculer(self.config, maintenant, self.decisions) + self.extra
                          if convient(a)]
            if not candidates:
                return None, False
            cible = min(candidates, key=lambda a: a["timestamp"])
            if cible in self.extra:
                self.extra.remove(cible)
                self.envoyer()
                return cible["timestamp"], False
            config, m = self.copie_config(), IDENT.fullmatch(cible["id"])
            for reveil, son, normal in occurrences(config, maintenant):
                if m and m.groups() == (reveil["nom"], str(normal), str(son)):
                    repetee = "date" not in reveil
                    if repetee:
                        hier = (dt.date.today() - dt.timedelta(days=1)).isoformat()
                        reveil["sauf"] = [d for d in reveil.get("sauf", []) if d >= hier] + [
                            dt.date.fromtimestamp(normal).isoformat()]
                    else:
                        reveil["actif"] = False
                    self.enregistrer_config(config)
                    return cible["timestamp"], repetee
            return None, False

    # Mot cle

    def apprendre_mot(self):
        """Le reveil fait repeter quatre fois une phrase et calcule lui-meme l'empreinte."""
        with self.verrou_son:  # aucun autre son ni reglage pendant l'enregistrement
            session = self.session
            if session is None:
                return
            self.fin_mot.clear()
            session.repondre({"action": 79010})
            base.log("Enregistrement du mot cle demande")
            self.fin_mot.wait(90)

    def commander_mot(self, commencer):
        with self.verrou:
            self.exiger_connexion()
            if not commencer:
                self.session.repondre({"action": 79011})
                self.fin_mot.set()
                return
            if self.sonnerie_recente() and self.envoyees:
                raise ValueError("attendez 10 minutes après une sonnerie")
        if self.radio.station:
            self.arreter_radio()
        self.lancer(self.apprendre_mot)

    def changer_volume(self, ecart):
        with self.verrou:
            nom = "radio" if self.radio.station else "annonce"
            config, volumes = self.copie_config(), lire_volumes(self.config)
            volumes[nom] = max(0, min(7, volumes[nom] + ecart))
            config["volume"] = volumes
            self.enregistrer_config(config)
            return nom, volumes[nom]

    # Reveil conditionnel

    def examiner_conditions(self):
        """Consulte la meteo peu avant une alarme conditionnelle. Au moindre probleme, ne
        change rien : le reveil garde l'heure normale qu'il a deja recue."""
        maintenant = time.time()
        if maintenant < self.prochain_essai_meteo:
            return
        with self.verrou:
            lieu = self.config.get("annonce", {}).get("lieu")
            if (not lieu or not self.connecte()
                    or any(0 <= maintenant - a["timestamp"] < 60 for a in self.envoyees)):
                return
            a_voir = []
            for reveil, _, normal in occurrences(self.config, maintenant):
                if not reveil.get("condition") or cle_decision(reveil, normal) in self.decisions:
                    continue
                effet = reveil["condition"]["effet"]
                limite = normal + (min(0, effet * 60) if effet != "annuler" else 0)
                if reveil.get("voiture"):  # decider avant que la route puisse avancer l'alarme
                    limite -= bonjour_voiture.MAXIMUM * 60
                if limite - AVANCE <= maintenant < limite - 30:
                    a_voir.append((reveil, normal, limite))
        for reveil, normal, limite in a_voir:
            condition = reveil["condition"]
            try:
                remplie, raison = bonjour_meteo.evaluer(condition, lieu, normal)
            except (OSError, ValueError, KeyError, TypeError) as error:
                base.log(f"Meteo indisponible, heure normale gardee : {error!r}")
                self.prochain_essai_meteo = time.time() + 60
                continue
            with self.verrou:
                if time.time() > limite - 15 or not self.connecte():
                    continue
                texte = f"{self.effet_en_clair(condition, normal, remplie)} ({raison})"
                self.garder_decision(cle_decision(reveil, normal), {
                    "normal": normal, "remplie": remplie, "texte": texte})
                base.log(f"Condition meteo : {texte}")
                if remplie:
                    self.envoyer()

    def garder_decision(self, cle, decision):
        self.decisions = {c: d for c, d in self.decisions.items()
                          if d["normal"] > time.time() - 2 * 86400}
        self.decisions[cle] = decision
        ecrire(DECISIONS, json.dumps(self.decisions, ensure_ascii=False))

    # Trajet du matin (voir bonjour_train et bonjour_voiture)

    def trajets_du_jour(self, jour, moyen="train"):
        """{(jour, gare, destination, heure): (trajet, alarmes)}, sans le decalage du trajet."""
        debut, trouves = dt.datetime.combine(jour, dt.time()).timestamp(), {}
        with self.verrou:
            autres = {c: d for c, d in self.decisions.items() if "alarmes" not in d}
            for reveil in self.config["reveils"]:
                train = reveil.get(moyen)
                if not train:
                    continue
                fin = bonjour_train.depart_prevu(train, jour)
                alarmes = [a for a in calculer({"reveils": [reveil]}, debut - 1, autres)
                           if debut <= a["timestamp"] < fin]
                if alarmes:
                    cle = (jour, train["gare"], train["destination"], train["heure"])
                    trouves.setdefault(cle, (train, []))[1].extend(alarmes)
        return trouves

    def prevenir_vacances(self, titre, texte):
        try:
            self.maison.notifier(titre, texte, discret=True, sujet="Vacances")
        except Exception as error:
            base.log(f"Vacances : telephone non prevenu ({error})")

    def matin_silencieux(self, instant):
        """Matins ou le reveil ne dit rien apres l'alarme (reglage `silence`)."""
        quand = dt.datetime.fromtimestamp(instant)
        return quand.hour < 12 and JOURS[quand.weekday()] in self.config.get("silence", [])

    def decalage_train(self, cle):
        return self.decisions.get(cle, {}).get("decalage", 0)

    def decaler_train(self, cle, prevu, alarmes, secondes, texte):
        with self.verrou:
            self.garder_decision(cle, {
                "normal": prevu, "remplie": bool(secondes), "texte": texte, "alarmes": alarmes,
                "decalage": secondes})
            base.log(f"Trajet, alarme : {texte}")
            self.envoyer()

    def leve_depuis(self, sonnerie):
        """Secondes depuis l'arret de l'alarme du matin, ou -1 si elle n'est pas arretee."""
        if self.dernier_arret < sonnerie or self.sonnerie_en_cours():
            return -1
        return time.time() - self.dernier_arret

    @staticmethod
    def effet_en_clair(condition, normal, remplie):
        def heure(instant):
            return time.strftime("%H:%M", time.localtime(instant))
        if not remplie:
            return f"Alarme de {heure(normal)} maintenue"
        if condition["effet"] == "annuler":
            return f"Alarme de {heure(normal)} annulée"
        return f"Alarme de {heure(normal)} déplacée à {heure(normal + condition['effet'] * 60)}"

    def essayer_condition(self, nom):
        """Prevision actuelle pour la prochaine sonnerie d'une alarme, sans rien changer."""
        with self.verrou:
            lieu = self.config.get("annonce", {}).get("lieu")
            maintenant = time.time()
            suite = [(n, r) for r, _, n in occurrences(self.config, maintenant)
                     if r["nom"] == nom and r.get("condition") and n > maintenant]
        if not lieu:
            raise ValueError("choisissez d'abord une commune dans l'annonce")
        if not suite:
            raise ValueError("cette alarme n'a pas de sonnerie prévue dans les 7 jours")
        normal, reveil = min(suite, key=lambda x: x[0])
        try:
            remplie, raison = bonjour_meteo.evaluer(reveil["condition"], lieu, normal)
        except (OSError, KeyError, TypeError):
            raise ConnectionError("Météo indisponible, l'alarme garderait son heure normale")
        return (f"Prévision actuelle pour le {time.strftime('%d.%m', time.localtime(normal))} : "
                f"{self.effet_en_clair(reveil['condition'], normal, remplie).lower()} ({raison})")

    def surveiller(self):
        while True:
            time.sleep(5)
            try:
                self.surveiller_radio()
                self.surveiller_volume()
                self.surveiller_affichage()
                self.examiner_conditions()
                with self.verrou:
                    if self.relire() or (self.a_synchroniser and not self.sonnerie_recente()):
                        self.synchroniser()
                        continue
                    maintenant = time.time()
                    if any(0 <= maintenant - a["timestamp"] < CALME for a in self.envoyees):
                        continue
                    connues = {a["id"] for a in self.envoyees}
                    if any(a["id"] not in connues 
                           for a in calculer(self.config, maintenant, self.decisions)):
                        self.envoyer()
            except Exception as error:  # la surveillance ne doit jamais s'arreter
                base.log(f"ERREUR de surveillance : {error!r}")


REVEILS = Reveils()


class File(queue.Queue):
    """Previent quand le paquet de connexion `40` part vers le reveil."""

    def __init__(self, au_depart):
        super().__init__()
        self.au_depart = au_depart

    def get(self, *args, **kwargs):
        paquet = super().get(*args, **kwargs)
        if paquet == "40":
            minuterie = threading.Timer(0.3, self.au_depart)
            minuterie.daemon = True
            minuterie.start()
        return paquet


class Session(base.Session):
    def __init__(self):
        super().__init__()
        self.debut = self.vu = time.time()
        self.out = File(self.authentifier)

    def emettre(self, nom, texte):
        # L'argument doit etre une chaine, jamais un objet. Ne jamais emettre
        # `unauthorized` : le reveil effacerait ses jetons.
        self.out.put("42" + json.dumps([nom, texte], ensure_ascii=False, separators=(",", ":")))

    def authentifier(self):
        self.emettre("authenticated", "local")
        base.log("Authentification envoyee")

    def repondre(self, contenu):
        self.emettre("response", json.dumps(contenu, ensure_ascii=False, separators=(",", ":")))

    def receive(self, packet):
        self.vu = time.time()
        super().receive(packet)
        if not isinstance(packet, str):
            return
        if packet in ("41", "1"):
            base.log(f"Coupure par le reveil apres {time.time() - self.debut:.0f} s")
            with REVEILS.verrou:
                if REVEILS.session is self:
                    REVEILS.session = None
            return
        if not packet.startswith("42"):
            return
        try:
            nom, *arguments = json.loads(packet[packet.index("["):])
            if nom == "ASR:" and arguments:
                recu = arguments[0]
                recu = json.loads(recu) if isinstance(recu, str) else recu
                REVEILS.lancer(REVEILS.ecouter, str(recu.get("ASR") or ""))
                return
            if nom == "REGISTER:":
                REVEILS.enregistrer(self)
            elif nom == "INTERNAL:" and arguments:
                contenu = arguments[0]
                if isinstance(contenu, str):
                    contenu = json.loads(contenu)
                if contenu.get("ACTION") == "BIOMETRY":
                    etat = (contenu.get("INTERNAL") or {}).get("SET")
                    if etat is not None:
                        REVEILS.mot = str(etat).lower() == "true"
                    REVEILS.fin_mot.set()
                elif contenu.get("ACTION") == "SNOOZE":
                    REVEILS.rappeler(self, contenu.get("INTERNAL", {}).get("uuid"))
                elif contenu.get("ACTION") == "STOP_ALARM":
                    REVEILS.dernier_arret = time.time()
                    REVEILS.apres_arret()
        except (ValueError, TypeError, AttributeError) as error:
            base.log(f"Evenement non compris : {error!r}")


base.Session = Session

if __name__ == "__main__":
    options = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    options.add_argument("--essai", type=float, metavar="MINUTES")
    options.add_argument("--web", default="127.0.0.1", metavar="ADRESSE")
    options.add_argument("--port-web", type=int, nargs="+", default=[8080])
    options.add_argument("--nom", nargs="+", default=[], help="noms de domaine permis pour la page")
    options.add_argument("--port-radio", type=int, default=8081)
    choix, reste = options.parse_known_args()
    sys.argv[1:] = reste
    if choix.essai:
        moment = int(time.time() + choix.essai * 60)
        REVEILS.extra.append(alarme(f"essai-{moment}", moment))
    threading.Thread(target=REVEILS.surveiller, daemon=True).start()
    threading.Thread(target=REVEILS.maison.surveiller, daemon=True).start()
    threading.Thread(target=REVEILS.train.surveiller, daemon=True).start()
    threading.Thread(target=REVEILS.voiture.surveiller, daemon=True).start()
    threading.Thread(target=bonjour_vacances.surveiller, args=(base.log, REVEILS.prevenir_vacances),
                     daemon=True).start()
    base.JOURNAL = os.devnull  # remplace par base.main()
    REVEILS.relire()
    try:
        REVEILS.radio.demarrer(choix.port_radio)
        bonjour_web.NOMS.update(nom.lower() for nom in choix.nom)
        for port in choix.port_web:  # le plus sur d'abord : un port occupe arrete la boucle
            bonjour_web.demarrer(REVEILS, choix.web, port, lambda message: print(message, flush=True))
    except OSError as error:
        print(f"Page web ou radio indisponible ({error}), les alarmes continuent.")
    try:
        base.main()
    except KeyboardInterrupt:
        sys.exit("\nArret.")
