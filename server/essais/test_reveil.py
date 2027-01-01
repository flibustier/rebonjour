#!/usr/bin/env python3
# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Un vrai serveur et de faux réveils : python3 essais/test_reveil.py. Sans Internet."""
import json
import os
import re
import sys
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from faux_reveil import FauxReveil, VraiServeur, attendre, http

JOURS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
SEMAINE = {"nom": "semaine", "actif": True, "heure": "07:20", "jours": JOURS[:5], "son": 3}


class Station(BaseHTTPRequestHandler):
    """Une radio en direct, qui ne s'arrête jamais."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.end_headers()
        try:
            while True:
                self.wfile.write(b"son!" * 1000)
                time.sleep(0.05)
        except OSError:
            pass


class Cerveau(BaseHTTPRequestHandler):
    """Joue `ask_url` et `routine_url`."""
    demandes, reponse = [], b"{}"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.demandes.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.reponse)


def ouvrir(classe):
    serveur = ThreadingHTTPServer(("127.0.0.1", 0), classe)
    serveur.daemon_threads = True
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{serveur.server_port}/"


def radios():
    return {"fip": {"name": "FIP", "url": ouvrir(Station)}, "morte": {"name": "Morte", "url": "http://127.0.0.1:1/rien"}}


class Essai(unittest.TestCase):
    clocks, conf = {"TEST": "Noir"}, {}

    def setUp(self):
        self.serveur = VraiServeur(self.clocks, radios=radios(), **self.conf)
        self.addCleanup(self.serveur.fermer)

    def run(self, resultat=None):
        """Montre le journal du serveur quand un essai échoue."""
        avant = len(resultat.failures) + len(resultat.errors)
        super().run(resultat)
        if len(resultat.failures) + len(resultat.errors) > avant and self.vu:
            print(f"--- journal du serveur, {self.id()}\n{self.vu}", file=sys.stderr)

    vu = ""

    def tearDown(self):
        self.vu = self.serveur.journal()

    def reveil(self, serie="TEST"):
        r = FauxReveil(self.serveur, serie)
        self.addCleanup(r.partir)
        r.attendre(100)
        return r


class Connexion(Essai):
    def test_inconnu(self):
        url = f"https://127.0.0.1:{self.serveur.https}/socket.io/?EIO=3&transport=polling"
        self.assertEqual([http(url)[0], http(url, serial="AUTRE")[0]], [403, 403])
        self.assertIn("AUTRE", self.serveur.journal())  # pour le recopier dans config.json
        self.assertEqual(self.serveur.appeler("/say", {"text": "x"})[0], 503)

    def test_accueil(self):
        r = self.reveil()
        self.assertEqual(r.brut[:2], ["40", '42["authenticated","local"]'])  # le serveur parle le premier
        reglages = r.attendre(79001)
        self.assertEqual(set(reglages), {"action", "language", "clock", "measurement", "timezone", "luminosity"})
        self.assertTrue(all(reglages.values()))
        self.assertLess(r.actions().index(79001), r.actions().index(100))

    def test_accents_et_emoji(self):
        r = self.reveil()
        self.assertEqual(self.serveur.appeler("/say", {"text": "Bonjour « é » ☁️🎉"})[0], 200)
        r.attendre(lambda m: m.get("speech") == "Bonjour « é » ☁️🎉")
        self.assertEqual(self.serveur.appeler("/say", {"text": "suite"})[0], 200)
        r.attendre(lambda m: m.get("speech") == "suite")  # la longueur du paquet d'avant était juste

    def test_actions_dangereuses(self):
        r = self.reveil()
        for mauvais in ({"action": 99300}, {"action": 80100, "routine": [{"action": 79020}]}, [], {"action": 99302},
                        {"action": 79012}, {"action": "99300"}, {"action": 99300.5}, {"action": 99300 + 2 ** 32}, {"action": True},
                        {"action": 79001, "luminosity": 50}, {"action": 80100, "routine": [{"action": "79020"}]}):
            self.assertEqual(self.serveur.appeler("/response", mauvais)[0], 400, mauvais)
        self.assertNotIn(99300, r.actions())
        self.assertEqual(http(self.serveur.api + "/say", b'{"text":"x"}', Content_Type="text/plain")[0], 400)

    def test_capteur(self):
        r = self.reveil()
        r.interne("SENSOR", TEMPERATUR="24.77", HUMIDITY="44.205")
        capteur = attendre(lambda: self.serveur.appeler("/state")[1]["sensor"])
        self.assertEqual((capteur["temperature"], capteur["humidity"]), (24.077, 44.205))
        r.interne("SENSOR", TEMPERATUR="", HUMIDITY="")
        attendre(lambda: self.serveur.appeler("/state")[1]["sensor"] is None)


class Alarmes(Essai):
    def test_une_semaine_d_avance(self):
        self.serveur.config(reveils=[SEMAINE])
        r = self.reveil()
        liste = r.attendre(lambda m: m.get("action") == 100 and m["alarms"])["alarms"]
        self.assertIn(len(liste), (5, 6))
        self.assertEqual(len({a["id"] for a in liste}), len(liste))
        self.assertTrue(all(a["default_sound"] == "sound_3" and "player" not in a for a in liste))
        self.assertTrue(all(s["envoyee"] for s in self.serveur.sur_la_page("etat")[1]["sonneries"]))

    def test_changer(self):
        self.serveur.config(reveils=[SEMAINE])
        r = self.reveil()
        r.attendre(lambda m: m.get("action") == 100 and m["alarms"])
        r.recus.clear()
        self.serveur.config(reveils=[{**SEMAINE, "heure": "07:30", "radio": "fip"}])
        annulees, liste = r.attendre(103)["alarms"], r.attendre(100)["alarms"]
        self.assertIn(len(annulees), (5, 6))
        self.assertFalse({a["id"] for a in annulees} & {a["id"] for a in liste})
        self.assertRegex(liste[0]["player"]["uri"], r"/radio/a/fip\.txt$")
        self.assertTrue(liste[0]["player"]["metadata"]["imageUrl"])  # vide, il fait planter l'appli
        r.recus.clear()
        self.serveur.config(reveils=[])
        r.attendre(lambda m: m == {"action": 103, "alarms": []})  # tout annuler se dit avec une liste vide

    def test_refusees(self):
        for faux in ({"heure": "25:00"}, {"son": 9}, {"jours": []}, {"jours": ["lundi"]}, {"radio": "x"}, {"nom": ""},
                     {"condition": {"si": "vent", "effet": 5}}, {"train": {"gare": "A"}}):
            code, recu = self.serveur.sur_la_page("config", {"reveils": [{**SEMAINE, **faux}]})
            self.assertEqual(code, 400, faux)
            self.assertTrue(recu["erreur"])
        self.assertEqual(self.serveur.sur_la_page("etat")[1]["config"]["reveils"], [])

    def test_modifiees_ailleurs(self):
        code, recu = self.serveur.sur_la_page("config", {"reveils": []}, version="ancienne")
        self.assertEqual((code, "config" in recu), (409, True))

    def test_rappel(self):
        r = self.reveil()
        self.serveur.sur_la_page("essai", {"son": 6})
        sonnerie = r.attendre(lambda m: m.get("action") == 100 and m["alarms"])["alarms"][0]
        r.interne("SNOOZE", uuid=sonnerie["id"])
        rappel = r.attendre(120)["alarms"][0]
        self.assertAlmostEqual(rappel["timestamp"], time.time() + 9 * 60, delta=3)
        self.assertEqual(rappel["default_sound"], "sound_6")
        # Un redémarrage du serveur ne perd pas le rappel.
        attendre(lambda: rappel["timestamp"] in [s["instant"] for s in self.serveur.sur_la_page("etat")[1]["sonneries"]])
        r.partir()
        self.serveur.arreter()
        self.serveur.demarrer()
        self.assertIn(rappel["timestamp"], [s["instant"] for s in self.serveur.sur_la_page("etat")[1]["sonneries"]])

    def test_rien_de_neuf_rien_d_envoye(self):
        r = self.reveil()
        self.serveur.config(reveils=[SEMAINE])
        r.attendre(lambda m: m.get("action") == 100 and m["alarms"])
        r.recus.clear()
        self.serveur.config(volume={"alarme": 4, "annonce": 5, "radio": 1})
        self.serveur.config(affichage={"cadran": 2, "jour": 40, "auto": False})
        self.assertEqual((r.attendre(79001)["clock"], r.attendre(79001)["luminosity"]), (2, 40))
        time.sleep(1.5)
        self.assertEqual(r.actions(), [79001])

    def test_deja_passee(self):
        passee = {"nom": "p", "heure": "07:00", "date": "2020-01-01"}
        self.assertEqual(self.serveur.sur_la_page("config", {"reveils": [passee]})[0], 400)
        self.serveur.config(reveils=[{**passee, "actif": False}])

    def test_redemarrage(self):
        self.serveur.config(reveils=[SEMAINE])
        self.serveur.arreter()
        self.serveur.demarrer()
        self.assertEqual(self.serveur.sur_la_page("etat")[1]["config"]["reveils"], [SEMAINE])

    def abimer(self, texte, copie):
        """Arrête le serveur, abîme les réglages (None : les efface), et le relance. Le réveil se reconnecte."""
        self.serveur.arreter()
        chemin = os.path.join(self.serveur.conf["data"], "TEST", "reveils.json")
        if not copie:
            os.remove(chemin + ".bon")
        if texte is None:
            os.remove(chemin)
        else:
            with open(chemin, "w") as f:
                f.write(texte)
        self.serveur.demarrer()
        r = FauxReveil(self.serveur, "TEST")
        self.addCleanup(r.partir)
        r.attendre(79001)
        time.sleep(3)
        return r, chemin

    def test_fichier_abime(self):
        """La copie des derniers bons réglages prend la suite."""
        self.serveur.config(reveils=[SEMAINE])
        for texte in ("{oups", None):
            r, chemin = self.abimer(texte, copie=True)
            self.assertTrue(r.attendre(100)["alarms"], texte)
            self.assertEqual(self.serveur.sur_la_page("etat")[1]["config"]["reveils"], [SEMAINE])
            r.partir()
        with open(chemin + ".illisible") as f:
            self.assertEqual(f.read(), "{oups")  # à réparer à la main, si besoin

    def test_aucun_reglage_lisible(self):
        """Sans copie, surtout pas de liste vide : le réveil garde ses alarmes."""
        self.serveur.config(reveils=[SEMAINE])
        self.reveil().partir()
        for texte in ("{oups", None):
            r, _ = self.abimer(texte, copie=False)
            self.assertFalse({100, 103} & set(r.actions()), texte)
            self.serveur.sur_la_page("essai", {"son": 2})
            self.assertEqual(len(r.attendre(99)["alarms"]), 1)  # un essai ou un minuteur s'ajoute
            self.assertFalse({100, 103} & set(r.actions()))
            self.serveur.config(reveils=[SEMAINE])  # réparé depuis la page
            self.assertTrue(r.attendre(100)["alarms"])
            r.partir()


class ApiLocale(Essai):
    def test_alarmes(self):
        dans_2_h = time.strftime("%H:%M", time.localtime(time.time() + 7200))
        code, une = self.serveur.appeler("/alarms", {"time": dans_2_h, "sound": "sound_3"})
        self.assertEqual((code, une["time"], une["sound"], "date" in une), (200, dans_2_h, "sound_3", True))
        code, semaine = self.serveur.appeler("/alarms", {"time": "7:30", "days": [0, 1, 2, 3, 4], "radio": "fip"})
        self.assertEqual((code, semaine["time"], semaine["days"]), (200, "07:30", [0, 1, 2, 3, 4]))
        instant = int(time.time()) + 95
        code, minuteur = self.serveur.appeler("/alarms", {"timestamp": instant})
        self.assertEqual((code, minuteur["timestamp"]), (200, instant))
        for faux in ({"time": "25:00"}, {"time": "07:30", "sound": "x"}, {"time": "07:30", "radio": "x"},
                     {"timestamp": 5}, {"time": "07:30", "days": [7]}, {}):
            self.assertEqual(self.serveur.appeler("/alarms", faux)[0], 400, faux)
        liste = self.serveur.appeler("/alarms")[1]
        self.assertEqual({a["id"] for a in liste}, {une["id"], semaine["id"], minuteur["id"]})
        self.serveur.config(routines=[Matin.ROUTINE])
        code, autre = self.serveur.appeler("/alarms", {"time": "08:00", "days": [6]})
        self.assertEqual((une["routine"], autre["routine"]), (None, "a"))  # seule, elle suit d'office
        self.assertEqual(self.serveur.appeler("/alarms", {"time": "08:00", "routine": None})[1]["routine"], None)
        self.assertEqual(self.serveur.appeler("/alarms", {"time": "08:00", "routine": "x"})[0], 400)
        for alarme in liste:
            self.assertEqual(self.serveur.appeler("/alarms/" + alarme["id"], methode="DELETE")[0], 200)
            self.assertEqual(self.serveur.appeler("/alarms/" + alarme["id"], methode="DELETE")[0], 404)


class Radio(Essai):
    def url(self, station, genre):
        return f"http://127.0.0.1:{self.serveur.radio}/radio/a/{station}.{genre}"

    def finit(self, flux):
        fin = time.time() + 5
        while flux.read(1 << 16):
            self.assertLess(time.time(), fin, "le son doit s'arrêter")

    def test_a_la_demande(self):
        r = self.reveil()
        self.assertEqual(self.serveur.sur_la_page("radio", {"jouer": True, "station": "fip"})[0], 200)
        lecteur = r.attendre(78010)["player"]
        self.assertEqual(lecteur["uri"], self.url("fip", "txt"))
        self.assertEqual(http(lecteur["uri"]), (200, self.url("fip", "mp3").encode() + b"\n"))
        with urllib.request.urlopen(self.url("fip", "mp3"), timeout=5) as flux:
            self.assertEqual(flux.read(8), b"son!son!")
            lecture = attendre(lambda: (self.serveur.sur_la_page("etat")[1]["lecture"] or {}).get("entendue")
                               and self.serveur.sur_la_page("etat")[1]["lecture"])
            self.assertAlmostEqual(lecture["fin"], time.time() + 1800, delta=10)
            self.serveur.sur_la_page("radio", {"jouer": False})
            self.finit(flux)
        self.assertEqual(http(self.url("fip", "mp3"))[0], 404)  # le réveil insiste parfois : silence
        self.assertIsNone(self.serveur.sur_la_page("etat")[1]["lecture"])

    def test_alarme_jamais_muette(self):
        r = self.reveil()
        self.assertEqual(http(self.url("morte", "txt"))[0], 200)
        with urllib.request.urlopen(self.url("morte", "mp3"), timeout=9) as flux:
            debut = flux.read(200000)
            self.assertEqual((debut[:4], any(debut[44:])), (b"RIFF", True))
            r.interne("STOP_ALARM")
            self.finit(flux)

    def test_tout_arreter_ferme_le_son(self):
        self.reveil()
        http(self.url("fip", "txt"))
        with urllib.request.urlopen(self.url("fip", "mp3"), timeout=9) as flux:
            flux.read(1000)
            self.serveur.appeler("/response", {"action": 102})
            self.finit(flux)

    def test_adresses(self):
        self.assertEqual(http(self.url("inconnue", "txt"))[0], 404)
        self.assertEqual(http(self.url("fip", "txt").replace("/a/", "/z/"))[0], 404)
        self.assertEqual(http(self.url("fip", "jpg"))[1][:4], b"\x89PNG")

    def test_volume_pendant_la_radio(self):
        """« Moins » ne doit pas faire plonger puis remonter le son : un seul cran, dans le bon sens."""
        r = self.reveil()
        self.serveur.sur_la_page("radio", {"jouer": True, "station": "fip"})
        r.attendre(78010)
        r.recus.clear()
        self.serveur.config(volume={"alarme": 4, "annonce": 2, "radio": 1})
        r.attendre(78021)
        time.sleep(1)
        self.assertEqual([a for a in r.actions() if a in (78020, 78021, 78023, 78024)], [78021])


class Matin(Essai):
    ROUTINE = {"id": "a", "nom": "Ma routine", "pour": "moi", "annonce": True, "prenom": "Jon", "radio": True, "station": "fip"}

    def test_routine_puis_radio(self):
        self.serveur.config(routines=[self.ROUTINE], volume={"alarme": 4, "annonce": 2, "radio": 3})
        r = self.reveil()
        r.recus.clear()
        r.interne("STOP_ALARM")
        routine = r.attendre(80100)
        self.assertRegex(routine["speech"], r"^Bon(jour|soir) Jon\. Il est ")
        self.assertEqual(routine["routine"][-1]["player"]["uri"].rsplit("/", 1)[1], "fip.txt")
        self.assertEqual(r.actions()[-4:], [78024, 78020, 78020, 80100])  # volume de la voix, puis plus rien
        self.serveur.config(reveils=[SEMAINE])  # ne doit pas couper la parole
        time.sleep(1.5)
        self.assertEqual(r.actions()[-1], 80100)
        http(routine["routine"][-1]["player"]["uri"])  # le réveil arrive à la radio
        r.attendre(100)
        attendre(lambda: 78020 in r.actions()[r.actions().index(80100):])  # et passe au volume de la radio
        self.assertEqual(self.serveur.sur_la_page("etat")[1]["lecture"]["station"], "fip")

    def test_routine_coupee_par_le_micro(self):
        """Vu sur un vrai réveil : son mot clé s'est déclenché sur sa propre voix."""
        self.serveur.config(routines=[{**self.ROUTINE, "prenom": "un prénom qui dure assez longtemps"}])
        r = self.reveil()
        r.interne("STOP_ALARM")
        r.attendre(80100)
        r.interne("TRIGGER_WORD_DETECT")
        r.interne("TRIGGER_WORD_TIMEOUT")
        r.attendre(78010, 4)  # sans attendre la fin prévue de la routine

    def test_question_pendant_la_routine(self):
        self.serveur.config(routines=[self.ROUTINE])
        r = self.reveil()
        r.interne("STOP_ALARM")
        r.attendre(80100)
        r.dire("ASR:", {"ASR": "quel jour on est"})
        r.attendre(lambda m: str(m.get("speech")).startswith("Nous sommes"), 4)
        time.sleep(4)
        self.assertNotIn(78010, r.actions())  # quelqu'un a pris la main

    def test_sans_routine_puis_a_la_demande(self):
        """À plusieurs, rien ne suit une alarme qui n'a pas choisi la sienne."""
        autre = {**self.ROUTINE, "id": "b", "nom": "Camille", "pour": "autre", "prenom": "Camille"}
        self.serveur.config(routines=[self.ROUTINE, autre])
        r = self.reveil()
        r.interne("STOP_ALARM")
        time.sleep(3)
        self.assertNotIn(80100, r.actions())
        self.assertEqual(self.serveur.sur_la_page("routine", {"id": "b"})[0], 200)
        self.assertRegex(r.attendre(80100)["speech"], "^Bon(jour|soir) Camille[.]")
        self.assertEqual(self.serveur.sur_la_page("routine", {"id": "x"})[0], 400)

    def test_anciens_reglages(self):
        """Convertis au démarrage, une seule fois, avec une copie."""
        self.serveur.arreter()
        dossier = os.path.join(self.serveur.conf["data"], "TEST")
        ancien = {"reveils": [SEMAINE], "annonce": {"active": True, "prenom": "Jon"}, "silence": ["mer"],
                  "radio": {"station": "fip", "apres": True, "minutes": 60}}
        os.makedirs(dossier, exist_ok=True)
        with open(os.path.join(dossier, "reveils.json"), "w", encoding="utf-8") as f:
            json.dump(ancien, f)
        self.serveur.demarrer()
        config = self.serveur.sur_la_page("etat")[1]["config"]
        self.assertEqual([(r["nom"], r["prenom"], r["station"]) for r in config["routines"]], [("Ma routine", "Jon", "fip")])
        self.assertEqual((config["reveils"][0]["routine"], config["reveils"][0]["routine_sauf"]), ("matin", ["mer"]))
        self.assertEqual((config["radio"], "silence" in config), ({"station": "fip", "minutes": 60}, False))
        with open(os.path.join(dossier, "reveils.json.avant-routines"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), ancien)
        with open(os.path.join(dossier, "reveils.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), config)


class ProgrammeExterieur(Essai):
    def setUp(self):
        Cerveau.demandes, Cerveau.reponse = [], b"{}"
        url = ouvrir(Cerveau)
        self.conf = {"ask_url": url, "routine_url": url}
        super().setUp()

    def test_phrases(self):
        r = self.reveil()
        Cerveau.reponse = '{"speech": "Fait !"}'.encode()
        r.dire("ASR:", {"ASR": "allume le salon"})
        r.attendre(lambda m: m.get("speech") == "Fait !")
        self.assertEqual(Cerveau.demandes, [{"text": "allume le salon", "clock": "Noir"}])
        Cerveau.reponse = b"{}"  # « pas pour moi » : le serveur comprend lui-même
        r.dire("ASR:", {"ASR": "quelle heure est-il"})
        r.attendre(lambda m: str(m.get("speech")).startswith("Il est "))

    def test_routine(self):
        r = self.reveil()
        self.assertNotIn("matin", self.serveur.sur_la_page("etat")[1]["capacites"])
        for reponse in (b"oops", b"{}", b'{"action":80100,"routine":[{"action":99300}]}'):
            Cerveau.reponse = reponse
            r.interne("STOP_ALARM")
        time.sleep(3)
        self.assertEqual(len(Cerveau.demandes), 3)
        self.assertNotIn(80100, r.actions())
        Cerveau.reponse = b'{"action":80100,"speech":"Hello","routine":[{"speech":"Bye"},{"action":78010,"radio":"fip"}]}'
        r.interne("STOP_ALARM")
        self.assertTrue(r.attendre(80100)["routine"][1]["player"]["uri"].endswith("/fip.txt"))


class DeuxReveils(Essai):
    clocks = {"SERIEA": "Noir", "SERIE400B": "Blanc"}

    def test_chacun_le_sien(self):
        noir, blanc = self.reveil("SERIEA"), self.reveil("SERIE400B")
        self.serveur.config("Blanc", reveils=[{**SEMAINE, "radio": "fip"}])
        lecteur = blanc.attendre(lambda m: m.get("action") == 100 and m["alarms"])["alarms"][0]["player"]
        self.assertIn("/radio/b/fip", lecteur["uri"])  # jamais 400 dans une adresse
        self.assertNotIn("400", re.sub(r"^http://[^/]+", "", lecteur["uri"]))
        self.assertFalse(any(m.get("alarms") for m in noir.recus))
        etat = self.serveur.sur_la_page("etat", reveil="Blanc")[1]
        self.assertEqual((etat["reveil"], [x["nom"] for x in etat["reveils"]]), ("Blanc", ["Noir", "Blanc"]))
        self.assertEqual(self.serveur.sur_la_page("etat", reveil="Vert")[0], 404)
        self.serveur.appeler("/say?clock=Blanc", {"text": "coucou"})
        blanc.attendre(lambda m: m.get("speech") == "coucou")
        self.assertFalse(any(m.get("speech") for m in noir.recus))

    def test_radio_de_l_un_sans_couper_l_autre(self):
        self.reveil("SERIEA"), self.reveil("SERIE400B")
        adresse = f"http://127.0.0.1:{self.serveur.radio}/radio/%s/fip.%s"
        for lettre in "ab":
            http(adresse % (lettre, "txt"))
        with urllib.request.urlopen(adresse % ("a", "mp3")) as a, urllib.request.urlopen(adresse % ("b", "mp3")) as b:
            a.read(100), b.read(100)
            self.serveur.sur_la_page("radio", {"jouer": False}, "Noir")
            fin = time.time() + 5
            while a.read(1 << 16):
                self.assertLess(time.time(), fin)
            self.assertTrue(b.read(100000))


class Page(Essai):
    def test_protections(self):
        page = self.serveur.page
        self.assertEqual(http(page + "/")[0], 200)
        self.assertEqual(http(page + "/", Host="pirate.example.com")[0], 403)
        self.assertEqual(http(page + "/api/parler", {"texte": "x"})[0], 403)  # sans X-Reveil
        self.assertEqual(http(page + "/api/nimporte", {}, X_Reveil="1")[0], 404)
        self.assertEqual(http(page + "/api/radio/logo", {"url": f"http://127.0.0.1:{self.serveur.radio}/x"},
                              X_Reveil="1")[0], 400)  # pas d'exploration du réseau de la maison

    def test_absent(self):
        for nom, donnees in (("parler", {"texte": "x"}), ("essai", {}), ("mot", {"commencer": True}),
                             ("radio", {"jouer": True}), ("annonce", {}), ("voix", {"texte": "stop"})):
            self.assertEqual(self.serveur.sur_la_page(nom, donnees)[0], 503, nom)


if __name__ == "__main__":
    unittest.main()
