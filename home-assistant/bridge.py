#!/usr/bin/env python3
"""Between the clock's server and Home Assistant. Python 3.9+, standard library only.

    python3 bridge.py [config.json]

    POST /ask      {"text": "turn on the light"}   what you say goes to Assist; its answer goes back to the clock
    POST /routine  {"event": "alarm_stopped"}      a morning routine: time, weather, today's events, then a radio

Give these two addresses to ../server: "ask_url" and "routine_url". Nothing here is sent anywhere but to your Home Assistant.
"""
import json, os, re, sys, time, urllib.request
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULTS = {
    "listen": "127.0.0.1:8098",         # no password: keep it on this machine
    "url": "http://127.0.0.1:8123",     # Home Assistant
    "token": "",                        # a long-lived access token, or the variable HA_TOKEN
    "language": "fr",                   # fr or en
    "agents": [""],                     # conversation agents, tried in order until one understands. "" is the default one
    "name": "",                         # said after "Bonjour"
    "weather": "",                      # e.g. weather.home
    "place": "",                        # shown on the weather screen
    "calendars": [],                    # e.g. ["calendar.family"]
    "radio": "",                        # id of a radio of ../server, played at the end
}
ICONS = {"sunny": "sun", "clear-night": "sun", "partlycloudy": "clouds_sun", "cloudy": "clouds", "fog": "mist", "rainy": "shower_rain", "pouring": "rain", "lightning": "thunderstorm",
         "lightning-rainy": "thunderstorm", "snowy": "snow", "snowy-rainy": "snow", "hail": "snow", "windy": "clouds_sun", "windy-variant": "clouds_sun", "exceptional": "clouds"}
SKY = {"fr": {"sunny": "du soleil", "clear-night": "un ciel dégagé", "partlycloudy": "quelques nuages", "cloudy": "un ciel couvert", "fog": "du brouillard", "rainy": "de la pluie", "pouring": "de fortes pluies",
              "lightning": "de l'orage", "lightning-rainy": "de l'orage et de la pluie", "snowy": "de la neige", "snowy-rainy": "de la neige fondue", "hail": "de la grêle", "windy": "du vent", "windy-variant": "du vent et des nuages"},
       "en": {"sunny": "sunny", "clear-night": "clear", "partlycloudy": "some clouds", "cloudy": "cloudy", "fog": "foggy", "rainy": "rainy", "pouring": "heavy rain", "lightning": "thunderstorms",
              "lightning-rainy": "thunderstorms and rain", "snowy": "snowy", "snowy-rainy": "sleet", "hail": "hail", "windy": "windy", "windy-variant": "windy and cloudy"}}
DAYS = {"fr": "lundi mardi mercredi jeudi vendredi samedi dimanche".split(), "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()}
MONTHS = {"fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(), "en": "January February March April May June July August September October November December".split()}
NOTHING, DOT, MOST = {"action": 1}, {"speech": "."}, 5      # an unknown action does nothing
conf, refreshed = dict(DEFAULTS), {"at": 0}


def log(*a): print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def ha(path, body, timeout=10):
    r = urllib.request.Request(conf["url"].rstrip("/") + path, json.dumps(body).encode(), {"Authorization": "Bearer " + conf["token"], "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as f: return json.load(f)


def clean(text):
    """The clock reads everything aloud: no link, no emoji, no Markdown."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", str(text or ""))
    text = re.sub(r"https?://\S+|[*_#`>|]|[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D\x00-\x1f]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# ---- what you say ------------------------------------------------------------
def ask(text):
    said = ""
    for agent in conf["agents"]:
        r = ha("/api/conversation/process", {"text": text, "language": conf["language"], **({"agent_id": agent} if agent else {})}, 25)["response"]
        said = clean(r.get("speech", {}).get("plain", {}).get("speech"))
        if r.get("response_type") != "error": break
    return {"speech": said or ("C'est fait." if conf["language"] == "fr" else "Done.")}


# ---- the morning routine -------------------------------------------------------
def say_time(t):
    if conf["language"] == "en": return f"{t.hour}:{t.minute:02d}"
    return ("minuit" if t.hour == 0 else f"{t.hour} heure{'s' if t.hour > 1 else ''}") + (f" {t.minute}" if t.minute else "")


def weather(today):
    fr = conf["language"] == "fr"
    l = ha("/api/services/weather/get_forecasts?return_response", {"entity_id": conf["weather"], "type": "daily"})["service_response"][conf["weather"]]["forecast"]
    p = next(p for p in l if datetime.fromisoformat(p["datetime"].replace("Z", "+00:00")).astimezone().date() == today)
    high = round(p["temperature"]); low = round(p["templow"]) if p.get("templow") is not None else high
    n = lambda x: (f"moins {-x}" if fr else f"minus {-x}") if x < 0 else str(x)
    range_ = f"{n(high)} {'degré' if fr else 'degree'}{'s' if abs(high) > 1 else ''}" if low == high else f"entre {n(low)} et {n(high)} degrés" if fr else f"between {n(low)} and {n(high)} degrees"
    sky = SKY[conf["language"]].get(p["condition"], "un temps variable" if fr else "changeable")
    return {"action": 400, "city": conf["place"], "data": [{"icon": ICONS.get(p["condition"], "clouds"), "temp": high, "min": low, "max": high, "speech": f"{'Aujourd’hui' if fr else 'Today'}, {sky}, {range_}."}]}


def events(now):
    """Today's events, as (time or None for the whole day, title). Those that have started are left out."""
    if time.time() - refreshed["at"] > 600:                 # Home Assistant may read a remote calendar only once a day
        try: ha("/api/services/homeassistant/update_entity", {"entity_id": conf["calendars"]}, 12); refreshed["at"] = time.time()
        except (OSError, ValueError) as e: log("calendars not refreshed:", repr(e))
    today, start = now.date(), now.replace(hour=0, minute=0, second=0, microsecond=0)
    r = ha("/api/services/calendar/get_events?return_response", {"entity_id": conf["calendars"], "start_date_time": start.isoformat(), "end_date_time": (start + timedelta(days=1)).isoformat()})
    whole, timed = set(), set()
    for e in (e for c in r["service_response"].values() for e in c["events"]):
        title = clean(e.get("summary")).strip(" .,;:-")
        title = (title if len(title) <= 60 else title[:60].rsplit(" ", 1)[0]) or ("Sans titre" if conf["language"] == "fr" else "No title")
        a, b = str(e["start"]), str(e.get("end") or "")
        if len(a) == 10:
            if a <= today.isoformat() < max(b[:10], (date.fromisoformat(a) + timedelta(days=1)).isoformat()): whole.add(title)
            continue
        a = datetime.fromisoformat(a.replace("Z", "+00:00")).astimezone(); b = datetime.fromisoformat(b.replace("Z", "+00:00")).astimezone() if len(b) > 10 else a
        if a.date() == today:
            if a >= now - timedelta(minutes=5): timed.add((a, title))
        elif a.date() < today < b.date(): whole.add(title)
    return [(None, t) for t in sorted(whole)] + sorted(timed)


def compose(now, forecast, today):
    """The steps, counted so that each one starts at the right time: see "Morning routine" in ../docs/actions.md.
    today: list of events, empty = none, None = unknown."""
    fr, l = conf["language"] == "fr", conf["language"]; name = " " + conf["name"] if conf["name"] else ""
    if fr:
        hello = f"{'Bonsoir' if now.hour >= 18 else 'Bonjour'}{name} ! Nous sommes {DAYS[l][now.weekday()]} {'premier' if now.day == 1 else now.day} {MONTHS[l][now.month - 1]}, il est {say_time(now)}."
        bye = "Bonne soirée !" if now.hour >= 18 else "Bonne journée !"
    else:
        hello = f"Good {'evening' if now.hour >= 18 else 'afternoon' if now.hour >= 12 else 'morning'}{name}! It is {DAYS[l][now.weekday()]}, {MONTHS[l][now.month - 1]} {now.day}, {say_time(now)}."
        bye = "Have a nice evening!" if now.hour >= 18 else "Have a nice day!"
    steps = [forecast, DOT, DOT] if forecast else []        # the weather moves on by one step or two: the dots absorb it
    if today:
        shown = [{"event_name": t, "time": f"{h:%H:%M}" if h else ("Journée" if fr else "All day"), "day": DAYS[l][now.weekday()].capitalize(), "date": str(now.day),
                  "speech": ((f"À {say_time(h)}, " if fr else f"At {say_time(h)}, ") if h else "Toute la journée, " if fr else "All day, ") + t + "."} for h, t in today[:MOST]]
        steps += [{"action": 280, "events": shown}] + [NOTHING] * (len(shown) - 1)      # one step per sentence
        more = len(today) - MOST
        if more > 0: bye = (f"Et {more} autre{'s' if more > 1 else ''} rendez-vous. " if fr else f"And {more} more. ") + bye
    elif today == []: bye = ("Aucun rendez-vous aujourd'hui. " if fr else "Nothing in your calendar today. ") + bye
    steps.append({"speech": bye})
    if conf["radio"]: steps.append({"action": 78010, "radio": conf["radio"]})
    return {"action": 80100, "speech": hello, "routine": steps}


def routine():
    now, found = datetime.now().astimezone(), {"weather": None, "calendars": None}
    for what, f in (("weather", lambda: weather(now.date())), ("calendars", lambda: events(now))):
        if conf[what]:
            try: found[what] = f()
            except Exception as e: log(what, "skipped:", repr(e))       # the rest of the routine matters more
    return compose(now, found["weather"], found["calendars"])


# ---- HTTP --------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    timeout = 20
    def log_message(self, *a): pass

    def do_POST(self):
        try:
            if "json" not in (self.headers.get("Content-Type") or ""): raise ValueError("send Content-Type: application/json")
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            if self.path == "/ask": code, out = 200, ask(str(d["text"])[:500])
            elif self.path == "/routine": code, out = 200, routine()
            else: code, out = 404, {"error": "unknown address"}
        except (ValueError, KeyError, TypeError) as e: code, out = 400, {"error": repr(e)}
        except OSError as e: log("Home Assistant:", repr(e)); code, out = 502, {"error": repr(e)}
        b = json.dumps(out, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    with open(path) as f: given = json.load(f)
    unknown = set(given) - set(DEFAULTS)
    if unknown: sys.exit(f"unknown settings in {path}: {', '.join(sorted(unknown))}")
    conf.update(given); conf["token"] = conf["token"] or os.environ.get("HA_TOKEN", "")
    if not conf["token"]: sys.exit("a Home Assistant token is needed")
    if conf["language"] not in DAYS: sys.exit("language: fr or en")
    host, port = conf["listen"].rsplit(":", 1); log(f"ready on {conf['listen']}")
    ThreadingHTTPServer((host, int(port)), Handler).serve_forever()


if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: pass
