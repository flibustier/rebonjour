#!/usr/bin/env python3
# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Reprendre les réglages des anciens serveurs : python3 essais/test_migration.py"""
import json
import os
import sys
import tempfile
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, ".."))

from migrer import migrer  # noqa: E402
from noyau.serveur import Serveur, lire_radios  # noqa: E402
from rebonjour import DEFAUTS  # noqa: E402

EXEMPLE = os.path.join(ICI, "..", "..", "community", "bonjour-pichto", "reveils.exemple.json")


class Migration(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.ancien, self.neuf = (os.path.join(dossier.name, n) for n in ("ancien", "neuf"))
        os.makedirs(self.ancien)

    def ecrire(self, nom, contenu):
        with open(os.path.join(self.ancien, nom), "w", encoding="utf-8") as f:
            f.write(contenu if isinstance(contenu, str) else json.dumps(contenu))

    def relire(self):
        """Le nouveau serveur accepte-t-il ces réglages ?"""
        radios = lire_radios(os.path.join(ICI, "..", "radios.json"))
        serveur = Serveur({**DEFAUTS, "clocks": {"S1": "Noir"}, "data": self.neuf, "radios": radios,
                           "public_url": "http://127.0.0.1:1"})
        return serveur.trouver()

    def test_depuis_pichto(self):
        with open(EXEMPLE, encoding="utf-8") as f:
            exemple = json.load(f)
        exemple["radio"] = {"station": "franceculture", "apres": True, "journal": False, "minutes": 60}
        self.ecrire("reveils.json", exemple)
        self.ecrire("agenda.json", [{"id": "x", "nom": "Famille", "url": "https://exemple.org/secret"}])
        self.ecrire("voiture_cle.json", {"google": "cle"})
        self.assertEqual(migrer(self.ancien, self.neuf, "S1"), ["reveils.json", "agenda.json", "voiture_cle.json",
                                                                    "réglages du matin convertis en routine"])
        reveil = self.relire()
        routine = reveil.config["routines"][0]
        self.assertEqual((routine["pour"], routine["agendas"], routine["radio"], routine["station"]),
                         ("moi", ["x"], True, "franceculture"))
        self.assertEqual([{**a, "routine": "matin"} for a in exemple["reveils"]], reveil.config["reveils"])
        self.assertEqual(reveil.son.choix()["station"], "franceculture")
        etat = reveil.etat()
        self.assertEqual((etat["agendas"], etat["voiture"]), ([{"id": "x", "nom": "Famille"}], True))
        self.assertNotIn("secret", json.dumps(etat))
        with self.assertRaises(SystemExit):  # jamais deux fois
            migrer(self.ancien, self.neuf, "S1")

    def test_routines_deja_la(self):
        """Ses réglages récents ont déjà des routines, au même format : rien n'est touché."""
        config = {"routines": [{"id": "r", "nom": "Alex", "pour": "moi", "radio": True, "station": "nova"}],
                  "radio": {"station": "nova", "minutes": 60},
                  "reveils": [{"nom": "a", "heure": "07:00", "jours": ["lun"], "routine": "r", "routine_sauf": ["lun"]}]}
        self.ecrire("reveils.json", config)
        self.assertEqual(migrer(self.ancien, self.neuf, "S1"), ["reveils.json"])
        self.assertEqual(self.relire().config, config)

    def test_fichier_abime(self):
        self.ecrire("reveils.json", "{oups")
        migrer(self.ancien, self.neuf, "S1")
        self.assertFalse(self.relire().lisible)  # les alarmes du réveil ne sont pas effacées

    def test_toutes_ses_stations(self):
        """Ses réglages gardent leurs radios."""
        sys.path.insert(0, os.path.dirname(EXEMPLE))
        import bonjour_radio
        self.assertLessEqual(set(bonjour_radio.STATIONS), set(lire_radios(os.path.join(ICI, "..", "radios.json"))))

    def test_depuis_l_ancien_server(self):
        self.ecrire("alarms.json", {"n": 3, "last_ring": 0, "alarms": [
            {"id": "a1", "name": "école", "time": "07:30", "days": [0, 4], "sound": "sound_3", "radio": "fip", "skip": ["2026-12-31"]},
            {"id": "a2", "timestamp": 1798700400, "sound": "sound_1", "radio": None, "off": True},
            {"id": "a3", "timestamp": 1798700400, "sound": "sound_1", "radio": None, "kind": "snooze"}]})
        self.ecrire("page.json", {"volume": 5, "sent": 5, "due": False, "snooze": 7, "wake_word": True,
                                  "settings": {"clock": 2, "luminosity": 40},
                                  "radios": {"abcdefgh": {"name": "Perso", "url": "https://exemple.org/s", "v": 1}}})
        migrer(self.ancien, self.neuf, "S1")
        reveil = self.relire()
        ecole, seule = reveil.config["reveils"]
        self.assertEqual(ecole, {"nom": "école", "actif": True, "son": 3, "radio": "fip", "heure": "07:30",
                                 "jours": ["lun", "ven"], "sauf": ["2026-12-31"]})
        self.assertEqual((seule["nom"], seule["actif"], len(seule["date"])), ("a2", False, 10))
        self.assertEqual((reveil.config["rappel_minutes"], reveil.config["volume"]["alarme"]), (7, 5))
        self.assertEqual(reveil.config["affichage"], {"cadran": 2, "jour": 40, "auto": False})
        self.assertEqual(reveil.etat()["mes_radios"]["abcdefgh"]["nom"], "Perso")
        self.assertIs(reveil.etat()["mot"], True)

    def test_dossier_vide(self):
        with self.assertRaises(SystemExit):
            migrer(self.ancien, self.neuf, "S1")


if __name__ == "__main__":
    unittest.main()
