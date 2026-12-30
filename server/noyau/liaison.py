# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""La liaison avec les réveils : HTTPS et Socket.IO (Engine.IO 3, « long polling »).

Le protocole est décrit dans ../../docs/protocol.md. Ce fichier ne sait rien des alarmes.
"""
import json
import os
import ssl
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .outils import journal, lancer

# 99300 efface le Wi-Fi et l'empreinte vocale, 99301 et 99302 le Wi-Fi, 79012 l'empreinte ; 79020 ouvre le
# réseau de réglage.
INTERDITES = {99300, 99301, 99302, 79012, 79020}
REGLAGES = {"language", "clock", "measurement", "timezone", "luminosity"}
PATIENCE = 5  # le réveil abandonne après 10 s sans réponse : on lui répond toujours avant


def verifier(contenu):
    """Aucun message qui effacerait les réglages du réveil. Lève ValueError."""
    if not isinstance(contenu, dict):
        raise ValueError("un objet JSON est attendu")
    action = contenu.get("action", 0)
    # Le réveil lit aussi "99300", 99300.5 ou un nombre trop grand, en les ramenant à 99300.
    if type(action) is not int or not 0 <= action < 2 ** 31:
        raise ValueError("le numéro d'une action est un nombre entier")
    if action in INTERDITES:
        raise ValueError("cette action efface les réglages du réveil : refusée")
    if action == 79001 and not REGLAGES <= set(contenu):
        manquent = ", ".join(sorted(REGLAGES - set(contenu)))
        raise ValueError(f"79001 remettrait à zéro ce qui manque : {manquent}")
    for etape in contenu.get("routine") or []:
        verifier(etape)


def coder(paquets):
    """Format texte d'Engine.IO 3 : longueur en unités UTF-16, puis paquet."""
    return "".join(f"{len(p.encode('utf-16-le')) // 2}:{p}" for p in paquets).encode("utf-8")


def decoder(corps):
    """Accepte les formats texte et binaire d'Engine.IO 3."""
    paquets, place = [], 0
    if corps[:1] in (b"\x00", b"\x01"):
        while place < len(corps):
            fin = corps.index(b"\xff", place + 1)
            taille = int("".join(str(n) for n in corps[place + 1:fin]))
            donnees = corps[fin + 1:fin + 1 + taille]
            paquets.append(donnees if corps[place] == 1 else donnees.decode("utf-8", "replace"))
            place = fin + 1 + taille
        return paquets
    brut, deux_points = corps.decode("utf-8", "replace").encode("utf-16-le"), ":".encode("utf-16-le")
    while place < len(brut):
        fin = place
        while brut[fin:fin + 2] != deux_points:
            fin += 2
            if fin >= len(brut):
                raise ValueError("longueur absente")
        taille = int(brut[place:fin].decode("utf-16-le")) * 2
        paquets.append(brut[fin + 2:fin + 2 + taille].decode("utf-16-le", "replace"))
        place = fin + 2 + taille
    return paquets


class Session:
    """Une connexion d'un réveil. Il en ouvre une nouvelle à chaque coupure."""

    def __init__(self, reveil):
        self.sid, self.reveil = uuid.uuid4().hex[:20], reveil
        self.vu, self.file, self.condition = time.time(), [], threading.Condition()

    def ouvrir(self):
        self.envoyer("40")  # « connecté » : le réveil l'attend sans jamais le demander
        # Sans cet évènement il raccroche après 10 s. Ne jamais envoyer `unauthorized` : il effacerait ses jetons.
        minuterie = threading.Timer(0.3, self.emettre, ("authenticated", "local"))
        minuterie.daemon = True
        minuterie.start()

    def envoyer(self, paquet):
        with self.condition:
            self.file.append(paquet)
            self.condition.notify_all()

    def emettre(self, nom, texte):
        self.envoyer("42" + json.dumps([nom, texte], ensure_ascii=False, separators=(",", ":")))

    def repondre(self, contenu):
        """Le réveil n'accepte qu'une chaîne qui contient du JSON. Un objet fait planter son appli."""
        verifier(contenu)
        self.emettre("response", json.dumps(contenu, ensure_ascii=False, separators=(",", ":")))

    def attendre(self):
        with self.condition:
            if not self.file:
                self.condition.wait(PATIENCE)
            paquets, self.file = self.file, []
        self.vu = time.time()
        return paquets or ["6"]  # rien à dire

    def recevoir(self, paquet):
        self.vu = time.time()
        if not isinstance(paquet, str):
            return
        if paquet.startswith("2"):
            self.envoyer("3" + paquet[1:])  # ping, pong
        elif paquet.startswith(("1", "41")):
            self.reveil.deconnecter(self)
        elif paquet.startswith("40/"):
            self.envoyer(paquet.split("?")[0].rstrip(",") + ",")
        elif paquet.startswith("42"):
            try:
                nom, *arguments = json.loads(paquet[paquet.index("["):])
                contenu = arguments[0] if arguments else None
                if isinstance(contenu, str) and contenu.startswith("{"):
                    contenu = json.loads(contenu)
            except (ValueError, TypeError) as erreur:
                journal(f"Évènement illisible : {erreur!r}")
                return
            lancer(self.reveil.recevoir, self, nom, contenu)


class Requete(BaseHTTPRequestHandler):
    """Base des trois petits serveurs HTTP : réveils, radios, page."""
    protocol_version, timeout = "HTTP/1.1", 60

    def log_message(self, *a):
        pass

    def repondre(self, code, corps=b"", genre="text/plain; charset=utf-8", **entetes):
        self.send_response(code)
        self.send_header("Content-Type", genre)
        self.send_header("Content-Length", str(len(corps)))
        for nom, valeur in entetes.items():
            self.send_header(nom.replace("_", "-"), valeur)
        self.end_headers()
        self.wfile.write(corps)

    def corps(self, maximum=1_000_000):
        taille = int(self.headers.get("Content-Length") or 0)
        if not 0 <= taille <= maximum:
            raise ValueError("taille incorrecte")
        return self.rfile.read(taille)


class Ecoute(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 64  # la page demande tous les logos à la fois

    def handle_error(self, request, client_address):
        journal(f"{client_address[0]} : connexion interrompue ({repr(sys.exc_info()[1])[:120]})")


def ecouter(adresse, port, classe, contexte=None):
    serveur = Ecoute((adresse, port), classe)
    if contexte:
        serveur.socket = contexte.wrap_socket(serveur.socket, server_side=True, do_handshake_on_connect=False)
    lancer(serveur.serve_forever)
    return serveur


def requete_reveil(serveur):
    """Les requêtes des réveils, sur le port 443. `serveur.reveils` : {numéro de série: Reveil}."""
    sessions = {}

    class Reveils(Requete):
        def setup(self):
            self.request.settimeout(15)
            self.request.do_handshake()
            super().setup()

        def session(self):
            url = urlsplit(self.path)
            if not url.path.startswith("/socket.io"):
                self.repondre(404)
                return None
            sid = parse_qs(url.query).get("sid", [None])[0]
            if sid:
                if sid not in sessions:
                    self.repondre(400, b'{"code":1,"message":"Session ID unknown"}', "application/json")
                return sessions.get(sid)
            serie = self.headers.get("serial") or ""
            reveil = serveur.reveils.get(serie)
            if reveil is None:
                journal(f'Refusé : le numéro de série "{serie[:40]}" n\'est pas dans "clocks"')
                self.repondre(403)
                return None
            nouvelle = Session(reveil)
            anciennes = [s for s, x in list(sessions.items()) if x.reveil is reveil]
            for ancienne in anciennes[:-3]:
                sessions.pop(ancienne, None)
            sessions[nouvelle.sid] = nouvelle
            nouvelle.ouvrir()
            accueil = {"sid": nouvelle.sid, "upgrades": [], "pingInterval": 25000, "pingTimeout": 60000}
            self.repondre(200, coder(["0" + json.dumps(accueil, separators=(",", ":"))]))
            return None

        def do_GET(self):
            session = self.session()
            if session:
                self.repondre(200, coder(session.attendre()))

        def do_POST(self):
            corps = self.corps(50_000_000)
            session = self.session()
            if not session:
                return
            try:
                paquets = decoder(corps)
            except ValueError:
                self.repondre(400)
                return
            for paquet in paquets:
                session.recevoir(paquet)
            self.repondre(200, b"ok")

    return Reveils


def certificat(dossier):
    """Un certificat fait sur place, une seule fois. Le réveil les accepte tous."""
    cert, cle = os.path.join(dossier, "cert.pem"), os.path.join(dossier, "key.pem")
    if not os.path.exists(cert):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                        "-subj", "/CN=bonjour-main.bonjour.ws", "-keyout", cle, "-out", cert],
                       check=True, capture_output=True)
        os.chmod(cle, 0o600)
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexte.load_cert_chain(cert, cle)
    return contexte
