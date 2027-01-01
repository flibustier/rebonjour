#!/usr/bin/env python3
# Copyright (C) 2026 pichto et flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Les fonctions, sans reveil ni Internet : python3 essais/test_fonctions.py"""
import base64
import datetime as dt
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, ".."))

from noyau import flux, outils, page, routines, son, sonneries  # noqa: E402
from noyau import reveil as reveil_  # noqa: E402
from noyau.francais import simplifier  # noqa: E402
from noyau.serveur import Serveur  # noqa: E402
from noyau.sonneries import base, decision  # noqa: E402
from rebonjour import DEFAUTS, lire_radios  # noqa: E402

import fonctions  # noqa: E402
from fonctions import agenda, maison, matin, meteo, radios, train, vacances, voiture, voix  # noqa: E402
import modeles_ia  # noqa: E402

outils.journal.__globals__["print"] = lambda *a, **k: None  # silence
SAMEDI = dt.datetime(2026, 12, 26, 18, 30).timestamp()  # samedi soir
SEMAINE = {"nom": "s", "heure": "07:20", "jours": ["lun", "mar", "mer", "jeu", "ven"]}
# Alex a le réveil, Camille aussi, et une routine commune.
ALEX = {"id": "a", "nom": "Alex", "pour": "moi", "mots": ["mon mari"], "annonce": True, "prenom": "Alex", "agendas": ["a1"],
        "journal": True, "radio": True, "station": "franceculture"}
CAMILLE = {"id": "c", "nom": "Camille", "pour": "autre", "mots": ["ma femme", "mon épouse"], "annonce": True,
           "agendas": ["a2"], "radio": True, "station": "nova"}
ENSEMBLE = {"id": "e", "nom": "Ensemble", "pour": "nous", "annonce": True, "agendas": ["a1", "a2"]}
CONF = {**DEFAUTS, "clocks": {"TEST": "Noir"}, "public_url": "http://127.0.0.1:1",
        "settings": {**DEFAUTS["settings"], "timezone": "Europe/Zurich"},
        "radios": lire_radios(os.path.join(ICI, "..", "radios.json"))}


class Essai(unittest.TestCase):
    """Un serveur neuf et son reveil, sans reseau. `connecter` note ce que le reveil recevrait."""

    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = dossier.name
        self.nouveau()

    def nouveau(self, **config):
        self.serveur = Serveur({**CONF, "radios": dict(CONF["radios"]), "data": self.dossier})
        self.reveil = self.serveur.trouver()
        self.reveil.config = {"reveils": [], **config}
        self.recus = []
        return self.reveil

    def connecter(self):
        self.reveil.session = types.SimpleNamespace(vu=time.time() + 1e9, repondre=self.recus.append)

    def remplacer(self, objet, nom, valeur):
        """Le temps de l'essai."""
        self.addCleanup(setattr, objet, nom, getattr(objet, nom))
        setattr(objet, nom, valeur)

    def a_l_heure(self):
        """time.time() suit `self.maintenant`."""
        montre = mock.patch("time.time", lambda: self.maintenant)
        montre.start()
        self.addCleanup(montre.stop)


def instants(alarme, decisions=None):
    return [dt.datetime.fromtimestamp(s.instant).strftime("%d %H:%M")
            for s in sonneries.calculer({"reveils": [alarme]}, SAMEDI, decisions)]


class Alarmes(Essai):
    def test_semaine(self):
        self.assertEqual(instants(SEMAINE)[:2], ["28 07:20", "29 07:20"])

    def test_date_annulee(self):
        self.assertEqual(instants({**SEMAINE, "sauf": ["2026-12-28"]})[0], "29 07:20")

    def test_desactivee_ou_passee(self):
        self.assertEqual(instants({**SEMAINE, "actif": False}), [])
        self.assertEqual(instants({"nom": "d", "heure": "18:00", "date": "2026-12-26"}), [])

    def test_decisions(self):
        """Deplacee, maintenue, annulee ; et une decision ne compte plus si son reglage a change."""
        alarme = {**SEMAINE, "condition": {"si": "neige", "effet": -30}}
        normal = int(dt.datetime(2026, 12, 28, 7, 20).timestamp())
        for decalage, attendu in ((-1800, "28 06:50"), (0, "28 07:20"), (None, "29 07:20")):
            prise = {"m": decision(alarme, "condition", [base(alarme, normal)], normal, decalage, "")}
            self.assertEqual(instants(alarme, prise)[0], attendu)
            change = {**alarme, "condition": {"si": "gel", "effet": -30}}
            self.assertEqual(instants(change, prise)[0], "28 07:20")

    def test_identifiants(self):
        """Neufs des que l'heure, le son ou la radio change."""
        def ident(**champs):
            return sonneries.calculer({"reveils": [{**SEMAINE, **champs}]}, SAMEDI)[0].id
        idents = {ident(), ident(heure="07:21"), ident(son=2), ident(radio="fip")}
        self.assertEqual((len(idents), ident()), (4, ident()))

    def test_noms_de_la_page(self):
        for nom in ("bonjour.lan", "bonjour.local:8080", "10.0.0.2:8080", "reveil"):
            self.assertTrue(page.nom_permis(nom), nom)
        for nom in ("exemple.com", "bonjour.lan.exemple.com", "10.0.0.2.exemple.com", ""):
            self.assertFalse(page.nom_permis(nom), nom)
        permis = {"bonjour.exemple.com"}
        self.assertTrue(page.nom_permis("Bonjour.exemple.com:8080", permis))
        for nom in ("exemple.com", "x.bonjour.exemple.com", "bonjour.exemple.com.pirate.net"):
            self.assertFalse(page.nom_permis(nom, permis), nom)

    def test_capacites(self):
        """Ce serveur annonce ce qu'il sait faire ; la notification seulement avec Home Assistant."""
        self.assertNotIn("telephone", self.reveil.etat()["capacites"])
        self.reveil.f.maison.centrale.jeton = "x"
        self.assertLessEqual({"train", "voiture", "vacances", "routines", "routine-defaut", "telephone", "nuit", "meteo"},
                             set(self.reveil.etat()["capacites"]))

    def test_reglages_refuses(self):
        for faux in ({**SEMAINE, "jours": []}, {**SEMAINE, "heure": "25:00"}, {**SEMAINE, "son": 9}):
            with self.assertRaises(ValueError):
                self.reveil.enregistrer({"reveils": [faux]})


class FonctionCassee(Essai):
    def test_les_alarmes_d_abord(self):
        """Une fonction qui plante partout n'empeche ni les alarmes, ni la page, ni la voix des autres."""
        class Cassee(fonctions.Fonction):
            nom = "cassee"

            def __getattribute__(self, nom):
                if nom in ("muette", "jour_de_conge", "connexion", "alarme_arretee", "evenement", "capacites", "etat",
                           "reglages_changes", "au_matin"):
                    raise RuntimeError("cassee")
                return object.__getattribute__(self, nom)

        class Absente(fonctions.Fonction):
            nom = "absente"

            def __init__(self, reveil):
                raise RuntimeError("cassee")
        self.remplacer(fonctions, "charger", lambda charger=fonctions.charger: [Cassee, Absente, *charger()])
        reveil = self.nouveau()
        self.remplacer(time, "sleep", lambda s: None)
        session = types.SimpleNamespace(vu=time.time() + 1e9, repondre=self.recus.append)
        reveil.enregistrer_session(session)
        reveil.enregistrer({"reveils": [{**SEMAINE, "actif": True}]})
        self.assertEqual([m["action"] for m in self.recus], [79001, 100])
        self.assertIn(len(self.recus[-1]["alarms"]), (5, 6))
        self.assertIn("train", reveil.etat()["capacites"])
        reveil.interne(session, "STOP_ALARM", {})
        self.assertEqual(reveil.f.voix.comprendre("quel jour on est", SAMEDI)[0], "Nous sommes le samedi 26 décembre.")
        self.assertTrue(reveil.f.matin.composer(SAMEDI, {})["speech"].startswith("Bonsoir. Il est 18 heures 30"))


class Redemarrage(Essai):
    def test_alarme_arretee(self):
        """Le serveur redemarre juste apres une alarme arretee : il sait qu'elle ne sonne plus."""
        maintenant = time.time()
        self.reveil.envoyees = [sonneries.unique("essai", int(maintenant) - 5)]
        self.reveil.garder_sonneries()
        self.assertTrue(self.nouveau().sonnerie_en_cours(maintenant))
        self.reveil.interne(None, "STOP_ALARM", {})
        reveil = self.nouveau()
        self.assertFalse(reveil.sonnerie_en_cours(maintenant))
        self.assertGreaterEqual(reveil.leve_depuis(maintenant - 5), 0)


class DisquePlein(Essai):
    def test_rappel_et_arret(self):
        def plein(*a):
            raise OSError("disque plein")
        self.connecter()
        self.remplacer(reveil_, "ecrire", plein)
        self.reveil.envoyees = [sonneries.unique("essai", int(time.time()) - 5)]
        self.reveil.rappeler(self.reveil.session, "x")
        self.assertEqual(self.recus[-1]["action"], 120)
        self.reveil.config["routines"] = [ALEX]
        self.remplacer(matin, "lancer", lambda *a: None)
        self.reveil.interne(None, "STOP_ALARM", {})
        self.assertTrue(self.reveil.f.matin.derniere[1])  # la routine part quand meme


class Matinee(Essai):
    LIEU = {"nom": "Lyon, France", "lat": 45.7, "lon": 4.8}

    def test_routine(self):
        """Meteo et rendez-vous a l'ecran, avec les etapes vides que leurs phrases font avancer."""
        reveil = self.nouveau(annonce={"lieu": self.LIEU})
        routine = {**ALEX, "prenom": " Jon ", "ecran": True, "agendas": ["x"]}
        self.remplacer(meteo, "previsions", lambda lieu, jours: {
            "current": {"temperature_2m": 3.4, "weather_code": 3}, "daily": {
                "weather_code": [3], "temperature_2m_max": [7.2], "temperature_2m_min": [-1.6],
                "precipitation_probability_max": [80]}})
        demain = dt.date.today() + dt.timedelta(days=1)
        reveil.f.agenda.liste = [{"id": "x", "nom": "x", "url": "x"}]
        self.remplacer(agenda, "telecharger", lambda adresse, jour: "BEGIN:VCALENDAR\r\n" + "".join(
            f"BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:{dt.date.today():%Y%m%d}\r\nDTEND;VALUE=DATE:{demain:%Y%m%d}\r\n"
            f"SUMMARY:Jour {n}\r\nEND:VEVENT\r\n" for n in range(1, 8)) + "END:VCALENDAR")
        matin = dt.datetime(2026, 12, 28, 7, 20).timestamp()
        message = reveil.f.matin.composer(matin, routine)
        self.assertEqual((message["action"], message["speech"]), (80100, "Bonjour Jon. Il est 7 heures 20."))
        self.assertEqual([e.get("action") or e["speech"] for e in message["routine"]],
                         [400, ".", ".", 280, 1, 1, 1, 1, "Et 2 autres rendez-vous."])
        self.assertEqual(message["routine"][0]["city"], "Lyon")
        routine["ecran"] = False
        dites = [e["speech"] for e in reveil.f.matin.composer(matin, routine)["routine"]]
        self.assertIn("Dehors, il fait 3 degrés et le ciel est couvert.", dites[0])
        self.assertEqual(dites[1], "Toute la journée : Jour 1, Jour 2, Jour 3.")

    def test_meteo_en_panne(self):
        reveil = self.nouveau(annonce={"lieu": self.LIEU})

        def panne(*a):
            raise OSError("panne")
        self.remplacer(meteo, "previsions", panne)
        self.assertEqual(reveil.f.matin.composer(SAMEDI, ALEX)["routine"], [])

    def test_pas_apres_un_minuteur(self):
        reveil = self.nouveau(routines=[ALEX])
        for genre, lancee in (("api", False), ("essai", True)):
            reveil.f.matin.derniere = None, 0
            reveil.envoyees = [sonneries.unique(genre, int(time.time()) - 5)]
            self.remplacer(matin, "lancer", lambda *a: None)
            reveil.f.matin.alarme_arretee()
            self.assertEqual(bool(reveil.f.matin.derniere[1]), lancee, genre)


class Routines(Essai):
    """Une routine par personne, une commune, et des alarmes qui en ont une ou non."""

    def setUp(self):
        super().setUp()
        self.maintenant = dt.datetime(2026, 12, 28, 5, 50, 30).timestamp()  # lundi
        self.a_l_heure()
        self.connecter()
        self.faits = []
        for module in (matin, son):
            self.remplacer(module, "lancer", lambda f, *a: f(*a))
        self.remplacer(time, "sleep", lambda s: None)
        reveil, self.matin = self.reveil, self.reveil.f.matin
        reveil.son.routine = lambda message, radio=None: self.faits.append((message["speech"].split(".")[0], radio))
        reveil.son.jouer = lambda station=None: self.faits.append(station)
        reveil.f.journal.jouer = lambda puis_radio=None: self.faits.append(("journal", puis_radio))
        reveil.config = {"routines": [ALEX, CAMILLE, ENSEMBLE], "reveils": [
            {"nom": "a", "heure": "05:50", "jours": ["lun", "mar", "mer"], "routine": "a", "routine_sauf": ["mar"]},
            {"nom": "c", "heure": "07:00", "jours": ["lun", "mar"], "routine": "c"},
            {"nom": "rien", "heure": "08:00", "jours": ["lun"]}]}
        reveil.envoyees = reveil.calculer(dt.datetime(2026, 12, 28, 3).timestamp())

    def arret(self, jour, heure, minute=0):
        """Ce qui suit l'alarme arrêtée à ce moment-là."""
        self.maintenant = dt.datetime(2026, 12, jour, heure, minute, 30).timestamp()
        self.faits.clear()
        self.reveil.interne(self.reveil.session, "STOP_ALARM", {})
        return list(self.faits)

    def test_chacun_la_sienne(self):
        self.assertEqual(self.arret(28, 5, 50), [("Bonjour Alex", None), ("journal", "franceculture")])
        self.assertEqual(self.arret(28, 5, 50), [])  # le même arrêt, signalé deux fois
        self.assertEqual(self.arret(28, 7), [("Bonjour", "nova")])
        self.assertEqual(self.arret(28, 8), [])
        self.assertEqual(self.arret(29, 5, 50), [])  # mardi : exclu

    def test_rappels(self):
        """La routine suit l'alarme de départ, même après plusieurs rappels et des réglages enregistrés."""
        for minute, ident in ((50, self.reveil.envoyees[0].id), (59, "inconnu")):
            self.maintenant = dt.datetime(2026, 12, 28, 5, minute, 30).timestamp()
            self.reveil.interne(self.reveil.session, "SNOOZE", {"uuid": ident})
        self.maintenant = dt.datetime(2026, 12, 28, 6, 30).timestamp()  # il sonne depuis plus d'un quart d'heure
        self.reveil.a_synchroniser = True
        self.reveil.envoyer()
        self.assertEqual(self.arret(28, 6, 31), [("Bonjour Alex", None), ("journal", "franceculture")])
        reveil = self.reveil
        self.assertEqual(self.nouveau().envoyees, reveil.envoyees)  # gardé après un redémarrage

    def test_rappel_apres_minuit(self):
        """Le jour qui compte est celui de l'alarme."""
        self.reveil.config["reveils"] = [{"nom": "a", "heure": "23:55", "jours": ["lun"], "routine": "a", "routine_sauf": ["mar"]}]
        self.maintenant = dt.datetime(2026, 12, 28, 23, 55, 30).timestamp()
        self.reveil.envoyees = self.reveil.calculer(self.maintenant - 60)
        self.reveil.interne(self.reveil.session, "SNOOZE", {"uuid": self.reveil.envoyees[0].id})
        self.assertEqual(len(self.arret(29, 0, 5)), 2)

    def test_meme_heure(self):
        self.reveil.config["reveils"][2]["heure"] = "05:50"
        self.reveil.envoyees = self.reveil.calculer(self.maintenant - 3600)
        self.assertEqual(len(self.arret(28, 5, 50)), 2)

    def test_arret_demande_annule_la_suite(self):
        self.reveil.son.routine = lambda *a: self.reveil.son.arreter()
        self.assertEqual(self.arret(28, 5, 50), [])

    def test_station_retiree(self):
        self.reveil.config["routines"] = [ALEX, {**CAMILLE, "station": "disparue"}]
        self.reveil.config["radio"] = {"station": "fip"}
        self.reveil.verifier(self.reveil.config)
        self.assertEqual(self.arret(28, 7), [("Bonjour", "fip")])

    def test_par_defaut(self):
        for liste, choix, attendu in (([], None, None), ([ALEX], None, "a"), ([ENSEMBLE], "x", "e"), ([CAMILLE], None, None),
                                      ([ALEX, CAMILLE], None, None), ([ALEX, CAMILLE], "a", "a"), ([ALEX, CAMILLE], "x", None)):
            trouvee = routines.par_defaut({"routines": liste, "routine_defaut": choix})
            self.assertEqual(trouvee and trouvee["id"], attendu, (liste, choix))

    def test_essais(self):
        """Écouter une sonnerie n'est suivi de rien ; l'essai complet, de la routine par défaut."""
        self.reveil.config["routine_defaut"] = "a"
        for choix, delai, suite in ((3, 20, 0), (None, 60, 2)):
            self.reveil.envoyees, self.reveil.extra = [], []
            self.reveil.essayer(choix)
            self.maintenant += delai + 5
            self.faits.clear()
            self.reveil.interne(self.reveil.session, "STOP_ALARM", {})
            self.assertEqual(len(self.faits), suite, choix)

    def test_ma_routine_n_est_pas_celle_d_un_autre(self):
        for liste, attendu in (([CAMILLE], ("inconnue", None)), ([ENSEMBLE], ("trouvee", ENSEMBLE)),
                               ([ALEX], ("trouvee", ALEX)), ([ALEX, CAMILLE], ("trouvee", ALEX))):
            self.assertEqual(routines.designer("lance ma routine", liste), attendu)
        self.assertEqual(routines.designer("lance la routine de camille", [CAMILLE]), ("trouvee", CAMILLE))

    def test_annonce_pendant_une_radio(self):
        """La radio s'arrête d'abord : si le réveil la redemandait, la routine passerait pour finie."""
        self.reveil.config["routine_defaut"] = "a"
        for demande in (self.matin.annoncer, lambda: self.reveil.f.voix.ecouter("bonjour")):
            self.faits.clear()
            self.recus.clear()
            self.reveil.son.ecoute = flux.Ecoute("nova")
            demande()
            self.assertIsNone(self.reveil.son.ecoute)
            self.assertIn({"action": son.TOUT_ARRETER}, self.recus)
            self.assertEqual(self.faits, [("Bonjour Alex", None)])  # ni journal ni radio

    def test_annonce_pendant_une_parole(self):
        """La demande la plus récente l'emporte."""
        avant = self.reveil.son.coupures
        with self.reveil.son.verrou:
            self.matin.annoncer()
        self.assertGreater(self.reveil.son.coupures, avant)  # celle qui parlait s'arrête
        self.assertEqual(self.faits, [("Bonjour", None)])  # aucune routine par défaut : l'heure et la météo

    def test_trajet_de_chacun(self):
        """L'annonce de Camille ne parle pas du train d'Alex."""
        trajet = {"gare": "A", "destination": "B", "heure": "23:58"}
        self.reveil.config["reveils"][0]["train"] = trajet
        self.maintenant = dt.datetime(2026, 12, 28, 5, 51).timestamp()
        etat = train.Etat()
        etat.situation = {**train.NORMAL, "part": self.maintenant + 3600}
        self.reveil.f.train.etats = {(dt.date(2026, 12, 28), "A", "B", "23:58"): etat}
        dites = [self.reveil.f.train.au_matin(self.maintenant, r) for r in (ALEX, CAMILLE, {})]
        self.assertEqual([len(d) for d in dites], [1, 0, 0])
        recus = []  # l'annonce demandée à la main en parle aussi
        self.reveil.son.routine = lambda message, radio=None: recus.append(message["routine"])
        self.matin.annoncer(routine=ALEX)
        self.assertIn(dites[0][0], recus[0])

    def test_agendas(self):
        pages = {"1": "", "2": ""}

        def ligne(heure, titre):
            return f"BEGIN:VEVENT\nDTSTART:{dt.date.today():%Y%m%d}T{heure}00\nSUMMARY:{titre}\nEND:VEVENT\n"
        self.maintenant = dt.datetime.combine(dt.date.today(), dt.time()).timestamp()
        self.reveil.f.agenda.liste = [{"id": "a1", "nom": "x", "url": "1"}, {"id": "a2", "nom": "y", "url": "2"}]
        self.remplacer(agenda, "telecharger", lambda url, jour: f"BEGIN:VCALENDAR\n{pages[url]}END:VCALENDAR")
        self.remplacer(agenda.dt, "datetime", Minuit)
        pages["2"] = ligne("2350", "Cinéma") + ligne("2355", "Glace")
        pages["1"] = ligne("2352", "Dentiste")

        def dits(routine):
            return [e["speech"] for e in self.reveil.f.agenda.au_matin(self.maintenant, routine)]
        self.assertEqual(dits(ALEX), ["Vous avez un rendez-vous aujourd'hui, à 23 heures 52 : Dentiste."])
        self.assertEqual(dits(ENSEMBLE), ["Alex a un rendez-vous aujourd'hui, à 23 heures 52 : Dentiste.",
                                          "Camille a 2 rendez-vous aujourd'hui. Le premier, à 23 heures 50 : Cinéma."])
        self.assertEqual(dits({**ALEX, "agendas": []}), [])
        montres = self.reveil.f.agenda.au_matin(self.maintenant, {**ENSEMBLE, "ecran": True})
        self.assertEqual([e["event_name"] for e in montres[0]["events"]],
                         ["Camille : Cinéma", "Alex : Dentiste", "Camille : Glace"])

        def demander(phrase):
            return self.reveil.f.voix.comprendre(phrase, self.maintenant)[0]
        self.assertIn("Camille a", demander("quels sont nos rendez-vous"))
        self.assertIn("Cinéma", demander("quels sont les rendez-vous de Camille"))
        self.assertIn("Dentiste", demander("quels sont mes rendez-vous"))
        self.reveil.f.agenda.liste.pop()
        self.assertEqual(demander("quels sont les rendez-vous de Camille"),
                         "Aucun agenda n'est relié à la routine de Camille.")

    def test_designer(self):
        for phrase, attendu in (
                ("réveille-moi demain à 7 heures", ("rien", None)),
                ("réveille-moi demain à 7 heures avec ma routine", ("trouvee", "a")),
                ("réveille-moi à 7 h avec la routine d'Alex", ("trouvee", "a")),
                ("réveille mon mari à 7 heures", ("trouvee", "a")),
                ("réveille Camille demain à 7 heures", ("trouvee", "c")),
                ("réveille ma femme demain à 7 heures", ("trouvee", "c")),
                ("réveille Camille à 7 heures avec sa routine", ("trouvee", "c")),
                ("réveille Camille à 7 heures avec ma routine", ("trouvee", "a")),
                ("réveille-nous demain à 7 heures", ("trouvee", "e")),
                ("réveille Alex et Camille à 7 heures", ("trouvee", "e")),
                ("réveille-moi et ma femme à 7 heures", ("trouvee", "e")),
                ("réveille ma femme et moi à 7 heures", ("trouvee", "e")),
                ("réveille-moi à 7 heures avec notre routine", ("trouvee", "e")),
                ("réveille-moi à 7 heures avec la routine commune", ("trouvee", "e")),
                ("réveille Camille à 7 heures sans routine", ("sans", None)),
                ("réveille-moi à 7 heures avec la routine de Paul", ("inconnue", None))):
            sorte, routine = routines.designer(simplifier(phrase), self.reveil.config["routines"])
            self.assertEqual((sorte, routine and routine["id"]), attendu, phrase)

    def dire(self, phrase):
        self.maintenant += 1
        texte, _, ensuite = self.reveil.f.voix.comprendre(phrase, self.maintenant)
        if ensuite:
            ensuite()
        return texte

    def test_alarmes_par_la_voix(self):
        self.maintenant = SAMEDI
        self.reveil.config["reveils"] = []

        def alarmes():
            return [(a["heure"], a.get("routine")) for a in self.reveil.config["reveils"] if a["actif"]]
        dire = self.dire
        self.assertEqual(dire("réveille-moi demain à 7 heures"), "D'accord, je vous réveille demain à 7 heures.")
        self.assertEqual(alarmes(), [("07:00", None)])
        self.assertEqual(dire("réveille-moi demain à 7 heures avec ma routine"),
                         "D'accord, je vous réveille demain à 7 heures avec la routine d'Alex.")
        self.assertEqual(alarmes(), [("07:00", "a")])  # complétée, pas doublée
        dire("réveille-moi demain à 7 heures sans routine")
        self.assertEqual(alarmes(), [("07:00", None)])
        self.assertIn("la routine de Camille", dire("réveille Camille demain à 8 heures"))
        self.assertIn("la routine commune", dire("réveille-nous après-demain à 9 heures"))
        self.assertIn("pas reconnu", dire("réveille-moi demain à 10 heures avec la routine de Paul"))
        self.assertEqual(alarmes(), [("07:00", None), ("08:00", "c"), ("09:00", "e"), ("10:00", None)])
        self.assertEqual(dire("à quelle heure est le réveil de Camille"),
                         "La prochaine alarme avec la routine de Camille sonnera demain à 8 heures.")
        self.assertIn("demain à 7 heures", dire("à quelle heure est mon réveil"))
        self.assertIn("demain à 7 heures", dire("bonne nuit"))
        self.assertIn("gardée", dire("annule la routine de l'alarme de demain"))
        self.assertIn("8 heures avec la routine de Camille est annulée", dire("ne réveille pas Camille demain"))
        self.assertIn("aucune alarme avec la routine de Camille", dire("annule le réveil de Camille demain"))
        self.assertEqual(alarmes(), [("07:00", None), ("09:00", "e"), ("10:00", None)])
        self.assertEqual(dire("annule toutes nos alarmes"), "1 alarme désactivée.")
        self.assertEqual(dire("annule toutes les alarmes"), "2 alarmes désactivées.")

    def test_sans_nommer_personne(self):
        """Seule, la routine suit d'office ; à plusieurs, celle choisie sur la page."""
        for liste, choix, attendue, dit in (([{**ALEX, "nom": "Ma routine"}], None, "a", "avec votre routine."),
                                            ([ALEX, CAMILLE], "c", "c", "avec la routine de Camille."),
                                            ([ALEX, CAMILLE], None, None, "7 heures.")):
            self.maintenant = SAMEDI
            self.reveil.config = {"routines": liste, "reveils": [], **({"routine_defaut": choix} if choix else {})}
            self.assertTrue(self.dire("réveille-moi demain à 7 heures").endswith(dit))
            self.assertEqual(self.reveil.config["reveils"][0].get("routine"), attendue)
            self.dire("réveille-moi demain à 8 heures sans routine")
            self.assertIsNone(self.reveil.config["reveils"][1].get("routine"))

    def test_mes_alarmes(self):
        """« Mes alarmes » laisse celles de l'autre personne, et la réponse le dit."""
        def dire(phrase, *de):
            self.maintenant = SAMEDI
            self.reveil.config["reveils"] = [
                {"nom": f"{r}{h}", "actif": True, "heure": f"{h:02}:00", "date": "2026-12-27", "routine": r or None}
                for h, r in enumerate(de, 5)]
            return self.dire(phrase), [a["nom"] for a in self.reveil.config["reveils"] if a["actif"]]
        for phrase in ("annule toutes mes alarmes", "annule mes alarmes"):
            self.assertEqual(dire(phrase, "c", "a", "e", "", "c"),
                             ("3 alarmes désactivées. Il en reste avec la routine de Camille.", ["c5", "c9"]))
        self.assertEqual(dire("annule mes alarmes de demain", "c", "a", "e")[1], ["c5"])
        self.assertEqual(dire("annule toutes les alarmes", "c", "a", "e")[1], [])
        self.assertEqual(dire("annule les deux alarmes de demain", "c", "a")[1], [])
        for phrase in ("ne me réveille pas demain", "annule mon réveil"):
            self.assertEqual(dire(phrase, "c", "a"),
                             ("L'alarme prévue demain à 6 heures avec la routine d'Alex est annulée.", ["c5"]))
        self.assertEqual(dire("annule mon réveil", "c"),
                         ("Aucune alarme n'est prévue pour vous. Il en reste avec la routine de Camille.", ["c5"]))
        self.assertEqual(dire("ne me réveille pas demain", "c"),
                         ("Je ne trouve aucune alarme à ce moment-là. Il en reste avec la routine de Camille.", ["c5"]))
        self.assertEqual(dire("à quelle heure est mon réveil", "c", "e")[0],
                         "La prochaine alarme avec la routine commune sonnera demain à 6 heures.")

    def test_annuler_un_rappel(self):
        """Le rappel de Camille n'est pas à moi."""
        self.reveil.config["reveils"] = self.reveil.config["reveils"][1:2]
        self.maintenant = dt.datetime(2026, 12, 29, 7, 0, 30).timestamp()
        self.reveil.envoyees = self.reveil.calculer(self.maintenant - 60)
        self.reveil.interne(self.reveil.session, "SNOOZE", {"uuid": self.reveil.envoyees[0].id})
        self.dire("annule mon réveil")
        self.assertEqual(len(self.reveil.extra), 1)
        self.dire("annule le réveil de Camille")
        self.assertEqual(self.reveil.extra, [])

    def test_lancer_par_la_voix(self):
        self.dire("lance la routine de Camille")
        self.assertEqual(self.faits, [("Bonjour", "nova")])
        self.faits.clear()
        self.dire("ma routine")
        self.assertEqual(self.faits[-1], ("journal", "franceculture"))
        self.assertEqual(self.dire("mets la routine de Paul"), "Je n'ai pas reconnu la routine.")
        self.faits.clear()
        self.dire("arrête la routine")
        self.dire("bonjour")
        self.assertEqual(self.faits, [("Bonjour", None)])

    def test_une_alarme_qui_pourrait_ne_pas_sonner(self):
        """Redemandée à la voix, elle est doublée : elle doit sonner."""
        self.maintenant = SAMEDI
        self.reveil.config["reveils"] = [{"nom": "x", "heure": "07:00", "date": "2026-12-27",
                                          "condition": {"si": "neige", "effet": "annuler"}}]
        self.dire("réveille-moi demain à 7 heures")
        self.assertEqual(len(self.reveil.config["reveils"]), 2)

    def test_reglages_refuses(self):
        def refuse(*liste, **alarme):
            with self.assertRaises((ValueError, KeyError, TypeError, AttributeError)):
                self.reveil.enregistrer({"routines": list(liste), "reveils": [{**SEMAINE, **alarme}]})
        refuse({**ALEX, "nom": " "})
        refuse({**ALEX, "pour": "elle"})
        refuse({**ALEX, "mots": "ma femme"})
        refuse(ALEX, {**CAMILLE, "id": "a"})
        refuse(ALEX, {**CAMILLE, "pour": "moi"})
        refuse(ALEX, {**CAMILLE, "mots": ["Mon mari"]})
        refuse(ALEX, routine="c")
        refuse(ALEX, routine_sauf=["mercredi"])

    def test_conversion(self):
        ancien = {"annonce": {"active": True, "prenom": "Jon", "ecran": True, "lieu": {"nom": "Ici", "lat": 1, "lon": 2}},
                  "radio": {"station": "fip", "apres": True, "journal": False, "minutes": 60}, "silence": ["lun", "dim"],
                  "reveils": [{**SEMAINE, "routine_sauf": []}, {"nom": "soir", "heure": "18:00", "jours": ["lun"]},
                              {"nom": "dimanche", "heure": "09:00", "date": "2026-12-27"}]}
        avant = json.dumps(ancien)
        neuf = routines.convertir(ancien, ["a1"])
        self.assertEqual(json.dumps(ancien), avant)
        self.assertEqual(neuf["routines"], [{
            "id": "matin", "nom": "Ma routine", "pour": "moi", "mots": [], "annonce": True, "prenom": "Jon", "ecran": True,
            "agendas": ["a1"], "journal": False, "radio": True, "station": "fip"}])
        self.assertEqual([(a.get("routine"), a.get("routine_sauf")) for a in neuf["reveils"]],
                         [("matin", ["lun"]), ("matin", None), (None, None)])
        self.assertEqual((neuf["annonce"], neuf["radio"]), ({"lieu": ancien["annonce"]["lieu"]}, {"station": "fip", "minutes": 60}))
        self.assertIs(routines.convertir(neuf, []), neuf)
        self.assertEqual(routines.convertir({"reveils": [], "radio": {"station": "fip"}}, [])["routines"], [])
        rien = {"reveils": [dict(SEMAINE)]}
        self.assertIs(routines.convertir(rien, []), rien)


class Minuit(dt.datetime):
    """Il est toujours minuit : les rendez-vous du jour sont à venir."""
    @classmethod
    def now(cls, tz=None):
        return dt.datetime.combine(dt.date.today(), dt.time())


class AjoutDeRadio(Essai):
    MP3 = b"\xff\xfb\x92\x64" + bytes(400)
    JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + bytes(300)).decode()

    def setUp(self):
        super().setUp()
        self.pages = {
            "http://r/direct": (self.MP3 * 20, "audio/mpeg"), "http://r/aac": (b"\xff\xf1\x50\x80" * 900, "audio/aacp"),
            "http://r/liste.pls": (b"[playlist]\nFile1=http://r/direct\n", "audio/x-scpls"),
            "http://r/boucle.m3u": (b"#EXTM3U\nhttp://r/boucle.m3u", "audio/x-mpegurl"),
            "http://r/hls": (b"#EXTM3U\n#EXT-X-VERSION:3\n", "audio/mpeg"),
            "http://r/page": (b"<!DOCTYPE html>", "audio/mpeg"), "http://r/autre": (bytes(6000), "audio/mpeg")}

        class Reponse(io.BytesIO):
            def __init__(self, corps, genre):
                super().__init__(corps)
                self.headers = {"Content-Type": genre}
        self.remplacer(radios, "telecharger", lambda url, delai=8: Reponse(*self.pages[url]))

    def refusee(self, fonction, *arguments):
        with self.assertRaises(outils.Refus, msg=arguments) as refus:
            fonction(*arguments)
        return str(refus.exception)

    def test_flux(self):
        self.assertEqual([radios.flux(f"http://r/{n}")["format"] for n in ("direct", "aac")], ["MP3", "AAC"])
        self.assertEqual(radios.flux("http://r/liste.pls")["url"], "http://r/direct")
        for nom in ("boucle.m3u", "hls", "page", "autre"):
            self.refusee(radios.flux, "http://r/" + nom)
        for url in ("http://127.0.0.1/", "http://192.168.1.1/x", "http://[::1]/", "file:///etc/passwd",
                    "http://moi@example.org/", "http://169.254.1.1/"):
            self.refusee(radios.publique, url)

    def test_ajouter_modifier_supprimer(self):
        ajoutees = self.reveil.f.radios.ajoutees
        neuve = {"nom": "Ma  radio", "url": "http://r/liste.pls", "logos": self.JPEG, "ecrans": self.JPEG}
        for faux in ({"nom": "x"}, {"logos": "aGVsbG8="}, {"id": "zzzzzzzz"}, {"logos": ""}):
            self.refusee(ajoutees.enregistrer, {**neuve, **faux})
        ident = ajoutees.enregistrer(neuve)["id"]
        self.assertRegex(ident, "^[a-z]{8}$")
        self.assertEqual((self.serveur.stations[ident]["name"], self.serveur.image(ident)[0][:3]), ("Ma radio", b"\xff\xd8\xff"))
        ajoutees.enregistrer({"id": ident, "nom": "Autre", "url": "http://r/direct"})  # meme logo
        self.reveil.config["reveils"] = [{**SEMAINE, "radio": ident}]
        self.assertIn("07:20 du réveil Noir", self.refusee(ajoutees.supprimer, {"id": ident}))
        reveil = self.nouveau(radio={"station": ident})  # apres un redemarrage
        self.assertEqual(reveil.etat()["mes_radios"][ident]["nom"], "Autre")
        ajoutees = reveil.f.radios.ajoutees
        self.assertIn("radio par défaut", self.refusee(ajoutees.supprimer, {"id": ident}))
        reveil.config = {"reveils": []}
        ajoutees.supprimer({"id": ident})
        self.assertIsNone(self.serveur.image(ident))
        self.refusee(ajoutees.supprimer, {"id": "fip"})  # la liste de depart ne se touche pas ici


class Condition(Essai):
    def test_neige(self):
        """Consultee 10 minutes avant l'heure avancee ; en panne, rien ne change."""
        alarme = {**SEMAINE, "condition": {"si": "neige", "effet": -30}}
        reveil = self.nouveau(reveils=[alarme], annonce={"lieu": {"nom": "Ici", "lat": 1, "lon": 1}})
        self.a_l_heure()
        self.maintenant = SAMEDI
        self.connecter()
        reponses = [OSError("panne"), (True, "2 cm")]
        vues = []

        def evaluer(*a):
            vues.append(self.maintenant)
            reponse = reponses.pop(0)
            if isinstance(reponse, Exception):
                raise reponse
            return reponse
        self.remplacer(meteo, "evaluer", evaluer)
        for heure in ("06:35", "06:41", "06:41:30", "06:43", "06:44"):
            self.maintenant = dt.datetime.fromisoformat(f"2026-12-28T{heure}").timestamp()
            reveil.f.meteo.passer(self.maintenant)
        self.assertEqual([time.strftime("%H:%M", time.localtime(v)) for v in vues], ["06:41", "06:43"])
        self.assertEqual(time.strftime("%H:%M", time.localtime(self.recus[-1]["alarms"][0]["timestamp"])), "06:50")
        self.assertIn("déplacée à 06:50 (2 cm)", reveil.etat()["decision"])


class Voix(Essai):
    def setUp(self):
        super().setUp()
        self.appels = []
        self.reveil.son.jouer = lambda station=None: self.appels.append(station)
        self.reveil.f.journal.jouer = lambda: self.appels.append("journal")

    def dire(self, phrase):
        texte, _, ensuite = self.reveil.f.voix.comprendre(phrase, SAMEDI)
        if ensuite:
            ensuite()
        return texte

    def test_alarme(self):
        for phrase, attendu in (("réveille-moi demain à 6h45", ("06:45", "2026-12-27")),
                                ("réveille-moi lundi à sept heures et demie", ("07:30", "2026-12-28")),
                                ("réveille-moi dans 20 minutes", ("18:50", "2026-12-26"))):
            champs, _ = voix.preparer_alarme(simplifier(phrase), SAMEDI)
            self.assertEqual((champs["heure"], champs["date"]), attendu, phrase)

    def test_ecoute(self):
        for phrase in ("mets France Culture", "mets Radio Nova", "mets le journal", "mets France Info"):
            self.dire(phrase)
        self.assertEqual(self.appels, ["franceculture", "nova", "journal", "franceinfo"])

    def test_silence(self):
        self.assertEqual(self.dire("stop"), "")
        for phrase in ("tais-toi", "ferme-la", "ta g*****"):
            self.assertIn(self.dire(phrase), voix.REPLIQUES["impoli"])
        self.assertEqual(self.dire("ferme la radio"), "")

    def test_radios(self):
        """Le nom le plus long d'abord, et un nom fait d'un mot courant demande un verbe."""
        self.serveur.stations["perso"] = {"name": "Matin", "url": "x"}
        for phrase, attendu in (("mets Option Musique", "option-musique"), ("France Musique", "francemusique"),
                                ("FIP", "fip"), ("mets FIP Rock", "fiprock"), ("mets de la musique", None),
                                ("mets la radio Matin", "perso"), ("RTL2 s'il te plaît", "rtl2")):
            self.appels.clear()
            self.dire(phrase)
            self.assertEqual(self.appels, [attendu], phrase)
        self.appels.clear()
        self.assertNotEqual(self.dire("quel temps fait-il ce matin"), "")
        self.assertEqual(self.appels, [])

    def test_annuler(self):
        self.maintenant = SAMEDI
        self.a_l_heure()
        self.dire("réveille-moi lundi à 7 heures")
        self.reveil.enregistrer({"reveils": [*self.reveil.config["reveils"], {**SEMAINE, "actif": True}]})
        self.assertIn("lundi à 7 heures", self.dire("à quelle heure est mon réveil ?"))
        self.assertEqual(self.dire("annule l'alarme de lundi à 7 heures"), "L'alarme prévue lundi à 7 heures est annulée.")
        self.assertIn("Les suivantes sont gardées", self.dire("annule la prochaine alarme"))
        self.assertEqual(self.reveil.config["reveils"][1]["sauf"], ["2026-12-28"])
        self.assertIn("mardi à 7 heures 20", self.dire("quelle est la prochaine alarme"))
        self.assertEqual(self.dire("annule toutes les alarmes"), "1 alarme désactivée.")
        self.assertEqual(self.dire("annule l'alarme"), "Aucune alarme n'est prévue.")

    def test_volume(self):
        self.assertEqual(self.dire("plus fort"), "Volume 4 sur 8.")
        self.assertEqual(self.reveil.config["volume"], {"alarme": 4, "annonce": 3, "radio": 2})


class Lecture(unittest.TestCase):
    def test_reprise_du_fichier(self):
        """Le reveil redemande le son a chaque changement de volume : on reprend, sans recommencer."""
        audio = bytes(range(256)) * 400
        fichier = {"titre": "Test", "audio": audio, "duree": 60, "entendu": 30}
        ecoute = flux.Ecoute("journal", fichier=fichier)
        sortie = io.BytesIO()
        fil = threading.Thread(target=flux.lire_fichier, args=(ecoute, sortie))
        fil.start()
        time.sleep(0.3)
        ecoute.arret.set()
        fil.join(3)
        self.assertFalse(fil.is_alive())
        self.assertTrue(sortie.getvalue().startswith(audio[len(audio) // 2:][:1000]))


class Volume(Essai):
    def setUp(self):
        super().setUp()
        self.remplacer(son, "lancer", lambda fonction, *a: fonction(*a))
        self.reveil.son.regler = self.recus.append
        self.connecter()

    def surveiller(self):
        self.reveil.son.surveiller_volume(time.time())

    def prevoir(self, *delais):
        self.reveil.envoyees = [sonneries.unique("a", time.time() + d) for d in delais]

    def test_une_fois_avant_chaque_alarme(self):
        for delais, attendu in (((200,), []), ((110, 5000), [4]), ((5,), [])):
            self.recus.clear()
            self.prevoir(*delais)
            self.surveiller()
            self.surveiller()
            self.assertEqual(self.recus, attendu, delais)

    def test_recommence_apres_une_coupure(self):
        self.prevoir(110)

        def couper(niveau):
            self.recus.append(niveau)
            self.reveil.session = None
        self.reveil.son.regler = couper
        self.surveiller()
        self.surveiller()  # hors connexion : rien
        self.assertEqual(self.recus, [4])
        self.reveil.son.regler = self.recus.append
        self.connecter()
        self.surveiller()
        self.surveiller()
        self.assertEqual(self.recus, [4, 4])

    def test_attend_la_radio_la_parole_et_la_sonnerie(self):
        self.prevoir(110)
        self.reveil.son.ecoute = flux.Ecoute("nova")
        self.surveiller()
        self.reveil.son.ecoute = None
        with self.reveil.son.verrou:
            self.surveiller()
        self.prevoir(-60, 110)  # une alarme vient de sonner
        self.surveiller()
        self.assertEqual(self.recus, [])
        self.prevoir(110)
        self.surveiller()
        self.assertEqual(self.recus, [4])


class Surprises(Essai):
    def test_commandes(self):
        for phrase, action, reponse in (("C'est une bonne situation, ça, scribe ?", 42001, "fait"),
                                        ("Otis", 42001, "fait"), ("Bonjour HAL", 42000, "fait"),
                                        ("blabla", 42000, "pas compris")):
            reveil = self.nouveau()
            self.connecter()
            reveil.son.patienter = lambda *a: True
            niveaux = []
            reveil.son.regler = niveaux.append
            reveil.ecouter(phrase)
            self.assertEqual((niveaux, [m["action"] for m in self.recus], reveil.f.voix.derniere["reponse"]),
                             ([2, 4], [action], reponse), phrase)


class Affichage(Essai):
    ECRAN = {"jour": 90, "nuit": 3, "debut": "22:00", "fin": "07:00", "fin_weekend": "08:00"}

    def suivre(self, reveils, *moments, **ecran):
        """Cadran (1 aiguilles, 2 chiffres) a chaque moment, « jour heure » de decembre 2026."""
        f, vus = self.nouveau(reveils=reveils, affichage={**self.ECRAN, **ecran}).f, []
        for moment in moments:
            instant = dt.datetime.strptime("2026-12-" + moment, "%Y-%m-%d %H:%M:%S").timestamp()
            message = f.affichage.message(f.affichage.nuit(instant))
            # Une cle absente remettrait ce reglage a sa valeur par defaut.
            self.assertLessEqual({"language", "measurement", "timezone"}, set(message))
            self.assertEqual(message["luminosity"], 3 if message["clock"] == 2 else 90)
            vus.append(message["clock"])
        return vus

    def test_sans_alarme(self):  # le 26 est un samedi
        self.assertEqual(self.suivre([], "26 21:59:59", "26 22:00:00", "27 07:30:00", "27 08:00:00",
                                     "27 23:00:00", "28 06:59:59", "28 07:00:00"),
                         [1, 2, 2, 1, 2, 2, 1])

    def test_vacances_comme_le_week_end(self):  # le 28 est un lundi
        with open(os.path.join(self.dossier, "vacances.ics"), "w", encoding="utf-8") as handle:
            handle.write("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261224\r\n"
                         "DTEND;VALUE=DATE:20261229\r\nSUMMARY:Vacances d'hiver\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        moments = "28 07:00:00", "28 07:59:59", "28 08:00:00", "29 06:59:59", "29 07:00:00"
        self.assertEqual(self.suivre([], *moments), [2, 2, 1, 2, 1])
        self.assertEqual(self.suivre([SEMAINE], "28 07:19:39", "28 07:19:40"), [2, 1])  # l'alarme decide

    def test_jusqu_a_l_alarme(self):
        self.assertEqual(self.suivre([SEMAINE], "27 23:00:00", "28 07:10:00", "28 07:19:39",
                                     "28 07:19:40", "28 07:30:00", "28 21:00:00", "28 22:00:00"),
                         [2, 2, 2, 1, 1, 1, 2])
        tot = {**SEMAINE, "heure": "06:00"}  # pas de retour a la nuit entre 6 h et 7 h
        self.assertEqual(self.suivre([tot], "28 05:59:00", "28 06:00:00", "28 06:30:00"), [2, 1, 1])
        self.assertEqual(self.suivre([tot], "28 06:30:00"), [1])  # serveur redemarre entre-temps

    def test_alarmes_sans_effet(self):
        for reveil in ({**SEMAINE, "actif": False}, {**SEMAINE, "sauf": ["2026-12-28"]},
                       {"nom": "soir", "heure": "23:00", "date": "2026-12-27"},
                       {"nom": "midi", "heure": "14:00", "date": "2026-12-28"}):
            self.assertEqual(self.suivre([reveil], "27 23:30:00", "28 07:00:00"), [2, 1], reveil)

    def test_alarme_ajoutee_le_matin(self):
        reveils = []
        f = self.nouveau(reveils=reveils, affichage=self.ECRAN).f.affichage
        matin = dt.datetime(2026, 12, 27, 8, 0).timestamp()
        self.assertFalse(f.nuit(matin))
        reveils.append({"nom": "m", "heure": "10:00", "date": "2026-12-27"})
        self.assertFalse(f.nuit(matin + 60))

    def test_apres_minuit_et_desactive(self):
        self.assertEqual(self.suivre([], "28 00:29:00", "28 00:30:00", "28 07:00:00", debut="00:30"),
                         [1, 2, 1])
        self.assertEqual(self.suivre([], "28 02:00:00", auto=False), [1])


class FausseMaison(BaseHTTPRequestHandler):
    """Home Assistant reduit a trois appareils."""
    etats, appels, sourd = {}, [], False

    def repondre(self, contenu):
        self.send_response(200 if contenu is not None else 404)
        self.end_headers()
        self.wfile.write(json.dumps(contenu).encode())

    def do_GET(self):
        self.repondre(self.etats.get(self.path.rsplit("/", 1)[1]))

    def do_POST(self):
        recu = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        nom, entite = self.path.rsplit("/", 1)[1], self.etats[recu["entity_id"]]
        self.appels.append((recu["entity_id"].split(".")[0], nom))
        if not self.sourd:
            if nom in ("turn_on", "turn_off", "set_hvac_mode"):
                entite["state"] = {"turn_on": "on", "turn_off": "off"}.get(nom, "heat")
            for champ in ("temperature", "humidity"):
                if champ in recu:
                    entite["attributes"][champ] = recu[champ]
        self.repondre([])

    def log_message(self, *a):
        pass


class Maison(Essai):
    def setUp(self):
        super().setUp()
        FausseMaison.etats = {
            "climate.b": {"state": "off", "attributes": {"temperature": 19, "current_temperature": 17}},
            "switch.s": {"state": "on"}, "switch.c": {"state": "off"}}
        FausseMaison.appels, FausseMaison.sourd = [], False
        ha = HTTPServer(("127.0.0.1", 0), FausseMaison)
        threading.Thread(target=ha.serve_forever, daemon=True).start()
        self.addCleanup(ha.server_close)
        self.addCleanup(ha.shutdown)
        self.ecrire("maison.json", {
            "modele": "essai", "home_assistant": f"http://127.0.0.1:{ha.server_port}", "appareils": [
                {"id": "chauffage", "nom": "le chauffage", "entite": "climate.b", "min": 5, "max": 23,
                 "arret_minutes": 120, "mots": ["chauffage"]},
                {"id": "salon", "nom": "la prise du salon", "entite": "switch.s", "mots": ["prise", "prises"]},
                {"id": "cuisine", "nom": "la prise de la cuisine", "entite": "switch.c", "mots": ["prises"]}]})
        self.ecrire("maison_cles.json", {"home_assistant": "j", "claude": "c"})
        self.maison = maison.Centrale(self.dossier)

    def ecrire(self, nom, contenu):
        outils.ecrire(os.path.join(self.dossier, nom), contenu)

    def demander(self, statut, *actions, phrase="C'est fait."):
        complet = [{"valeur": None, "quand": None, "duree_minutes": None, **a} for a in actions]
        self.maison.interroger = lambda contenu: (
            {"statut": statut, "actions": complet, "phrase": phrase}, None)
        return self.maison.demander("essai")

    def etat(self, entite):
        return FausseMaison.etats[entite]["state"]

    def test_chauffage_et_arret_automatique(self):
        dit = self.demander("actions", {"appareil": "chauffage", "action": "regler", "valeur": 21,
                                        "duree_minutes": 600})
        self.assertRegex(dit, "Arrêt automatique (demain )?à")  # demain apres 22 h
        self.assertEqual(self.etat("climate.b"), "heat")
        self.assertEqual(FausseMaison.etats["climate.b"]["attributes"]["temperature"], 21)
        relue = maison.Centrale(self.dossier)  # apres un redemarrage du serveur
        self.assertEqual(len(relue.minuteries), 1)
        relue.executer_minuteries(time.time() + 119 * 60)
        self.assertEqual(self.etat("climate.b"), "heat")
        relue.executer_minuteries(time.time() + 121 * 60)
        self.assertEqual((self.etat("climate.b"), relue.minuteries), ("off", []))

    def test_arret_programme_sans_cle_d_ia(self):
        """Seul le jeton de Home Assistant est necessaire pour executer ce qui est deja programme."""
        self.demander("actions", {"appareil": "chauffage", "action": "regler", "valeur": 21})
        self.ecrire("maison_cles.json", {"home_assistant": "j"})
        reglages = outils.lire(os.path.join(self.dossier, "maison.json"), {})
        self.ecrire("maison.json", {**reglages, "modele": ""})
        relue = maison.Centrale(self.dossier)
        self.assertFalse(relue.prete())
        relue.executer_minuteries(time.time() + 121 * 60)
        self.assertEqual((self.etat("climate.b"), relue.minuteries), ("off", []))

    def test_chauffage_maintenu(self):
        """Sans `arret_minutes`, le thermostat garde la temperature jusqu'a nouvel ordre."""
        del self.maison.appareils["chauffage"]["arret_minutes"]
        dit = self.demander("actions", {"appareil": "chauffage", "action": "regler", "valeur": 22})
        self.assertEqual((dit, self.etat("climate.b"), self.maison.minuteries), ("C'est fait.", "heat", []))
        self.demander("actions", {"appareil": "chauffage", "action": "regler", "valeur": 22,
                                  "duree_minutes": 30})
        self.assertEqual([m["action"] for m in self.maison.minuteries], ["eteindre"])

    def test_refus_sans_rien_faire(self):
        for mauvais in ({"appareil": "chauffage", "action": "regler", "valeur": 35},
                        {"appareil": "porte", "action": "allumer"},
                        {"appareil": "salon", "action": "regler", "valeur": 20},
                        {"appareil": "salon", "action": "eteindre", "quand": "2031-01-01T00:00"}):
            with self.assertRaises(maison.Refus):
                self.demander("actions", {"appareil": "salon", "action": "eteindre"}, mauvais)
        with self.assertRaises(maison.Refus):
            self.demander("impossible")
        self.assertEqual(FausseMaison.appels, [])

    def test_programmer_puis_annuler(self):
        quand = dt.datetime.fromtimestamp(time.time() + 3600).isoformat()[:16]
        self.demander("actions", {"appareil": "salon", "action": "eteindre", "quand": quand})
        self.assertEqual((self.etat("switch.s"), len(self.maison.minuteries)), ("on", 1))
        self.assertIn("Programmé : eteindre", self.maison.contexte("x", time.time()))
        self.demander("actions", {"appareil": "salon", "action": "annuler"})
        self.assertEqual((self.etat("switch.s"), self.maison.minuteries), ("on", []))

    def test_annuler_garde_la_securite_du_chauffage(self):
        self.demander("actions", {"appareil": "chauffage", "action": "allumer"})
        self.demander("actions", {"appareil": "chauffage", "action": "annuler"})
        self.assertEqual([m["action"] for m in self.maison.minuteries], ["eteindre"])

    def test_sans_confirmation(self):
        FausseMaison.sourd = True
        self.remplacer(maison, "time", types.SimpleNamespace(
            time=time.time, sleep=lambda s: None, strftime=time.strftime, localtime=time.localtime))
        dit = self.demander("actions", {"appareil": "salon", "action": "eteindre"})
        self.assertIn("sans confirmation", dit)

    def test_aiguillage(self):
        reveil, recu = self.nouveau(), []
        reveil.f.maison.demander, reveil.son.arreter = recu.append, lambda *a, **k: recu.append("arret")
        for phrase, attendu in (("éteins les prises du salon", None), ("éteins", "arret"),
                                ("éteins la radio", "arret"), ("programme le chauffage à 7 heures", None),
                                ("une phrase inconnue", None)):
            recu.clear()
            ensuite = reveil.f.voix.comprendre(phrase, SAMEDI)[2]
            if ensuite:
                ensuite()
            self.assertEqual(recu, [attendu or phrase])

    def dire(self, entendue, *actions, phrase="C'est fait.", apres=100):
        """Donne le nombre d'appels a l'IA pour cette phrase, sans la comprehension sur place."""
        self.maison.simple = lambda cle: None
        appels = []
        complet = [{"valeur": None, "quand": None, "duree_minutes": None, **a} for a in actions]
        self.maison.interroger = lambda contenu: appels.append(1) or (
            {"statut": "actions", "actions": complet, "phrase": phrase}, None)
        if self.maison.precedent:
            self.maison.precedent = (time.time() - apres, *self.maison.precedent[1:])
        self.dit = self.maison.demander(entendue)
        return len(appels)

    def test_phrase_apprise(self):
        regler = {"appareil": "chauffage", "action": "regler", "valeur": 22}
        appels = [self.dire("Mets le chauffage à vingt-deux", regler, phrase=p) for p in
                  ("Vingt-deux, c'est noté.", "Il fait 17, je passe à 22.", "Cap sur 22.", "jamais dite")]
        self.assertEqual(appels, [1, 1, 1, 0])
        self.assertRegex(self.dit, "^(Vingt-deux, c'est noté|Cap sur 22)")  # pas celle qui cite 17
        FausseMaison.etats["climate.b"]["state"] = "off"
        self.maison = maison.Centrale(self.dossier)  # apres un redemarrage
        self.assertEqual(self.dire("mets le chauffage à 22 !"), 0)
        self.assertEqual(self.etat("climate.b"), "heat")
        self.assertEqual(self.dire("mets le chauffage à 21", {**regler, "valeur": 21}), 1)
        self.assertEqual(self.maison.phrases_connues(), [["mets le chauffage a 22", "Mets le chauffage à vingt-deux", "régler le chauffage à 22"]])
        self.maison.oublier_phrase("mets le chauffage a 22")
        self.assertEqual(self.dire("mets le chauffage à 22", regler), 1)

    def test_phrase_apprise_puis_limite_changee(self):
        for _ in range(3):
            self.dire("allume la prise du salon", {"appareil": "salon", "action": "allumer"})
        self.assertEqual(self.dire("allume la prise du salon"), 0)
        reglages = outils.lire(os.path.join(self.dossier, "maison.json"), {})
        reglages["appareils"].pop()
        self.ecrire("maison.json", reglages)
        self.assertEqual(maison.Centrale(self.dossier).phrases_connues(), [])

    def test_phrases_jamais_apprises(self):
        allumer, regler = {"appareil": "chauffage", "action": "allumer"}, {"appareil": "chauffage", "action": "regler"}
        for phrase, action in (
                ("monte un peu le chauffage", {**regler, "valeur": 20}),
                ("mets le chauffage bien chaud", {**regler, "valeur": 22}),
                ("éteins-le", {"appareil": "salon", "action": "eteindre"}),
                ("allume le chauffage s'il fait froid", allumer),
                ("éteins les prises allumées", {"appareil": "salon", "action": "eteindre"}),
                ("chauffage une demi-heure", {**allumer, "duree_minutes": 30}),
                ("allume le chauffage ce soir", allumer)):
            self.assertEqual([self.dire(phrase, action) for _ in range(5)], [1] * 5, phrase)
        ordre = "la prise du salon"  # complete l'ordre donne juste avant
        for _ in range(4):
            self.dire("éteins le chauffage", {"appareil": "chauffage", "action": "eteindre"})
            self.assertEqual(self.dire(ordre, {"appareil": "salon", "action": "eteindre"}, apres=5), 1)

    def test_ordres_simples(self):
        """Compris sur place, ou laisses a l'IA ; jamais compris autrement que prevu."""
        self.maison.appareils = {a["id"]: a for a in (
            {"id": "chauffage_bureau", "nom": "le chauffage du bureau", "entite": "climate.x", "min": 5,
             "max": 25, "mots": ["chauffage", "radiateur", "chauffe", "temperature du bureau"]},
            {"id": "deshumidificateur", "nom": "le déshumidificateur de la salle de bain",
             "entite": "humidifier.x", "min": 25, "max": 80,
             "mots": ["deshumidificateur", "humidificateurs", "humidite", "salle de bain"]},
            {"id": "prise_salon", "nom": "la prise des chargeurs du salon", "entite": "switch.x",
             "mots": ["prise", "prises", "chargeur", "chargeurs"]},
            {"id": "prise_cuisine", "nom": "la prise de la cuisine", "entite": "switch.y",
             "mots": ["prise", "prises"]})}
        compris = set()
        for phrase, statut, attendues, _ in modeles_ia.ESSAIS:
            choix = self.maison.simple(simplifier(phrase))
            if choix:
                compris.add(phrase)
                if statut == "impossible":  # hors limites : refuse au moment d'agir, comme avec l'IA
                    with self.assertRaises(maison.Refus):
                        self.maison.verifier(choix["actions"][0], time.time())
                    continue
                self.assertEqual({(a["appareil"], a["action"], a["valeur"]) for a in choix["actions"]}, attendues)
                self.assertEqual(statut, "actions")
        self.assertEqual(compris, {
            "allume le chauffage au bureau", "éteins le chauffage", "éteint les prises du salon",
            "coupe les chargeurs", "allume la prise de la cuisine",
            "règle le déshumidificateur sur cinquante pour cent", "mets le chauffage à quarante degrés"})
        for phrase in ("éteins les prises", "allume le chauffage de la cuisine", "mets le chauffage",
                       "allume le chauffage à 7", "mets le chauffage à 21,5", "mets le chauffage à 18 h",
                       "n'allume pas le chauffage", "allume le chauffage et la prise du salon",
                       "éteins le chauffage demain", "mets la prise du salon à 20", "éteins"):
            self.assertIsNone(self.maison.simple(simplifier(phrase)), phrase)
        for phrase, valeur in (("mets le chauffage à vingt-deux degrés s'il te plaît", 22),
                               ("Règle le chauffage du bureau sur 21 °C", 21)):
            self.assertEqual(self.maison.simple(simplifier(phrase))["actions"][0]["valeur"], valeur)

    def test_simple_sans_ia(self):
        self.maison.interroger = None  # un appel ferait echouer le test
        self.assertIn("la prise du salon", self.maison.demander("Éteins la prise du salon"))
        self.assertEqual(self.etat("switch.s"), "off")
        with self.assertRaises(maison.Refus):
            self.maison.demander("mets le chauffage à 40 degrés")

    def test_suite_d_un_ordre(self):
        """« Eteins-le » juste apres un ordre pour la maison ; sinon, c'est la radio."""
        reveil, recu = self.nouveau(), []
        reveil.f.maison.demander, reveil.son.arreter = recu.append, lambda *a, **k: recu.append("arret")

        def dire(phrase):
            recu.clear()
            ensuite = reveil.f.voix.comprendre(phrase, time.time())[2]
            if ensuite:
                ensuite()
            return recu[0]
        self.assertEqual(dire("éteins-le"), "arret")
        reveil.f.maison.centrale.precedent = (time.time() - 20, "allume le chauffage", "C'est fait.")
        for phrase in ("éteins-le", "et maintenant, éteins-la", "coupe-les s'il te plaît", "arrête-le"):
            self.assertEqual(dire(phrase), phrase)
        for phrase in ("éteins", "stop", "arrête", "éteins la radio", "coupe le son"):
            self.assertEqual(dire(phrase), "arret", phrase)
        reveil.f.maison.centrale.precedent = (time.time() - 200, "allume le chauffage", "C'est fait.")
        self.assertEqual(dire("éteins-le"), "arret")

    def test_mesure_d_une_piece(self):
        self.maison.appareils["chauffage"]["nom"] = "le chauffage du bureau"
        for phrase, attendu in (("quelle température il fait au bureau ?", True),
                                ("est-ce qu'il fait froid dans le bureau", True),
                                ("quelle température fait-il", False), ("quel temps fait-il demain", False),
                                ("il fait froid dans la cuisine", False)):
            self.assertEqual(self.maison.concerne(simplifier(phrase)), attendu, phrase)

    def test_schema(self):
        choix = maison.schema(list(self.maison.appareils.values()))
        self.assertEqual(choix["properties"]["actions"]["items"]["properties"]["appareil"]["enum"],
                         ["chauffage", "salon", "cuisine"])


class Vacances(Essai):
    """Le calendrier officiel est simule : une page, un lien, un fichier."""
    JOUR = dt.datetime(2026, 12, 28, 12).timestamp()
    ANNEE = [("20261224", "20270111", "Vacances d'hiver"), ("20270206", "20270215", "Relâches"),
             ("20270326", "20270412", "Vacances de Pâques"), ("20270703", "20270823", "Vacances d'été"),
             ("20270823", "20270824", "Rentrée scolaire"), ("20271009", "20271025", "Vacances d'automne"),
             ("20270118", "20270123", "Semaine scolaire 19 - 3 semaines avant les vacances")]

    def setUp(self):
        super().setUp()
        self.messages, self.pages = [], {}
        self.remplacer(vacances, "telecharger", lambda adresse: self.pages[adresse])
        self.calendrier = self.reveil.f.vacances.calendrier
        self.publier(self.ANNEE)

    def publier(self, periodes, hote="https://www.vd.ch"):
        self.pages = {vacances.SITE: '<a href="/x/toutes-les-vacances-2031">',
                      "https://www.vd.ch/x/toutes-les-vacances-2031": f'<a href="{hote}/f/v.ics">',
                      f"{hote}/f/v.ics": "BEGIN:VCALENDAR\r\n" + "".join(
                          f"BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:{d}\r\nDTEND;VALUE=DATE:{f}\r\n"
                          f"SUMMARY:{nom}\r\nEND:VEVENT\r\n" for d, f, nom in periodes) + "END:VCALENDAR\r\n"}

    def actualiser(self):
        self.messages.clear()
        self.calendrier.actualiser(self.JOUR, lambda *a: self.messages.append(a))

    def test_jours_d_ecole(self):
        self.actualiser()
        self.assertTrue(self.calendrier.conge(dt.date(2027, 1, 8)))
        for jour in (dt.date(2027, 1, 11), dt.date(2027, 1, 20), dt.date(2027, 8, 23)):
            self.assertFalse(self.calendrier.conge(jour), jour)

    def test_date_changee(self):
        self.actualiser()
        self.actualiser()
        self.assertEqual([m for m in self.messages if "modifiées" in m[0]], [])
        self.publier([("20270208", "20270216", "Relâches") if p[2] == "Relâches" else p for p in self.ANNEE])
        self.actualiser()
        self.assertEqual(self.messages, [("Vacances scolaires : dates modifiées", "Nouveaux congés : 15.02.2027.")])
        self.assertTrue(self.calendrier.conge(dt.date(2027, 2, 15)))

    FRANCE = [("20261219", "20270104", "Vacances de Noël"), ("20270213", "20270301", "Vacances d'Hiver"),
              ("20270410", "20270426", "Vacances de Printemps"), ("20270507", "20270507", "Pont de l'Ascension"),
              ("20270703", "20270902", "Vacances d'Été"), ("20270703", "20270703", "Début des Vacances d'Été"),
              ("20271023", "20271108", "Vacances de la Toussaint"), ("20271218", "20280103", "Vacances de Noël")]

    def test_region(self):
        def choisir(region):
            self.calendrier.choisir(region, self.JOUR)
        self.assertEqual(self.calendrier.region(), "")
        choisir("vaud")
        self.assertTrue(self.calendrier.conge(dt.date(2027, 1, 8)))
        with self.assertRaises(ValueError):
            choisir("mars")
        zone = vacances.FRANCE.format("B")
        self.publier(self.FRANCE)
        self.pages[zone] = "rien"
        with self.assertRaises(ConnectionError):  # refuse : l'ancien calendrier reste
            choisir("france-b")
        self.assertEqual((self.calendrier.region(), self.calendrier.conge(dt.date(2027, 1, 8))), ("vaud", True))
        self.pages = {zone: self.pages["https://www.vd.ch/f/v.ics"]}
        choisir("france-b")
        self.assertEqual([self.calendrier.conge(dt.date(2027, m, j)) for m, j in ((1, 1), (1, 8), (5, 7), (5, 8))],
                         [True, False, True, False])
        self.actualiser()  # la suite vient de la meme zone, sans alerte
        self.assertEqual((self.calendrier.region(), self.messages), ("france-b", []))
        choisir("")
        self.assertEqual((self.calendrier.region(), self.calendrier.periodes()), ("", []))

    def test_calendrier_douteux(self):
        self.actualiser()
        avant = self.calendrier.periodes()
        for faux in ([], self.ANNEE[:2], self.ANNEE + [("20270301", "20270601", "Vacances")]):
            self.publier(faux)
            with self.assertRaises(ValueError):
                self.actualiser()
        self.publier(self.ANNEE[1:], hote="https://ailleurs.example")
        with self.assertRaises(ValueError):
            self.actualiser()
        self.assertEqual((self.calendrier.periodes(), self.messages), (avant, []))

    def test_fin_du_calendrier(self):
        self.JOUR = dt.datetime(2027, 5, 1).timestamp()
        self.publier(self.ANNEE + [("20270501", "20270502", "Congé")])
        self.actualiser()  # reste 177 jours : prevenu une seule fois
        self.assertIn("s'arrête le 25.10.2027", self.messages[-1][1])
        self.actualiser()
        self.assertEqual(self.messages, [])

    FERIES = {"2027-01-01": "1er janvier", "2027-03-29": "Lundi de Pâques", "2027-05-01": "1er mai",
              "2027-05-06": "Ascension", "2027-05-08": "8 mai", "2027-05-17": "Lundi de Pentecôte",
              "2027-07-14": "14 juillet", "2027-08-15": "Assomption", "2027-11-01": "Toussaint",
              "2027-11-11": "11 novembre", "2027-12-25": "Jour de Noël", "2006-01-01": "1er janvier"}

    def test_jours_feries(self):
        """Le calendrier français a le pont de l'Ascension, mais pas l'Ascension."""
        self.publier(self.FRANCE)
        self.pages[vacances.FRANCE.format("A")] = self.pages["https://www.vd.ch/f/v.ics"]
        self.pages[vacances.FERIES] = json.dumps(self.FERIES)
        self.calendrier.choisir("france-a", self.JOUR)
        jeudi, lundi, vendredi = dt.date(2027, 5, 6), dt.date(2027, 5, 17), dt.date(2027, 5, 14)
        self.assertEqual([self.calendrier.conge(j) for j in (jeudi, lundi, vendredi)], [True, True, False])
        noms = [nom for _, _, nom in self.calendrier.periodes()]
        self.assertIn("Ascension", noms)
        self.assertNotIn("14 juillet", noms)  # deja dans les vacances
        self.pages[vacances.FERIES] = "{}"  # liste douteuse : l'ancienne reste
        self.actualiser()
        self.assertTrue(self.calendrier.conge(jeudi))
        self.publier(self.ANNEE)
        self.calendrier.choisir("vaud", self.JOUR)
        self.assertEqual(self.calendrier.feries(), [])

    def test_alarme_muette(self):
        self.actualiser()
        for hors, attendu in ((True, dt.date(2027, 1, 11)), (False, dt.date(2027, 1, 4))):
            self.reveil.config = {"reveils": [{**SEMAINE, "hors_vacances": hors}]}
            premiere = self.reveil.calculer(dt.datetime(2027, 1, 4, 6).timestamp() + (6 * 86400 if hors else 0))[0]
            self.assertEqual(dt.date.fromtimestamp(premiere.instant), attendu)


class Train(Essai):
    """Matin simule : alarme a 5 h 50, train a 6 h 38."""
    LUNDI = dt.date(2026, 12, 28)

    def setUp(self):
        super().setUp()
        self.a_l_heure()
        self.maintenant = SAMEDI
        self.reveil.config = {"routines": [ALEX], "reveils": [
            {"nom": "t", "heure": "05:50", "jours": ["lun", "mar", "mer"], "routine": "a", "routine_sauf": ["mer"],
             "train": {"gare": "A", "destination": "B", "heure": "06:38"}},
            {"nom": "sans train", "heure": "06:00", "jours": ["lun", "jeu"]}]}
        self.notifs, self.dits, self.donnees = [], [], {}
        self.arret = None
        self.trajets = [[("A", "06:38", "B", "07:27")], [("A", "06:58", "B", "08:29")],
                        [("A", "07:09", "B", "07:58")]]
        self.reveil.prevenir = lambda titre, texte, discret=False, sujet="": self.notifs.append(
            (titre, texte, discret))
        self.reveil.connecte = lambda: True
        self.reveil.envoyer = lambda auto=False: None
        self.remplacer(train, "lancer", lambda f, *a: self.dits.append(a[0]))
        self.reveil.leve_depuis = lambda sonnerie: (
            self.maintenant - self.arret if self.arret and self.arret >= sonnerie else -1)
        self.remplacer(train, "horaire", lambda choix, jour, nombre=8: self.lire(jour))

    def lire(self, jour):
        if self.donnees is None:
            raise OSError("panne")
        def troncon(de, depart, a, arrivee):
            retard = self.donnees.get(depart, "+0")
            return {"name": de, "departure": f"{jour} {depart}:00", "type": "train", "dep_delay": retard,
                    "cancelled": retard == "X" or None,
                    "exit": {"name": a, "arrival": f"{jour} {arrivee}:00", "arr_delay": retard}}
        return train.lire_trajets({"connections": [
            {"departure": f"{jour} {t[0][1]}:00", "arrival": f"{jour} {t[-1][3]}:00",
             "legs": [troncon(*x) for x in t] + [{"name": "B"}]} for t in self.trajets]})

    def a(self, heure, jour=None, arret=False, **retards):
        self.maintenant = dt.datetime.combine(jour or self.LUNDI, dt.time.fromisoformat(heure)).timestamp()
        if arret:
            self.arret = self.maintenant
        self.reveil.f.train.passer(self.maintenant)

    def alarmes(self, jour=None):
        debut = dt.datetime.combine(jour or self.LUNDI, dt.time(3)).timestamp()
        liste = self.reveil.calculer(debut, alarmes=self.reveil.config["reveils"][:1])
        return dt.datetime.fromtimestamp(liste[0].instant).strftime("%d %H:%M")

    def test_a_l_heure(self):
        for heure in ("05:30", "05:41", "05:52", "06:20", "06:37"):
            self.a(heure, arret=heure == "05:52")
        self.assertEqual((self.notifs, self.dits, self.alarmes()), ([], [], "28 05:50"))

    def test_supprime(self):
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.assertEqual(self.alarmes(), "28 06:21")
        autre = self.reveil.calculer(self.maintenant, alarmes=self.reveil.config["reveils"][1:])[0].instant
        self.assertEqual(time.strftime("%H:%M", time.localtime(autre)), "06:00")  # sans train : inchangee
        titre, texte, discret = self.notifs[0]
        self.assertEqual((titre, discret), ("Train de 6 h 38 supprimé", True))
        self.assertIn("7 h 09. Réveil à 6 h 21", texte)
        self.a("05:52")
        self.a("06:23", arret=True)
        self.a("06:25")
        self.assertEqual(len(self.notifs), 1)
        self.assertIn("supprimé. Le suivant part à 7 heures 9", self.dits[0])
        self.donnees["07:09"] = "+7"  # le suivant n'a pas encore ete signale en retard
        self.a("06:45")
        self.assertIn("(+7 min)", self.notifs[1][1])

    def semaine(self, aujourdhui, normale):
        """Horaires differents ce jour-la et la semaine suivante."""
        def horaire(choix, jour, nombre=8):
            self.lus.append(jour)
            return [dict(t) for t in (aujourdhui if jour == self.LUNDI else normale)(jour)]
        self.lus = []
        self.remplacer(train, "horaire", horaire)

    def test_correspondance_remplacee_dans_la_nuit(self):
        def avec(arrivee):
            def lire(jour):
                self.trajets = [[("A", "06:38", "C", "06:50"), ("C", "06:55", "B", arrivee)]]
                return self.lire(jour)
            return lire
        self.semaine(avec("08:00"), avec("07:27"))
        self.a("05:41")
        self.assertEqual((self.notifs, self.alarmes()), ([], "28 05:50"))
        self.a("05:52")
        self.assertEqual(self.notifs[0][:2], ("Correspondance modifiée", "Arrivée vers 8 h 00."))
        self.assertEqual(len(self.lus), 3)  # une seule lecture de reference

    def test_quelques_minutes_ou_train_direct(self):
        def avec(*trajet):
            def lire(jour):
                self.trajets = [list(trajet)]
                return self.lire(jour)
            return lire
        debut = ("A", "06:38", "C", "06:50")
        self.semaine(avec(debut, ("C", "06:55", "B", "07:31")), avec(debut, ("C", "06:55", "B", "07:27")))
        self.a("05:52")
        self.assertEqual(self.notifs, [])
        self.reveil.f.train.etats.clear()
        self.semaine(avec(("A", "06:38", "B", "07:27")), avec(debut))
        self.a("05:53")
        self.assertEqual((self.notifs, len(self.lus)), ([], 1))  # direct : pas de reference

    def test_depart_a_pied_deplace_par_un_retard(self):
        def avec(maison, retard):
            def lire(jour):
                return train.lire_trajets({"connections": [
                    {"departure": f"{jour} {maison}:00", "arrival": f"{jour} 07:27:00", "legs": [
                        {"name": "Rue 1", "departure": f"{jour} {maison}:00", "type": "walk", "runningtime": 600,
                         "exit": {"name": "A", "arrival": f"{jour} 06:48:00"}},
                        {"name": "A", "departure": f"{jour} 06:48:00", "type": "train", "dep_delay": retard,
                         "exit": {"name": "B", "arrival": f"{jour} 07:27:00", "arr_delay": retard}},
                        {"name": "B"}]}]})
            return lire
        for depart in ("06:38", "06:50"):  # heure de depart gardee, ou repoussee avec le train
            with self.subTest(depart):
                self.notifs.clear()
                self.reveil.f.train.etats.clear()
                self.semaine(avec(depart, "+12"), avec("06:38", None))
                self.a("05:52")
                self.assertEqual(self.notifs[0][:2], ("Trajet de 6 h 38 : 12 min de retard",
                                                      "Départ à 6 h 50. Finis ton café."))

    def test_alarme_decalee_reconnue_et_annulable(self):
        """Page (« Ne pas sonner cette fois ») et voix, meme avec un nom qui contient des tirets."""
        self.reveil.config["reveils"][0]["nom"] = "voix-1798311505159"
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        decalee = next(s for s in self.reveil.calculer(self.maintenant) if s.instant != s.normal)
        vue = next(x for x in self.reveil.etat()["sonneries"] if x["instant"] == decalee.instant)
        self.assertEqual((vue["nom"], vue["date"]), ("voix-1798311505159", "2026-12-28"))
        self.reveil.config["reveils"].pop()
        self.a("05:52")  # heure normale passee, sonnerie decalee a venir
        annulee = self.reveil.f.voix.annuler_prochaine(self.maintenant, voix.Demande("", self.reveil.config))
        self.assertEqual((annulee.instant, annulee.repetee), (decalee.instant, True))
        self.assertEqual(self.reveil.config["reveils"][0]["sauf"], ["2026-12-28"])

    def test_train_puis_meteo(self):
        """La neige annoncee apres la suppression du train ne fait pas perdre le decalage."""
        reveil = self.reveil.config["reveils"][0]
        reveil["condition"] = {"si": "neige", "effet": -5}
        self.donnees = {"06:38": "X"}
        self.a("05:36")
        self.a("05:41")
        self.assertEqual(self.alarmes(), "28 06:21")
        normal = int(dt.datetime(2026, 12, 28, 5, 50).timestamp())
        self.reveil.decisions["meteo"] = decision(reveil, "condition", [base(reveil, normal)], normal, -300, "")
        self.assertEqual(self.alarmes(), "28 06:16")

    def test_supprime_puis_retabli(self):
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.donnees = {}
        self.a("05:55")  # apres l'heure normale : sonner tout de suite, pas a 6 h 21
        self.assertEqual(self.alarmes(), "28 05:56")
        self.assertIn("rétabli", self.notifs[-1][0])

    def test_supprime_trop_tard(self):
        self.a("05:41")
        self.donnees = {"06:38": "X"}
        self.a("05:55", arret=True)
        self.assertEqual(self.alarmes(), "28 05:50")
        self.assertFalse(self.notifs[0][2])

    def test_retard_puis_rattrape(self):
        self.donnees = {"06:38": "+8"}
        self.a("05:41")
        self.assertEqual((self.notifs, self.alarmes()), ([], "28 05:50"))
        self.a("05:51", arret=True)
        self.assertEqual(self.notifs[0][:2], ("Train de 6 h 38 : 8 min de retard",
                                              "Départ à 6 h 46. Finis ton café."))
        self.a("05:53")
        self.assertEqual(self.dits, ["Votre train de 6 heures 38 a 8 minutes de retard. Départ à 6 heures 46."])
        self.donnees = {"06:38": "+9"}
        self.a("06:00")
        self.assertEqual(len(self.notifs), 1)
        self.donnees = {"06:38": "+3"}
        self.a("06:30")
        self.assertIn("plus que 3 min", self.notifs[1][0])
        self.assertEqual((len(self.notifs), len(self.dits)), (2, 2))

    AVEC_CHANGEMENT = [[("A", "06:38", "L", "06:52"), ("L", "07:00", "B", "07:40")],
                       [("A", "07:09", "L", "07:23"), ("L", "07:30", "B", "08:10")]]

    def test_correspondance_supprimee(self):
        """Signalee, mais l'alarme ne bouge pas : le premier train circule."""
        self.trajets, self.donnees = self.AVEC_CHANGEMENT, {"07:00": "X"}
        self.a("05:41")
        self.assertEqual((self.notifs, self.alarmes()), ([], "28 05:50"))
        self.a("05:51", arret=True)
        self.a("05:53")
        self.assertEqual(self.notifs, [("Correspondance supprimée à L", "Celle de 7 h 00. Autre trajet : "
                                        "départ à 7 h 09, arrivée à 8 h 10.", False)])
        self.assertEqual(self.dits, ["Attention, à L, votre correspondance de 7 heures est supprimée. "
                                     "Autre trajet : départ à 7 heures 9, arrivée à 8 heures 10."])

    def test_correspondance_menacee(self):
        self.trajets, self.donnees = self.AVEC_CHANGEMENT, {"06:38": "+7"}
        self.a("05:51", arret=True)
        self.assertEqual(self.notifs[0][0], "Correspondance menacée à L")
        self.assertIn("7 min de retard", self.notifs[0][1])
        self.donnees = {"06:38": "+6"}  # marge de 2 min : pas encore sur, pas de nouveau message
        self.a("05:53")
        self.donnees = {"06:38": "+7"}
        self.a("05:55")
        self.assertEqual(len(self.notifs), 1)
        self.donnees = {}
        self.a("05:57")
        self.assertEqual(self.notifs[1][0], "Correspondance rétablie")
        self.donnees = {"06:38": "+7", "07:00": "+7"}  # la correspondance attend
        self.a("06:00")
        self.assertIn("7 min de retard", self.notifs[2][0])

    def test_correspondance_apres_le_depart(self):
        self.trajets = self.AVEC_CHANGEMENT
        self.a("05:51", arret=True)
        self.a("06:30")
        dits = len(self.dits)
        self.donnees = {"07:00": "X"}
        self.a("06:45")
        self.assertEqual(self.notifs[0][:2], ("Correspondance supprimée à L", "Celle de 7 h 00. Arrivée vers 8 h 10."))
        self.assertEqual(len(self.dits), dits)  # plus personne a la maison
        self.a("07:05")
        self.assertEqual(len(self.notifs), 1)

    def test_premier_train_supprime_avec_changement(self):
        self.trajets, self.donnees = self.AVEC_CHANGEMENT, {"06:38": "X"}
        self.a("05:41")
        self.assertEqual(self.alarmes(), "28 06:21")

    def test_trajet_remplace_ou_partiel(self):
        """L'horaire peut remplacer le trajet d'origine par un autre qui part a la meme heure."""
        self.trajets = self.AVEC_CHANGEMENT
        self.a("05:51", arret=True)
        self.trajets = [[("A", "06:38", "L", "06:52"), ("L", "07:15", "B", "07:55")]]
        self.a("05:53")
        self.assertEqual(self.notifs[0][:2], ("Correspondance modifiée", "Arrivée vers 7 h 55."))
        partiel = train.lire_trajet({"departure": "2026-12-28 11:12:00", "arrival": "2026-12-28 11:59:00", "legs": [
            {"name": "Thun", "departure": "2026-12-28 11:12:00", "type": "strain", "dep_delay": "+0", "cancelled": True,
             "exit": {"name": "Flamatt", "arrival": "2026-12-28 11:59:00", "arr_delay": "X"}}]})
        self.assertEqual((partiel["supprime"], partiel["rupture"][0]), (False, "partiel"))

    def test_marche_entre_deux_arrets(self):
        def trajet(retard):
            j = "2026-12-28 "
            return train.lire_trajet({"departure": j + "10:51:00", "arrival": j + "11:11:00", "legs": [
                {"name": "P", "departure": j + "10:51:00", "type": "train", "dep_delay": retard,
                 "exit": {"name": "L", "arrival": j + "11:02:00", "arr_delay": retard}},
                {"name": "L", "departure": j + "11:02:00", "type": "walk", "runningtime": 300,
                 "exit": {"name": "Lg", "arrival": j + "11:07:00"}},
                {"name": "Lg", "departure": j + "11:09:00", "type": "tram", "exit": {"name": "F", "arrival": j + "11:11:00"}},
                {"name": "F"}]})
        self.assertEqual((trajet("+0")["rupture"], trajet("+0")["changements"]), (None, ["Lg"]))
        self.assertEqual((trajet("+0")["nom"], trajet("+0")["arret"], trajet("+0")["marche"]), ("train", "F", 0))
        self.assertEqual(trajet("+1")["rupture"][:2], ("menacee", "Lg"))

    def test_adresses(self):
        """Marche au debut et a la fin : heure de depart de la maison, dernier arret, minutes a pied."""
        j = "2026-12-28 "
        def legs(retard):
            return [{"name": "Chez moi", "departure": j + "06:38:00", "type": "walk", "runningtime": 420,
                     "exit": {"name": "A", "arrival": j + "06:45:00"}},
                    {"name": "A", "departure": j + "06:45:00", "type": "bus", "dep_delay": retard,
                     "exit": {"name": "F", "arrival": j + "07:00:00", "arr_delay": retard}},
                    {"name": "F", "departure": j + "07:00:00", "type": "walk", "runningtime": 120,
                     "exit": {"name": "Rue", "arrival": j + "07:02:00"}}, {"name": "Rue"}]
        def lire(retard):
            return train.lire_trajets({"connections": [
                {"departure": j + "06:38:00", "arrival": j + "07:02:00", "legs": legs(retard)},
                {"departure": j + "06:38:00", "arrival": j + "08:00:00", "legs": legs(retard)[:1] + [{"name": "Rue"}]}]})
        trajets = lire("+6")
        self.assertEqual(len(trajets), 1)  # tout a pied : ecarte
        self.assertEqual([trajets[0][c] for c in ("gare", "destination", "arret", "marche", "changements")],
                         ["Chez moi", "Rue", "F", 2, []])
        prevu = trajets[0]["depart"]
        self.assertEqual(train.phrase(train.situer(trajets, prevu), prevu),
                         "Votre trajet de 6 heures 38 a 6 minutes de retard. Départ à 6 heures 44.")
        self.assertTrue(train.situer(lire("X"), prevu)["supprime"])

    def test_mercredi_silencieux(self):
        mercredi = dt.date(2026, 12, 30)
        self.donnees = {"06:38": "+12"}
        self.a("05:51", mercredi, arret=True)
        self.a("05:55", mercredi)
        self.assertEqual((len(self.notifs), self.dits), (1, []))

    def test_sans_alarme_ou_autre_jour(self):
        self.donnees = {"06:38": "X"}
        self.a("05:41", dt.date(2026, 12, 31))
        self.reveil.config["reveils"][0]["sauf"] = ["2026-12-28"]
        self.a("05:41")
        self.assertEqual(self.notifs, [])

    def test_horaire_en_panne(self):
        self.donnees = None
        self.a("05:41")
        self.a("05:52", arret=True)
        self.assertEqual((self.notifs, self.alarmes()), ([], "28 05:50"))

    def test_reglages(self):
        self.maintenant = SAMEDI
        alarme = self.reveil.config["reveils"][0]
        train.verifier(alarme)
        for faux in ({"gare": ""}, {"destination": " "}, {"heure": "6h38"}, {"heure": "05:50"}):
            with self.assertRaises(ValueError):
                train.verifier({**alarme, "train": {**alarme["train"], **faux}})
        with self.assertRaises(ValueError):
            self.reveil.enregistrer({"reveils": [{**alarme, "routine_sauf": ["mercredi"]}]})

    def test_deux_trains(self):
        self.reveil.config["reveils"][1]["train"] = {"gare": "A", "destination": "B", "heure": "07:09"}
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.assertEqual(len(self.reveil.f.train.trajets_du_jour(self.LUNDI)), 2)
        self.assertEqual(self.alarmes(), "28 06:21")
        self.assertEqual(len(self.notifs), 1)

    def test_vacances(self):
        with open(os.path.join(self.dossier, "vacances.ics"), "w", encoding="utf-8") as handle:
            handle.write("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261224\r\n"
                         "DTEND;VALUE=DATE:20270111\r\nSUMMARY:Vacances d'hiver - Reprise\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        alarme = self.reveil.config["reveils"][0]
        self.assertEqual(self.alarmes(), "28 05:50")  # case non cochee
        alarme["hors_vacances"] = True
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.assertEqual((self.notifs, self.reveil.f.train.trajets_du_jour(self.LUNDI)), ([], {}))
        self.assertEqual(self.alarmes(dt.date(2027, 1, 10)), "11 05:50")
        self.assertEqual(self.reveil.f.vacances.etat(dt.datetime(2026, 12, 28).timestamp())["vacances"], [["2026-12-24", "2027-01-11", "Vacances d'hiver"]])

    def test_jour_sans_routine(self):
        lancees = []
        self.remplacer(matin, "lancer", lambda f, routine, *a: lancees.append(routine["id"]))
        for jour in (30, 29):  # mercredi, puis mardi
            self.maintenant = dt.datetime(2026, 12, jour, 5, 51).timestamp()
            self.reveil.envoyees = self.reveil.calculer(self.maintenant - 300)
            self.reveil.f.matin.alarme_arretee()
            self.assertEqual(lancees, [] if jour == 30 else ["a"])

    def test_par_la_voix(self):
        ajoutees = []
        self.reveil.enregistrer = lambda config: ajoutees.append(config["reveils"][-1])
        self.maintenant = SAMEDI
        dit = self.reveil.f.voix.comprendre("réveille-moi demain à 5h50 pour mon train", SAMEDI)
        self.assertEqual(ajoutees[0].get("train", {}).get("heure"), "06:38", dit)
        self.reveil.f.voix.comprendre("réveille-moi demain à 6h pour le train de 7h09", SAMEDI)
        self.assertEqual((ajoutees[1]["heure"], ajoutees[1]["train"]["heure"]), ("06:00", "07:09"))
        self.reveil.f.voix.comprendre("réveille-moi demain à 6h", SAMEDI)
        self.assertNotIn("train", ajoutees[2])


class Voiture(Essai):
    """Matin simule : alarme a 6 h, depart a 7 h, 30 minutes de route d'habitude."""
    LUNDI = dt.date(2026, 12, 28)

    def setUp(self):
        super().setUp()
        self.a_l_heure()
        self.maintenant = SAMEDI
        self.regle = {"nom": "v", "heure": "06:00", "jours": ["lun", "mar", "mer"], "routine": "a", "routine_sauf": ["mer"],
                       "voiture": {"gare": "Ici", "destination": "La-bas", "heure": "07:00"}}
        self.reveil.config = {"routines": [ALEX], "reveils": [self.regle]}
        self.notifs, self.dits, self.demandes, self.duree, self.arret = [], [], [], 30, None
        self.reveil.prevenir = lambda titre, texte, discret=False, sujet="": self.notifs.append(
            (titre, texte, discret))
        self.reveil.connecte = lambda: True
        self.reveil.envoyer = lambda auto=False: None
        self.remplacer(voiture, "lancer", lambda f, *a: self.dits.append(a[0]))
        self.reveil.leve_depuis = lambda sonnerie: (
            self.maintenant - self.arret if self.arret and self.arret >= sonnerie else -1)

        def itineraire(trajet, instant=None, secret="", region="", heure_locale=""):
            self.demandes.append(instant)
            if self.duree is None:
                raise OSError("panne")
            habituel = instant and instant > self.maintenant + 3 * 86400
            return {"minutes": 30 if habituel else self.duree, "km": 25, "via": "A9", "douteux": []}
        self.remplacer(voiture, "itineraire", itineraire)

    def a(self, heure, duree=30, jour=None, arret=False):
        self.maintenant = dt.datetime.combine(jour or self.LUNDI, dt.time.fromisoformat(heure)).timestamp()
        self.duree = duree
        if arret:
            self.arret = self.maintenant
        self.reveil.f.voiture.passer(self.maintenant)

    def alarme(self, jour=None):
        debut = dt.datetime.combine(jour or self.LUNDI, dt.time(3)).timestamp()
        liste = self.reveil.calculer(debut)
        return dt.datetime.fromtimestamp(liste[0].instant).strftime("%d %H:%M")

    def test_route_normale(self):
        for heure in ("04:50", "05:06", "05:30", "06:05", "06:40", "07:01"):
            self.a(heure, 38)
        self.assertEqual((self.notifs, self.dits, self.alarme()), ([], [], "28 06:00"))
        self.assertEqual(len(self.demandes), 5)  # ni trop tot, ni apres le depart ; une seule reference
        semaine = dt.datetime.combine(self.LUNDI + dt.timedelta(days=7), dt.time(7)).timestamp()
        self.assertEqual(self.demandes[0], semaine)

    def test_bouchon_confirme(self):
        self.a("05:06")
        self.a("05:12", 55)
        self.assertEqual((self.notifs, self.alarme()), ([], "28 06:00"))  # une seule lecture ne suffit pas
        self.a("05:13", 52)
        self.assertEqual(self.alarme(), "28 05:38")
        self.assertEqual(self.notifs, [("Route : 22 min de plus que d'habitude",
                                        "Départ conseillé à 6 h 38 (trajet : 52 min). Réveil à 5 h 38.", True)])
        self.a("05:39", 52, arret=True)
        self.a("05:45", 53)
        self.assertEqual(len(self.notifs), 1)
        self.assertEqual(self.dits, ["Attention, comptez 23 minutes de plus que d'habitude sur la route. "
                                     "Départ conseillé à 6 heures 37."])

    def test_erreur_isolee(self):
        self.a("05:06")
        self.a("05:12", 95)
        self.a("05:13")
        self.a("05:19")
        self.assertEqual((self.notifs, self.alarme()), ([], "28 06:00"))

    def test_plafond_et_retour(self):
        self.a("05:06", 130)
        self.a("05:07", 130)
        self.assertEqual(self.alarme(), "28 05:15")
        self.a("05:13", 32)
        self.assertEqual(self.alarme(), "28 05:15")  # a confirmer aussi dans ce sens
        self.a("05:14", 32)
        self.assertEqual(self.alarme(), "28 06:00")
        self.assertEqual(self.notifs[-1][0], "Route dégagée")

    def test_trop_tard_pour_tout_avancer(self):
        self.a("05:45")
        self.a("05:50", 60)
        self.a("05:51", 60)
        self.assertEqual(self.alarme(), "28 05:52")

    def test_apres_la_sonnerie(self):
        self.a("05:50")
        self.a("06:01", arret=True)
        self.a("06:10", 48)
        self.a("06:11", 48)
        self.assertEqual((self.alarme(), self.notifs[0][0], self.notifs[0][2]),
                         ("28 06:00", "Route : 18 min de plus que d'habitude", False))
        self.assertEqual(len(self.dits), 1)
        self.a("06:20", 31)
        self.a("06:21", 31)
        self.assertEqual(self.notifs[1][0], "Route dégagée")

    def test_voix_attend_aussi_la_deuxieme_lecture(self):
        self.a("05:50")
        self.a("06:01", 37, arret=True)
        next(iter(self.reveil.f.voiture.etats.values())).voix = 7  # dit par l'annonce, trop peu pour le telephone
        self.a("06:07", 30)
        self.assertEqual(self.dits, [])
        self.a("06:08", 30)
        self.assertEqual(self.dits, ["La route est normale, comptez 30 minutes."])

    def test_mercredi_silencieux(self):
        jour = dt.date(2026, 12, 30)
        self.a("06:01", 50, jour, arret=True)
        self.a("06:03", 50, jour)
        self.assertEqual((len(self.notifs), self.dits), (1, []))

    def test_panne_et_autre_jour(self):
        self.a("05:10", None)
        self.a("05:20", None)
        self.a("05:20", 90, dt.date(2026, 12, 31))
        self.assertEqual((self.notifs, self.alarme()), ([], "28 06:00"))

    def test_avancee_reconnue_et_meteo_d_abord(self):
        self.regle["condition"] = {"si": "neige", "effet": 30}
        self.reveil.config["annonce"] = {"lieu": {"nom": "Ici"}}
        vues = []
        self.remplacer(meteo, "evaluer", lambda *a: vues.append(a) or (False, ""))
        self.maintenant = dt.datetime(2026, 12, 28, 5, 5, 30).timestamp()
        self.reveil.f.meteo.passer(self.maintenant)
        self.assertEqual(len(vues), 1)  # decide avant toute avance possible
        self.a("05:06", 50)
        self.a("05:07", 50)
        premiere = self.reveil.calculer(self.maintenant)[0]
        self.assertEqual((premiere.instant - premiere.normal, premiere.nom), (-1200, "v"))

    def test_reglages(self):
        voiture.verifier(self.regle)
        for faux in ({"gare": ""}, {"destination": " "}, {"heure": ""}, {"heure": "05:50"}):
            with self.assertRaises(ValueError):
                voiture.verifier({**self.regle, "voiture": {**self.regle["voiture"], **faux}})
        with self.assertRaises(ValueError):
            voiture.verifier({**self.regle, "train": {"gare": "A"}})

    def test_pays(self):
        """Le calendrier des vacances d'abord, puis le fuseau horaire."""
        for region, fuseau, code in (("", "Europe/Zurich", "CH"), ("", "Europe/Paris", "FR"),
                                     ("vaud", "Europe/Paris", "CH"), ("france-b", "Europe/Zurich", "FR")):
            self.assertEqual(voiture.pays(region, fuseau), {"languageCode": f"fr-{code}", "regionCode": code})

    def test_reponse_de_google(self):
        lu = voiture.lire_reponse({
            "routes": [{"duration": "1834s", "distanceMeters": 24800, "description": "A9"}],
            "geocodingResults": {"origin": {"placeId": "x"}, "destination": {"partialMatch": True}}})
        self.assertEqual((round(lu["minutes"]), lu["km"], lu["via"], lu["douteux"]), (31, 25, "A9", ["destination"]))
        with self.assertRaises(ValueError):
            voiture.lire_reponse({})

    def test_par_la_voix(self):
        self.maintenant = dt.datetime(2026, 12, 28, 5, 0).timestamp()
        self.duree = 41
        self.assertEqual(self.reveil.f.voix.comprendre("est-ce qu'il y a des bouchons", self.maintenant),
                         ("En partant maintenant, comptez 41 minutes de route.", None, None))
        self.assertEqual(self.demandes, [None])
        self.regle.update(jours=["lun"])
        self.maintenant = dt.datetime(2026, 12, 28, 7, 2).timestamp()  # parti avec deux minutes de retard
        self.reveil.f.voiture.trajets_du_jour = lambda jour: (
            {} if jour != self.LUNDI else {(jour, "Ici", "La-bas", "07:00"): (self.regle["voiture"], [])})
        self.assertIn("41 minutes", self.reveil.f.voiture.repondre(self.maintenant))


if __name__ == "__main__":
    unittest.main()
