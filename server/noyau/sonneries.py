# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Quand le réveil doit sonner. Rien que du calcul : pas de réseau, pas de fichier.

Une alarme est écrite comme sur la page (voir ../../web/README.md). Le réveil, lui, ne connaît que des
sonneries, une par une : « semaine » du lundi au vendredi donne cinq sonneries, toutes envoyées d'avance.
"""
import datetime as dt
import re
from collections import namedtuple

from .francais import JOURS

HORIZON = 7  # jours envoyés d'avance : le réveil sonne même si ce serveur est arrêté

# base : nom et heure normale, ce qui ne change pas quand la sonnerie est décalée. nom : None pour un rappel ou un essai.
# origine : nom de l'alarme qu'un rappel prolonge (`normal` est alors son heure à elle).
Sonnerie = namedtuple("Sonnerie", "id instant base nom normal son radio repetee origine", defaults=(None,))


def heure(texte):
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(texte)):
        raise ValueError("heure incorrecte")
    return dt.time.fromisoformat(texte)


def verifier(alarme, stations):
    """Lève ValueError, KeyError ou TypeError si l'alarme est mal écrite."""
    heure(alarme["heure"])
    if not isinstance(alarme["nom"], str) or not 0 < len(alarme["nom"]) <= 60:
        raise ValueError("nom d'alarme incorrect")
    son = alarme.get("son", 1)
    if type(son) is not int or not 1 <= son <= 8:
        raise ValueError("sonnerie de 1 à 8")
    if alarme.get("radio") and alarme["radio"] not in stations:
        raise ValueError("radio inconnue")
    if "date" in alarme:
        dt.date.fromisoformat(alarme["date"])
    elif not alarme["jours"]:
        raise ValueError("choisissez au moins un jour pour chaque alarme répétée")
    elif any(j not in JOURS for j in alarme["jours"]):
        raise ValueError("jour inconnu")
    for jour in alarme.get("sauf", []):
        dt.date.fromisoformat(jour)


def occurrences(config, maintenant, muette=lambda alarme, jour: False):
    """(alarme, instant normal) de la veille à HORIZON. `muette` : vacances, par exemple."""
    aujourdhui = dt.date.fromtimestamp(maintenant)
    for alarme in config["reveils"]:
        if not alarme.get("actif", True):
            continue
        if "date" in alarme:
            jours = [dt.date.fromisoformat(alarme["date"])]
        else:
            voulus = {JOURS.index(j) for j in alarme["jours"]}
            jours = [aujourdhui + dt.timedelta(days=n) for n in range(-1, HORIZON + 1)]
            jours = [j for j in jours if j.weekday() in voulus and j.isoformat() not in alarme.get("sauf", [])
                     and not muette(alarme, j)]
        for jour in jours:
            yield alarme, int(dt.datetime.combine(jour, heure(alarme["heure"])).timestamp())


def base(alarme, normal):
    return f"{alarme['nom']}-{normal}"


def decision(alarme, champ, bases, normal, decalage, texte):
    """Une fonction déplace des sonneries (`decalage` en secondes), ou les annule (None).

    `regle` garde le réglage qui l'a causée : s'il change sur la page, la décision ne compte plus."""
    return {"champ": champ, "regle": alarme[champ], "sonneries": list(bases), "normal": normal,
            "decalage": decalage, "texte": texte}


def calculer(config, maintenant, decisions=None, muette=lambda alarme, jour: False):
    """Prochaines sonneries, dans l'ordre."""
    trouvees = {}
    for alarme, normal in occurrences(config, maintenant, muette):
        origine = base(alarme, normal)
        decalages = [d["decalage"] for d in (decisions or {}).values()
                     if origine in d["sonneries"] and alarme.get(d["champ"]) == d["regle"]]
        if None in decalages:
            continue
        instant = normal + sum(decalages)
        if instant <= maintenant:
            continue
        son, radio = alarme.get("son", 1), alarme.get("radio")
        # Un identifiant neuf dès que l'heure, le son ou la radio change : avec un ancien, le réveil
        # reprendrait l'ancienne heure.
        ident = f"{origine}-{son}{f'-{radio}' if radio else ''}{f'-decale{instant - normal}' if instant != normal else ''}"
        trouvees[ident] = Sonnerie(ident, instant, origine, alarme["nom"], normal, son, radio, "date" not in alarme)
    return sorted(trouvees.values(), key=lambda s: s.instant)


def unique(genre, instant, son=1, radio=None):
    """Rappel, essai ou minuteur : une sonnerie sans alarme."""
    ident = f"{genre}-{instant}"
    return Sonnerie(ident, instant, ident, None, instant, son, radio, False)
