"""Checks on the radios that people add from the page. The messages are in French, like the page."""
import ipaddress, json, re, socket, time, urllib.error, urllib.parse, urllib.request

AGENT = {"User-Agent": "rebonjour"}


class Refused(ValueError): pass


def public(url):
    """Only addresses on the internet. The page has no password: it must not become a way to explore the home network."""
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or len(url) > 500 or re.search(r"[\s\x00-\x1f]", url):
        raise Refused("Cette adresse n’est pas valable : elle doit commencer par https:// ou http://")
    try: found = {x[4][0] for x in socket.getaddrinfo(p.hostname, p.port or 80, proto=socket.IPPROTO_TCP)}
    except (OSError, UnicodeError, ValueError): raise Refused("Ce site est introuvable. Vérifiez l’adresse.")
    if not all(ipaddress.ip_address(i.split("%")[0]).is_global for i in found): raise Refused("Les adresses de la maison ne sont pas acceptées.")
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new): public(new); return super().redirect_request(req, fp, code, msg, headers, new)


opener = urllib.request.build_opener(Redirects)
def fetch(url, timeout=8): return opener.open(urllib.request.Request(public(url), headers=AGENT), timeout=timeout)


def explain(e, what):
    if isinstance(e, Refused): return str(e)
    if isinstance(e, urllib.error.HTTPError): return f"Le site {what} refuse la demande (code {e.code})."
    return f"Le site {what} ne répond pas."


def stream(url, depth=0):
    """Follows playlists down to a live MP3 or AAC stream. Returns {"url", "format"}."""
    if depth > 2: raise Refused("Cette adresse renvoie d’une liste à l’autre, sans jamais arriver à un flux.")
    try:
        with fetch(url) as r:
            kind = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower(); rate = (r.headers.get("icy-br") or "").split(",")[0]; size = r.headers.get("Content-Length")
            b, end = b"", time.time() + 8
            while len(b) < 6000 and time.time() < end:
                more = r.read1(6000)
                if not more: break
                b += more
    except (OSError, ValueError) as e: raise Refused(explain(e, "de la radio"))
    text = b[:6000].decode("latin1"); start = text.lstrip().lower()
    if "#EXT-X-" in text: raise Refused("C’est un flux HLS (.m3u8), pas encore géré ici. Cherchez l’adresse MP3 ou AAC de cette radio.")
    if start.startswith(("[playlist]", "#extm3u")) or kind in ("audio/x-scpls", "audio/x-mpegurl", "audio/mpegurl", "application/pls+xml"):
        m = re.search(r"https?://[^\s\"'<>]+", text)
        if not m: raise Refused("Cette liste ne contient aucune adresse de radio.")
        return stream(m[0], depth + 1)
    if "html" in kind or start[:1] == "<": raise Refused("C’est une page web, pas un flux audio. Il faut l’adresse directe du son.")
    # the sound itself must look right too, not only its label: every MP3 or AAC frame starts with a sync mark
    sync = [b[i + 1] for i in range(min(len(b) - 1, 5000)) if b[i] == 0xFF]
    found = ("AAC" if kind.startswith(("audio/aac", "audio/x-aac")) and any(x & 0xF6 == 0xF0 for x in sync) else
             "MP3" if kind in ("audio/mpeg", "audio/mp3", "application/octet-stream") and (b[:3] == b"ID3" or any(x & 0xE0 == 0xE0 and x & 6 for x in sync)) else None)
    if not found: raise Refused(f"Format non reconnu ({kind or 'inconnu'}). Le réveil lit les flux MP3 et AAC.")
    if size and int(size) < 50_000_000: raise Refused("C’est un fichier audio, pas une radio en direct : il s’arrêterait au bout de quelques minutes.")
    return {"url": url, "format": found + (f" {rate} kb/s" if rate.isdigit() and rate != "0" else "")}


def picture(url):
    """(bytes, type). The page draws it again as a small JPEG, and only that JPEG is kept."""
    try:
        with fetch(url) as r: b = r.read(3_000_001)
    except (OSError, ValueError) as e: raise Refused(explain(e, "du logo"))
    if len(b) > 3_000_000: raise Refused("Ce logo est trop lourd (3 Mo au maximum).")
    kind = ("image/png" if b[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if b[:3] == b"\xff\xd8\xff" else "image/gif" if b[:4] == b"GIF8" else
            "image/webp" if b[:4] == b"RIFF" and b[8:12] == b"WEBP" else "image/x-icon" if b[:4] == b"\0\0\1\0" else "image/svg+xml" if b"<svg" in b[:2000].lower() else None)
    if not kind: raise Refused("Ce lien ne mène pas à une image.")
    return b, kind


def search(text):
    """radio-browser.info, a free directory. It only receives the text."""
    q = urllib.parse.urlencode({"name": text, "limit": 60, "order": "votes", "reverse": "true", "hidebroken": "true"})
    try:
        with fetch("https://de1.api.radio-browser.info/json/stations/search?" + q) as r: found = json.loads(r.read(3_000_000))
    except (OSError, ValueError): raise Refused("L’annuaire des radios ne répond pas. Vous pouvez coller l’adresse vous-même.")
    seen, out = set(), []
    for s in sorted(found, key=lambda s: s.get("countrycode") != "FR"):         # the page is in French: French stations first, then by votes
        url = s.get("url_resolved") or s.get("url") or ""
        if s.get("hls") or not str(s.get("codec")).startswith(("MP3", "AAC")) or not url.startswith(("http://", "https://")) or url.split("?")[0] in seen: continue
        seen.add(url.split("?")[0])
        detail = [s.get("countrycode"), s["codec"], f"{s['bitrate']} kb/s" if s.get("bitrate") else ""]
        out.append({"nom": str(s.get("name", "")).strip()[:40], "url": url, "logo": s.get("favicon") or "", "detail": " · ".join(x for x in detail if x)})
    return out[:8]
