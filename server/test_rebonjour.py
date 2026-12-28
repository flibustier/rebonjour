"""Plays the clock against the server: python3 test_rebonjour.py"""
import json, os, socket, ssl, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
here = os.path.dirname(os.path.abspath(__file__))
def free():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]
P, R, L = free(), free(), free()                            # clock, radios, local API
tmp = tempfile.mkdtemp(); conf = os.path.join(tmp, "config.json")
json.dump({"clocks": ["TEST"], "https_port": P, "http_port": R, "public_url": f"http://127.0.0.1:{R}", "api": f"127.0.0.1:{L}",
           "data": os.path.join(tmp, "data"), "settings": {"language": "fr_FR"}, "radios": {"fip": {"name": "FIP", "url": "http://127.0.0.1:1/none"}}}, open(conf, "w"))
class Routine(BaseHTTPRequestHandler):           # plays the part of routine_url
    def log_message(self, *a): pass
    def do_POST(self):
        routine["asked"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))); self.send_response(200); self.end_headers(); self.wfile.write(routine["reply"])
routine = {"asked": [], "reply": b"{}"}; brain = HTTPServer(("127.0.0.1", 0), Routine); threading.Thread(target=brain.serve_forever, daemon=True).start()
c = json.load(open(conf)); c["routine_url"] = f"http://127.0.0.1:{brain.server_port}/"; json.dump(c, open(conf, "w"))
server = subprocess.Popen([sys.executable, os.path.join(here, "rebonjour.py"), conf], stdout=subprocess.DEVNULL)
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE


def http(url, data=None, method=None, **headers):
    r = urllib.request.Request(url, data.encode() if isinstance(data, str) else data, headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=9, context=ctx if url.startswith("https") else None) as f: return f.status, f.read().decode()
    except urllib.error.HTTPError as e: return e.code, e.read().decode()


def packets(body):
    out, i = [], 0
    while i < len(body):
        j = body.index(":", i); n = int(body[i:j]); out.append(body[j + 1:j + 1 + n]); i = j + 1 + n
    return out


C, A = f"https://127.0.0.1:{P}/socket.io/?EIO=3&transport=polling", f"http://127.0.0.1:{L}"
api = lambda path, d=None, method=None: (lambda c, b: (c, json.loads(b)))(*http(A + path, None if d is None else json.dumps(d), method, **{"Content-Type": "application/json"}))
def responses(sid, wait=3):
    """Everything the server says for a while, as parsed « response » payloads."""
    out, end = [], time.time() + wait
    while time.time() < end:
        for p in packets(http(C + "&sid=" + sid)[1]):
            if p.startswith("42"):
                name, arg = json.loads(p[2:]); assert isinstance(arg, str), "the argument must be a string"
                out.append((name, json.loads(arg) if name == "response" else arg))
    return out
def emit(sid, name, d):
    p = "42" + json.dumps([name, d if isinstance(d, str) else json.dumps(d)], ensure_ascii=False)
    assert http(C + "&sid=" + sid, f"{len(p)}:{p}")[0] == 200


try:
    for _ in range(50):
        try: api("/state"); break
        except OSError: time.sleep(0.2)
    assert http(C)[0] == 403 and http(C, serial="OTHER")[0] == 403                                          # unknown clock
    assert api("/say", {"text": "x"})[0] == 503                                                            # nobody there
    c, once = api("/alarms", {"time": time.strftime("%H:%M", time.localtime(time.time() + 7200)), "sound": "sound_3"}); assert c == 200 and "timestamp" in once
    c, rep = api("/alarms", {"time": "07:30", "days": [0, 1, 2, 3, 4], "radio": "fip"}); assert c == 200
    for bad in ({"time": "25:00"}, {"time": "07:30", "sound": "x"}, {"time": "07:30", "radio": "x"}, {"timestamp": 5}, {"time": "07:30", "days": [7]}, {}): assert api("/alarms", bad)[0] == 400, bad
    sid = json.loads(packets(http(C, serial="TEST")[1])[0][1:])["sid"]
    first = []
    while len(first) < 2: first += [p for p in packets(http(C + "&sid=" + sid)[1]) if p != "6"]
    assert first == ["40", '42["authenticated","local"]'], first                                          # the server speaks first
    emit(sid, "REGISTER:", "AA:BB"); r = [d for n, d in responses(sid, 4)]
    assert r[0]["action"] == 79001 and r[0]["language"] == "fr_FR" and r[0]["timezone"], r                  # full settings, even if the file gives only one
    assert len(r) == 2 and r[1]["action"] == 100 and len(r[1]["alarms"]) in (1 + 5, 1 + 6), r        # single ring + a week of the other
    assert len({a["id"] for a in r[1]["alarms"]}) == len(r[1]["alarms"]) and "player" in str(r[1])
    assert all(a["player"]["metadata"]["imageUrl"] for a in r[1]["alarms"] if "player" in a)                 # an empty one crashes the clock
    emit(sid, "ASR:", {"ASR": "quelle heure est-il"}); assert responses(sid, 1)[0][1] == {"speech": "quelle heure est-il"}
    emit(sid, "INTERNAL:", {"ACTION": "SNOOZE", "INTERNAL": {"uuid": "a"}}); s = responses(sid, 1)[0][1]
    assert s["action"] == 120 and 290 < s["alarms"][0]["timestamp"] - time.time() <= 300
    emit(sid, "INTERNAL:", {"ACTION": "SENSOR", "INTERNAL": {"TEMPERATUR": "24.77", "HUMIDITY": "44.205"}}); time.sleep(0.3)
    assert api("/state")[1]["sensor"]["temperature"] == 24.077
    emit(sid, "INTERNAL:", {"ACTION": "SENSOR", "INTERNAL": {"TEMPERATUR": "", "HUMIDITY": ""}})
    assert api("/response", {"action": 99300})[0] == 400 and http(A + "/say", '{"text":"x"}', **{"Content-Type": "text/plain"})[0] == 400
    assert api("/say", {"text": "Bonjour « é »"})[0] == 200; assert responses(sid, 1)[0][1]["speech"] == "Bonjour « é »"
    assert api("/alarms/" + rep["id"], method="DELETE")[0] == 200; d = responses(sid, 1)[0][1]
    assert d["action"] == 103 and len(d["alarms"]) in (5, 6) and api("/alarms/" + rep["id"], method="DELETE")[0] == 404
    assert http(f"http://127.0.0.1:{R}/radio/fip.txt") == (200, f"http://127.0.0.1:{R}/radio/fip.mp3\n") and http(f"http://127.0.0.1:{R}/radio/x.txt")[0] == 404
    with urllib.request.urlopen(f"http://127.0.0.1:{R}/radio/fip.mp3", timeout=9) as f:                   # the radio of this test is dead
        b = f.read(200000)
        assert b[:4] == b"RIFF" and any(b[44:])
        emit(sid, "INTERNAL:", {"ACTION": "STOP_ALARM", "INTERNAL": {}}); end = time.time() + 5
        while f.read(1 << 20): assert time.time() < end, "the stream must end"
    assert http(f"http://127.0.0.1:{R}/radio/fip.mp3")[0] == 404 and http(f"http://127.0.0.1:{R}/radio/fip.txt")[0] == 200   # a retry stays silent
    with urllib.request.urlopen(f"http://127.0.0.1:{R}/radio/fip.mp3", timeout=9) as f:                   # « stop everything » ends the stream too
        assert f.read(1000); assert api("/response", {"action": 102})[0] == 200; end = time.time() + 5
        while f.read(1 << 20): assert time.time() < end, "the stream must end after 102"
    # an alarm is stopped: the reply of routine_url goes to the clock, which is then left alone
    responses(sid, 3); routine["asked"].clear()                                                           # the alarm stopped above asked for one too
    for body in (b'{"action":80100,"speech":"Hello","routine":[{"speech":"Bye"},{"action":78010,"radio":"fip"}]}', b'{}', b'{"action":80100,"routine":[{"action":99300}]}', b'oops'):
        routine["reply"] = body; emit(sid, "INTERNAL:", {"ACTION": "STOP_ALARM", "INTERNAL": {}}); r = [d for n, d in responses(sid, 3)]
        if b"fip" in body: assert r[0]["action"] == 80100 and r[0]["routine"][1]["player"]["uri"].endswith("/radio/fip.txt") and len(r) == 1, r
        else: assert r == [], (body, r)
    assert routine["asked"] == [{"event": "alarm_stopped"}] * 4
    french = json.load(open(os.path.join(here, "radios-fr.json")))["radios"]
    assert all(set(r) == {"name", "url", "image"} and r["url"].startswith("https://") and r["image"].startswith("https://") and k.isalnum() for k, r in french.items())
    assert len(api("/alarms")[1]) == 2                                                                     # the single ring and the snooze
    print("all good")
finally:
    server.terminate()
