#!/usr/bin/env python3
# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Tests sans reveil ni Internet : python3 test_bonjour.py"""
import datetime as dt
import io
import json
import os
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

DOSSIER = tempfile.TemporaryDirectory()
os.environ["REVEILS_JSON"] = os.path.join(DOSSIER.name, "reveils.json")

import bonjour_affichage
import bonjour_alarmes as serveur
import bonjour_maison
import bonjour_radio
import bonjour_train
import bonjour_voiture
import bonjour_vacances
import bonjour_voix
import bonjour_web

serveur.base.JOURNAL = os.devnull
bonjour_radio.adresse_locale = lambda: "127.0.0.1"
SAMEDI = dt.datetime(2026, 12, 26, 18, 30).timestamp()  # samedi soir
SEMAINE = {"nom": "s", "heure": "07:20", "jours": ["lun", "mar", "mer", "jeu", "ven"]}


def instants(reveil, decisions=None):
    return [dt.datetime.fromtimestamp(a["timestamp"]).strftime("%d %H:%M")
            for a in serveur.calculer({"reveils": [reveil]}, SAMEDI, decisions)]


class Alarmes(unittest.TestCase):
    def test_semaine(self):
        self.assertEqual(instants(SEMAINE)[:2], ["28 07:20", "29 07:20"])

    def test_date_annulee(self):
        self.assertEqual(instants({**SEMAINE, "sauf": ["2026-12-28"]})[0], "29 07:20")

    def test_desactivee_ou_passee(self):
        self.assertEqual(instants({**SEMAINE, "actif": False}), [])
        self.assertEqual(instants({"nom": "d", "heure": "18:00", "date": "2026-12-26"}), [])

    def test_meteo(self):
        reveil = {**SEMAINE, "condition": {"si": "neige", "effet": -30}}
        normal = int(dt.datetime(2026, 12, 28, 7, 20).timestamp())
        cle = serveur.cle_decision(reveil, normal)
        self.assertEqual(instants(reveil, {cle: {"remplie": True}})[0], "28 06:50")
        self.assertEqual(instants(reveil, {cle: {"remplie": False}})[0], "28 07:20")

    def test_noms_de_la_page(self):
        for nom in ("bonjour.lan", "bonjour.local:8080", "10.0.0.2:8080", "reveil"):
            self.assertTrue(bonjour_web.nom_permis(nom), nom)
        for nom in ("exemple.com", "bonjour.lan.exemple.com", "10.0.0.2.exemple.com", ""):
            self.assertFalse(bonjour_web.nom_permis(nom), nom)
        bonjour_web.NOMS.add("bonjour.exemple.com")
        self.addCleanup(bonjour_web.NOMS.clear)
        self.assertTrue(bonjour_web.nom_permis("Bonjour.exemple.com:8080"))
        for nom in ("exemple.com", "x.bonjour.exemple.com", "bonjour.exemple.com.pirate.net"):
            self.assertFalse(bonjour_web.nom_permis(nom), nom)

    def test_capacites(self):
        """Ce serveur annonce ce qu'il sait faire ; la notification seulement avec Home Assistant."""
        reveils = serveur.Reveils()
        reveils.maison.jeton = ""
        self.assertNotIn("telephone", reveils.etat()["capacites"])
        reveils.maison.jeton = "x"
        self.assertLessEqual({"train", "voiture", "vacances", "silence", "telephone"}, set(reveils.etat()["capacites"]))

    def test_reglages_refuses(self):
        reveils = serveur.Reveils()
        for faux in ({**SEMAINE, "jours": []}, {**SEMAINE, "heure": "25:00"}, {**SEMAINE, "son": 9}):
            with self.assertRaises(ValueError):
                reveils.enregistrer_config({"reveils": [faux]})


class Demarrage(unittest.TestCase):
    """Un fichier de reglages abime ou absent ne doit jamais effacer les alarmes gardees par le reveil."""

    def setUp(self):
        self.nettoyer()
        self.addCleanup(self.nettoyer)

    def nettoyer(self):
        for fin in ("", ".bon", ".illisible", ".tmp"):
            if os.path.exists(serveur.FICHIER + fin):
                os.remove(serveur.FICHIER + fin)
        if os.path.exists(serveur.ENVOYEES):
            os.remove(serveur.ENVOYEES)

    def ecrire(self, texte, fin=""):
        with open(serveur.FICHIER + fin, "w", encoding="utf-8") as handle:
            handle.write(texte)

    def demarrer(self):
        """Un serveur neuf, puis la connexion du reveil : ce que celui-ci recoit."""
        reveils, recus = serveur.Reveils(), []
        reveils.lancer = lambda *a, **k: None
        reveils.relire()
        reveils.enregistrer(types.SimpleNamespace(repondre=recus.append))
        return reveils, [(m["action"], len(m["alarms"])) for m in recus]

    BON = json.dumps({"reveils": [{**SEMAINE, "jours": serveur.JOURS}]})

    def test_copie_reprise(self):
        self.ecrire(self.BON)
        normal = self.demarrer()[1]
        self.assertEqual(normal, [(serveur.REMPLACER, 7)])
        self.ecrire(self.BON[:40])
        reveils, recus = self.demarrer()
        self.assertEqual((recus, reveils.config), (normal, json.loads(self.BON)))
        with open(serveur.FICHIER + ".illisible", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), self.BON[:40])
        os.remove(serveur.FICHIER)
        self.assertEqual(self.demarrer()[1], normal)
        reveils.enregistrer_config({"reveils": [SEMAINE]})  # la page repare le fichier
        self.assertEqual(self.demarrer()[0].config, {"reveils": [SEMAINE]})

    def test_sans_copie_rien_n_est_efface(self):
        for texte in ("", self.BON[:40], None):
            self.nettoyer()
            if texte is not None:
                self.ecrire(texte)
                self.ecrire("{", ".bon")
            reveils, recus = self.demarrer()
            self.assertEqual(recus, [])
            reveils.extra.append(serveur.alarme("essai-1", int(time.time()) + 60))
            recus = []
            reveils.session.repondre = recus.append
            reveils.envoyer()
            reveils.envoyer()
            self.assertEqual([(m["action"], len(m["alarms"])) for m in recus], [(serveur.AJOUTER, 1)])
            self.assertFalse(reveils.relire())
            self.ecrire(self.BON)  # repare a la main : tout repart sans redemarrer
            self.assertTrue(reveils.relire())

    def test_abime_en_marche(self):
        self.ecrire(self.BON)
        reveils, _ = self.demarrer()
        self.ecrire("{")
        self.assertFalse(reveils.relire())
        self.assertEqual(reveils.config, json.loads(self.BON))
        with open(serveur.FICHIER + ".bon", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), self.BON)


class Voix(unittest.TestCase):
    def setUp(self):
        self.reveils = serveur.Reveils()
        self.reveils.lancer = lambda *a: None
        self.appels = []
        self.reveils.jouer_radio = lambda station=None, *a: self.appels.append(station)
        self.reveils.jouer_journal = lambda: self.appels.append("journal")

    def dire(self, phrase):
        texte, _, ensuite = bonjour_voix.traiter(phrase, self.reveils, SAMEDI)
        if ensuite:
            ensuite()
        return texte

    def test_alarme(self):
        for phrase, attendu in (("réveille-moi demain à 6h45", ("06:45", "2026-12-27")),
                                ("réveille-moi lundi à sept heures et demie", ("07:30", "2026-12-28")),
                                ("réveille-moi dans 20 minutes", ("18:50", "2026-12-26"))):
            champs, _ = bonjour_voix.preparer_alarme(bonjour_voix.simplifier(phrase), SAMEDI)
            self.assertEqual((champs["heure"], champs["date"]), attendu, phrase)

    def test_ecoute(self):
        for phrase in ("mets France Culture", "mets Radio Nova", "mets le journal", "mets France Info"):
            self.dire(phrase)
        self.assertEqual(self.appels, ["franceculture", "nova", "journal", "franceinfo"])

    def test_silence(self):
        self.assertEqual(self.dire("stop"), "")
        for phrase in ("tais-toi", "ferme-la", "ta g*****"):
            self.assertIn(self.dire(phrase), bonjour_voix.REPLIQUES["impoli"])
        self.assertEqual(self.dire("ferme la radio"), "")


class Lecture(unittest.TestCase):
    def test_reprise_du_fichier(self):
        """Le reveil redemande le son a chaque changement de volume : on reprend, sans recommencer."""
        radio = bonjour_radio.Radio(lambda *a: None)
        radio.port = 1
        audio = bytes(range(256)) * 400
        fichier = {"titre": "Test", "audio": audio, "duree": 60, "entendu": 30}
        radio.ouvrir(bonjour_radio.JOURNAL, 1, fichier)
        sortie = io.BytesIO()
        fil = threading.Thread(target=radio.relayer, args=(radio.numero, sortie))
        fil.start()
        time.sleep(0.3)
        radio.fermer()
        fil.join(3)
        self.assertFalse(fil.is_alive())
        self.assertTrue(sortie.getvalue().startswith(audio[len(audio) // 2:][:1000]))


class Volume(unittest.TestCase):
    def setUp(self):
        self.reveils, self.recus = serveur.Reveils(), []
        self.reveils.lancer = lambda fonction, *a: fonction(*a)
        self.reveils.regler_volume = self.recus.append
        self.connecter()

    def connecter(self):
        self.reveils.session = types.SimpleNamespace(vu=time.time(), repondre=lambda m: None)

    def prevoir(self, *delais):
        self.reveils.envoyees = [{"id": f"a{d}", "timestamp": time.time() + d} for d in delais]

    def test_une_fois_avant_chaque_alarme(self):
        for delais, attendu in (((200,), []), ((110, 5000), [4]), ((5,), [])):
            self.recus.clear()
            self.prevoir(*delais)
            self.reveils.surveiller_volume()
            self.reveils.surveiller_volume()
            self.assertEqual(self.recus, attendu, delais)

    def test_recommence_apres_une_coupure(self):
        self.prevoir(110)

        def couper(niveau):
            self.recus.append(niveau)
            self.reveils.session = None
        self.reveils.regler_volume = couper
        self.reveils.surveiller_volume()
        self.reveils.surveiller_volume()  # hors connexion : rien
        self.assertEqual(self.recus, [4])
        self.reveils.regler_volume = self.recus.append
        self.connecter()
        self.reveils.surveiller_volume()
        self.reveils.surveiller_volume()
        self.assertEqual(self.recus, [4, 4])

    def test_attend_la_radio_la_parole_et_la_sonnerie(self):
        self.prevoir(110)
        self.reveils.radio.station = "nova"
        self.reveils.surveiller_volume()
        self.reveils.radio.station = None
        with self.reveils.verrou_son:
            self.reveils.surveiller_volume()
        self.prevoir(-60, 110)  # une alarme vient de sonner
        self.reveils.surveiller_volume()
        self.assertEqual(self.recus, [])
        self.prevoir(110)
        self.reveils.surveiller_volume()
        self.assertEqual(self.recus, [4])


class Surprises(unittest.TestCase):
    def test_commandes(self):
        for phrase, action, reponse in (("C'est une bonne situation, ça, scribe ?", 42001, "fait"),
                                        ("Otis", 42001, "fait"), ("Bonjour HAL", 42000, "fait"),
                                        ("blabla", 42000, "pas compris")):
            reveils, recus = serveur.Reveils(), []
            reveils.session = type("S", (), {"repondre": lambda s, m: recus.append(m["action"])})()
            reveils.patienter = lambda *a: True
            reveils.regler_volume = recus.append
            reveils.ecouter(phrase)
            niveau = 2  # voix et radio
            self.assertEqual((recus, reveils.voix["reponse"]), ([niveau, action, 4], reponse), phrase)


class Affichage(unittest.TestCase):
    ECRAN = {"jour": 90, "nuit": 3, "debut": "22:00", "fin": "07:00", "fin_weekend": "08:00"}

    def suivre(self, reveils, *moments, **ecran):
        """Cadran (1 aiguilles, 2 chiffres) a chaque moment, « jour heure » de decembre 2026."""
        serveur_ = serveur.Reveils()
        serveur_.config = {"reveils": reveils, "affichage": {**self.ECRAN, **ecran}}
        vus = []
        for moment in moments:
            instant = dt.datetime.strptime("2026-12-" + moment, "%Y-%m-%d %H:%M:%S").timestamp()
            message = bonjour_affichage.message(serveur_.config, serveur_.nuit(instant))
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
        with open(bonjour_vacances.FICHIER, "w", encoding="utf-8") as handle:
            handle.write("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261224\r\n"
                         "DTEND;VALUE=DATE:20261229\r\nSUMMARY:Vacances d'hiver\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        self.addCleanup(os.remove, bonjour_vacances.FICHIER)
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
        serveur_ = serveur.Reveils()
        serveur_.config = {"reveils": reveils, "affichage": self.ECRAN}
        matin = dt.datetime(2026, 12, 27, 8, 0).timestamp()
        self.assertFalse(serveur_.nuit(matin))
        reveils.append({"nom": "m", "heure": "10:00", "date": "2026-12-27"})
        self.assertFalse(serveur_.nuit(matin + 60))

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


class Maison(unittest.TestCase):
    def setUp(self):
        FausseMaison.etats = {
            "climate.b": {"state": "off", "attributes": {"temperature": 19, "current_temperature": 17}},
            "switch.s": {"state": "on"}, "switch.c": {"state": "off"}}
        FausseMaison.appels, FausseMaison.sourd = [], False
        ha = HTTPServer(("127.0.0.1", 0), FausseMaison)
        threading.Thread(target=ha.serve_forever, daemon=True).start()
        self.addCleanup(ha.server_close)
        self.addCleanup(ha.shutdown)
        bonjour_maison.ecrire("maison.json", {
            "modele": "essai", "home_assistant": f"http://127.0.0.1:{ha.server_port}", "appareils": [
                {"id": "chauffage", "nom": "le chauffage", "entite": "climate.b", "min": 5, "max": 23,
                 "arret_minutes": 120, "mots": ["chauffage"]},
                {"id": "salon", "nom": "la prise du salon", "entite": "switch.s", "mots": ["prise", "prises"]},
                {"id": "cuisine", "nom": "la prise de la cuisine", "entite": "switch.c", "mots": ["prises"]}]})
        bonjour_maison.ecrire("maison_cles.json", {"home_assistant": "j", "claude": "c"})
        for nom in ("maison.json", "maison_cles.json", "maison_minuteries.json"):
            self.addCleanup(lambda n=nom: os.path.exists(os.path.join(DOSSIER.name, n))
                            and os.remove(os.path.join(DOSSIER.name, n)))
        self.maison = bonjour_maison.Maison(lambda *a: None)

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
        relue = bonjour_maison.Maison(lambda *a: None)  # apres un redemarrage du serveur
        self.assertEqual(len(relue.minuteries), 1)
        relue.executer_minuteries(time.time() + 119 * 60)
        self.assertEqual(self.etat("climate.b"), "heat")
        relue.executer_minuteries(time.time() + 121 * 60)
        self.assertEqual((self.etat("climate.b"), relue.minuteries), ("off", []))

    def test_arret_programme_sans_cle_d_ia(self):
        """Seul le jeton de Home Assistant est necessaire pour executer ce qui est deja programme."""
        self.demander("actions", {"appareil": "chauffage", "action": "regler", "valeur": 21})
        bonjour_maison.ecrire("maison_cles.json", {"home_assistant": "j"})
        reglages = bonjour_maison.lire("maison.json", {})
        bonjour_maison.ecrire("maison.json", {**reglages, "modele": ""})
        relue = bonjour_maison.Maison(lambda *a: None)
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
            with self.assertRaises(bonjour_maison.Refus):
                self.demander("actions", {"appareil": "salon", "action": "eteindre"}, mauvais)
        with self.assertRaises(bonjour_maison.Refus):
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
        dormir, bonjour_maison.time = bonjour_maison.time, types.SimpleNamespace(
            time=time.time, sleep=lambda s: None, strftime=time.strftime, localtime=time.localtime)
        self.addCleanup(setattr, bonjour_maison, "time", dormir)
        dit = self.demander("actions", {"appareil": "salon", "action": "eteindre"})
        self.assertIn("sans confirmation", dit)

    def test_aiguillage(self):
        reveils = serveur.Reveils()
        recu = []
        reveils.demander_maison, reveils.arreter_radio = recu.append, lambda *a, **k: recu.append("arret")
        for phrase, attendu in (("éteins les prises du salon", None), ("éteins", "arret"),
                                ("éteins la radio", "arret"), ("programme le chauffage à 7 heures", None),
                                ("une phrase inconnue", None)):
            recu.clear()
            ensuite = bonjour_voix.traiter(phrase, reveils, SAMEDI)[2]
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
        self.addCleanup(os.remove, os.path.join(DOSSIER.name, "maison_phrases.json"))
        regler = {"appareil": "chauffage", "action": "regler", "valeur": 22}
        appels = [self.dire("Mets le chauffage à vingt-deux", regler, phrase=p) for p in
                  ("Vingt-deux, c'est noté.", "Il fait 17, je passe à 22.", "Cap sur 22.", "jamais dite")]
        self.assertEqual(appels, [1, 1, 1, 0])
        self.assertRegex(self.dit, "^(Vingt-deux, c'est noté|Cap sur 22)")  # pas celle qui cite 17
        FausseMaison.etats["climate.b"]["state"] = "off"
        self.maison = bonjour_maison.Maison(lambda *a: None)  # apres un redemarrage
        self.assertEqual(self.dire("mets le chauffage à 22 !"), 0)
        self.assertEqual(self.etat("climate.b"), "heat")
        self.assertEqual(self.dire("mets le chauffage à 21", {**regler, "valeur": 21}), 1)
        self.assertEqual(self.maison.phrases_connues(), [["mets le chauffage a 22", "Mets le chauffage à vingt-deux", "régler le chauffage à 22"]])
        self.maison.oublier_phrase("mets le chauffage a 22")
        self.assertEqual(self.dire("mets le chauffage à 22", regler), 1)

    def test_phrase_apprise_puis_limite_changee(self):
        self.addCleanup(os.remove, os.path.join(DOSSIER.name, "maison_phrases.json"))
        for _ in range(3):
            self.dire("allume la prise du salon", {"appareil": "salon", "action": "allumer"})
        self.assertEqual(self.dire("allume la prise du salon"), 0)
        reglages = bonjour_maison.lire("maison.json", {})
        reglages["appareils"].pop()
        bonjour_maison.ecrire("maison.json", reglages)
        self.assertEqual(bonjour_maison.Maison(lambda *a: None).phrases_connues(), [])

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
        for phrase, statut, attendues, _ in bonjour_maison.ESSAIS:
            choix = self.maison.simple(bonjour_voix.simplifier(phrase))
            if choix:
                compris.add(phrase)
                if statut == "impossible":  # hors limites : refuse au moment d'agir, comme avec l'IA
                    with self.assertRaises(bonjour_maison.Refus):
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
            self.assertIsNone(self.maison.simple(bonjour_voix.simplifier(phrase)), phrase)
        for phrase, valeur in (("mets le chauffage à vingt-deux degrés s'il te plaît", 22),
                               ("Règle le chauffage du bureau sur 21 °C", 21)):
            self.assertEqual(self.maison.simple(bonjour_voix.simplifier(phrase))["actions"][0]["valeur"], valeur)

    def test_simple_sans_ia(self):
        self.maison.interroger = None  # un appel ferait echouer le test
        self.assertIn("la prise du salon", self.maison.demander("Éteins la prise du salon"))
        self.assertEqual(self.etat("switch.s"), "off")
        with self.assertRaises(bonjour_maison.Refus):
            self.maison.demander("mets le chauffage à 40 degrés")

    def test_suite_d_un_ordre(self):
        """« Eteins-le » juste apres un ordre pour la maison ; sinon, c'est la radio."""
        reveils = serveur.Reveils()
        recu = []
        reveils.demander_maison, reveils.arreter_radio = recu.append, lambda *a, **k: recu.append("arret")

        def dire(phrase):
            recu.clear()
            ensuite = bonjour_voix.traiter(phrase, reveils, time.time())[2]
            if ensuite:
                ensuite()
            return recu[0]
        self.assertEqual(dire("éteins-le"), "arret")
        reveils.maison.precedent = (time.time() - 20, "allume le chauffage", "C'est fait.")
        for phrase in ("éteins-le", "et maintenant, éteins-la", "coupe-les s'il te plaît", "arrête-le"):
            self.assertEqual(dire(phrase), phrase)
        for phrase in ("éteins", "stop", "arrête", "éteins la radio", "coupe le son"):
            self.assertEqual(dire(phrase), "arret", phrase)
        reveils.maison.precedent = (time.time() - 200, "allume le chauffage", "C'est fait.")
        self.assertEqual(dire("éteins-le"), "arret")

    def test_mesure_d_une_piece(self):
        self.maison.appareils["chauffage"]["nom"] = "le chauffage du bureau"
        for phrase, attendu in (("quelle température il fait au bureau ?", True),
                                ("est-ce qu'il fait froid dans le bureau", True),
                                ("quelle température fait-il", False), ("quel temps fait-il demain", False),
                                ("il fait froid dans la cuisine", False)):
            self.assertEqual(self.maison.concerne(bonjour_voix.simplifier(phrase)), attendu, phrase)

    def test_schema(self):
        choix = bonjour_maison.schema(list(self.maison.appareils.values()))
        self.assertEqual(choix["properties"]["actions"]["items"]["properties"]["appareil"]["enum"],
                         ["chauffage", "salon", "cuisine"])


class Sessions(unittest.TestCase):
    def test_anciennes_oubliees(self):
        base = serveur.base
        self.addCleanup(base.SESSIONS.clear)
        toutes = []
        for _ in range(12):
            toutes.append(base.Session())
            base.ouvrir(toutes[-1])
        self.assertEqual(list(base.SESSIONS.values()), toutes[-base.SESSIONS_MAX:])


class Vacances(unittest.TestCase):
    """Le calendrier officiel est simule : une page, un lien, un fichier."""
    JOUR = dt.datetime(2026, 12, 28, 12).timestamp()
    ANNEE = [("20261224", "20270111", "Vacances d'hiver"), ("20270206", "20270215", "Relâches"),
             ("20270326", "20270412", "Vacances de Pâques"), ("20270703", "20270823", "Vacances d'été"),
             ("20270823", "20270824", "Rentrée scolaire"), ("20271009", "20271025", "Vacances d'automne"),
             ("20270118", "20270123", "Semaine scolaire 19 - 3 semaines avant les vacances")]

    def setUp(self):
        self.messages, self.pages = [], {}
        self.addCleanup(setattr, bonjour_vacances, "telecharger", bonjour_vacances.telecharger)
        bonjour_vacances.telecharger = lambda adresse: self.pages[adresse]
        self.addCleanup(lambda: [os.remove(f) for f in (bonjour_vacances.FICHIER, bonjour_vacances.SUIVI)
                                 if os.path.exists(f)])
        self.publier(self.ANNEE)

    def publier(self, periodes, hote="https://www.vd.ch"):
        self.pages = {bonjour_vacances.SITE: '<a href="/x/toutes-les-vacances-2031">',
                      "https://www.vd.ch/x/toutes-les-vacances-2031": f'<a href="{hote}/f/v.ics">',
                      f"{hote}/f/v.ics": "BEGIN:VCALENDAR\r\n" + "".join(
                          f"BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:{d}\r\nDTEND;VALUE=DATE:{f}\r\n"
                          f"SUMMARY:{nom}\r\nEND:VEVENT\r\n" for d, f, nom in periodes) + "END:VCALENDAR\r\n"}

    def actualiser(self):
        self.messages.clear()
        bonjour_vacances.actualiser(self.JOUR, lambda *a: None, lambda *a: self.messages.append(a))

    def test_jours_d_ecole(self):
        self.actualiser()
        self.assertTrue(bonjour_vacances.conge(dt.date(2027, 1, 8)))
        for jour in (dt.date(2027, 1, 11), dt.date(2027, 1, 20), dt.date(2027, 8, 23)):
            self.assertFalse(bonjour_vacances.conge(jour), jour)

    def test_date_changee(self):
        self.actualiser()
        self.actualiser()
        self.assertEqual([m for m in self.messages if "modifiées" in m[0]], [])
        self.publier([("20270208", "20270216", "Relâches") if p[2] == "Relâches" else p for p in self.ANNEE])
        self.actualiser()
        self.assertEqual(self.messages, [("Vacances scolaires : dates modifiées", "Nouveaux congés : 15.02.2027.")])
        self.assertTrue(bonjour_vacances.conge(dt.date(2027, 2, 15)))

    FRANCE = [("20261219", "20270104", "Vacances de Noël"), ("20270213", "20270301", "Vacances d'Hiver"),
              ("20270410", "20270426", "Vacances de Printemps"), ("20270507", "20270507", "Pont de l'Ascension"),
              ("20270703", "20270902", "Vacances d'Été"), ("20270703", "20270703", "Début des Vacances d'Été"),
              ("20271023", "20271108", "Vacances de la Toussaint"), ("20271218", "20280103", "Vacances de Noël")]

    def test_region(self):
        def choisir(region):
            bonjour_vacances.choisir(region, self.JOUR, lambda *a: None)
        self.assertEqual(bonjour_vacances.region(), "")
        choisir("vaud")
        self.assertTrue(bonjour_vacances.conge(dt.date(2027, 1, 8)))
        with self.assertRaises(ValueError):
            choisir("mars")
        zone = bonjour_vacances.FRANCE.format("B")
        self.publier(self.FRANCE)
        self.pages[zone] = "rien"
        with self.assertRaises(ConnectionError):  # refuse : l'ancien calendrier reste
            choisir("france-b")
        self.assertEqual((bonjour_vacances.region(), bonjour_vacances.conge(dt.date(2027, 1, 8))), ("vaud", True))
        self.pages = {zone: self.pages["https://www.vd.ch/f/v.ics"]}
        choisir("france-b")
        self.assertEqual([bonjour_vacances.conge(dt.date(2027, m, j)) for m, j in ((1, 1), (1, 8), (5, 7), (5, 8))],
                         [True, False, True, False])
        self.actualiser()  # la suite vient de la meme zone, sans alerte
        self.assertEqual((bonjour_vacances.region(), self.messages), ("france-b", []))
        choisir("")
        self.assertEqual((bonjour_vacances.region(), bonjour_vacances.periodes()), ("", []))

    def test_calendrier_douteux(self):
        self.actualiser()
        avant = bonjour_vacances.periodes()
        for faux in ([], self.ANNEE[:2], self.ANNEE + [("20270301", "20270601", "Vacances")]):
            self.publier(faux)
            with self.assertRaises(ValueError):
                self.actualiser()
        self.publier(self.ANNEE[1:], hote="https://ailleurs.example")
        with self.assertRaises(ValueError):
            self.actualiser()
        self.assertEqual((bonjour_vacances.periodes(), self.messages), (avant, []))

    def test_fin_du_calendrier(self):
        self.JOUR = dt.datetime(2027, 5, 1).timestamp()
        self.publier(self.ANNEE + [("20270501", "20270502", "Congé")])
        self.actualiser()  # reste 177 jours : prevenu une seule fois
        self.assertIn("s'arrête le 25.10.2027", self.messages[-1][1])
        self.actualiser()
        self.assertEqual(self.messages, [])


class Train(unittest.TestCase):
    """Matin simule : alarme a 5 h 50, train a 6 h 38."""
    LUNDI = dt.date(2026, 12, 28)

    def setUp(self):
        self.reveils = serveur.Reveils()
        self.reveils.decisions = {}
        self.reveils.config = {"silence": ["mer"], "reveils": [
            {"nom": "t", "heure": "05:50", "jours": ["lun", "mar", "mer"],
             "train": {"gare": "A", "destination": "B", "heure": "06:38"}},
            {"nom": "sans train", "heure": "06:00", "jours": ["lun", "jeu"]}]}
        self.notifs, self.dits, self.donnees = [], [], {}
        self.arret = None
        self.trajets = [[("A", "06:38", "B", "07:27")], [("A", "06:58", "B", "08:29")],
                        [("A", "07:09", "B", "07:58")]]
        self.reveils.maison.notifier = lambda titre, texte, discret=False: self.notifs.append(
            (titre, texte, discret))
        self.reveils.connecte = lambda: True
        self.reveils.envoyer = lambda: None
        self.reveils.lancer = lambda f, *a: self.dits.append(a[0])
        self.reveils.leve_depuis = lambda sonnerie: (
            self.maintenant - self.arret if self.arret and self.arret >= sonnerie else -1)
        self.addCleanup(setattr, bonjour_train, "horaire", bonjour_train.horaire)
        self.addCleanup(setattr, serveur, "time", serveur.time)
        serveur.time = types.SimpleNamespace(**{n: getattr(time, n) for n in ("strftime", "localtime", "sleep")},
                                             time=lambda: self.maintenant)
        bonjour_train.horaire = lambda choix, jour, nombre=8: self.lire(jour)

    def lire(self, jour):
        if self.donnees is None:
            raise OSError("panne")
        def troncon(de, depart, a, arrivee):
            retard = self.donnees.get(depart, "+0")
            return {"name": de, "departure": f"{jour} {depart}:00", "type": "train", "dep_delay": retard,
                    "cancelled": retard == "X" or None,
                    "exit": {"name": a, "arrival": f"{jour} {arrivee}:00", "arr_delay": retard}}
        return bonjour_train.lire_trajets({"connections": [
            {"departure": f"{jour} {t[0][1]}:00", "arrival": f"{jour} {t[-1][3]}:00",
             "legs": [troncon(*x) for x in t] + [{"name": "B"}]} for t in self.trajets]})

    def a(self, heure, jour=None, arret=False, **retards):
        self.maintenant = dt.datetime.combine(jour or self.LUNDI, dt.time.fromisoformat(heure)).timestamp()
        if arret:
            self.arret = self.maintenant
        self.reveils.train.passer(self.maintenant)

    def alarmes(self, jour=None):
        debut = dt.datetime.combine(jour or self.LUNDI, dt.time(3)).timestamp()
        liste = serveur.calculer({"reveils": self.reveils.config["reveils"][:1]}, debut, self.reveils.decisions)
        return dt.datetime.fromtimestamp(liste[0]["timestamp"]).strftime("%d %H:%M")

    def test_a_l_heure(self):
        for heure in ("05:30", "05:41", "05:52", "06:20", "06:37"):
            self.a(heure, arret=heure == "05:52")
        self.assertEqual((self.notifs, self.dits, self.alarmes()), ([], [], "28 05:50"))

    def test_supprime(self):
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.assertEqual(self.alarmes(), "28 06:21")
        autre = serveur.calculer({"reveils": self.reveils.config["reveils"][1:]}, self.maintenant,
                                 self.reveils.decisions)[0]["timestamp"]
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
        self.lus, bonjour_train.horaire = [], horaire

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
        self.reveils.train.etats.clear()
        self.semaine(avec(("A", "06:38", "B", "07:27")), avec(debut))
        self.a("05:53")
        self.assertEqual((self.notifs, len(self.lus)), ([], 1))  # direct : pas de reference

    def test_depart_a_pied_deplace_par_un_retard(self):
        def avec(maison, retard):
            def lire(jour):
                return bonjour_train.lire_trajets({"connections": [
                    {"departure": f"{jour} {maison}:00", "arrival": f"{jour} 07:27:00", "legs": [
                        {"name": "Rue 1", "departure": f"{jour} {maison}:00", "type": "walk", "runningtime": 600,
                         "exit": {"name": "A", "arrival": f"{jour} 06:48:00"}},
                        {"name": "A", "departure": f"{jour} 06:48:00", "type": "train", "dep_delay": retard,
                         "exit": {"name": "B", "arrival": f"{jour} 07:27:00", "arr_delay": retard}},
                        {"name": "B"}]}]})
            return lire
        for maison in ("06:38", "06:50"):  # heure de depart gardee, ou repoussee avec le train
            with self.subTest(maison):
                self.notifs.clear()
                self.reveils.train.etats.clear()
                self.semaine(avec(maison, "+12"), avec("06:38", None))
                self.a("05:52")
                self.assertEqual(self.notifs[0][:2], ("Trajet de 6 h 38 : 12 min de retard",
                                                      "Départ à 6 h 50. Finis ton café."))

    def test_alarme_decalee_reconnue_et_annulable(self):
        """Page (« Ne pas sonner cette fois ») et voix, meme avec un nom qui contient des tirets."""
        self.reveils.config["reveils"][0]["nom"] = "voix-1798311505159"
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        liste = serveur.calculer(self.reveils.config, self.maintenant, self.reveils.decisions)
        decalee = next(a for a in liste if "-train" in a["id"])
        vue = self.reveils.decrire(decalee)
        self.assertEqual((vue["nom"], vue["date"]), ("voix-1798311505159", "2026-12-28"))
        self.reveils.enregistrer_config = lambda config: setattr(self.reveils, "config", config)
        self.reveils.config["reveils"].pop()
        self.a("05:52")  # heure normale passee, sonnerie decalee a venir
        instant, repetee = self.reveils.annuler_prochaine()
        self.assertEqual((instant, repetee), (decalee["timestamp"], True))
        self.assertEqual(self.reveils.config["reveils"][0]["sauf"], ["2026-12-28"])

    def test_train_puis_meteo(self):
        """La neige annoncee apres la suppression du train ne fait pas perdre le decalage."""
        reveil = self.reveils.config["reveils"][0]
        reveil["condition"] = {"si": "neige", "effet": -5}
        self.donnees = {"06:38": "X"}
        self.a("05:36")
        self.a("05:41")
        self.assertEqual(self.alarmes(), "28 06:21")
        normal = int(dt.datetime(2026, 12, 28, 5, 50).timestamp())
        self.reveils.decisions[serveur.cle_decision(reveil, normal)] = {
            "normal": normal, "remplie": True, "texte": ""}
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
        partiel = bonjour_train.lire_trajet({"departure": "2026-12-28 11:12:00", "arrival": "2026-12-28 11:59:00", "legs": [
            {"name": "Thun", "departure": "2026-12-28 11:12:00", "type": "strain", "dep_delay": "+0", "cancelled": True,
             "exit": {"name": "Flamatt", "arrival": "2026-12-28 11:59:00", "arr_delay": "X"}}]})
        self.assertEqual((partiel["supprime"], partiel["rupture"][0]), (False, "partiel"))

    def test_marche_entre_deux_arrets(self):
        def trajet(retard):
            j = "2026-12-28 "
            return bonjour_train.lire_trajet({"departure": j + "10:51:00", "arrival": j + "11:11:00", "legs": [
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
            return bonjour_train.lire_trajets({"connections": [
                {"departure": j + "06:38:00", "arrival": j + "07:02:00", "legs": legs(retard)},
                {"departure": j + "06:38:00", "arrival": j + "08:00:00", "legs": legs(retard)[:1] + [{"name": "Rue"}]}]})
        trajets = lire("+6")
        self.assertEqual(len(trajets), 1)  # tout a pied : ecarte
        self.assertEqual([trajets[0][c] for c in ("gare", "destination", "arret", "marche", "changements")],
                         ["Chez moi", "Rue", "F", 2, []])
        prevu = trajets[0]["depart"]
        self.assertEqual(bonjour_train.phrase(bonjour_train.situer(trajets, prevu), prevu),
                         "Votre trajet de 6 heures 38 a 6 minutes de retard. Départ à 6 heures 44.")
        self.assertTrue(bonjour_train.situer(lire("X"), prevu)["supprime"])

    def test_mercredi_silencieux(self):
        mercredi = dt.date(2026, 12, 30)
        self.donnees = {"06:38": "+12"}
        self.a("05:51", mercredi, arret=True)
        self.a("05:55", mercredi)
        self.assertEqual((len(self.notifs), self.dits), (1, []))

    def test_sans_alarme_ou_autre_jour(self):
        self.donnees = {"06:38": "X"}
        self.a("05:41", dt.date(2026, 12, 31))
        self.reveils.config["reveils"][0]["sauf"] = ["2026-12-28"]
        self.a("05:41")
        self.assertEqual(self.notifs, [])

    def test_horaire_en_panne(self):
        self.donnees = None
        self.a("05:41")
        self.a("05:52", arret=True)
        self.assertEqual((self.notifs, self.alarmes()), ([], "28 05:50"))

    def test_reglages(self):
        self.maintenant = SAMEDI
        alarme = self.reveils.config["reveils"][0]
        bonjour_train.verifier(alarme)
        for faux in ({"gare": ""}, {"destination": " "}, {"heure": "6h38"}, {"heure": "05:50"}):
            with self.assertRaises(ValueError):
                bonjour_train.verifier({**alarme, "train": {**alarme["train"], **faux}})
        with self.assertRaises(ValueError):
            self.reveils.enregistrer_config({"reveils": [], "silence": ["mercredi"]})

    def test_deux_trains(self):
        self.reveils.config["reveils"][1]["train"] = {"gare": "A", "destination": "B", "heure": "07:09"}
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.assertEqual(len(self.reveils.trajets_du_jour(self.LUNDI)), 2)
        self.assertEqual(self.alarmes(), "28 06:21")
        self.assertEqual(len(self.notifs), 1)

    def test_vacances(self):
        with open(bonjour_vacances.FICHIER, "w", encoding="utf-8") as handle:
            handle.write("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261224\r\n"
                         "DTEND;VALUE=DATE:20270111\r\nSUMMARY:Vacances d'hiver - Reprise\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        self.addCleanup(os.remove, bonjour_vacances.FICHIER)
        alarme = self.reveils.config["reveils"][0]
        self.assertEqual(self.alarmes(), "28 05:50")  # case non cochee
        alarme["hors_vacances"] = True
        self.donnees = {"06:38": "X"}
        self.a("05:41")
        self.assertEqual((self.notifs, self.reveils.trajets_du_jour(self.LUNDI)), ([], {}))
        self.assertEqual(self.alarmes(dt.date(2027, 1, 10)), "11 05:50")
        self.assertEqual(bonjour_vacances.a_venir(self.LUNDI), [["2026-12-24", "2027-01-11", "Vacances d'hiver"]])

    def test_matin_silencieux(self):
        self.reveils.config["annonce"] = {"active": True}
        mercredi = dt.datetime(2026, 12, 30, 5, 51)
        self.maintenant = mercredi.timestamp()
        self.assertTrue(self.reveils.matin_silencieux(self.maintenant))
        self.assertFalse(self.reveils.matin_silencieux(self.maintenant - 86400))
        self.assertFalse(self.reveils.matin_silencieux(self.maintenant + 12 * 3600))
        self.reveils.derniere_annonce = 0
        self.reveils.apres_arret()
        self.assertEqual(self.reveils.derniere_annonce, 0)  # rien n'a ete lance

    def test_par_la_voix(self):
        ajoutees = []
        self.reveils.ajouter_alarme = ajoutees.append
        self.maintenant = SAMEDI
        dit = bonjour_voix.traiter("réveille-moi demain à 5h50 pour mon train", self.reveils, SAMEDI)
        self.assertEqual(ajoutees[0].get("train", {}).get("heure"), "06:38", dit)
        bonjour_voix.traiter("réveille-moi demain à 6h pour le train de 7h09", self.reveils, SAMEDI)
        self.assertEqual((ajoutees[1]["heure"], ajoutees[1]["train"]["heure"]), ("06:00", "07:09"))
        bonjour_voix.traiter("réveille-moi demain à 6h", self.reveils, SAMEDI)
        self.assertNotIn("train", ajoutees[2])


class Voiture(unittest.TestCase):
    """Matin simule : alarme a 6 h, depart a 7 h, 30 minutes de route d'habitude."""
    LUNDI = dt.date(2026, 12, 28)

    def setUp(self):
        self.reveils = serveur.Reveils()
        self.reveils.decisions = {}
        self.reveil = {"nom": "v", "heure": "06:00", "jours": ["lun", "mar", "mer"],
                       "voiture": {"gare": "Ici", "destination": "La-bas", "heure": "07:00"}}
        self.reveils.config = {"silence": ["mer"], "reveils": [self.reveil]}
        self.notifs, self.dits, self.demandes, self.duree, self.arret = [], [], [], 30, None
        self.reveils.maison.notifier = lambda titre, texte, discret=False, sujet="": self.notifs.append(
            (titre, texte, discret))
        self.reveils.connecte = lambda: True
        self.reveils.envoyer = lambda: None
        self.reveils.lancer = lambda f, *a: self.dits.append(a[0])
        self.reveils.leve_depuis = lambda sonnerie: (
            self.maintenant - self.arret if self.arret and self.arret >= sonnerie else -1)
        self.addCleanup(setattr, bonjour_voiture, "itineraire", bonjour_voiture.itineraire)
        self.addCleanup(setattr, serveur, "time", serveur.time)
        serveur.time = types.SimpleNamespace(**{n: getattr(time, n) for n in ("strftime", "localtime", "sleep")},
                                             time=lambda: self.maintenant)

        def itineraire(trajet, instant=None):
            self.demandes.append(instant)
            if self.duree is None:
                raise OSError("panne")
            habituel = instant and instant > self.maintenant + 3 * 86400
            return {"minutes": 30 if habituel else self.duree, "km": 25, "via": "A9", "douteux": []}
        bonjour_voiture.itineraire = itineraire

    def a(self, heure, duree=30, jour=None, arret=False):
        self.maintenant = dt.datetime.combine(jour or self.LUNDI, dt.time.fromisoformat(heure)).timestamp()
        self.duree = duree
        if arret:
            self.arret = self.maintenant
        self.reveils.voiture.passer(self.maintenant)

    def alarme(self, jour=None):
        debut = dt.datetime.combine(jour or self.LUNDI, dt.time(3)).timestamp()
        liste = serveur.calculer(self.reveils.config, debut, self.reveils.decisions)
        return dt.datetime.fromtimestamp(liste[0]["timestamp"]).strftime("%d %H:%M")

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
        next(iter(self.reveils.voiture.etats.values())).voix = 7  # dit par l'annonce, trop peu pour le telephone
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
        self.reveil["condition"] = {"si": "neige", "effet": 30}
        self.reveils.config["annonce"] = {"lieu": {"nom": "Ici"}}
        vues = []
        self.addCleanup(setattr, serveur.bonjour_meteo, "evaluer", serveur.bonjour_meteo.evaluer)
        serveur.bonjour_meteo.evaluer = lambda *a: vues.append(a) or (False, "")
        self.maintenant = dt.datetime(2026, 12, 28, 5, 5, 30).timestamp()
        self.reveils.examiner_conditions()
        self.assertEqual(len(vues), 1)  # decide avant toute avance possible
        self.a("05:06", 50)
        self.a("05:07", 50)
        liste = serveur.calculer(self.reveils.config, self.maintenant, self.reveils.decisions)
        self.assertTrue(liste[0]["id"].endswith("-train-1200"))
        self.assertEqual(self.reveils.decrire(liste[0])["nom"], "v")

    def test_reglages(self):
        bonjour_voiture.verifier(self.reveil)
        for faux in ({"gare": ""}, {"destination": " "}, {"heure": ""}, {"heure": "05:50"}):
            with self.assertRaises(ValueError):
                bonjour_voiture.verifier({**self.reveil, "voiture": {**self.reveil["voiture"], **faux}})
        with self.assertRaises(ValueError):
            bonjour_voiture.verifier({**self.reveil, "train": {"gare": "A"}})

    def test_pays(self):
        """Sans calendrier francais, la Suisse est preferee."""
        self.addCleanup(setattr, bonjour_vacances, "region", bonjour_vacances.region)
        for region, code in (("", "CH"), ("vaud", "CH"), ("france-b", "FR")):
            bonjour_vacances.region = lambda: region
            self.assertEqual(bonjour_voiture.pays(), {"languageCode": f"fr-{code}", "regionCode": code})

    def test_reponse_de_google(self):
        lu = bonjour_voiture.lire_reponse({
            "routes": [{"duration": "1834s", "distanceMeters": 24800, "description": "A9"}],
            "geocodingResults": {"origin": {"placeId": "x"}, "destination": {"partialMatch": True}}})
        self.assertEqual((round(lu["minutes"]), lu["km"], lu["via"], lu["douteux"]), (31, 25, "A9", ["destination"]))
        with self.assertRaises(ValueError):
            bonjour_voiture.lire_reponse({})

    def test_par_la_voix(self):
        self.maintenant = dt.datetime(2026, 12, 28, 5, 0).timestamp()
        self.duree = 41
        self.assertEqual(bonjour_voix.traiter("est-ce qu'il y a des bouchons", self.reveils, self.maintenant),
                         ("En partant maintenant, comptez 41 minutes de route.", None, None))
        self.assertEqual(self.demandes, [None])
        self.reveil.update(jours=["lun"])
        self.maintenant = dt.datetime(2026, 12, 28, 7, 2).timestamp()  # parti avec deux minutes de retard
        self.reveils.voiture.reveils.trajets_du_jour = lambda jour, moyen: (
            {} if jour != self.LUNDI else {(jour, "Ici", "La-bas", "07:00"): (self.reveil["voiture"], [])})
        self.assertIn("41 minutes", self.reveils.voiture.repondre(self.maintenant))


if __name__ == "__main__":
    unittest.main()
