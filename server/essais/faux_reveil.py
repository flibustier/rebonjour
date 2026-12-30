# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Un faux réveil et un vrai serveur, pour les essais. Sans Internet."""
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, ".."))
from noyau.liaison import coder, decoder  # noqa: E402

TLS = ssl.create_default_context()
TLS.check_hostname, TLS.verify_mode = False, ssl.CERT_NONE


def port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(url, corps=None, methode=None, **entetes):
    """(code, contenu)"""
    if isinstance(corps, (dict, list)):
        corps, entetes = json.dumps(corps).encode(), {"Content-Type": "application/json", **entetes}
    demande = urllib.request.Request(url, corps, {k.replace("_", "-"): v for k, v in entetes.items()}, method=methode)
    try:
        with urllib.request.urlopen(demande, timeout=12, context=TLS if url.startswith("https") else None) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as erreur:
        with erreur:
            return erreur.code, erreur.read()


def attendre(condition, secondes=12):
    fin = time.time() + secondes
    while time.time() < fin:
        trouve = condition()
        if trouve:
            return trouve
        time.sleep(0.05)
    raise AssertionError("rien ne vient")


class VraiServeur:
    """rebonjour.py dans son propre processus, avec un dossier provisoire."""

    def __init__(self, clocks, **conf):
        self.dossier = tempfile.TemporaryDirectory()
        self.demande = {"clocks": clocks, "data": os.path.join(self.dossier.name, "data"), **conf}
        for _ in range(5):  # un autre essai, lancé en même temps, a pu prendre un de nos ports
            self.https, self.radio, api, page = (port_libre() for _ in range(4))
            self.api, self.page = f"http://127.0.0.1:{api}", f"http://127.0.0.1:{page}"
            self.conf = {"https_port": self.https, "http_port": self.radio, "public_url": f"http://127.0.0.1:{self.radio}",
                         "api": f"127.0.0.1:{api}", "page": f"127.0.0.1:{page}", **self.demande}
            if "400" not in str(self.radio) and self.demarrer():
                return
        raise AssertionError(f"le serveur ne démarre pas :\n{self.journal()}")

    def demarrer(self):
        """Faux s'il s'est arrêté tout de suite."""
        chemin = os.path.join(self.dossier.name, "config.json")
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(self.conf, f)
        self.sortie = open(os.path.join(self.dossier.name, "journal.txt"), "a", encoding="utf-8")
        self.processus = subprocess.Popen([sys.executable, os.path.join(ICI, "..", "rebonjour.py"), chemin],
                                          stdout=self.sortie, stderr=self.sortie)

        def pret():
            if self.processus.poll() is not None:
                return "arrêté"
            try:
                return http(self.api + "/state")[0] == 200 and "prêt"
            except OSError:
                return False
        return attendre(pret) == "prêt"

    def arreter(self):
        self.processus.terminate()
        self.processus.wait(5)
        self.sortie.close()

    def fermer(self):
        self.arreter()
        self.dossier.cleanup()

    def journal(self):
        with open(self.sortie.name, encoding="utf-8") as f:
            return f.read()

    def appeler(self, chemin, corps=None, methode=None):
        code, recu = http(self.api + chemin, corps, methode)
        return code, json.loads(recu)

    def sur_la_page(self, nom, donnees=None, reveil="", version=""):
        choix = f"?reveil={urllib.parse.quote(reveil)}" if reveil else ""
        entetes = {"X-Version": version} if version else {}
        code, recu = http(f"{self.page}/api/{nom}{choix}", donnees, X_Reveil="1", **entetes)
        return code, json.loads(recu)

    def config(self, reveil="", **changements):
        etat = self.sur_la_page("etat", reveil=reveil)[1]
        code, recu = self.sur_la_page("config", {**etat["config"], **changements}, reveil, etat["version"])
        assert code == 200, recu
        return recu


class FauxReveil:
    """Se connecte, interroge le serveur sans arrêt comme le vrai, et garde tout ce qu'il reçoit."""

    def __init__(self, serveur, serie):
        self.url = f"https://127.0.0.1:{serveur.https}/socket.io/?EIO=3&transport=polling"
        self.serie, self.recus, self.brut, self.vivant = serie, [], [], True
        self.connecter()

    def connecter(self):
        code, corps = http(self.url, serial=self.serie)
        assert code == 200, code
        self.sid = json.loads(decoder(corps)[0][1:])["sid"]
        threading.Thread(target=self._ecouter, args=(self.sid,), daemon=True).start()
        attendre(lambda: '42["authenticated","local"]' in self.brut)
        self.dire("REGISTER:", "AA:BB")

    def _ecouter(self, sid):
        while self.vivant and self.sid == sid:
            try:
                code, corps = http(f"{self.url}&sid={sid}")
            except OSError:
                return
            for paquet in decoder(corps) if code == 200 else []:
                self.brut.append(paquet)
                if paquet.startswith("42"):
                    nom, contenu = json.loads(paquet[2:])
                    assert isinstance(contenu, str), "le réveil n'accepte qu'une chaîne"
                    if nom == "response":
                        self.recus.append(json.loads(contenu))

    def dire(self, nom, contenu):
        contenu = contenu if isinstance(contenu, str) else json.dumps(contenu)
        code, _ = http(f"{self.url}&sid={self.sid}", coder(["42" + json.dumps([nom, contenu], ensure_ascii=False)]))
        assert code == 200, code

    def interne(self, action, **details):
        self.dire("INTERNAL:", {"ACTION": action, "INTERNAL": details})

    def partir(self):
        self.vivant = False

    def attendre(self, condition, secondes=12):
        """Le premier message reçu qui convient. `condition` : une fonction, ou le numéro d'une action."""
        convient = condition if callable(condition) else lambda m: m.get("action") == condition
        return attendre(lambda: next((m for m in self.recus if convient(m)), None), secondes)

    def actions(self):
        return [m.get("action") for m in self.recus]
