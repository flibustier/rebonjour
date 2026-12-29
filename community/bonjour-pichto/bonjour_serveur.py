#!/usr/bin/env python3
# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Liaison avec le reveil Holi Bonjour : HTTPS et Socket.IO (Engine.IO 3, mode polling).

Ce module ne fait que tenir la connexion. Le serveur a lancer est bonjour_alarmes.py.
"""
import argparse
import base64
import json
import os
import queue
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

NAME = "bonjour-main.bonjour.ws"
LOCK = threading.Lock()
SESSIONS = {}
SESSIONS_MAX = 5  # le reveil n'en a qu'une ; une coupure peut en laisser d'anciennes
JOURNAL = ""
PING_INTERVAL, PING_TIMEOUT = 25, 60
HIDDEN = {"wifi-pw", "token"}
FIXE = "My secret password"  # valeur constante de `wifi-pw`, selon flibustier


def montrer(nom, valeur):
    """Valeur d'en-tete pour le journal, sans jamais ecrire un secret."""
    if nom.lower() not in HIDDEN:
        return valeur
    if nom.lower() != "wifi-pw":
        return "(masque)"
    fixe = valeur.strip() in (FIXE, base64.b64encode(FIXE.encode()).decode())
    return "(texte fixe, pas le vrai mot de passe)" if fixe else "(masque, valeur differente du texte fixe)"


def log(message):
    line = f"{time.strftime('%H:%M:%S')} {message}"
    with LOCK:
        print(line, flush=True)
        with open(JOURNAL, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def encode_payload(packets):
    """Format texte d'Engine.IO 3 : longueur en unites UTF-16, puis paquet."""
    return "".join(f"{len(p.encode('utf-16-le')) // 2}:{p}" for p in packets).encode("utf-8")


def decode_payload(body):
    """Accepte les formats texte et binaire d'Engine.IO 3."""
    packets = []
    if body[:1] in (b"\x00", b"\x01"):
        at = 0
        while at < len(body):
            is_binary = body[at] == 1
            end = body.index(b"\xff", at + 1)
            size = int("".join(str(n) for n in body[at + 1:end]))
            data = body[end + 1:end + 1 + size]
            packets.append(data if is_binary else data.decode("utf-8", "replace"))
            at = end + 1 + size
        return packets
    raw, at = body.decode("utf-8", "replace").encode("utf-16-le"), 0
    colon = ":".encode("utf-16-le")
    while at < len(raw):
        end = at
        while raw[end:end + 2] != colon:
            end += 2
            if end >= len(raw):
                raise ValueError("longueur absente")
        size = int(raw[at:end].decode("utf-16-le")) * 2
        packets.append(raw[end + 2:end + 2 + size].decode("utf-16-le", "replace"))
        at = end + 2 + size
    return packets


class Session:
    def __init__(self):
        self.sid = uuid.uuid4().hex[:20]
        self.out = queue.Queue()

    def receive(self, packet):
        if isinstance(packet, bytes):
            log(f"<<< DONNEES BINAIRES, {len(packet)} octets, debut : {packet[:48].hex()}")
            return
        if packet.startswith("2"):
            self.out.put("3" + packet[1:])
        elif packet.startswith("1"):
            log("Le reveil ferme la session")
            self.out.put("6")
        elif packet.startswith("40/"):
            log(f"<<< ESPACE DE NOMS {packet[2:]}")
            self.out.put(packet.split("?")[0].rstrip(",") + ",")
        elif packet.startswith("42"):
            start = packet.find("[")
            text = packet[start:]
            try:
                text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
            except ValueError:
                pass
            prefix = packet[2:start]
            log(f"<<< EVENEMENT{' (attend un accuse : ' + prefix + ')' if prefix else ''}\n{text}")
        else:
            log(f"<<< PAQUET {packet[:3000]}")


def ouvrir(session):
    SESSIONS[session.sid] = session
    for ancienne in list(SESSIONS)[:-SESSIONS_MAX]:
        SESSIONS.pop(ancienne, None)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", kind="text/plain; charset=UTF-8"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(size, 50_000_000)) if size else b""
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}

        if not url.path.startswith("/socket.io"):
            # L'empreinte vocale est une donnee sensible : jamais dans le journal.
            shown = (f"(empreinte vocale, {len(body)} octets)" if "biometry" in url.path
                     else body[:3000].decode("utf-8", "backslashreplace"))
            log(f"AUTRE REQUETE {self.command} {self.path}\n{shown}")
            self.reply(404)
            return
        if query.get("transport") != "polling":
            log(f"Transport non gere : {query.get('transport')}")
            self.reply(400)
            return

        sid = query.get("sid")
        if sid is None:
            session = Session()
            ouvrir(session)
            shown = "\n".join(
                f"  {k}: {montrer(k, v)}" for k, v in self.headers.items())
            log(f"NOUVELLE SESSION {session.sid}\n{shown}")
            hello = json.dumps({"sid": session.sid, "upgrades": [],
                                "pingInterval": PING_INTERVAL * 1000,
                                "pingTimeout": PING_TIMEOUT * 1000}, separators=(",", ":"))
            session.out.put("40")
            self.reply(200, encode_payload(["0" + hello]))
            return
        session = SESSIONS.get(sid)
        if session is None:
            self.reply(400, b'{"code":1,"message":"Session ID unknown"}', "application/json")
            return
        if self.command == "POST":
            try:
                packets = decode_payload(body)
            except ValueError as error:
                log(f"Contenu illisible ({error}) : {body[:300]!r}")
                self.reply(400)
                return
            for packet in packets:
                session.receive(packet)
            self.reply(200, b"ok")
            return
        try:
            packets = [session.out.get(timeout=PING_INTERVAL + PING_TIMEOUT)]
            while not session.out.empty():
                packets.append(session.out.get_nowait())
        except queue.Empty:
            SESSIONS.pop(sid, None)
            log(f"Session {sid} expiree")
            packets = ["1"]
        self.reply(200, encode_payload(packets))

    do_GET = do_POST = do_PUT = do_DELETE = do_OPTIONS = handle_any


class Server(ThreadingHTTPServer):
    daemon_threads = True
    context = None

    def finish_request(self, request, address):
        request.settimeout(20)
        try:
            stream = self.context.wrap_socket(request, server_side=True)
        except OSError as error:
            log(f"{address[0]} : connexion TLS echouee : {error}")
            return
        try:
            Handler(stream, address, self)
        except OSError as error:
            log(f"{address[0]} : connexion interrompue : {error!r}")
        finally:
            stream.close()


def certificate(folder):
    conf, key, cert = (os.path.join(folder, n) for n in ("c.cnf", "k.pem", "c.pem"))
    with open(conf, "w") as handle:
        handle.write("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                     f"[dn]\nCN={NAME}\n[ext]\nsubjectAltName=DNS:{NAME},DNS:*.bonjour.ws\n")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
                    "-sha256", "-config", conf, "-keyout", key, "-out", cert],
                   check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


def main():
    global JOURNAL
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--journal", default=os.devnull)
    args = parser.parse_args()
    JOURNAL = args.journal
    with tempfile.TemporaryDirectory() as folder:
        Server.context = certificate(folder)
    try:
        server = Server(("0.0.0.0", args.port), Handler)
    except OSError as error:
        sys.exit(f"Port {args.port} indisponible ({error}). Un autre serveur tourne-t-il deja ?")
    log(f"Serveur pret sur le port {args.port}. Journal : {JOURNAL}")
    server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nArret.")
