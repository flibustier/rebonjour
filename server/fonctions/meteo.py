# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Météo (Open-Meteo, gratuit, sans compte) : le matin, à la demande, et pour décaler une alarme."""
import json
import re
import time
import urllib.parse
import urllib.request

from noyau.francais import SEMAINE, degres
from noyau.sonneries import base, decision, occurrences

from . import Fonction

CIELS = [
    ((0,), "le ciel est dégagé"), ((1, 2), "le ciel est peu nuageux"),
    ((3,), "le ciel est couvert"), ((45, 48), "il y a du brouillard"),
    ((51, 53, 55), "il bruine"), ((56, 57, 66, 67), "il y a de la pluie verglaçante"),
    ((61, 63, 80, 81), "il pleut"), ((65, 82), "il pleut fort"),
    ((71, 73, 77, 85), "il neige"), ((75, 86), "il neige beaucoup"),
    ((95, 96, 99), "il y a de l'orage"),
]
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
PANNES = (OSError, ValueError, KeyError, IndexError, TypeError)
AVANCE = 10 * 60  # la météo est consultée 10 minutes avant l'heure la plus proche


def demander(adresse, **parametres):
    url = adresse + "?" + urllib.parse.urlencode(parametres)
    with urllib.request.urlopen(url, timeout=6) as reponse:
        return json.loads(reponse.read(500_000).decode("utf-8"))


def chercher_lieux(nom):
    trouve = demander("https://geocoding-api.open-meteo.com/v1/search",
                      name=nom, count=6, language="fr", format="json")
    # Position arrondie à environ 1 km : suffisant pour la météo, plus discret.
    return [{"nom": ", ".join(x for x in (l["name"], l.get("admin1"), l.get("country")) if x),
             "lat": round(l["latitude"], 2), "lon": round(l["longitude"], 2)}
            for l in trouve.get("results", [])]


def previsions(lieu, jours):
    return demander(
        "https://api.open-meteo.com/v1/forecast", latitude=lieu["lat"], longitude=lieu["lon"],
        current="temperature_2m,weather_code",
        daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        timezone="auto", forecast_days=jours)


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


def icone(code):
    return next((nom for codes, nom in ICONES if code in codes), "clouds")


def ecran(lieu, jours=1, depuis=0):
    """Message affichant la météo sur l'écran du réveil, dite jour par jour."""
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
        ecrans.append({"icon": symbole, "temp": actuelle, "min": mini, "max": maxi, "speech": texte})
    return {"action": 400, "city": lieu["nom"].split(",")[0], "data": ecrans}


def verifier_condition(condition):
    if condition["si"] not in ("pluie", "neige", "gel"):
        raise ValueError("condition inconnue")
    effet = condition["effet"]
    if effet != "annuler" and (type(effet) is not int or effet == 0 or not -120 <= effet <= 180):
        raise ValueError("décalage de -120 à 180 minutes")


def evaluer(condition, lieu, instant):
    """(remplie, explication) pour une alarme prévue à `instant`. Lève une erreur si les prévisions manquent :
    l'alarme garde alors son heure normale."""
    h = demander("https://api.open-meteo.com/v1/forecast", latitude=lieu["lat"],
                 longitude=lieu["lon"], hourly="precipitation,snowfall,temperature_2m",
                 timeformat="unixtime", timezone="GMT", past_days=1, forecast_days=9)["hourly"]

    def valeurs(champ, debut, fin):
        # Pluie et neige : cumul de l'heure qui précède chaque horodatage.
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


def effet_en_clair(condition, normal, remplie):
    def heure(instant):
        return time.strftime("%H:%M", time.localtime(instant))
    if not remplie:
        return f"Alarme de {heure(normal)} maintenue"
    if condition["effet"] == "annuler":
        return f"Alarme de {heure(normal)} annulée"
    return f"Alarme de {heure(normal)} déplacée à {heure(normal + condition['effet'] * 60)}"


class Meteo(Fonction):
    nom, PAUSE, RANG_MATIN = "meteo", 5, 10

    def __init__(self, reveil):
        super().__init__(reveil)
        self.prochain_essai = 0

    def lieu(self):
        return self.reveil.config.get("annonce", {}).get("lieu")

    def verifier(self, config):
        lieu = config.get("annonce", {}).get("lieu")
        if lieu is not None:
            str(lieu["nom"])
            if not (-90 <= float(lieu["lat"]) <= 90 and -180 <= float(lieu["lon"]) <= 180):
                raise ValueError("position incorrecte")

    def verifier_alarme(self, alarme):
        if alarme.get("condition"):
            verifier_condition(alarme["condition"])

    def capacites(self):
        return ["meteo", "commune", "condition"]

    # Le matin et à la demande

    def au_matin(self, maintenant, routine):
        if not self.lieu():
            return []
        message = ecran(self.lieu())
        if not routine.get("ecran"):
            return [{"speech": message["data"][0]["speech"]}]
        # Cet écran fait avancer la routine d'une étape ou de deux, selon la longueur de sa phrase. Deux « . » :
        # en double, le second est ignoré ; sinon, ils passent l'un après l'autre. Le compte est toujours bon.
        return [message, {"speech": "."}, {"speech": "."}]

    def phrases(self):
        return [(54, self.repondre)]

    def repondre(self, t, phrase, maintenant):
        if not re.search(r"\b(meteo|quel temps|temps fait|temps fera|pleut|pleuvoir|pluie|neige|neiger|"
                         r"temperature|fait il (froid|chaud)|parapluie)\b", t):
            return None
        if not self.lieu():
            return "Choisissez d'abord une commune sur la page de réglage.", None, None
        try:
            return "", ecran(self.lieu(), 1, depuis=1 if re.search(r"(?<!apres )\bdemain\b", t) else 0), None
        except PANNES:
            return "La météo n'est pas disponible.", None, None

    def montrer(self, donnees):
        self.reveil.exiger_connexion()
        if not self.lieu():
            raise ValueError("choisissez d'abord une commune dans l'annonce")
        try:
            message = ecran(self.lieu(), 3)
        except PANNES:
            raise ConnectionError("Météo indisponible")
        self.reveil.son.commander(self.reveil.dire, "", message)

    def lieux(self, parametres):
        nom = parametres.get("q", "").strip()[:80]
        try:
            return chercher_lieux(nom) if len(nom) > 1 else []
        except PANNES:
            raise ConnectionError("Recherche de commune indisponible")

    def commandes(self):
        return {"meteo": self.montrer, "condition": self.essayer}

    def lectures(self):
        return {"lieux": self.lieux}

    # Alarme conditionnelle

    def passer(self, maintenant):
        """Consulte la météo peu avant une alarme conditionnelle. Au moindre problème, ne change rien : le
        réveil garde l'heure normale qu'il a déjà reçue."""
        reveil = self.reveil
        if maintenant < self.prochain_essai:
            return
        with reveil.verrou:
            lieu = self.lieu()
            if not lieu or not reveil.connecte() or any(0 <= maintenant - s.instant < 60 for s in reveil.envoyees):
                return
            a_voir = []
            for alarme, normal in occurrences(reveil.config, maintenant, reveil.muette):
                condition = alarme.get("condition")
                if not condition or self.cle(alarme, normal) in reveil.decisions:
                    continue
                effet = condition["effet"]
                limite = normal + (min(0, effet * 60) if effet != "annuler" else 0)
                if alarme.get("voiture"):  # décider avant que la route puisse avancer l'alarme
                    limite -= 45 * 60
                if limite - AVANCE <= maintenant < limite - 30:
                    a_voir.append((alarme, normal, limite))
        for alarme, normal, limite in a_voir:
            condition = alarme["condition"]
            try:
                remplie, raison = evaluer(condition, lieu, normal)
            except PANNES as erreur:
                reveil.journal(f"Météo indisponible, heure normale gardée : {erreur!r}")
                self.prochain_essai = time.time() + 60
                continue
            if time.time() > limite - 15 or not reveil.connecte():
                continue
            decalage = 0 if not remplie else None if condition["effet"] == "annuler" else condition["effet"] * 60
            reveil.decider(self.cle(alarme, normal), decision(
                alarme, "condition", [base(alarme, normal)], normal, decalage,
                f"{effet_en_clair(condition, normal, remplie)} ({raison})"))

    @staticmethod
    def cle(alarme, normal):
        return f"meteo-{base(alarme, normal)}-{alarme['condition']['si']}-{alarme['condition']['effet']}"

    def essayer(self, donnees):
        """Prévision actuelle pour la prochaine sonnerie d'une alarme, sans rien changer."""
        maintenant = time.time()
        suite = [(n, a) for a, n in occurrences(self.reveil.config, maintenant, self.reveil.muette)
                 if a["nom"] == donnees["nom"] and a.get("condition") and n > maintenant]
        if not self.lieu():
            raise ValueError("choisissez d'abord une commune dans l'annonce")
        if not suite:
            raise ValueError("cette alarme n'a pas de sonnerie prévue dans les 7 jours")
        normal, alarme = min(suite, key=lambda x: x[0])
        try:
            remplie, raison = evaluer(alarme["condition"], self.lieu(), normal)
        except PANNES:
            raise ConnectionError("Météo indisponible, l'alarme garderait son heure normale")
        return {**self.reveil.etat(), "message": (
            f"Prévision actuelle pour le {time.strftime('%d.%m', time.localtime(normal))} : "
            f"{effet_en_clair(alarme['condition'], normal, remplie).lower()} ({raison})")}
