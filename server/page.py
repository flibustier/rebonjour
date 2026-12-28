"""What the web page can ask to this server. The page and its own server are in ../web.

Field names are French: the page was written by pichto for another server, and every server speaks the same format.
It is described in ../web/README.md.
"""
import base64, hashlib, json, os, re, threading, time, urllib.request
from datetime import date, datetime

DAYS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
CAN = ["alarme-radio", "volume-unique"]                 # what the page may show; it hides the rest (weather, morning routine…)
VOLUME = {78020: 1, 78021: -1, 78023: 7, 78024: -7}     # action -> steps, out of 8 levels (0 to 7)
IMAGES = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"GIF8": "image/gif", b"RIFF": "image/webp", b"\0\0\1\0": "image/x-icon"}


class Refused(Exception):
    def __init__(self, code, text): super().__init__(text); self.code = code


class Page:
    def __init__(self, app):
        self.app, self.lock, self.turn, self.own = app, threading.RLock(), threading.Lock(), False
        self.path, self.logos, self.voice = os.path.join(app.conf["data"], "page.json"), {}, {"texte": "", "reponse": ""}
        # volume: None = never chosen here. sent: level the clock should be at, None = unknown. due: changed while the clock was away
        self.d = {"volume": None, "sent": None, "due": False, "snooze": None, "settings": {}, "radios": {}, "wake_word": None}
        if os.path.exists(self.path):
            with open(self.path) as f: self.d.update(json.load(f))
        self.apply()

    def apply(self):
        """The choices made on the page win over config.json."""
        c = self.app.conf
        c["radios"].update({i: {**r, "added": True} for i, r in self.d["radios"].items()})
        c["settings"].update(self.d["settings"])
        if self.d["snooze"]: c["snooze_minutes"] = self.d["snooze"]

    def save(self):
        with open(self.path + ".tmp", "w") as f:
            json.dump(self.d, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
        os.replace(self.path + ".tmp", self.path)

    # -- what goes to the clock
    def saw(self, action):
        """Every action sent to the clock goes through here, to follow the volume. Its buttons do not tell us."""
        if action not in VOLUME: return
        with self.lock:
            if action in (78023, 78024): self.d["sent"] = 7 if action == 78023 else 0
            elif self.d["sent"] is not None: self.d["sent"] = min(7, max(0, self.d["sent"] + VOLUME[action]))
            if not self.own and self.d["volume"] is not None: self.d["volume"] = min(7, max(0, self.d["volume"] + VOLUME[action]))
            self.save()

    def set_volume(self):
        """Only the steps that are needed: each command is shown on the screen, and makes a radio reconnect."""
        with self.turn:
            want, sent = self.d["volume"], self.d["sent"]
            if want is None or want == sent: self.d["due"] = False; return
            if want in (0, 7): steps = [78023 if want else 78024]
            elif sent is None: steps = [78024] + [78020] * want
            else: steps = [78020 if want > sent else 78021] * abs(want - sent)
            self.own = True
            try:
                for a in steps:
                    if not self.app.respond({"action": a}): return          # catch_up() finishes when the clock comes back
                    time.sleep(0.3)
                self.d["due"] = False; self.save()
            finally: self.own = False

    def catch_up(self): threading.Thread(target=self.set_volume, daemon=True).start()

    def connected(self):
        """The app goes back to 7 out of 15 when it restarts, and a restart looks like any other connection: the level is now unknown.
        Do not send it again by itself: it may have been lowered with the buttons. The next change starts from a level we know."""
        with self.lock: self.d["sent"] = None; self.save()
        if self.d["due"]: self.catch_up()

    def heard_wake_word(self):
        if not self.d["wake_word"]:
            with self.lock: self.d["wake_word"] = True; self.save()

    # -- state
    @staticmethod
    def alarm(a):
        """One of our alarms, as the page writes it."""
        when = datetime.fromtimestamp(a["timestamp"]) if "timestamp" in a else None
        d = {"nom": a.get("name", a["id"]), "actif": not a.get("off"), "heure": when.strftime("%H:%M") if when else a["time"], "son": int(a["sound"][-1])}
        if a["radio"]: d["radio"] = a["radio"]
        if when: d["date"] = when.date().isoformat()
        else:
            d["jours"] = [DAYS[i] for i in a["days"]]
            if a.get("skip"): d["sauf"] = a["skip"]
        return d

    def config(self):
        v, s = self.d["volume"], self.app.conf["settings"]
        v = 3 if v is None else v                                           # 7 out of 15, the level of the clock when it is new
        return {"reveils": [self.alarm(a) for a in self.app.alarms.listing() if not a.get("kind")], "volume": {"alarme": v, "annonce": v, "radio": v},
                "affichage": {"cadran": 1 if s["clock"] == 1 else 2, "jour": s["luminosity"], "auto": False},
                "rappel_minutes": self.app.conf["snooze_minutes"]}

    @staticmethod
    def version(config): return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]

    def state(self):
        app, config, rings = self.app, self.config(), []
        for a in app.alarms.listing():
            if a.get("kind") == "trial": continue
            for r in app.alarms.rings(a):
                rings.append({"nom": None if a.get("kind") else a.get("name", a["id"]), "instant": r["timestamp"],
                              "date": date.fromtimestamp(r["timestamp"]).isoformat(), "envoyee": r["id"] in app.known})
        can = CAN + (["ajout-radio"] if app.conf["public_url"] else []) + (["phrases"] if app.conf["ask_url"] else [])
        return {"version": self.version(config), "config": config, "connecte": app.current() is not None, "sonneries": sorted(rings, key=lambda r: r["instant"]),
                "stations": [[i, r["name"]] for i, r in app.conf["radios"].items()], "mes_radios": {i: {"nom": r["name"], "url": r["url"], "v": r["v"]} for i, r in self.d["radios"].items()},
                "lecture": self.listening(), "mot": self.d["wake_word"], "voix": self.voice, "decision": "", "agendas": [], "capacites": can}

    def listening(self):
        """The clock does not say when a radio is stopped with its button, but it takes no more sound."""
        p = self.app.playing; r = self.app.conf["radios"].get(p["radio"])
        if not r or time.time() - p["at"] > (25 if p["stream"] else 15): return None
        return {"station": p["radio"], "nom": r["name"], "entendue": bool(p["stream"])}

    # -- settings
    def read_alarm(self, r):
        """An alarm written by the page -> ours, without its id."""
        m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(r["heure"]))
        if not m: raise ValueError("heure incorrecte")
        if not isinstance(r["nom"], str) or not 0 < len(r["nom"]) <= 60: raise ValueError("nom d’alarme incorrect")
        if type(r.get("son", 1)) is not int or not 1 <= r.get("son", 1) <= 8: raise ValueError("sonnerie de 1 à 8")
        if r.get("radio") and r["radio"] not in self.app.conf["radios"]: raise ValueError("radio inconnue")
        if r.get("condition"): raise ValueError("ce serveur ne sait pas décaler une alarme selon la météo")
        a = {"name": r["nom"], "sound": f"sound_{r.get('son', 1)}", "radio": r.get("radio") or None}
        if r.get("actif") is False: a["off"] = True
        if "date" in r:
            d = date.fromisoformat(r["date"]); a["timestamp"] = int(datetime(d.year, d.month, d.day, int(m[1]), int(m[2])).timestamp())
            if a["timestamp"] <= time.time() and not a.get("off"): raise ValueError("cette date et cette heure sont déjà passées")
        else:
            a["time"], a["days"] = m[0], sorted({DAYS.index(j) for j in r["jours"]})
            if not a["days"]: raise ValueError("choisissez au moins un jour")
            skip = sorted({date.fromisoformat(x).isoformat() for x in r.get("sauf", [])} - {""})
            if len(skip) > 60: raise ValueError("trop de dates sautées")
            if skip: a["skip"] = skip
        return a

    def set_alarms(self, wanted):
        """Compares with what is set. Only the differences go to the clock."""
        app, new = self.app, [self.read_alarm(r) for r in wanted]           # everything is checked before anything changes
        if len(new) > 50 or len({a["name"] for a in new}) != len(new): raise ValueError("liste d’alarmes incorrecte")
        with app.alarms.lock:
            old = {a.get("name", a["id"]): a for a in app.alarms.state["alarms"] if not a.get("kind")}
            same = {a["name"] for a in new if a["name"] in old and self.alarm({"id": "", **a}) == self.alarm(old[a["name"]])}
            gone, new = [a for n, a in old.items() if n not in same], [a for a in new if a["name"] not in same]
            if not gone and not new: return
            cancel = [r for a in gone for r in app.alarms.rings(a) if r["id"] in app.known]
            app.alarms.state["alarms"] = [a for a in app.alarms.state["alarms"] if a not in gone]
            for a in new:                                                   # never the same id twice: the clock would keep the old time
                app.alarms.state["n"] += 1; a["id"] = f"a{app.alarms.state['n']}"; app.alarms.state["alarms"].append(a)
            app.alarms._save()
        app.last_rings = [t for t in app.last_rings if t not in {r["timestamp"] for r in cancel}]
        if cancel: app.respond({"action": 103, "alarms": cancel})           # never with an empty list: it would cancel everything
        for a in new:
            rings = app.alarms.rings(a)
            if rings and app.respond({"action": 99, "alarms": rings}): app.expect(rings)

    def change(self, c):
        now, screen = self.config(), {**self.config()["affichage"], **c.get("affichage", {})}
        volume = {**now["volume"], **c.get("volume", {})}
        if any(type(v) is not int or not 0 <= v <= 7 for v in volume.values()): raise ValueError("volume de 0 à 7")
        volume = next((v for k, v in volume.items() if v != now["volume"].get(k)), None)
        snooze = c.get("rappel_minutes", now["rappel_minutes"])
        if type(snooze) is not int or not 1 <= snooze <= 60: raise ValueError("report de 1 à 60 minutes")
        if screen["cadran"] not in (1, 2) or type(screen["jour"]) is not int or not 1 <= screen["jour"] <= 100: raise ValueError("écran : cadran 1 ou 2, luminosité de 1 à 100")
        self.set_alarms(c["reveils"])
        with self.lock:
            if snooze != now["rappel_minutes"]: self.d["snooze"] = snooze
            changed = (screen["cadran"], screen["jour"]) != (now["affichage"]["cadran"], now["affichage"]["jour"])
            if changed: self.d["settings"] = {"clock": screen["cadran"], "luminosity": screen["jour"]}
            if volume is not None: self.d.update(volume=volume, due=True)
            self.apply(); self.save()
        if changed: self.app.respond({"action": 79001, **self.app.conf["settings"]})
        if volume is not None: self.catch_up()

    # -- radios added from the page. ../web has checked the address and drawn the pictures.
    def file(self, id, kind): return os.path.join(self.app.conf["data"], "pictures", f"{id}.{kind}.jpg")

    def picture(self, id, kind):
        if id not in self.d["radios"]: return None
        try:
            with open(self.file(id, kind), "rb") as f: return f.read()
        except OSError: return None

    def logo(self, id):
        """(picture, type) for the page. A picture given by its address in config.json is fetched once and kept in memory."""
        own = self.picture(id, "logo")
        if own: return own, "image/jpeg"
        url = self.app.conf["radios"].get(id, {}).get("image")
        if url and id not in self.logos:
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "rebonjour"}), timeout=8) as f: b = f.read(3_000_000)
                self.logos[id] = next(((b, t) for start, t in IMAGES.items() if b.startswith(start)), None)
            except (OSError, ValueError): self.logos[id] = None
        return self.logos.get(id)

    def save_radio(self, d):
        id = str(d["id"])
        if not re.fullmatch("[a-z]{8}", id): raise ValueError("identifiant de radio incorrect")     # letters only: the clock ignores an address that contains 400
        if not re.match("https?://", d["url"]) or not d["nom"]: raise ValueError("radio incorrecte")
        os.makedirs(os.path.dirname(self.file(id, "logo")), exist_ok=True)
        for field, kind in (("logos", "logo"), ("ecrans", "screen")):
            if d.get(field):
                b = base64.b64decode(d[field], validate=True)
                if b[:3] != b"\xff\xd8\xff" or len(b) > 250_000: raise ValueError("logo illisible")
                with open(self.file(id, kind), "wb") as f: f.write(b)
        with self.lock:
            self.d["radios"][id] = {"name": str(d["nom"])[:30], "url": d["url"], "v": int(time.time())}
            self.apply(); self.save()

    def remove_radio(self, d):
        with self.lock:
            if self.d["radios"].pop(d["id"], None): self.app.conf["radios"].pop(d["id"], None); self.save()
        for kind in ("logo", "screen"):
            if re.fullmatch("[a-z]{8}", str(d["id"])) and os.path.exists(self.file(d["id"], kind)): os.remove(self.file(d["id"], kind))

    # -- requests
    def handle(self, d):
        op, x = d.get("op"), d.get("data") or {}
        try:
            if op == "config":
                if d.get("version") and d["version"] != self.version(self.config()):
                    return {"code": 409, "body": {**self.state(), "erreur": "Réglages modifiés ailleurs, page actualisée"}}
                self.change(x)
            elif op == "radio-save": self.save_radio(x)
            elif op == "radio-remove": self.remove_radio(x)
            elif op in ("parler", "voix", "essai", "mot", "radio"):
                if not self.app.current(): raise Refused(503, "Le réveil n’est pas connecté")
                getattr(self, "do_" + op)(x)
            elif op != "etat": raise Refused(404, "Commande inconnue")
            return {"code": 200, "body": self.state()}
        except Refused as e: return {"code": e.code, "body": {"erreur": str(e)}}
        except (ValueError, KeyError, TypeError, AttributeError) as e: return {"code": 400, "body": {"erreur": f"Réglage refusé : {e}"}}

    def do_parler(self, x):
        text = str(x["texte"]).strip()[:500]
        if not text: raise ValueError("texte vide")
        self.app.respond({"speech": text})

    def do_voix(self, x):
        """As if the sentence had been said to the clock."""
        text = str(x["texte"]).strip()[:300]
        if not text: raise ValueError("phrase vide")
        def run():
            d = self.app.answer(text); self.voice = {"texte": text, "reponse": d.get("speech") or "fait"}; self.app.respond(d)
        threading.Thread(target=run, daemon=True).start()

    def do_essai(self, x):
        n = x.get("son")
        if n is not None and (type(n) is not int or not 1 <= n <= 8): raise ValueError("sonnerie de 1 à 8")
        self.app.add_alarm({"timestamp": time.time() + (20 if n else 60), "sound": f"sound_{n or 1}"}, "trial")

    def do_mot(self, x):
        self.app.respond({"action": 79010 if x["commencer"] is True else 79011})

    def do_radio(self, x):
        if x["jouer"] is not True: self.app.respond({"action": 102})
        elif x.get("station") not in self.app.conf["radios"]: raise ValueError("radio inconnue")
        else: self.app.respond({"action": 78010, "player": self.app.radio_json(x["station"])})
