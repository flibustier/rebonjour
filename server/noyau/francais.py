# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Dire et comprendre les heures, les dates et les nombres en français."""
import datetime as dt
import re
import unicodedata

SEMAINE = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
JOURS = [j[:3] for j in SEMAINE]  # lun, mar… : l'écriture des réglages
MOIS_DITS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre"]
MOIS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre",
        "octobre", "novembre", "decembre"]
UNITES = ("zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze "
          "quinze seize").split()
DIZAINES = {"vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50}


# Dire

def heure_parlee(h, m):
    moment = {0: "minuit", 12: "midi"}.get(h, f"{h} heure{'s' if h > 1 else ''}")
    return f"{moment}{f' {m}' if m else ''}"


def dite(instant):
    quand = dt.datetime.fromtimestamp(instant)
    return heure_parlee(quand.hour, quand.minute)


def ecrite(instant):
    quand = dt.datetime.fromtimestamp(instant)
    return f"{quand.hour} h {quand.minute:02d}"


def minutes(n):
    return f"{n} minute{'s' if n > 1 else ''}"


def degres(valeur):
    n = round(valeur)
    return f"{'moins ' if n < 0 else ''}{abs(n)} degré{'s' if abs(n) > 1 else ''}"


def date_parlee(jour):
    return f"{SEMAINE[jour.weekday()]} {'premier' if jour.day == 1 else jour.day} {MOIS_DITS[jour.month - 1]}"


def moment_parle(instant, maintenant):
    quand = dt.datetime.fromtimestamp(instant)
    ecart = (quand.date() - dt.datetime.fromtimestamp(maintenant).date()).days
    if ecart in (0, 1):
        jour = ("aujourd'hui", "demain")[ecart]
    else:
        jour = SEMAINE[quand.weekday()]
        if ecart > 6:
            jour = f"le {quand.day} {MOIS_DITS[quand.month - 1]}"
    return f"{jour} à {heure_parlee(quand.hour, quand.minute)}"


# Comprendre

def simplifier(texte):
    """Minuscules, sans accents ni ponctuation, nombres en chiffres."""
    t = unicodedata.normalize("NFD", texte.lower().replace("œ", "oe"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = " ".join(re.sub(r"[^a-z0-9:]", " ", t).split())
    t = re.sub(r"\bune heures?\b", "1 heure", t)

    def dizaine(m):
        return str(DIZAINES[m.group(1)] + (UNITES.index(m.group(2)) if m.group(2) else 0))
    t = re.sub(r"\b(vingt|trente|quarante|cinquante)(?: (?:et )?(un|deux|trois|quatre|cinq|six|"
               r"sept|huit|neuf)\b)?", dizaine, t)
    t = re.sub(r"\bdix (sept|huit|neuf)\b", lambda m: str(10 + UNITES.index(m.group(1))), t)
    # « un » seul reste un article.
    return re.sub(r"\b(zero|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|treize|"
                  r"quatorze|quinze|seize)\b", lambda m: str(UNITES.index(m.group(1))), t)


def lire_heure(t):
    """(heure, minute) ou None."""
    t = re.sub(r"\bapres midi\b", "apresmidi", t)
    t = re.sub(r"\bmidi\b", "12 heures", re.sub(r"\bminuit\b", "0 heures", t))
    m = re.search(r"\b(\d{1,2}) ?(?:heures?\b|h(?![a-z])|:) ?"
                  r"(?:(\d{1,2})\b(?! (?:%s))|et (quart|demie?)\b|moins (le quart|\d{1,2})\b)?"
                  % "|".join(MOIS), t)
    if m:
        h, minute = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3):
            minute = 15 if m.group(3) == "quart" else 30
        if m.group(4):
            retrait = 15 if m.group(4) == "le quart" else int(m.group(4))
            h, minute = (h - 1) % 24, 60 - retrait
    else:
        m = re.search(r"\b(?:a|pour) (\d{1,2})(?: (\d{2}))?\b(?! (?:minutes?|%s))" % "|".join(MOIS), t)
        if not m:
            return None
        h, minute = int(m.group(1)), int(m.group(2) or 0)
    if h < 12 and re.search(r"\b(soir|apresmidi)\b", t):
        h += 12
    return (h, minute) if h < 24 and 0 <= minute < 60 else None


def lire_jour(t, aujourdhui):
    """Date demandée, ou None si la phrase n'en donne pas."""
    if "apres demain" in t:
        return aujourdhui + dt.timedelta(days=2)
    if re.search(r"\bdemain\b", t):
        return aujourdhui + dt.timedelta(days=1)
    m = re.search(r"\b(1er|\d{1,2}) (%s)\b" % "|".join(MOIS), t)
    if m:
        jour, mois = int(m.group(1).replace("er", "")), MOIS.index(m.group(2)) + 1
        date = dt.date(aujourdhui.year, mois, jour)
        return date if date >= aujourdhui else dt.date(aujourdhui.year + 1, mois, jour)
    for n, nom in enumerate(SEMAINE):
        if re.search(rf"\b{nom}\b", t):
            return aujourdhui + dt.timedelta(days=(n - aujourdhui.weekday()) % 7)
    if re.search(r"\b(aujourd hui|ce soir|ce matin|cet apres midi)\b", t):
        return aujourdhui
    return None
