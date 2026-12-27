#!/usr/bin/env python3
# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Tests sans reveil ni Internet : python3 test_bonjour.py"""
import datetime as dt
import io
import os
import tempfile
import threading
import time
import unittest

DOSSIER = tempfile.TemporaryDirectory()
os.environ["REVEILS_JSON"] = os.path.join(DOSSIER.name, "reveils.json")

import bonjour_affichage
import bonjour_alarmes as serveur
import bonjour_radio
import bonjour_voix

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

    def test_reglages_refuses(self):
        reveils = serveur.Reveils()
        for faux in ({**SEMAINE, "jours": []}, {**SEMAINE, "heure": "25:00"}, {**SEMAINE, "son": 9}):
            with self.assertRaises(ValueError):
                reveils.enregistrer_config({"reveils": [faux]})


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


if __name__ == "__main__":
    unittest.main()
