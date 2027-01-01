# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Ce que fait le réveil après une alarme arrêtée, pour chacun. Rien que du calcul : pas de réseau, pas de fichier.

Chaque alarme choisit sa routine (`routine`, absente : rien ne suit), sauf certains jours (`routine_sauf`).
Une routine est à la personne qui parle (`pour` : moi), à une autre (autre) ou à tous (nous).
"""
import datetime as dt
import json
import re

from .francais import JOURS, simplifier

MAXIMUM = 8
NOUS = ["nous", "notre", "nos", "ensemble", "tous les 2", "toutes les 2", "routine commune"]


# Réglages

def expressions(routine):
    """Mots qui désignent la routine, dans la forme donnée par `simplifier`."""
    dites = [routine["nom"], *routine.get("mots", [])] + (NOUS if routine["pour"] == "nous" else [])
    return [e for e in map(simplifier, dites) if e]


def verifier(config):
    """Lève ValueError si une routine est mal écrite. Ce qui a disparu depuis (routine, station, agenda) est
    ignoré : les alarmes passent avant."""
    liste, connues, pris = config.get("routines", []), set(), {}
    if not isinstance(liste, list) or len(liste) > MAXIMUM:
        raise ValueError(f"{MAXIMUM} routines au plus")
    for r in liste:
        nom = r["nom"].strip()
        if not isinstance(r["id"], str) or not r["id"] or r["id"] in connues:
            raise ValueError("routine sans identifiant propre")
        if not simplifier(nom) or len(nom) > 40:
            raise ValueError("donnez un nom à chaque routine")
        if r["pour"] not in ("moi", "autre", "nous"):
            raise ValueError("indiquez pour qui est la routine")
        if r["pour"] != "autre" and any(x["pour"] == r["pour"] for x in liste if x is not r):
            raise ValueError("une seule routine peut être la vôtre, et une seule commune")
        for mots in (r.get("mots", []), r.get("agendas", [])):
            if not isinstance(mots, list) or len(mots) > 10 or any(not isinstance(x, str) or len(x) > 60 for x in mots):
                raise ValueError("liste de mots ou d'agendas incorrecte")
        if len(str(r.get("prenom", ""))) > 40:
            raise ValueError("prénom trop long")
        for mot in set(expressions(r)):
            if mot in pris:
                raise ValueError(f"« {mot} » désigne déjà la routine {pris[mot]}")
            pris[mot] = nom
        connues.add(r["id"])
    for alarme in config["reveils"]:
        if any(j not in JOURS for j in alarme.get("routine_sauf", [])):
            raise ValueError("jour inconnu")


def convertir(config, agendas):
    """Les anciens réglages du matin (`annonce`, `radio`, `silence`), communs à toutes les alarmes, deviennent une
    routine jointe à chacune. Rend `config` elle-même s'il n'y a rien à faire."""
    if "routines" in config or not any(c in config for c in ("annonce", "radio", "silence")) and not any(
            a.get("train") or a.get("voiture") for a in config["reveils"]):
        return config
    neuve = json.loads(json.dumps(config))
    annonce, radio, silence = neuve.pop("annonce", {}), neuve.pop("radio", {}), neuve.pop("silence", [])
    if annonce.get("lieu"):
        neuve["annonce"] = {"lieu": annonce["lieu"]}
    reste = {c: radio[c] for c in ("station", "minutes") if c in radio}
    if reste:
        neuve["radio"] = reste
    neuve["routines"] = []
    # Un trajet suivi se dit aussi sans annonce ; sans rien de tout cela, une routine vide ne servirait à rien.
    if not (annonce.get("active") or annonce.get("prenom") or radio.get("apres") or radio.get("journal")
            or any(a.get("train") or a.get("voiture") for a in neuve["reveils"])):
        return neuve
    neuve["routines"].append({
        "id": "matin", "nom": "Ma routine", "pour": "moi", "mots": [], "annonce": bool(annonce.get("active")),
        "prenom": annonce.get("prenom", ""), "ecran": bool(annonce.get("ecran")), "agendas": list(agendas),
        "journal": bool(radio.get("journal")), "radio": bool(radio.get("apres")), "station": radio.get("station", "")})
    for alarme in neuve["reveils"]:
        muets = silence if alarme["heure"] < "12" else []
        if "date" in alarme:
            if JOURS[dt.date.fromisoformat(alarme["date"]).weekday()] in muets:
                continue
        elif any(j in muets for j in alarme["jours"]):
            alarme["routine_sauf"] = [j for j in alarme["jours"] if j in muets]
        alarme["routine"] = "matin"
    return neuve


# Quelle routine pour quelle alarme

def trouver(config, ident):
    return next((r for r in config.get("routines", []) if r["id"] == ident), None)


def par_defaut(config):
    """Celle d'une alarme demandée sans nommer personne. Seule, elle suit d'office, sauf si c'est celle de
    quelqu'un d'autre ; à plusieurs, c'est celle choisie sur la page (`routine_defaut`), ou aucune."""
    liste = config.get("routines", [])
    if len(liste) == 1:
        return liste[0] if liste[0]["pour"] != "autre" else None
    return trouver(config, config.get("routine_defaut"))


def jointe(config, sonnerie):
    """La routine de cette alarme, même si elle ne suit pas ce jour-là. Un rappel garde celle de son alarme."""
    nom = sonnerie.nom or sonnerie.origine
    alarme = next((a for a in config["reveils"] if nom and a["nom"] == nom), {})
    return trouver(config, alarme.get("routine")), alarme


def routine_de(config, sonnerie):
    """La routine à lancer après cette sonnerie, ou None."""
    if sonnerie.id.startswith("essai-"):
        return par_defaut(config)
    routine, alarme = jointe(config, sonnerie)
    jour = JOURS[dt.date.fromtimestamp(sonnerie.normal).weekday()]
    return None if "date" not in alarme and jour in alarme.get("routine_sauf", []) else routine


# Voix

def designer(t, liste):
    """Routine nommée par une phrase simplifiée : (sorte, routine ou None).
    `sorte` : rien (personne n'est cité), sans (refusée), inconnue, ou trouvee."""
    if re.search(r"\bsans (?:la |ma |sa |notre |aucune )?routine\b|\bpas de routine\b|\bsans rien\b", t):
        return "sans", None

    def pour(qui):
        r = next((r for r in liste if r["pour"] == qui), None)
        return ("trouvee", r) if r else ("inconnue", None)

    def cites(texte):
        trouves, avec_moi = [], False
        for r in liste:
            for mot in map(re.escape, expressions(r)):
                # « annule les deux alarmes » compte des alarmes, pas des personnes.
                nombre = r"(?! (?:alarmes|reveils|sonneries)\b)" if mot.endswith("2") else ""
                if re.search(rf"\b{mot}\b{nombre}", texte):
                    if r not in trouves:
                        trouves.append(r)
                    avec_moi = avec_moi or bool(re.search(rf"\bmoi et {mot}\b|\b{mot} et moi\b", texte))
        if len(trouves) > 1 or avec_moi:
            return pour("nous")
        return ("trouvee", trouves[0]) if trouves else None

    nommee = re.search(r"\b(?:(\w+) )?routine\b.*", t)
    if nommee:  # « réveille Camille avec ma routine » : ce qui suit « routine » l'emporte
        if nommee.group(1) == "ma":
            seule = len(liste) == 1 and liste[0]["pour"] != "autre"
            return ("trouvee", liste[0]) if seule else pour("moi")
        if nommee.group(1) == "notre":
            return pour("nous")
    choix = (nommee and cites(nommee.group(0))) or cites(t)
    if choix:
        return choix
    if nommee:
        return ("trouvee", liste[0]) if len(liste) == 1 else ("inconnue", None)
    return "rien", None


def dite(routine):
    """« la routine d'Alex », « la routine commune »."""
    nom = routine["nom"].strip()
    if routine["pour"] == "nous":
        return "la routine commune"
    if simplifier(nom) == "ma routine":
        return "votre routine"
    return ("la routine d'" if simplifier(nom)[0] in "aeiou" else "la routine de ") + nom


def lecteurs(routine, liste):
    """[(personne ou "", agendas)] : une routine commune dit à qui est chaque rendez-vous."""
    groupes = {}
    for agenda in routine.get("agendas", []):
        a_qui = [r["nom"].strip() for r in liste if r["pour"] != "nous" and agenda in r.get("agendas", [])
                 and simplifier(r["nom"]) != "ma routine"]
        groupes.setdefault(a_qui[0] if routine["pour"] == "nous" and len(a_qui) == 1 else "", []).append(agenda)
    return list(groupes.items())
