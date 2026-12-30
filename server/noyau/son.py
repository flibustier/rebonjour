# Copyright (C) 2026 pichto et flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Tout ce qui s'entend : volume, parole, radio, routine. Un seul à la fois.

Le réveil n'a qu'un volume, ne dit pas quand ses boutons le changent, et ne dit pas non plus quand il a
fini de parler. D'où les volumes remis exprès, et les durées estimées.
"""
import random
import threading
import time

from .flux import Ecoute
from .outils import lancer

VOLUMES = {"alarme": 4, "annonce": 2, "radio": 2}  # niveaux de 0 à 7
MONTER, BAISSER, MAXIMUM, MINIMUM = 78020, 78021, 78023, 78024
JOUER, TOUT_ARRETER, ROUTINE = 78010, 102, 80100
DUREES = (15, 30, 60, 120)
RADIO = {"station": "", "apres": False, "journal": False, "minutes": 30}
VOLUME_AVANCE = 120  # secondes : le temps de recommencer après une coupure du Wi-Fi


def lire_volumes(config):
    volumes = {**VOLUMES, **config.get("volume", {})}
    if any(type(volumes[nom]) is not int or not 0 <= volumes[nom] <= 7 for nom in VOLUMES):
        raise ValueError("volume de 0 à 7")
    return volumes


def lire_radio(config, stations):
    choix = {**RADIO, **config.get("radio", {})}
    if choix["station"] not in stations:  # jamais choisie, ou retirée depuis
        choix["station"] = next(iter(stations), "")
    if choix["minutes"] not in DUREES:
        raise ValueError("durée de radio inconnue")
    return choix


def duree(message):
    """Secondes, à peu près, pour dire tout ce que contient un message."""
    etapes = [message, *(message.get("routine") or [])]
    paroles = [str(x.get("speech") or "") for e in etapes for x in [e, *(e.get("data") or []), *(e.get("events") or [])]]
    return 4 + sum(2.5 + len(p) / 12 for p in paroles if p)


class Son:
    def __init__(self, reveil):
        self.reveil = reveil
        self.verrou = threading.Lock()  # celui qui parle, joue ou règle le volume
        self.coupures = 0               # un arrêt demandé annule aussi la suite prévue
        self.ecoute = None              # la radio en cours
        self.coupee = None              # dernière station arrêtée : le réveil insiste parfois, on ne lui répond plus
        self.volume_remis = None        # dernière sonnerie préparée
        self.routine_jusqu = 0          # d'ici là, le moindre message arrêterait la routine
        self.radio_attendue = None      # dernière étape de la routine
        self.interrompue = False        # le réveil s'est mis à écouter au milieu, et personne n'a parlé

    # Volume

    def regler(self, niveau):
        """Repart d'un bout : c'est le seul niveau sûr, les boutons ont pu servir."""
        if niveau == 7:
            self.reveil.repondre({"action": MAXIMUM})
            return
        self.reveil.repondre({"action": MINIMUM})
        for _ in range(niveau):
            time.sleep(0.2)
            self.reveil.repondre({"action": MONTER})

    def glisser(self, ancien, nouveau):
        """Pendant une radio : seulement les crans utiles, on n'entend pas le son plonger puis remonter."""
        if nouveau in (0, 7) or ancien == nouveau:
            if ancien != nouveau:
                self.reveil.repondre({"action": MAXIMUM if nouveau else MINIMUM})
            return
        for _ in range(abs(nouveau - ancien)):
            self.reveil.repondre({"action": MONTER if nouveau > ancien else BAISSER})
            time.sleep(0.3)

    def niveau_repos(self):
        jouee = self.ecoute and not self.ecoute.alarme
        return lire_volumes(self.reveil.config)["radio" if jouee else "alarme"]

    def au_repos(self):
        with self.verrou:
            self.regler(self.niveau_repos())

    def volumes_changes(self, anciens):
        nouveaux = lire_volumes(self.reveil.config)
        if nouveaux == anciens or not self.reveil.connecte():
            return
        if self.ecoute and not self.ecoute.alarme:
            if nouveaux["radio"] != anciens["radio"]:
                lancer(self._glisser, anciens["radio"], nouveaux["radio"])
        elif nouveaux["alarme"] != anciens["alarme"]:
            lancer(self.au_repos)

    def _glisser(self, ancien, nouveau):
        with self.verrou:
            self.glisser(ancien, nouveau)

    def preparer(self, prochaine):
        """Juste avant une alarme, au cas où quelqu'un aurait baissé le volume avec les boutons."""
        with self.verrou:
            session = self.reveil.session
            if self.ecoute:
                return
            self.regler(self.niveau_repos())
            # Après une coupure en route, on recommence au passage suivant.
            if self.reveil.session is session and self.reveil.connecte():
                self.volume_remis = prochaine
                self.reveil.journal("Volume remis avant l'alarme")

    # Parole

    def patienter(self, secondes, coupures):
        """Attend, sauf si un arrêt est demandé. Vrai si l'attente est allée au bout."""
        fin = time.time() + secondes
        while time.time() < fin and self.coupures == coupures:
            time.sleep(0.2)
        return self.coupures == coupures

    def dire(self, texte, ecran=None):
        """Met le volume de la voix, parle, montre un écran si demandé, puis remet le volume."""
        with self.verrou:
            coupures = self.coupures
            if not self.reveil.connecte():
                return
            try:
                self.regler(lire_volumes(self.reveil.config)["annonce"])
                time.sleep(0.3)
                if texte:
                    self.reveil.repondre({"speech": texte})
                    self.patienter((2 if ecran else 5) + len(texte) / 10, coupures)
                if ecran and self.coupures == coupures:
                    self.reveil.repondre(ecran)
                    self.patienter(duree(ecran), coupures)
            finally:
                self.regler(self.niveau_repos())

    def surprise(self, action, volume, secondes):
        """Un son déjà dans le réveil."""
        if self.ecoute:
            self.arreter()
        with self.verrou:
            coupures = self.coupures
            try:
                self.regler(lire_volumes(self.reveil.config)[volume])
                time.sleep(0.3)
                self.reveil.repondre({"action": action})
                self.patienter(secondes, coupures)
            finally:
                self.regler(self.niveau_repos())

    # Routine : le réveil enchaîne lui-même les étapes (action 80100)

    def en_routine(self):
        return time.time() < self.routine_jusqu

    def routine_coupee(self, par_une_phrase):
        """Le micro s'est ouvert pendant la routine, ce qui l'arrête. Le réveil croit parfois entendre son mot clé
        dans sa propre voix : si personne ne parle, on passe tout de suite à la radio."""
        if self.en_routine():
            self.routine_jusqu = 0
            self.interrompue = True
            if par_une_phrase:
                self.coupures += 1  # quelqu'un a pris la main : pas de suite

    def routine(self, message, radio=None):
        """Envoie la routine puis se tait jusqu'à la fin. `radio` : jouée en dernière étape."""
        with self.verrou:
            coupures = self.coupures
            volumes = lire_volumes(self.reveil.config)
            self.regler(volumes["annonce"])
            time.sleep(0.3)
            if radio:
                message = {**message, "routine": [*message["routine"], {"action": JOUER, "player": self.lecteur(radio)}]}
            attente = duree(message)
            self.radio_attendue, self.routine_jusqu, self.interrompue = radio, time.time() + attente, False  # avant l'envoi
            self.reveil.repondre(message)
            limite = time.time() + attente + (8 if radio else 0)
            while (time.time() < limite and self.coupures == coupures and not self.interrompue
                   and (self.radio_attendue or not radio)):
                time.sleep(0.2)
            venue, self.radio_attendue, self.routine_jusqu = radio and not self.radio_attendue, None, 0
            if venue and self.coupures == coupures:
                time.sleep(1.5)  # le lecteur démarre
                self.glisser(volumes["annonce"], volumes["radio"])
                return
        if self.coupures != coupures:
            return
        if radio:
            self.reveil.journal("Routine finie sans la radio : lancée à part")
            self.jouer(radio)
        else:
            self.au_repos()

    # Radio

    def connait(self, station):
        return station in self.reveil.serveur.stations or bool(
            self.ecoute and self.ecoute.fichier and self.ecoute.station == station)

    def lecteur(self, station, titre=None, image=None):
        adresse = f"{self.reveil.serveur.adresse}/radio/{self.reveil.lettre}/{station}"
        fiche = self.reveil.serveur.stations.get(station, {})
        # Une image vide ou absente fait planter l'appli.
        return {"type": "webradio", "uri": f"{adresse}.txt", "metadata": {
            "type": "radio", "stationName": titre or fiche["name"], "imageUrl": image or fiche.get("image") or f"{adresse}.jpg"}}

    def demandee(self, station):
        """Le réveil vient chercher une radio : on l'a lancée, une routine arrive à sa fin, ou une alarme sonne."""
        self.coupee, self.routine_jusqu = None, 0  # la radio est toujours la dernière étape
        if self.ecoute and self.ecoute.station == station:
            self.ecoute.vue = time.time()
        elif self.radio_attendue == station:
            self.remplacer(Ecoute(station, time.time() + 60 * self.choix()["minutes"]))
            self.radio_attendue = None
        else:
            self.remplacer(Ecoute(station, alarme=True))

    def reprendre(self, station):
        """Pour le son lui-même. Après un redémarrage du serveur, le réveil peut le redemander directement."""
        if self.coupee == station:
            return None
        if not self.ecoute or self.ecoute.station != station:
            self.remplacer(Ecoute(station, alarme=True))
        return self.ecoute

    def remplacer(self, ecoute):
        ancienne, self.ecoute = self.ecoute, ecoute
        if ancienne:
            ancienne.arret.set()

    def couper(self):
        """Ferme le son relayé. Le réveil garderait la connexion ouverte plusieurs minutes sans rien jouer."""
        if self.ecoute:
            self.coupee = self.ecoute.station
        self.remplacer(None)

    def choix(self):
        return lire_radio(self.reveil.config, self.reveil.serveur.stations)

    def jouer(self, station=None):
        choix = self.choix()
        station = station or choix["station"]
        if station not in self.reveil.serveur.stations:
            raise ValueError("station inconnue")
        self._jouer(Ecoute(station, time.time() + 60 * choix["minutes"]), self.lecteur(station))

    def jouer_fichier(self, fichier):
        """`fichier` : titre, audio, duree, image, et `suite`, une fonction appelée à la fin."""
        station = f"fichier{random.randint(100, 399)}"  # une adresse neuve : le contenu a changé
        self._jouer(Ecoute(station, time.time() + fichier["duree"] + 60, fichier),
                    self.lecteur(station, fichier["titre"], fichier.get("image")))

    def _jouer(self, ecoute, lecteur):
        with self.verrou:
            if not self.reveil.connecte():
                return
            self.remplacer(ecoute)
            self.coupee = None
            self.regler(self.niveau_repos())
            self.reveil.repondre({"action": JOUER, "player": lecteur})
            self.reveil.journal(f"Radio lancée : {lecteur['metadata']['stationName']}")

    def relancer(self, ecoute, lecteur):
        with self.verrou:
            if self.ecoute is not ecoute or not self.reveil.connecte():
                return
            self.reveil.session.repondre({"action": TOUT_ARRETER})
            time.sleep(2)
            if self.ecoute is ecoute:  # quelqu'un a pu l'arrêter entre-temps
                self.reveil.repondre({"action": JOUER, "player": lecteur})

    def arreter(self, tout=True):
        """`tout` arrête aussi une sonnerie : à éviter pour un arrêt automatique."""
        self.coupures += 1
        etait_alarme = self.ecoute and self.ecoute.alarme
        self.couper()
        if tout:
            self.reveil.repondre({"action": TOUT_ARRETER})
        if not etait_alarme:
            lancer(self.au_repos)

    def commander(self, fonction, *arguments):
        """Lance une lecture demandée par quelqu'un : la demande la plus récente l'emporte."""
        self.reveil.exiger_connexion()
        if self.verrou.locked():
            self.coupures += 1
            self.reveil.repondre({"action": TOUT_ARRETER})
        lancer(fonction, *arguments)

    def lecture(self):
        """Ce qui joue, pour la page, ou None."""
        e = self.ecoute
        if e is None:
            return None
        nom = e.fichier["titre"] if e.fichier else self.reveil.serveur.stations.get(e.station, {}).get("name", "")
        return {"station": e.station, "nom": nom, "entendue": e.entendue, **({"fin": int(e.fin)} if e.fin else {})}

    # Surveillance, chaque seconde

    def surveiller(self, maintenant):
        self.surveiller_radio(maintenant)
        self.surveiller_volume(maintenant)

    def surveiller_volume(self, maintenant):
        prochaine = min(((s.instant, s.id) for s in self.reveil.envoyees if s.instant > maintenant), default=None)
        # Trop près de l'heure, une coupure laisserait l'alarme presque muette.
        if (prochaine is None or not 10 < prochaine[0] - maintenant <= VOLUME_AVANCE or prochaine == self.volume_remis
                or not self.reveil.connecte() or self.reveil.sonnerie_en_cours(maintenant) or self.ecoute
                or self.verrou.locked()):
            return
        lancer(self.preparer, prochaine)

    def surveiller_radio(self, maintenant):
        e = self.ecoute
        if e is None:
            return
        if maintenant - e.vue > 45:
            self.reveil.journal("Radio : le réveil n'écoute plus")
            self.arreter(tout=False)
        elif e.alarme:
            return  # le réveil gère seul sa sonnerie
        elif any(0 < s.instant - maintenant <= 20 for s in self.reveil.envoyees):
            # Le volume et le haut-parleur doivent être libres pour l'alarme.
            self.arreter(tout=not self.reveil.sonnerie_en_cours(maintenant))
        elif e.fin and maintenant > e.fin:
            suite = e.fichier and e.fichier.get("suite")
            if suite:
                e.fin = maintenant + 60  # le temps de changer
                lancer(suite)
            else:
                self.arreter(tout=not self.reveil.sonnerie_en_cours(maintenant))
        elif (not e.entendue and not e.relancee and maintenant - e.debut > 8
              and not self.reveil.sonnerie_en_cours(maintenant) and not self.verrou.locked()):
            self.reveil.journal("Radio : le réveil ne demande pas le son, relance")
            e.relancee = True
            fichier = e.fichier or {}
            lancer(self.relancer, e, self.lecteur(e.station, fichier.get("titre"), fichier.get("image")))
