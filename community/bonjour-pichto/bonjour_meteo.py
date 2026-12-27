# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Annonce parlee du reveil : heure et meteo (Open-Meteo, gratuit, sans compte)."""
import json
import time
import urllib.parse
import urllib.request

CIELS = [
    ((0,), "le ciel est dégagé"), ((1, 2), "le ciel est peu nuageux"),
    ((3,), "le ciel est couvert"), ((45, 48), "il y a du brouillard"),
    ((51, 53, 55), "il bruine"), ((56, 57, 66, 67), "il y a de la pluie verglaçante"),
    ((61, 63, 80, 81), "il pleut"), ((65, 82), "il pleut fort"),
    ((71, 73, 77, 85), "il neige"), ((75, 86), "il neige beaucoup"),
    ((95, 96, 99), "il y a de l'orage"),
]


def demander(adresse, **parametres):
    url = adresse + "?" + urllib.parse.urlencode(parametres)
    with urllib.request.urlopen(url, timeout=6) as reponse:
        return json.loads(reponse.read(500_000).decode("utf-8"))


def chercher_lieux(nom):
    trouve = demander("https://geocoding-api.open-meteo.com/v1/search",
                      name=nom, count=6, language="fr", format="json")
    # Position arrondie a environ 1 km : suffisant pour la meteo, plus discret.
    return [{"nom": ", ".join(x for x in (l["name"], l.get("admin1"), l.get("country")) if x),
             "lat": round(l["latitude"], 2), "lon": round(l["longitude"], 2)}
            for l in trouve.get("results", [])]


def verifier(reglages):
    """Leve ValueError, KeyError ou TypeError si les reglages sont incorrects."""
    if len(str(reglages.get("prenom", ""))) > 40:
        raise ValueError("prénom trop long")
    lieu = reglages.get("lieu")
    if lieu is not None:
        str(lieu["nom"])
        if not (-90 <= float(lieu["lat"]) <= 90 and -180 <= float(lieu["lon"]) <= 180):
            raise ValueError("position incorrecte")


def degres(valeur):
    n = round(valeur)
    return f"{'moins ' if n < 0 else ''}{abs(n)} degré{'s' if abs(n) > 1 else ''}"


def phrase_meteo(donnees, heure):
    actuel, jour = donnees["current"], donnees["daily"]
    ciel = next((texte for codes, texte in CIELS if actuel["weather_code"] in codes), None)
    texte = f"Dehors, il fait {degres(actuel['temperature_2m'])}" + (f" et {ciel}." if ciel else ".")
    if heure < 15:
        texte += f" Maximum prévu : {degres(jour['temperature_2m_max'][0])}."
        pluie = jour["precipitation_probability_max"][0]
        if pluie is not None and pluie >= 50 and actuel["weather_code"] < 51:
            texte += " Des précipitations sont probables aujourd'hui."
    return texte


ICONES = [
    ((0,), "sun"), ((1,), "few_clouds"), ((2,), "clouds_sun"), ((3,), "clouds"),
    ((45, 48), "mist"), ((51, 53, 55, 56, 57, 80, 81, 82), "shower_rain"),
    ((61, 63, 65, 66, 67), "rain"), ((71, 73, 75, 77, 85, 86), "snow"),
    ((95, 96, 99), "thunderstorm"),
]
CIELS_JOUR = {"sun": "du soleil", "few_clouds": "un ciel peu nuageux",
              "clouds_sun": "des nuages et du soleil", "clouds": "un ciel couvert",
              "mist": "du brouillard", "shower_rain": "des averses", "rain": "de la pluie",
              "snow": "de la neige", "thunderstorm": "de l'orage"}
SEMAINE = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def icone(code):
    return next((nom for codes, nom in ICONES if code in codes), "clouds")


def previsions(lieu, jours):
    return demander(
        "https://api.open-meteo.com/v1/forecast", latitude=lieu["lat"], longitude=lieu["lon"],
        current="temperature_2m,weather_code",
        daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        timezone="auto", forecast_days=jours)


def ecran(reglages, jours=1, depuis=0):
    """Message affichant la meteo sur l'ecran du reveil, dite jour par jour."""
    lieu = reglages.get("lieu")
    if not lieu:
        raise ValueError("choisissez d'abord une commune dans l'annonce")
    donnees = previsions(lieu, depuis + jours)
    maintenant, jour, ecrans = time.localtime(), donnees["daily"], []
    for n in range(depuis, depuis + jours):
        mini, maxi = (round(jour[f"temperature_2m_{x}"][n]) for x in ("min", "max"))
        if n == 0:
            symbole = icone(donnees["current"]["weather_code"])
            actuelle = round(donnees["current"]["temperature_2m"])
            texte = phrase_meteo(donnees, maintenant.tm_hour)
        else:
            symbole, actuelle = icone(jour["weather_code"][n]), maxi
            nom = "Demain" if n == 1 else SEMAINE[(maintenant.tm_wday + n) % 7].capitalize()
            texte = f"{nom}, {CIELS_JOUR[symbole]}, maximum {degres(maxi)}."
        ecrans.append({"icon": symbole, "temp": actuelle, "min": mini, "max": maxi,
                       "speech": texte})
    return {"action": 400, "city": lieu["nom"].split(",")[0], "data": ecrans}


def heure_parlee(h, m):
    moment = {0: "minuit", 12: "midi"}.get(h, f"{h} heure{'s' if h > 1 else ''}")
    return f"{moment}{f' {m}' if m else ''}"


def annonce(reglages, journal, meteo=True):
    """Texte complet. Sans meteo disponible, donne seulement l'heure."""
    maintenant = time.localtime()
    h, m = maintenant.tm_hour, maintenant.tm_min
    prenom = str(reglages.get("prenom", "")).strip()
    salut = ("Bonjour" if 4 <= h < 18 else "Bonsoir") + (f" {prenom}" if prenom else "")
    texte = f"{salut}. Il est {heure_parlee(h, m)}."
    lieu = reglages.get("lieu")
    if lieu and meteo:
        try:
            texte += " " + phrase_meteo(previsions(lieu, 1), h)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            journal(f"Meteo indisponible : {error!r}")
    return texte


# Reveil conditionnel

CONDITIONS = {"pluie": "pluie", "neige": "neige", "gel": "gel"}


def verifier_condition(condition):
    if condition["si"] not in CONDITIONS:
        raise ValueError("condition inconnue")
    effet = condition["effet"]
    if effet != "annuler" and (type(effet) is not int or effet == 0 or not -120 <= effet <= 180):
        raise ValueError("décalage de -120 à 180 minutes")


def evaluer(condition, lieu, instant):
    """(remplie, explication) pour une alarme prevue a `instant`. Leve une erreur si les
    previsions manquent : l'alarme garde alors son heure normale."""
    h = demander("https://api.open-meteo.com/v1/forecast", latitude=lieu["lat"],
                 longitude=lieu["lon"], hourly="precipitation,snowfall,temperature_2m",
                 timeformat="unixtime", timezone="GMT", past_days=1, forecast_days=9)["hourly"]

    def valeurs(champ, debut, fin):
        # Pluie et neige : cumul de l'heure qui precede chaque horodatage.
        liste = [v for t, v in zip(h["time"], h[champ])
                 if instant + debut * 3600 < t <= instant + fin * 3600]
        if not liste or None in liste:
            raise ValueError("prévisions incomplètes")
        return liste

    def nombre(x):
        return f"{x:.1f}".replace(".", ",")

    if condition["si"] == "pluie":
        total = sum(valeurs("precipitation", 0, 2))
        return total >= 0.3, f"{nombre(total)} mm de précipitations dans les 2 h suivantes"
    if condition["si"] == "neige":
        total = sum(valeurs("snowfall", -10, 2))
        return total >= 1, f"{nombre(total)} cm de neige pendant la nuit"
    froid = min(valeurs("temperature_2m", -3, 1))
    return froid <= 0, f"minimum de {nombre(froid)} °C avant le réveil"
