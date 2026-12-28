#!/usr/bin/env python3
"""A small home server for the Holi Bonjour alarm clock. Python 3.9+, standard library only.

    python3 rebonjour.py [config.json]

It speaks to the clock (HTTPS, Socket.IO), keeps the alarms, relays web radios, and offers a small local
HTTP API to control everything. The protocol is described in ../docs/protocol.md.
"""
import array, json, math, os, re, socket, ssl, struct, subprocess, sys, threading, time, urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from page import Page

DEFAULTS = {
    "clocks": [],                       # serial numbers allowed to connect
    "https_port": 443,                  # the clock always connects to port 443
    "http_port": 8080,                  # radio lists and streams, read by the clock
    "public_url": "",                   # how the clock reaches http_port, e.g. http://192.168.1.10:8080
    "api": "127.0.0.1:8099",            # local API: no password, so keep it on this machine
    "data": "data",                     # alarms and certificate
    "settings": {"language": "en_US", "clock": 1, "measurement": "metric", "timezone": "Europe/Paris", "luminosity": 100},
    "snooze_minutes": 5,
    "radios": {},                       # {"fip": {"name": "FIP", "url": "https://…mp3", "image": "https://…jpg"}}
    "ask_url": "",                      # what you say is POSTed there; the JSON reply goes back to the clock
    "routine_url": "",                  # called when an alarm is stopped; the JSON reply goes to the clock, for example a morning routine
}
# 99300 erases the Wi-Fi settings and the voice print; 99301/99302 erase the Wi-Fi settings too; 79020 opens the setup network.
FORBIDDEN = {99300, 99301, 99302, 79020}
SOUNDS = [f"sound_{n}" for n in range(1, 9)]
DAYS_AHEAD = 7                          # rings of repeated alarms stored in the clock, in case this server is down
QUIET = 600                             # seconds after a ring during which the alarm list is not replaced


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def compact(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


# ---- alarms -----------------------------------------------------------------
class Alarms:
    """The server's list is the reference. The clock keeps its own copy and rings without us.
    An alarm is {"id", "time": "07:30", "days": [0..6] (0 = Monday), "sound", "radio"} or {"id", "timestamp", …} for a single ring.
    From the page: "name", "off": true, "skip": ["2026-12-31"]. "kind" is set on what is not a real alarm: "snooze", "trial"."""

    def __init__(self, path, radio_json):
        self.path, self.radio_json, self.lock = path, radio_json, threading.RLock()
        self.state = {"n": 0, "last_ring": 0, "alarms": []}
        if os.path.exists(path):
            with open(path) as f: self.state = json.load(f)

    def _save(self):
        with open(self.path + ".tmp", "w") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
        os.replace(self.path + ".tmp", self.path)

    def add(self, d, radios=(), kind=None):
        a = {"sound": d.get("sound", "sound_1"), "radio": d.get("radio")}
        if kind: a["kind"] = kind
        if a["sound"] not in SOUNDS: raise ValueError("sound must be sound_1 to sound_8")
        if a["radio"] and a["radio"] not in radios: raise ValueError("unknown radio")
        if "timestamp" in d:
            a["timestamp"] = int(d["timestamp"])
            if a["timestamp"] <= time.time(): raise ValueError("this time is in the past")
        else:
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(d.get("time")))
            if not m: raise ValueError('expected "timestamp" (seconds) or "time" (HH:MM)')
            a["time"] = f"{int(m[1]):02d}:{m[2]}"
            days = d.get("days") or []
            if not all(isinstance(x, int) and 0 <= x <= 6 for x in days): raise ValueError("days are numbers from 0 (Monday) to 6")
            if days: a["days"] = sorted(set(days))
            else: a["timestamp"] = self._rings(a, 1)[0]; del a["time"]
        with self.lock:
            self.state["n"] += 1
            a["id"] = f"a{self.state['n']}"
            self.state["alarms"].append(a); self._save()
        return a

    def remove(self, id):
        with self.lock:
            a = next((a for a in self.state["alarms"] if a["id"] == id), None)
            if a: self.state["alarms"].remove(a); self._save()
            return a

    def _rings(self, a, days):
        """Future ring times of one alarm. Uses this machine's time zone, daylight saving included."""
        now = time.time()
        if a.get("off"): return []
        if "timestamp" in a: return [a["timestamp"]] if a["timestamp"] > now else []
        h, m = map(int, a["time"].split(":")); today = datetime.now().date(); out = []
        for k in range(days + 1):
            d = today + timedelta(days=k)
            if d.weekday() in a.get("days", range(7)) and d.isoformat() not in a.get("skip", ()):
                t = int(datetime(d.year, d.month, d.day, h, m).timestamp())
                if t > now: out.append(t)
        return out

    def rings(self, only=None):
        """What the clock must store. Each ring gets its own id: the clock would otherwise reuse the time of an older one."""
        with self.lock:
            out = []
            for a in [only] if only else self.state["alarms"]:
                for t in self._rings(a, DAYS_AHEAD):
                    r = {"id": f"{a['id']}-{t}", "timestamp": t, "hasCondition": False, "default_sound": a["sound"]}
                    if a["radio"]: r["player"] = self.radio_json(a["radio"])
                    out.append(r)
            return sorted(out, key=lambda r: r["timestamp"])

    def listing(self):
        with self.lock: return [dict(a) for a in self.state["alarms"]]

    def rang(self, t):
        with self.lock: self.state["last_ring"] = max(self.state["last_ring"], t); self._save()

    def tidy(self):
        with self.lock:
            now = time.time()
            left = [a for a in self.state["alarms"] if a.get("timestamp", now) > now - 60]
            if len(left) < len(self.state["alarms"]): self.state["alarms"] = left; self._save()

    def wait_before_sync(self):
        # Action 100 replaces everything: a snooze made while we were offline only exists in the clock, so leave it time to ring.
        with self.lock: return max(0, self.state["last_ring"] + QUIET - time.time())


# ---- Engine.IO v3 / Socket.IO, long polling only ----------------------------
class Session:
    def __init__(self, sid, serial):
        self.sid, self.serial, self.queue, self.cond = sid, serial, [], threading.Condition()
        self.registered, self.seen = False, time.time()

    def send(self, packet):
        with self.cond: self.queue.append(packet); self.cond.notify_all()

    def poll(self, patience=5):
        # The clock's HTTP client gives up after 10 s without an answer: never hold the request that long.
        with self.cond:
            if not self.queue: self.cond.wait(patience)
            out, self.queue = self.queue, []
        self.seen = time.time()
        return out or ["6"]                                 # noop

    def respond(self, d):
        """The clock only accepts a string that contains JSON. An object crashes its app."""
        self.send("42" + compact(["response", compact(d)]))


def encode(packets): return "".join(f"{len(p)}:{p}" for p in packets)


def decode(body):
    i = 0
    while (j := body.find(":", i)) > 0:
        n = int(body[i:j]); yield body[j + 1:j + 1 + n]; i = j + 1 + n


class Bonjour:
    def __init__(self, conf):
        self.conf, self.sessions, self.n, self.dirty = conf, {}, 0, False
        self.sensor, self.last_rings = None, []
        self.asked = {}                                     # radio -> stop signal of its last request
        self.playing = {"radio": None, "stream": None, "at": 0}     # at: last time the clock took some sound
        self.known = set()                                  # ids of the rings the clock has received
        self.quiet_until = 0                                # a routine is playing: any message would stop it
        os.makedirs(conf["data"], exist_ok=True)
        self.alarms = Alarms(os.path.join(conf["data"], "alarms.json"), self.radio_json)
        self.page = Page(self)

    def radio_json(self, r):
        d = self.conf["radios"].get(r) or {"name": r}
        return {"type": "webradio", "uri": f"{self.conf['public_url']}/radio/{r}.txt",
                # An empty or missing imageUrl crashes the app. An address that answers 404 is fine: it shows its own picture.
                "metadata": {"type": "radio", "stationName": d["name"], "imageUrl": d.get("image") or f"{self.conf['public_url']}/radio/{r}.jpg"}}

    def open(self, serial):
        self.n += 1
        s = Session(f"rebonjour{self.n:04d}{int(time.time()) % 100000}", serial)
        for old in list(self.sessions)[:-3]: self.sessions.pop(old, None)
        self.sessions[s.sid] = s
        s.send("40")                                        # Socket.IO "connected": the clock waits for it and never asks
        # Without this event the clock hangs up after 10 s. The argument must be a string.
        threading.Timer(0.3, s.send, ('42["authenticated","local"]',)).start()
        return s

    def current(self):
        alive = [s for s in self.sessions.values() if s.registered and time.time() - s.seen < 30]
        return alive[-1] if alive else None

    def cut_radio(self):
        """Ends the relayed streams. The clock keeps the connection open for minutes after it stops playing."""
        self.playing.update(radio=None, stream=None)
        for stop in list(self.asked.values()): stop.set()

    def fill(self, d):
        """{"action": 78010, "radio": "fip"} is enough: the address and the picture are added here, also inside a routine."""
        if d.get("action") == 78010 and "player" not in d: return {"action": 78010, "player": self.radio_json(d.get("radio"))}
        if isinstance(d.get("routine"), list): return {**d, "routine": [self.fill(x) if isinstance(x, dict) else x for x in d["routine"]]}
        return d

    def tell(self, s, d):
        if not isinstance(d, dict): return s.respond(d)
        d = self.fill(d); s.respond(d)
        self.quiet_until = time.time() + routine_length(d) if d.get("action") == 80100 else 0
        a, ids = d.get("action"), {r.get("id") for r in d.get("alarms") or []}
        if a == 100: self.known = ids
        elif a in (99, 101, 120): self.known |= ids
        elif a == 103: self.known -= ids
        elif a == 102: self.cut_radio()
        self.page.saw(a)

    def respond(self, d):
        s = self.current()
        if s: self.tell(s, d)
        return s is not None

    # -- packets from the clock
    def packet(self, s, p):
        s.seen = time.time()
        if p[:1] == "2": s.send("3" + p[1:])                # ping -> pong
        elif p[:1] == "1" or p[:2] == "41": s.registered = False
        elif p[:2] == "42":
            try:
                name, *args = json.loads(p[2:])
                arg = json.loads(args[0]) if args and args[0].startswith("{") else (args or [None])[0]
            except (ValueError, AttributeError) as e:
                return log("unreadable event", repr(e))
            threading.Thread(target=self.event, args=(s, name, arg), daemon=True).start()

    def event(self, s, name, arg):
        if name == "REGISTER:":
            log("clock connected"); time.sleep(1)
            s.respond({"action": 79001, **self.conf["settings"]})
            self.dirty = s.registered = True                # the keeper then sends the alarms
            self.page.connected()
        elif name == "ASR:":
            self.tell(s, self.answer(str(arg.get("ASR") or "")))
        elif name == "INTERNAL:":
            a, p = arg.get("ACTION"), arg.get("INTERNAL") or {}
            if a in ("SNOOZE", "STOP_ALARM"):               # a radio still loading would start after the snooze and play on: cut it here
                self.cut_radio()
            if str(a).startswith("TRIGGER_WORD_DETECT") and "BUTTON" not in a: self.page.heard_wake_word()
            if a == "STOP_ALARM" and self.conf["routine_url"]: self.routine(s)
            if a == "SNOOZE": self.tell(s, self.snooze())      # it keeps ringing until we answer
            elif a == "SENSOR": self.sensor = self.read_sensor(p)
            elif a != "BIOMETRY": log("clock:", a)

    @staticmethod
    def read_sensor(p):
        def value(v):                                       # "24.77" means 24 + 77/1000: the clock drops the zeros
            a, _, b = str(v).partition(".")
            return int(a) + int(b or 0) / 1000
        try: return {"temperature": value(p["TEMPERATUR"]), "humidity": value(p["HUMIDITY"]), "at": int(time.time())}
        except (KeyError, ValueError): return None          # some clocks send empty values

    def snooze(self):
        return {"action": 120, "alarms": self.expect(self.alarms.rings(self.alarms.add({"timestamp": time.time() + 60 * self.conf["snooze_minutes"]}, kind="snooze")))}

    def expect(self, rings):                                # remember when the clock will ring, see wait_before_sync
        self.last_rings = sorted({*self.last_rings, *(r["timestamp"] for r in rings)})
        return rings

    def add_alarm(self, d, kind=None):
        a = self.alarms.add(d, self.conf["radios"], kind)
        self.respond({"action": 99, "alarms": self.expect(self.alarms.rings(a))})       # offline: sent when the clock comes back
        return a

    def remove_alarm(self, id):
        a = self.alarms.remove(id); rings = self.alarms.rings(a) if a else []
        if rings: self.respond({"action": 103, "alarms": rings})                        # never with an empty list: it would cancel everything
        return a is not None

    def answer(self, text):
        if not self.conf["ask_url"]: return {"speech": text or "?"}    # no brain plugged in: repeat what was understood
        try:
            r = urllib.request.Request(self.conf["ask_url"], compact({"text": text}).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(r, timeout=20) as f: d = json.load(f)
            check(d); return d
        except Exception as e:
            log("ask_url failed:", repr(e))
            return {"speech": "Désolé, je n'ai pas pu répondre." if self.conf["settings"].get("language", "").startswith("fr") else "Sorry, I could not answer."}

    def routine(self, s):
        """After an alarm. If something fails, say nothing: the alarm did its job."""
        time.sleep(2)                                       # let the clock come back to its face
        try:
            r = urllib.request.Request(self.conf["routine_url"], b'{"event":"alarm_stopped"}', {"Content-Type": "application/json"})
            with urllib.request.urlopen(r, timeout=20) as f: d = json.load(f)
            if not d: return
            check(d)
            if self.current() is s: self.tell(s, d)
        except Exception as e: log("routine_url failed:", repr(e))

    # -- keep the clock's copy of the alarms up to date
    def keeper(self):
        last_sync = time.time()
        while True:
            time.sleep(1)
            try:
                now = time.time()
                if now < self.quiet_until: continue
                due = [t for t in self.last_rings if t <= now]
                if due: self.last_rings = [t for t in self.last_rings if t > now]; self.alarms.rang(due[-1])
                self.alarms.tidy()
                if not (self.dirty or now - last_sync > 12 * 3600) or self.alarms.wait_before_sync() or not self.current(): continue
                rings = self.alarms.rings()
                if rings and rings[0]["timestamp"] - now < 10: continue      # about to ring: do not touch anything
                self.dirty = False
                if self.respond({"action": 100, "alarms": rings}):
                    last_sync, self.last_rings = now, []; self.expect(rings)
                    log("alarms sent:", len(rings))
                else: self.dirty = True
            except Exception as e: log("keeper:", repr(e))


def routine_length(d):
    """Seconds, more or less: the clock does not say when it has finished."""
    steps = [d, *(x for x in d.get("routine") or [] if isinstance(x, dict))]
    said = [str(x.get("speech") or "") for e in steps for x in [e, *(y for k in ("data", "events") for y in e.get(k) or [] if isinstance(y, dict))]]
    return 4 + sum(2.5 + len(t) / 12 for t in said if t)


def check(d):
    if not isinstance(d, dict): raise ValueError("a JSON object is expected")
    for x in d.get("routine") or []: check(x)
    if d.get("action") in FORBIDDEN: raise ValueError("this action erases the clock's settings: refused")


# ---- HTTP -------------------------------------------------------------------
class Base(BaseHTTPRequestHandler):
    protocol_version, timeout = "HTTP/1.1", 60
    app = None                                              # the Bonjour object

    def log_message(self, *a): pass

    def reply(self, code, body, ctype="text/plain; charset=utf-8"):
        body = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def body(self): return self.rfile.read(int(self.headers.get("Content-Length") or 0))


class Clock(Base):
    """Port 443, for the clock."""

    def setup(self):
        self.request.settimeout(15); self.request.do_handshake(); super().setup()

    def session(self):
        u = urlparse(self.path)
        if not u.path.startswith("/socket.io"): return self.reply(404, "")
        sid = parse_qs(u.query).get("sid", [None])[0]
        if sid:
            s = self.app.sessions.get(sid)
            return s or self.reply(400, '{"code":1,"message":"Session ID unknown"}')
        serial = self.headers.get("serial") or ""
        if serial not in self.app.conf["clocks"]:
            log(f'refused: clock with serial "{serial[:40]}" is not in "clocks"')
            return self.reply(403, "")
        s = self.app.open(serial)
        self.reply(200, encode(["0" + compact({"sid": s.sid, "upgrades": [], "pingInterval": 25000, "pingTimeout": 60000})]))

    def do_GET(self):
        s = self.session()
        if s: self.reply(200, encode(s.poll()))

    def do_POST(self):
        body = self.body().decode("utf-8", "replace"); s = self.session()
        if s:
            for p in decode(body): self.app.packet(s, p)
            self.reply(200, "ok")


def beeps():
    """Endless WAV: three beeps, then a pause. Played when a radio does not answer, so that an alarm is never silent."""
    rate, out = 16000, array.array("h")
    for on in (1, 1, 1, 0, 0, 0): out.extend(int(on * 9000 * math.sin(2 * math.pi * 880 * n / rate)) if n < 2400 else 0 for n in range(4800))
    if sys.byteorder == "big": out.byteswap()
    size = 2 ** 31 - 2 ** 12
    yield b"RIFF" + struct.pack("<I", size + 36) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", size)
    while True: yield out.tobytes()


class Radio(Base):
    """Plain HTTP, for the clock: /radio/<id>.txt (list of addresses), /radio/<id>.mp3 (relayed stream, MP3 or AAC), /radio/<id>.jpg (picture of a radio added from the page)."""

    def do_GET(self):
        m = re.fullmatch(r"/radio/([\w-]+)\.(txt|mp3|jpg)", urlparse(self.path).path)
        r = m and self.app.conf["radios"].get(m[1])
        if not r: return self.reply(404, "")
        if m[2] == "jpg":
            picture = self.app.page.picture(m[1], "screen")
            return self.reply(200, picture, "image/jpeg") if picture else self.reply(404, "")
        if m[2] == "txt":                                   # the clock always reads this first, except when it retries a stream by itself
            self.app.quiet_until = 0                        # the radio is the last step of a routine
            self.app.asked[m[1]] = threading.Event(); self.app.playing.update(radio=m[1], stream=None, at=time.time())
            return self.reply(200, f"{self.app.conf['public_url']}/radio/{m[1]}.mp3\n")
        stop = self.app.asked.setdefault(m[1], threading.Event())
        if stop.is_set(): return self.reply(404, "")
        self.close_connection = True
        self.send_response(200); self.send_header("Content-Type", "audio/mpeg"); self.send_header("Connection", "close"); self.end_headers()
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)      # or the system swallows minutes of sound that nobody hears
        me = object(); self.app.playing.update(radio=m[1], stream=me, at=time.time())
        try: self.stream(r, m[1], stop, me)
        finally:
            if self.app.playing["stream"] is me: self.app.playing.update(radio=None, stream=None)

    def stream(self, r, id, stop, me):
        tries = started = 0
        while not stop.is_set():                                         # the clock ignores a broken stream and stays silent: reconnect for it
            try:
                q = urllib.request.Request(r["url"], headers={"User-Agent": "rebonjour"})
                with urllib.request.urlopen(q, timeout=8) as f:
                    while (b := f.read1(16384)) and not stop.is_set():
                        started = 1
                        try: self.wfile.write(b)
                        except OSError: return              # the clock stopped listening
                        if self.app.playing["stream"] is me: self.app.playing["at"] = time.time()
            except (OSError, ValueError) as e: log("radio", id, repr(e))
            tries += 1
            if tries >= 2 and not started:
                log("radio", id, "does not answer: playing beeps")
                try:
                    for b in beeps():
                        if stop.is_set(): return
                        self.wfile.write(b)
                except OSError: return
            time.sleep(1)


class Api(Base):
    """Local control. GET /state, GET /alarms, POST /alarms, DELETE /alarms/<id>, POST /say {"text"}, POST /response {…}.
    For the web page (../web): POST /page {"op", "data", "version"} and GET /logo/<radio>."""

    def json(self, code, d): self.reply(code, json.dumps(d, ensure_ascii=False) + "\n", "application/json")

    def do_GET(self):
        if self.path == "/state": return self.json(200, {"connected": self.app.current() is not None, "sensor": self.app.sensor})
        if self.path == "/alarms": return self.json(200, self.app.alarms.listing())
        if self.path.startswith("/logo/"):
            logo = self.app.page.logo(self.path[6:])
            if logo: return self.reply(200, *logo)
        self.json(404, {"error": "unknown address"})

    def do_POST(self):
        try:
            if "json" not in (self.headers.get("Content-Type") or ""): raise ValueError("send Content-Type: application/json")   # a web page cannot do that behind your back
            d = json.loads(self.body())
            if self.path == "/alarms": return self.json(200, self.app.add_alarm(d))
            if self.path == "/page": return self.json(200, self.app.page.handle(d))
            if self.path == "/say": d = {"speech": str(d["text"])}
            elif self.path != "/response": return self.json(404, {"error": "unknown address"})
            check(d)
            if self.app.respond(d): return self.json(200, {"sent": d})
            self.json(503, {"error": "the clock is not connected"})
        except (ValueError, KeyError, TypeError) as e: self.json(400, {"error": str(e)})

    def do_DELETE(self):
        found = self.path.startswith("/alarms/") and self.app.remove_alarm(self.path[8:])
        self.json(200 if found else 404, {"removed": bool(found)})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def handle_error(self, request, client): log("connection error", client[0], repr(sys.exc_info()[1])[:120])


def certificate(folder):
    cert, key = os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")
    if not os.path.exists(cert):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-subj", "/CN=bonjour-main.bonjour.ws",
                        "-keyout", key, "-out", cert], check=True, capture_output=True)
        os.chmod(key, 0o600)
    return cert, key


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    with open(path) as f: given = json.load(f)
    unknown = set(given) - set(DEFAULTS)
    if unknown: sys.exit(f"unknown settings in {path}: {', '.join(sorted(unknown))}")
    conf = {**DEFAULTS, **given}
    conf["settings"] = {**DEFAULTS["settings"], **conf["settings"]}   # the clock resets every setting that is missing
    if conf["radios"] and not conf["public_url"]: sys.exit('"public_url" is needed for the radios')
    app = Base.app = Bonjour(conf)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(*certificate(conf["data"]))
    clock = Server(("0.0.0.0", conf["https_port"]), Clock)
    clock.socket = ctx.wrap_socket(clock.socket, server_side=True, do_handshake_on_connect=False)
    host, port = conf["api"].rsplit(":", 1)
    for s in (clock, Server(("0.0.0.0", conf["http_port"]), Radio), Server((host, int(port)), Api)):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    log(f"ready: clock on {conf['https_port']}, radios on {conf['http_port']}, API on {conf['api']}")
    app.keeper()


if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: pass
