#!/usr/bin/env python3
"""Serves the web page, for one or several clocks. Python 3.9+, standard library only.

    python3 serve.py [config.json]

Each clock has its own server (../server/rebonjour.py). This program shows the page and passes its requests to the server
of the chosen clock. The page has no password: keep it on your home network.
"""
import base64, json, os, random, re, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import radios

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = {
    "listen": "0.0.0.0:8088",
    "clocks": [{"id": "clock", "name": "Réveil", "api": "http://127.0.0.1:8099"}],      # "api" of each server
    "hosts": [],                        # names you use to open the page, e.g. "clock.example.org". IP addresses and .local names always work
}
SAFE_HOST = re.compile(r"(\d+\.\d+\.\d+\.\d+|[a-z0-9-]+(\.local)?)")
OPS = {"config", "parler", "voix", "essai", "mot", "radio"}
MAX_RADIOS = 30
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
conf, clocks, pool = {}, {}, ThreadPoolExecutor(8)


def ask(clock, path, d=None, timeout=8):
    """A request to the server of one clock."""
    r = urllib.request.Request(clocks[clock]["api"] + path, json.dumps(d).encode() if d is not None else None, {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as f: return json.load(f)


def connected(clock):
    try: return ask(clock, "/state", timeout=2)["connected"]
    except (OSError, ValueError, KeyError): return False


def everyone(op, data=None):
    """The same request to every clock: they share the radios. Refused as soon as one of them cannot answer."""
    out = {}
    for i, c in clocks.items():
        try: r = ask(i, "/page", {"op": op, "data": data})
        except (OSError, ValueError): raise radios.Refused(f"Le serveur du réveil {c['name']} ne répond pas. Réessayez quand il sera revenu.")
        if r["code"] != 200: raise radios.Refused(f"{c['name']} : {r['body'].get('erreur')}")
        out[i] = r["body"]
    return out


# ---- radios added from the page ----------------------------------------------
def radio_search(d):
    text = str(d["q"]).strip()[:60]
    return {"radios": radios.search(text) if len(text) > 1 else []}


def radio_logo(d):
    b, kind = radios.picture(str(d["url"]).strip())
    return {"image": f"data:{kind};base64," + base64.b64encode(b).decode()}


def radio_save(d):
    name = re.sub(r"\s+", " ", str(d.get("nom", ""))).strip()
    if not 2 <= len(name) <= 30 or not re.search(r"[^\W_]{2}", name): raise radios.Refused("Le nom doit faire de 2 à 30 caractères.")
    pictures = {k: d[k].split(",", 1)[-1] for k in ("logos", "ecrans") if d.get(k)}
    for p in pictures.values():
        b = base64.b64decode(p, validate=True)
        if b[:3] != b"\xff\xd8\xff" or len(b) > 250_000: raise radios.Refused("Logo illisible.")
    found = radios.stream(str(d.get("url", "")).strip())
    known, id = set().union(*(s["mes_radios"] for s in everyone("etat").values())), d.get("id")
    if id and id not in known: raise radios.Refused("Cette radio n’existe plus.")
    if not id:
        if len(known) >= MAX_RADIOS: raise radios.Refused(f"{MAX_RADIOS} radios au maximum.")
        if len(pictures) != 2: raise radios.Refused("Logo manquant.")
        id = "".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=8))         # letters only: the clock ignores an address that contains 400
    everyone("radio-save", {"id": id, "nom": name, "url": found["url"], **pictures})
    return {"id": id, "format": found["format"]}


def radio_remove(d):
    """Not while a clock needs it: the alarm would ring without it."""
    id = str(d["id"])
    for i, s in everyone("etat").items():
        a = next((a for a in s["config"]["reveils"] if a.get("radio") == id), None)
        if a: raise radios.Refused(f"L’alarme de {a['heure']} du réveil {clocks[i]['name']} utilise cette radio. Changez d’abord sa sonnerie.")
        if s["config"].get("radio", {}).get("station") == id: raise radios.Refused(f"C’est la radio par défaut du réveil {clocks[i]['name']}. Choisissez-en une autre d’abord, dans Réglages.")
    everyone("radio-remove", {"id": id})
    return {"ok": True}


RADIOS = {"radio/chercher": radio_search, "radio/logo": radio_logo, "radio/enregistrer": radio_save, "radio/supprimer": radio_remove}


# ---- HTTP --------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def log_message(self, *a): pass

    def reply(self, code, body, kind="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(b))), ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"),
                     ("Referrer-Policy", "no-referrer"), ("Cache-Control", "max-age=86400" if kind.startswith("image/") else "no-store")): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def allowed(self):
        # A hostile website could make its own name lead to this address, and use the page through your browser.
        host = self.headers.get("Host", "").rsplit(":", 1)[0].lower() if ":" in self.headers.get("Host", "") else self.headers.get("Host", "").lower()
        if SAFE_HOST.fullmatch(host) or host in conf["hosts"]: return True
        self.reply(403, {"erreur": "Adresse non autorisée"}); return False

    def clock(self, url):
        i = parse_qs(url.query).get("reveil", [""])[0] or next(iter(clocks))
        if i in clocks: return i
        self.reply(404, {"erreur": "Réveil inconnu"})

    def forward(self, url, d):
        i = self.clock(url)
        if not i: return
        others = {k: pool.submit(connected, k) for k in clocks if k != i}
        try: r = ask(i, "/page", d)
        except (OSError, ValueError): return self.reply(502, {"erreur": f"Le serveur du réveil {clocks[i]['name']} ne répond pas."})
        body = r["body"]
        if "config" in body: body.update(reveil=i, reveils=[{"id": k, "nom": c["name"], "connecte": others[k].result() if k in others else body["connecte"]} for k, c in clocks.items()])
        self.reply(r["code"], body)

    def do_GET(self):
        if not self.allowed(): return
        url = urlsplit(self.path)
        if url.path == "/":
            with open(os.path.join(HERE, "index.html"), "rb") as f: return self.reply(200, f.read(), "text/html; charset=utf-8")
        if url.path == "/api/etat": return self.forward(url, {"op": "etat"})
        if re.fullmatch(r"/logo/[\w-]+", url.path):
            for i in clocks:
                try:
                    with urllib.request.urlopen(clocks[i]["api"] + url.path, timeout=12) as f:
                        kind = f.headers.get("Content-Type", "")
                        if kind.startswith("image/") and "svg" not in kind: return self.reply(200, f.read(), kind)
                except (OSError, ValueError): pass
        self.reply(404, {"erreur": "Page inconnue"})

    def do_POST(self):
        if not self.allowed(): return
        url = urlsplit(self.path); op = url.path[5:] if url.path.startswith("/api/") else ""
        if self.headers.get("X-Reveil") != "1": return self.reply(403, {"erreur": "Requête refusée"})       # another website cannot send this header
        if op not in OPS and op not in RADIOS: return self.reply(404, {"erreur": "Commande inconnue"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= (900_000 if op == "radio/enregistrer" else 100_000): raise ValueError
            d = json.loads(self.rfile.read(n))
            if not isinstance(d, dict): raise ValueError
        except ValueError: return self.reply(400, {"erreur": "Demande illisible"})
        if op in OPS: return self.forward(url, {"op": op, "data": d, "version": self.headers.get("X-Version")})
        try: self.reply(200, RADIOS[op](d))
        except radios.Refused as e: self.reply(400, {"erreur": str(e)})
        except (KeyError, TypeError, ValueError, AttributeError): self.reply(400, {"erreur": "Demande incorrecte"})


class Server(ThreadingHTTPServer):
    request_queue_size, daemon_threads = 64, True       # the page asks for all the logos at once


def main():
    given = {}
    path = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    if len(sys.argv) > 1 or os.path.exists(path):
        with open(path) as f: given = json.load(f)
    unknown = set(given) - set(DEFAULTS)
    if unknown: sys.exit(f"unknown settings in {path}: {', '.join(sorted(unknown))}")
    conf.update({**DEFAULTS, **given}); conf["hosts"] = {h.lower() for h in conf["hosts"]}
    clocks.update({c["id"]: c for c in conf["clocks"]})
    if len(clocks) != len(conf["clocks"]) or not clocks: sys.exit("each clock needs its own id")
    host, port = conf["listen"].rsplit(":", 1)
    print(time.strftime("%Y-%m-%d %H:%M:%S"), f"page on http://{conf['listen']}/ for {', '.join(c['name'] for c in clocks.values())}", flush=True)
    Server((host, int(port)), Handler).serve_forever()


if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: pass
