"""The bridge against a pretend Home Assistant: python3 test_bridge.py"""
import json, os, threading, urllib.error, urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import bridge
asked, broken = [], set(); today = datetime.now().astimezone().replace(second=0, microsecond=0)
day = lambda n: (today + timedelta(days=n)).date().isoformat(); at = lambda h, m=0, n=0: (today.replace(hour=h, minute=m) + timedelta(days=n)).isoformat()
EVENTS = [{"start": at(9, 30), "end": at(10), "summary": "Dentist 🦷 https://x.example"}, {"start": at(6), "end": at(6, 30), "summary": "Over"}, {"start": day(0), "end": day(1), "summary": "Birthday"},
          {"start": at(10, 0, -2), "end": at(10, 0, 2), "summary": "Trip"}, {"start": day(1), "end": day(2), "summary": "Tomorrow"}, {"start": at(18, 15), "end": at(20), "summary": ""}]


class HA(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); asked.append((self.path, d)); assert self.headers["Authorization"] == "Bearer secret"
        code, out = 200, {}
        if any(b in self.path for b in broken): code = 500
        elif "conversation" in self.path:
            ok = d.get("agent_id") == "llm" or "light" in d["text"]
            out = {"response": {"response_type": "action_done" if ok else "error", "speech": {"plain": {"speech": "**Turned on** 💡 [the light](http://x)" if ok else "Sorry"}}}}
        elif "forecasts" in self.path: out = {"service_response": {d["entity_id"]: {"forecast": [{"datetime": at(12, 0, n), "condition": "partlycloudy", "temperature": 6.4 + n, "templow": -2.2} for n in range(3)]}}}
        elif "get_events" in self.path: out = {"service_response": {c: {"events": EVENTS} for c in d["entity_id"]}}
        b = json.dumps(out).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


def serve(h): s = ThreadingHTTPServer(("127.0.0.1", 0), h); threading.Thread(target=s.serve_forever, daemon=True).start(); return f"http://127.0.0.1:{s.server_port}"
def post(path, d, kind="application/json"):
    try:
        with urllib.request.urlopen(urllib.request.Request(me + path, json.dumps(d).encode(), {"Content-Type": kind}), timeout=15) as f: return f.status, json.load(f)
    except urllib.error.HTTPError as e: return e.code, None


bridge.conf.update(url=serve(HA), token="secret", agents=["", "llm"], name="Léa", weather="weather.home", place="Paris", calendars=["calendar.a", "calendar.b"], radio="fip"); me = serve(bridge.Handler); bridge.log = lambda *a: None
# what you say: the first agent that understands
assert post("/ask", {"text": "turn on the light"}) == (200, {"speech": "Turned on the light"}) and len(asked) == 1
assert post("/ask", {"text": "tell me a story"})[0] == 200 and [d.get("agent_id") for _, d in asked[1:]] == [None, "llm"]
assert post("/ask", {})[0] == 400 and post("/ask", {"text": "x"}, "text/plain")[0] == 400 and post("/x", {})[0] == 404
# the events of the day: whole days first, then in order, without what has started, once each
l = bridge.events(today.replace(hour=7, minute=20)); assert [(h and h.strftime("%H:%M"), t) for h, t in l] == [(None, "Birthday"), (None, "Trip"), ("09:30", "Dentist"), ("18:15", "Sans titre")], l
# the routine: weather and its two dots, one empty step per extra event, the radio last
r = bridge.compose(datetime(2026, 12, 28, 7, 20), bridge.weather(today.date()), l)
assert r["speech"] == "Bonjour Léa ! Nous sommes lundi 28 décembre, il est 7 heures 20." and [s.get("action") for s in r["routine"]] == [400, None, None, 280, 1, 1, 1, None, 78010], r
assert r["routine"][0]["data"][0]["speech"] == "Aujourd’hui, quelques nuages, entre moins 2 et 6 degrés." and r["routine"][3]["events"][2]["speech"] == "À 9 heures 30, Dentist." and r["routine"][-1] == {"action": 78010, "radio": "fip"}
assert bridge.compose(datetime(2026, 12, 28, 7, 20), None, [])["routine"][0]["speech"] == "Aucun rendez-vous aujourd'hui. Bonne journée !"
assert len(bridge.compose(today, None, l * 3)["routine"][0]["events"]) == 5
bridge.conf.update(language="en"); r = bridge.compose(datetime(2026, 12, 28, 19, 5), None, l[2:3]); assert r["speech"] == "Good evening Léa! It is Monday, December 28, 19:05." and r["routine"][0]["events"][0]["speech"] == "At 9:30, Dentist."
# Home Assistant in trouble: the routine still ends with the radio
assert post("/routine", {"event": "alarm_stopped"})[1]["routine"][0]["action"] == 400
broken.update({"calendar", "weather"}); c, r = post("/routine", {}); assert c == 200 and [s.get("action") for s in r["routine"]] == [None, 78010]
broken.add("conversation"); assert post("/ask", {"text": "x"})[0] == 502
print("all good")
