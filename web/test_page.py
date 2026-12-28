"""The page's server, two real rebonjour servers and two pretend clocks: python3 test_page.py. No internet needed."""
import base64, copy, io, json, os, socket, ssl, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from datetime import date, datetime, timedelta
here = os.path.dirname(os.path.abspath(__file__)); server = os.path.join(here, "..", "server", "rebonjour.py")
def free():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]
tmp = tempfile.mkdtemp(); web = free(); running = []
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE


def http(url, data=None, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, {k.replace("_", "-"): v for k, v in headers.items()}), timeout=12, context=ctx if url.startswith("https") else None) as f: return f.status, f.read()
    except urllib.error.HTTPError as e: return e.code, e.read()


class Clock:
    """Receives what the server sends, like the real one."""
    def __init__(self, name):
        self.name, self.https, self.radio, self.api, self.got = name, free(), free(), free(), []
        c = {"clocks": [name], "https_port": self.https, "http_port": self.radio, "public_url": f"http://127.0.0.1:{self.radio}", "api": f"127.0.0.1:{self.api}",
             "data": os.path.join(tmp, name), "radios": {"fip": {"name": "FIP", "url": "http://127.0.0.1:1/none"}}}
        self.conf = os.path.join(tmp, name + ".json"); json.dump(c, open(self.conf, "w")); self.start()

    def start(self):
        self.process = subprocess.Popen([sys.executable, server, self.conf], stdout=subprocess.DEVNULL); running.append(self.process)
        wait(lambda: http(f"http://127.0.0.1:{self.api}/state")[0] == 200)

    def connect(self):
        self.url = f"https://127.0.0.1:{self.https}/socket.io/?EIO=3&transport=polling"
        self.url += "&sid=" + json.loads(http(self.url, serial=self.name)[1].decode().split(":", 1)[1][1:])["sid"]
        threading.Thread(target=self.listen, daemon=True).start(); self.say("REGISTER:", "AA:BB"); wait(lambda: 100 in self.actions(), 8)

    def listen(self):
        while True:
            try: b = http(self.url)[1].decode()
            except OSError: return
            while b:
                n, _, b = b.partition(":"); p, b = b[:int(n)], b[int(n):]
                if p.startswith('42["response"'): self.got.append(json.loads(json.loads(p[2:])[1]))

    def say(self, name, d): p = "42" + json.dumps([name, d if isinstance(d, str) else json.dumps(d)]); http(self.url, f"{len(p)}:{p}".encode())
    def actions(self): return [d.get("action") for d in self.got]


def wait(f, limit=5):
    end = time.time() + limit
    while time.time() < end:
        try:
            if f(): return
        except OSError: pass
        time.sleep(0.05)
    raise AssertionError("too long")


def page(path, d=None, clock="a", **headers):
    c, b = http(f"http://127.0.0.1:{web}/api/{path}?reveil={clock}", json.dumps(d).encode() if d is not None else None, **{"X_Reveil": "1", **headers}); return c, json.loads(b)


def change(f, clock="a", **headers):
    c = copy.deepcopy(page("etat", clock=clock)[1]["config"]); f(c); a.got.clear(); return page("config", c, clock, **headers)


try:
    a, b = Clock("A"), Clock("B"); conf = os.path.join(tmp, "web.json")
    json.dump({"listen": f"127.0.0.1:{web}", "clocks": [{"id": x.name.lower(), "name": n, "api": f"http://127.0.0.1:{x.api}"} for x, n in ((a, "Noir"), (b, "Blanc"))]}, open(conf, "w"))
    running.append(subprocess.Popen([sys.executable, os.path.join(here, "serve.py"), conf], stdout=subprocess.DEVNULL)); wait(lambda: http(f"http://127.0.0.1:{web}/")[0] == 200)
    # who may ask what
    assert http(f"http://127.0.0.1:{web}/", Host="evil.example")[0] == 403 and page("config", {}, X_Reveil="0")[0] == 403
    assert page("etat", clock="z")[0] == 404 and page("radio-save", {})[0] == 404 and page("parler", {"texte": "x"})[0] == 503
    # an alarm set while the clock is away, then received
    ring = {"nom": "p1", "actif": True, "heure": "07:20", "jours": ["lun", "mer", "dim"], "son": 3, "radio": "fip"}
    c, s = change(lambda c: c["reveils"].append(ring)); assert c == 200 and s["config"]["reveils"] == [ring] and s["sonneries"] and not any(r["envoyee"] for r in s["sonneries"]), s
    a.connect(); c, s = page("etat"); assert s["connecte"] and all(r["envoyee"] for r in s["sonneries"]) and [r["connecte"] for r in s["reveils"]] == [True, False], s
    assert page("etat", clock="b")[1]["config"]["reveils"] == []                                            # each clock has its own alarms
    # skip one ring, switch off, on again, delete: only what is needed goes to the clock
    held = {r["id"] for d in a.got for r in d.get("alarms") or []}; day = s["sonneries"][0]["date"]; count = len(s["sonneries"])
    c, s = change(lambda c: c["reveils"][0].update(sauf=[day])); wait(lambda: len(a.got) == 2); assert a.actions() == [103, 99] and len(s["sonneries"]) == count - 1 and day not in str(s["sonneries"])
    assert {r["id"] for r in a.got[0]["alarms"]} == held and not held & {r["id"] for r in a.got[1]["alarms"]}      # never the same id twice
    c, s = change(lambda c: c["reveils"][0].update(actif=False)); wait(lambda: a.got); time.sleep(.3); assert a.actions() == [103] and s["sonneries"] == [] and len(s["config"]["reveils"]) == 1
    c, s = change(lambda c: c["reveils"][0].update(actif=True, sauf=[])); wait(lambda: a.got); time.sleep(.3); assert a.actions() == [99] and len(s["sonneries"]) == count
    c, s = change(lambda c: None); time.sleep(.3); assert a.got == []                                       # nothing changed, nothing sent
    # refused as a whole
    before = page("etat")[1]["config"]; tomorrow = (date.today() + timedelta(days=1)).isoformat()
    for bad in ({"heure": "25:00"}, {"jours": []}, {"jours": ["monday"]}, {"son": 9}, {"son": "1"}, {"radio": "x"}, {"condition": {"si": "pluie"}}, {"nom": "p1"}):
        assert change(lambda c: c["reveils"].append({**ring, "nom": "p2", **bad}))[0] == 400 and page("etat")[1]["config"] == before, bad
    assert change(lambda c: c["reveils"].append({"nom": "p3", "heure": "07:00", "date": "2020-01-01"}))[0] == 400 and change(lambda c: c["volume"].update(alarme=8))[0] == 400
    assert change(lambda c: c["reveils"].clear(), X_Version="old")[0] == 409 and page("etat")[1]["config"] == before
    c, s = change(lambda c: c["reveils"].append({"nom": "p3", "heure": "09:05", "date": tomorrow, "son": 1})); assert c == 200 and s["config"]["reveils"][1]["date"] == tomorrow
    # volume: down is down, one step at a time
    change(lambda c: c["volume"].update(alarme=5)); wait(lambda: len(a.got) == 6); assert a.actions() == [78024] + [78020] * 5            # the level was unknown
    change(lambda c: c["volume"].update(radio=4)); wait(lambda: a.got); time.sleep(.5); assert a.actions() == [78021]
    change(lambda c: c["volume"].update(alarme=7)); wait(lambda: a.got); time.sleep(.5); assert a.actions() == [78023] and page("etat")[1]["config"]["volume"]["annonce"] == 7
    # the clock leaves and comes back: nothing is sent by itself, and the next change starts from a known level
    a.got.clear(); a.connect(); time.sleep(1); assert not {78020, 78021, 78023, 78024} & set(a.actions()), a.actions()
    change(lambda c: c["volume"].update(alarme=2)); wait(lambda: len(a.got) == 3); assert a.actions() == [78024, 78020, 78020]
    c, s = change(lambda c: (c["affichage"].update(cadran=2, jour=40), c.update(rappel_minutes=9))); wait(lambda: a.got); assert (a.got[0]["action"], a.got[0]["clock"], a.got[0]["luminosity"]) == (79001, 2, 40)
    a.got.clear(); a.say("INTERNAL:", {"ACTION": "SNOOZE", "INTERNAL": {}}); wait(lambda: a.got); assert 530 < a.got[0]["alarms"][0]["timestamp"] - time.time() <= 540
    s = page("etat")[1]; assert any(r["nom"] is None for r in s["sonneries"]) and len(s["config"]["reveils"]) == 2                            # the snooze is not an alarm
    # requests
    a.got.clear(); assert page("parler", {"texte": "Bonjour"})[0] == 200; wait(lambda: a.got); assert a.got == [{"speech": "Bonjour"}]
    a.got.clear(); assert page("essai", {"son": 8})[0] == 200; wait(lambda: a.got); assert a.got[0]["alarms"][0]["default_sound"] == "sound_8" and len(page("etat")[1]["config"]["reveils"]) == 2
    # a radio that plays, then the stop button of the page
    assert page("radio", {"jouer": True, "station": "fip"})[0] == 200 and http(f"http://127.0.0.1:{a.radio}/radio/fip.txt")[0] == 200
    with urllib.request.urlopen(f"http://127.0.0.1:{a.radio}/radio/fip.mp3", timeout=9) as f:
        f.read(1000); assert page("etat")[1]["lecture"] == {"station": "fip", "nom": "FIP", "entendue": True}
        page("radio", {"jouer": False}); assert page("etat")[1]["lecture"] is None
    # a radio added from the page, for both clocks
    sys.path.insert(0, here); import radios, serve
    serve.clocks.update({x.name.lower(): {"name": x.name, "api": f"http://127.0.0.1:{x.api}"} for x in (a, b)})
    class Reply(io.BytesIO):
        def __init__(self, body, kind): super().__init__(body); self.headers = {"Content-Type": kind}
    mp3, web_pages = b"\xff\xfb\x92\x64" + bytes(400), {}; real = radios.fetch; radios.fetch = lambda u, timeout=8: Reply(*web_pages[u])
    web_pages.update({"http://r/live": (mp3 * 20, "audio/mpeg"), "http://r/aac": (b"\xff\xf1\x50\x80" * 900, "audio/aacp"), "http://r/list.pls": (b"[playlist]\nFile1=http://r/live\n", "audio/x-scpls"), "http://r/loop.m3u": (b"#EXTM3U\nhttp://r/loop.m3u", "audio/x-mpegurl"),
                      "http://r/hls": (b"#EXTM3U\n#EXT-X-VERSION:3\n", "audio/mpeg"), "http://r/page": (b"<!DOCTYPE html>", "audio/mpeg"), "http://r/odd": (bytes(6000), "audio/mpeg")})
    assert radios.stream("http://r/live")["format"] == "MP3" and radios.stream("http://r/aac")["format"] == "AAC" and radios.stream("http://r/list.pls")["url"] == "http://r/live"
    def refused(f, *x):
        try: f(*x)
        except radios.Refused as e: return str(e)
        raise AssertionError(x)
    for u in ("loop.m3u", "hls", "page", "odd"): refused(radios.stream, "http://r/" + u)
    for u in ("http://127.0.0.1/", "http://192.168.1.1/x", "http://[::1]/", "file:///etc/passwd", "http://user@example.org/", "http://169.254.1.1/"): refused(radios.public, u)
    jpg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + bytes(300)).decode(); new = {"nom": "Ma  radio", "url": "http://r/list.pls", "logos": jpg, "ecrans": jpg}
    id = serve.radio_save(new)["id"]; assert "400" not in id and [page("etat", clock=x)[1]["mes_radios"][id]["nom"] for x in "ab"] == ["Ma radio"] * 2
    assert http(f"http://127.0.0.1:{a.radio}/radio/{id}.jpg")[0] == 200 and http(f"http://127.0.0.1:{web}/logo/{id}?1")[1][:3] == b"\xff\xd8\xff" and http(f"http://127.0.0.1:{web}/logo/..%2fx")[0] == 404
    refused(serve.radio_save, {**new, "nom": "x"}); refused(serve.radio_save, {**new, "logos": "aGVsbG8="}); refused(serve.radio_save, {**new, "id": "zzzzzzzz"})
    change(lambda c: c["reveils"].append({**ring, "radio": id}), "b"); assert "07:20 du réveil B " in refused(serve.radio_remove, {"id": id})      # an alarm needs it
    serve.radio_save({"id": id, "nom": "Autre", "url": "http://r/live"}); assert page("etat")[1]["mes_radios"][id]["nom"] == "Autre" and http(f"http://127.0.0.1:{web}/logo/{id}")[0] == 200     # new name, same logo
    # everything survives a restart
    before = page("etat", clock="b")[1]["config"]; b.process.terminate(); b.process.wait(); assert page("etat", clock="b")[0] == 502 and "B" in refused(serve.radio_save, new); b.start()
    s = page("etat", clock="b")[1]; assert s["config"] == before and id in s["mes_radios"]
    change(lambda c: c["reveils"].clear(), "b"); serve.radio_remove({"id": id}); assert not page("etat")[1]["mes_radios"] and http(f"http://127.0.0.1:{a.radio}/radio/{id}.jpg")[0] == 404
    print("all good")
finally:
    for p in running: p.terminate()
