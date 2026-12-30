# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""La maison, par Home Assistant : ordres en langage naturel, et notifications sur le telephone.

Un ordre suit ce chemin : phrase -> API d'IA -> liste fermee -> Home Assistant.

L'IA ne fait que choisir des actions dans une liste. Ce fichier verifie les limites, execute,
controle le resultat et programme les arrets. Sans maison.json ni cles, rien n'est actif.

    python3 cles.py                 enregistre les cles
    python3 essais/modeles_ia.py    compare des modeles
"""
import datetime as dt
import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.request

from noyau.francais import SEMAINE, heure_parlee, simplifier
from noyau.outils import ecrire, journal, lire

from . import Fonction

ACTIONS = {"climate": ("allumer", "eteindre", "regler", "annuler"),
           "humidifier": ("allumer", "eteindre", "regler", "annuler"),
           "switch": ("allumer", "eteindre", "annuler")}
UNITES = {"climate": "°C", "humidifier": "% d'humidité"}
DELAI_MAX = 24 * 3600
# Memoire : une phrase comprise de la meme facon autant de fois n'est plus envoyee a l'IA.
FOIS = 3
SOUVENIRS_MAX = 300
# Le sens de ces phrases depend du moment, de l'etat des appareils ou de ce qui precede.
VARIABLE = re.compile(
    r"\b(si|s il fait|sauf|sinon|quand|lorsque|des que|jusqu|tout|tous|toutes|autres?|meme|aussi|encore|deja|toujours|"
    r"allumees?|eteintes?|laisse|garde|reste|est|sont|plus|moins|un peu|monte|augmente|baisse|diminue|remets?|comme|puis|et (le|la|les) \w+$|"
    r"demain|ce soir|ce matin|cette nuit|midi|minuit|heures?|minutes?|secondes?|dans 1|pendant|pas|surtout)\b")
# Ordres simples compris ici, sans l'IA : un verbe, un seul appareil possible, aucun mot inconnu.
VERBES = {"allume": "allumer", "rallume": "allumer", "allumer": "allumer", "eteins": "eteindre",
          "eteint": "eteindre", "eteindre": "eteindre", "coupe": "eteindre", "mets": "regler", "met": "regler",
          "regle": "regler"}
VIDES = {"le", "la", "les", "l", "du", "de", "des", "d", "au", "dans"}
POLITESSE = re.compile(r"^(alors|ok|bonjour) | (s il (te|vous) plait|stp|merci)$")
REPONSES = {
    "allumer": ["J'ai allumé {nom}.", "J'ai allumé {nom}. Sans même me lever.",
                "J'ai allumé {nom}. Le service est compris."],
    "eteindre": ["J'ai éteint {nom}.", "J'ai éteint {nom}. La planète vous remercie.",
                 "J'ai éteint {nom}. Repos bien mérité."],
    "regler": ["J'ai réglé {nom} sur {valeur}.", "{valeur} pour {nom}, c'est noté et c'est fait.",
               "J'ai réglé {nom} sur {valeur}. À vos ordres."]}
MESURE = re.compile(r"\b(temperature|degres|humidite|fait il|il fait|froid|chaud|humide)\b")
SUITE = re.compile(r"(?:(?:et|puis|maintenant|non|finalement) )*(?:eteins|eteint|coupe|arrete) (?:le|la|les)"
                   r"(?: (?:maintenant|aussi|merci|stp|s il (?:te|vous) plait))*")
DATEE = re.compile(r"\b(deja|encore|toujours|nouveau|heures?|minutes?|passe de|au lieu)\b")
CONSIGNE = """Tu es la voix d'un réveil connecté, dans une maison francophone. On te donne une phrase \
transcrite par reconnaissance vocale, parfois mal transcrite, et l'état des appareils. Tu choisis les \
actions à exécuter ; un programme les vérifie et les exécute.

`statut` :
- "actions" : la phrase demande d'agir sur un ou plusieurs appareils de la liste.
- "reponse" : la phrase est une question sur ces appareils ou leurs mesures, ou bien il manque une \
précision indispensable (par exemple « allume la prise » quand il y en a deux). `actions` est vide.
- "impossible" : tout le reste. Appareil absent de la liste, valeur hors limites, demande sans rapport \
avec ces appareils, ou phrase incompréhensible. `actions` est vide.

Règles :
- N'agis que si la phrase le demande vraiment. Une remarque comme « il fait froid ce matin » n'est pas \
un ordre. « J'ai froid au bureau » non plus : propose d'allumer le chauffage, sans le faire.
- `regler` met en marche, fixe `valeur` et la maintient (thermostat) jusqu'à nouvel ordre. Dis alors la valeur visée. Pour « un peu plus chaud », pars du réglage actuel.
- `quand` : heure locale AAAA-MM-JJTHH:MM si l'action est à faire plus tard, sinon null. 24 heures au plus.
- `duree_minutes` : seulement si une durée de marche est demandée (« pendant une demi-heure »), sinon null.
- `annuler` supprime ce qui est programmé pour l'appareil, sans changer son état.
- `phrase` : une seule phrase courte, en français parlé, sans sigle ni symbole. Pour des actions, elle \
annonce ce qui est fait, au passé composé ou au futur si c'est programmé. Elle sera prononcée seulement \
si l'exécution réussit. Une pointe d'humour est bienvenue, jamais au détriment de la clarté."""


class Refus(Exception):
    """Demande interdite ou hors limites."""


class Injoignable(Exception):
    """Home Assistant ou l'IA ne repond pas."""


def schema(appareils):
    nul = {"type": "null"}
    action = {
        "appareil": {"type": "string", "enum": [a["id"] for a in appareils]},
        "action": {"type": "string", "enum": ["allumer", "eteindre", "regler", "annuler"]},
        "valeur": {"anyOf": [{"type": "integer"}, nul]},
        "quand": {"anyOf": [{"type": "string"}, nul]},
        "duree_minutes": {"anyOf": [{"type": "integer"}, nul]}}
    racine = {
        "statut": {"type": "string", "enum": ["actions", "reponse", "impossible"]},
        "actions": {"type": "array", "items": {
            "type": "object", "properties": action, "required": list(action),
            "additionalProperties": False}},
        "phrase": {"type": "string"}}
    return {"type": "object", "properties": racine, "required": list(racine),
            "additionalProperties": False}


def heure_dite(instant, maintenant):
    quand = dt.datetime.fromtimestamp(instant)
    demain = quand.date() > dt.datetime.fromtimestamp(maintenant).date()
    return ("demain à " if demain else "à ") + heure_parlee(quand.hour, quand.minute)


class Centrale:
    """Une seule pour la maison, meme avec plusieurs reveils : les arrets programmes n'ont lieu qu'une fois."""

    def __init__(self, dossier, client=None):
        self.dossier, self.client = dossier, client
        self.verrou = threading.RLock()
        self.precedent = None  # (instant, phrase, reponse), pour « et maintenant, eteins-le »
        self.charger()
        self.minuteries = lire(self.fichier("maison_minuteries.json"), [])

    def fichier(self, nom):
        return os.path.join(self.dossier, nom)

    def charger(self):
        reglages, cles = lire(self.fichier("maison.json"), {}), lire(self.fichier("maison_cles.json"), {})
        self.appareils = {a["id"]: a for a in reglages.get("appareils", [])
                          if a["entite"].split(".")[0] in ACTIONS}
        self.modele = reglages.get("modele", "")
        self.adresse = reglages.get("home_assistant", "http://127.0.0.1:8123").rstrip("/")
        self.telephone = reglages.get("telephone", "")
        self.jeton, self.cle = cles.get("home_assistant", ""), cles.get("claude", "")
        self.empreinte = hashlib.sha256(json.dumps(
            [CONSIGNE, reglages.get("appareils", [])], sort_keys=True).encode()).hexdigest()[:16]
        garde = lire(self.fichier("maison_phrases.json"), {})
        # Un appareil ou une limite a change : tout est reappris.
        self.souvenirs = garde.get("phrases", {}) if garde.get("empreinte") == self.empreinte else {}
        self.mots = {m for a in self.appareils.values() for m in a.get("mots", [])}

    def prete(self):
        return bool(self.appareils and self.modele and self.jeton and (self.cle or self.client))

    def concerne(self, mots):
        """La phrase (simplifiee) nomme-t-elle un appareil ? Passe alors avant « eteins », etc."""
        if not self.prete():
            return False
        if any(f" {m} " in f" {mots} " for m in self.mots):
            return True
        # « quelle temperature il fait au bureau » : une mesure et la piece d'un appareil
        return bool(MESURE.search(mots)) and any(
            piece in mots.split() for a in self.appareils.values() if a["entite"].split(".")[0] in UNITES
            for piece in simplifier(a["nom"]).split()[2:] if piece not in VIDES)

    def suite(self, mots, maintenant):
        """« Eteins-le » juste apres un ordre pour la maison."""
        return bool(self.prete() and self.precedent and maintenant - self.precedent[0] < 90
                    and SUITE.fullmatch(mots))

    # Home Assistant

    def appeler(self, chemin, contenu=None):
        requete = urllib.request.Request(
            f"{self.adresse}/api/{chemin}", None if contenu is None else json.dumps(contenu).encode(),
            {"Authorization": f"Bearer {self.jeton}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(requete, timeout=10) as reponse:
                return json.load(reponse)
        except (OSError, ValueError) as error:
            raise Injoignable(f"Home Assistant : {error}")

    def service(self, appareil, nom, **champs):
        entite = appareil["entite"]
        self.appeler(f"services/{entite.split('.')[0]}/{nom}", {"entity_id": entite, **champs})

    def notifier(self, titre, texte, discret=False, sujet="Réveil"):
        """Notification par l'application Home Assistant du telephone."""
        if not self.jeton:
            raise Injoignable("Home Assistant n'est pas relié")
        nom = self.telephone
        if not nom:
            services = next((d["services"] for d in self.appeler("services")
                             if d["domain"] == "notify"), {})
            trouves = [s for s in services if s.startswith("mobile_app_")]
            if len(trouves) != 1:
                raise Injoignable(f"{len(trouves)} téléphone relié à Home Assistant"
                                  f"{', à choisir dans maison.json' if trouves else ''}")
            nom = trouves[0]
        options = ({"push": {"interruption-level": "passive"}, "importance": "low",
                    "channel": f"{sujet}, discret"} if discret else
                   {"push": {"interruption-level": "time-sensitive"}, "ttl": 0, "priority": "high",
                    "channel": sujet})
        self.appeler(f"services/notify/{nom}", {"title": titre, "message": texte,
                                                "data": {**options, "tag": sujet.lower()}})
        journal(f"Telephone prevenu : {titre}")

    def lire_etat(self, appareil):
        """(marche ? ou None si hors ligne, reglage, mesure)."""
        try:
            recu = self.appeler(f"states/{appareil['entite']}")
        except Injoignable as error:
            if "404" in str(error):  # appareil retire ou renomme : les autres restent utilisables
                return None, None, None
            raise
        genre, attributs = appareil["entite"].split(".")[0], recu.get("attributes", {})
        marche = None if recu["state"] in ("unavailable", "unknown") else recu["state"] != "off"
        reglage = attributs.get({"climate": "temperature", "humidifier": "humidity"}.get(genre))
        mesure = attributs.get({"climate": "current_temperature",
                                "humidifier": "current_humidity"}.get(genre))
        if appareil.get("mesure"):
            try:
                mesure = float(self.appeler(f"states/{appareil['mesure']}")["state"])
            except (Injoignable, ValueError, KeyError):
                pass
        return marche, reglage, mesure

    def executer(self, appareil, action, valeur=None):
        """Execute, puis attend la confirmation de l'etat. Donne True si elle est venue."""
        genre = appareil["entite"].split(".")[0]
        if self.lire_etat(appareil)[0] is None:
            raise Injoignable(f"{appareil['nom']} est hors ligne")
        if action == "eteindre":
            self.service(appareil, "turn_off")
        elif genre == "climate":
            self.service(appareil, "set_hvac_mode", hvac_mode="heat")
        else:
            self.service(appareil, "turn_on")
        if action == "regler":
            nom, champ = (("set_temperature", "temperature") if genre == "climate"
                          else ("set_humidity", "humidity"))
            self.service(appareil, nom, **{champ: valeur})
        for _ in range(12):
            marche, reglage, _mesure = self.lire_etat(appareil)
            if marche == (action != "eteindre") and (action != "regler" or reglage == valeur):
                return True
            time.sleep(0.5)
        return False

    # Verification et execution des choix de l'IA

    def verifier(self, choix, maintenant):
        """(appareil, action, valeur, instant ou None, duree en minutes ou None). Leve Refus."""
        appareil = self.appareils.get(choix["appareil"])
        action, valeur = choix["action"], choix.get("valeur")
        if appareil is None or action not in ACTIONS[appareil["entite"].split(".")[0]]:
            raise Refus(f"{choix['appareil']} : {action} non autorisé")
        if action == "regler":
            if valeur is None or not appareil["min"] <= valeur <= appareil["max"]:
                raise Refus(f"{appareil['nom']} : {valeur} hors limites "
                            f"({appareil['min']} à {appareil['max']})")
        else:
            valeur = None
        instant = None
        if choix.get("quand") and action != "annuler":
            try:
                instant = dt.datetime.fromisoformat(choix["quand"]).timestamp()
            except ValueError:
                raise Refus(f"heure illisible : {choix['quand']}")
            if instant <= maintenant + 30:
                if instant < maintenant - 120:
                    raise Refus("heure déjà passée")
                instant = None
            elif instant > maintenant + DELAI_MAX:
                raise Refus("plus de 24 heures à l'avance")
        duree = choix.get("duree_minutes") if action in ("allumer", "regler") else None
        if duree is not None and not 1 <= duree <= 1440:
            raise Refus(f"durée de {duree} minutes")
        limite = appareil.get("arret_minutes")
        if limite and action in ("allumer", "regler"):
            duree = min(duree or limite, limite)
        return appareil, action, valeur, instant, duree

    def garder(self):
        ecrire(self.fichier("maison_minuteries.json"), self.minuteries)

    def programmer(self, appareil, action, valeur, instant, duree=None):
        with self.verrou:
            if action == "eteindre":  # un seul arret prevu ; jamais plus tard que l'arret de securite
                anciens = [m["instant"] for m in self.minuteries
                           if m["appareil"] == appareil["id"] and m["action"] == "eteindre"]
                if anciens and appareil.get("arret_minutes"):
                    instant = min(anciens + [instant])
                self.oublier(appareil, "eteindre")
            self.minuteries.append({"appareil": appareil["id"], "action": action, "valeur": valeur,
                                    "instant": instant, "duree": duree, "echecs": 0})
            self.garder()
        return instant

    def oublier(self, appareil, action=None):
        with self.verrou:
            self.minuteries = [m for m in self.minuteries if m["appareil"] != appareil["id"]
                               or (action and m["action"] != action)]
            self.garder()

    def faire(self, appareil, action, valeur, duree, maintenant):
        """Agit tout de suite. L'arret est programme avant la mise en marche, pour ne pas l'oublier."""
        if action == "eteindre":
            sur = self.executer(appareil, action)
            if sur:
                self.oublier(appareil, "eteindre")
            return sur, None
        self.oublier(appareil, "eteindre")
        arret = (self.programmer(appareil, "eteindre", None, maintenant + duree * 60)
                 if duree else None)
        return self.executer(appareil, action, valeur), arret

    def appliquer(self, demandes, phrase, maintenant):
        # Tout est verifie avant de commencer : une demande refusee n'est pas faite a moitie.
        verifiees = [self.verifier(d, maintenant) for d in demandes]
        suites, doutes = [], []
        for appareil, action, valeur, instant, duree in verifiees:
            nom = appareil["nom"]
            if action == "annuler":
                self.oublier(appareil)
                if appareil.get("arret_minutes") and self.lire_etat(appareil)[0]:
                    arret = self.programmer(appareil, "eteindre", None,
                                            maintenant + appareil["arret_minutes"] * 60)
                    suites.append(f"Arrêt automatique {heure_dite(arret, maintenant)}.")
                continue
            if instant:
                prevu = self.programmer(appareil, action, valeur, instant, duree)
                if abs(prevu - instant) >= 60:
                    suites.append(f"Arrêt automatique dès {heure_dite(prevu, maintenant)[2:]}.")
                journal(f"Maison : {nom}, {action} {valeur or ''} prevu "
                             f"{time.strftime('%d.%m %H:%M', time.localtime(prevu))}")
                continue
            sur, arret = self.faire(appareil, action, valeur, duree, maintenant)
            journal(f"Maison : {nom}, {action} {valeur or ''} "
                         f"{'confirme' if sur else 'NON CONFIRME'}")
            if arret:
                suites.append(f"Arrêt automatique {heure_dite(arret, maintenant)}.")
            if not sur:
                doutes.append(nom)
        if doutes:
            return f"J'ai transmis la demande, mais sans confirmation pour : {', '.join(doutes)}."
        return " ".join([phrase, *suites])

    def executer_minuteries(self, maintenant):
        """Execute ce qui est programme. Un arret rate est retente jusqu'a ce qu'il reussisse."""
        with self.verrou:
            dues = [m for m in self.minuteries if m["instant"] <= maintenant]
        for m in dues:
            appareil = self.appareils.get(m["appareil"])
            retard = maintenant - m["instant"]
            sur = False
            if appareil and not (m["action"] != "eteindre" and retard > 600):
                if not self.jeton:  # la cle d'IA ne sert pas ici : un arret prevu doit se faire sans elle
                    continue
                try:
                    if m["action"] == "eteindre":
                        sur = self.executer(appareil, "eteindre")
                    else:
                        sur, _ = self.faire(appareil, m["action"], m["valeur"], m["duree"], maintenant)
                except Injoignable as error:
                    journal(f"Maison, minuterie : {error}")
                m["echecs"] += 1
                if not sur and (m["action"] == "eteindre" or m["echecs"] < 5):
                    if m["echecs"] > 6:  # puis un essai toutes les 5 minutes
                        m["instant"] = maintenant + 300
                    continue
            with self.verrou:
                self.minuteries = [x for x in self.minuteries if x is not m]
                self.garder()
            journal(f"Maison, minuterie : {m['appareil']}, {m['action']} "
                         f"{'confirme' if sur else 'abandonne'}")

    # IA

    def decrire(self, maintenant):
        lignes = []
        for a in self.appareils.values():
            genre = a["entite"].split(".")[0]
            marche, reglage, mesure = self.lire_etat(a)
            ligne = (f"- {a['id']} : {a['nom']}. Actions : {', '.join(ACTIONS[genre])}. "
                     f"État : {'hors ligne' if marche is None else 'en marche' if marche else 'éteint'}")
            if genre in UNITES:
                ligne += (f", réglage {reglage} {UNITES[genre]}, mesuré {mesure} {UNITES[genre]}. "
                          f"Limites : {a['min']} à {a['max']}")
            for m in self.minuteries:
                if m["appareil"] == a["id"]:
                    ligne += (f". Programmé : {m['action']} "
                              f"{time.strftime('%Y-%m-%dT%H:%M', time.localtime(m['instant']))}")
            lignes.append(ligne + ".")
        ici = dt.datetime.fromtimestamp(maintenant)
        return "\n".join([f"Maintenant : {SEMAINE[ici.weekday()]} {ici:%Y-%m-%dT%H:%M}.",
                          "Appareils :", *lignes])

    def contexte(self, phrase, maintenant):
        texte = self.decrire(maintenant)
        if self.precedent and maintenant - self.precedent[0] < 90:
            texte += (f"\nÉchange précédent, il y a {maintenant - self.precedent[0]:.0f} s : "
                      f"« {self.precedent[1]} » → « {self.precedent[2]} »")
        return f"{texte}\n\nPhrase entendue : « {phrase[:300]} »"

    def interroger(self, contenu, modele=None):
        """(choix de l'IA, consommation). Leve Injoignable."""
        try:
            import anthropic
        except ImportError:
            raise Injoignable("module anthropic absent")
        if self.client is None:
            self.client = anthropic.Anthropic(api_key=self.cle, timeout=12.0, max_retries=1)
        try:
            recu = self.client.messages.create(
                model=modele or self.modele, max_tokens=3000, system=CONSIGNE,
                messages=[{"role": "user", "content": contenu}],
                output_config={"effort": "low", "format": {
                    "type": "json_schema", "schema": schema(list(self.appareils.values()))}})
        except anthropic.APIStatusError as error:
            raise Injoignable(f"IA : erreur {error.status_code}")
        except anthropic.APIError as error:
            raise Injoignable(f"IA : {type(error).__name__}")
        if recu.stop_reason == "refusal":
            return {"statut": "impossible", "actions": [], "phrase": "refusé"}, recu.usage
        textes = [b.text for b in recu.content if b.type == "text"]
        if recu.stop_reason != "end_turn" or not textes:
            raise Injoignable(f"IA : reponse incomplete ({recu.stop_reason})")
        try:
            return json.loads(textes[-1]), recu.usage
        except ValueError:
            raise Injoignable("IA : reponse illisible")

    def simple(self, cle):
        """Choix pour un ordre simple et sans ambiguite, sinon None : l'IA s'en charge."""
        t = POLITESSE.sub("", cle)
        m = re.fullmatch(r"(\w+) ([a-z ]+?)(?: (?:a|sur) (\d{1,2})(?: (?:degres?|c|pour cent))?)?", t)
        action = VERBES.get(m.group(1)) if m else None
        # « mets » exige une valeur ; « allume a 7 » pourrait etre une heure.
        if action is None or (action == "regler") != (m.group(3) is not None):
            return None
        dits = {x.rstrip("s") for x in m.group(2).split() if x not in VIDES}
        possibles = []
        for a in self.appareils.values():
            nom = {x.rstrip("s") for x in simplifier(a["nom"]).split()}
            if dits <= nom and dits & {x.rstrip("s") for x in a.get("mots", [])}:
                possibles.append(a)
        if len(possibles) != 1:
            return None
        appareil, valeur = possibles[0], int(m.group(3)) if m.group(3) else None
        genre = appareil["entite"].split(".")[0]
        if action not in ACTIONS[genre]:
            return None
        unite = {"climate": " degrés", "humidifier": " pour cent"}.get(genre, "")
        dite = random.choice(REPONSES[action]).format(nom=appareil["nom"], valeur=f"{valeur}{unite}")
        return {"statut": "actions", "phrase": dite,
                "actions": [{"appareil": appareil["id"], "action": action, "valeur": valeur}]}

    # Memoire des phrases

    def memorisable(self, cle, choix):
        """Cette phrase voudra-t-elle toujours dire la meme chose ? Dans le doute, non."""
        if choix["statut"] != "actions" or not choix["actions"]:
            return False
        if not self.concerne(cle) or VARIABLE.search(cle):
            return False
        nombres = {int(n) for n in re.findall(r"\d+", cle)}
        return all(a["action"] != "annuler" and not a.get("quand") and not a.get("duree_minutes")
                   and (a["action"] != "regler" or a.get("valeur") in nombres) for a in choix["actions"])

    def apprendre(self, cle, choix, texte):
        """A appeler apres une execution confirmee."""
        actions = [{"appareil": a["appareil"], "action": a["action"],
                    "valeur": a.get("valeur") if a["action"] == "regler" else None} for a in choix["actions"]]
        with self.verrou:
            souvenir = self.souvenirs.pop(cle, None)
            if souvenir is None or souvenir["actions"] != actions:
                souvenir = {"actions": actions, "fois": 0, "dites": []}
            souvenir["fois"] += 1
            souvenir["texte"] = texte[:300]
            dite = simplifier(choix["phrase"])
            valeurs = {str(a["valeur"]) for a in actions}
            if (not DATEE.search(dite) and set(re.findall(r"\d+", dite)) <= valeurs
                    and choix["phrase"] not in souvenir["dites"]):
                souvenir["dites"].append(choix["phrase"][:300])
            self.souvenirs[cle] = souvenir  # la plus recente en dernier
            while len(self.souvenirs) > SOUVENIRS_MAX:
                del self.souvenirs[next(iter(self.souvenirs))]
            self.garder_souvenirs()

    def garder_souvenirs(self):
        ecrire(self.fichier("maison_phrases.json"), {"empreinte": self.empreinte, "phrases": self.souvenirs})

    def connue(self, cle):
        with self.verrou:
            souvenir = self.souvenirs.get(cle)
            if not souvenir or souvenir["fois"] < FOIS or not souvenir["dites"]:
                return None
            return {"statut": "actions", "phrase": random.choice(souvenir["dites"]),
                    "actions": [dict(a) for a in souvenir["actions"]]}

    def oublier_phrase(self, cle):
        with self.verrou:
            if self.souvenirs.pop(cle, None):
                self.garder_souvenirs()

    def phrases_connues(self):
        """Pour la page : [[cle, phrase, effet]], la plus recente en premier."""
        with self.verrou:
            connues = [(cle, self.souvenirs[cle]) for cle in reversed(self.souvenirs)
                       if self.connue(cle)]
        faits = {"allumer": "allumer", "eteindre": "éteindre", "regler": "régler"}
        return [[cle, s["texte"], ", ".join(
            f"{faits[a['action']]} {self.appareils[a['appareil']]['nom']}"
            + (f" à {a['valeur']}" if a["valeur"] is not None else "") for a in s["actions"])]
            for cle, s in connues]

    def demander(self, phrase):
        """Phrase a prononcer. Leve Refus (impossible) ou Injoignable."""
        maintenant, cle = time.time(), simplifier(phrase)
        choix = self.connue(cle) or self.simple(cle)
        if choix:
            journal(f"Maison : compris sans l'IA {json.dumps(choix['actions'], ensure_ascii=False)}")
            dit = self.appliquer(choix["actions"], choix["phrase"], maintenant)
            self.precedent = (time.time(), phrase[:300], dit)
            return dit
        # Juste apres un autre ordre, la phrase peut le completer : on n'en retient rien.
        seule = (not self.precedent or maintenant - self.precedent[0] >= 90
                 or simplifier(self.precedent[1]) == cle)
        choix, _ = self.interroger(self.contexte(phrase, maintenant))
        journal(f"Maison : {choix['statut']} {json.dumps(choix['actions'], ensure_ascii=False)} "
                     f"en {time.time() - maintenant:.1f} s")
        if choix["statut"] == "impossible":
            raise Refus(choix["phrase"][:200])
        if choix["statut"] == "actions" and choix["actions"]:
            dit = self.appliquer(choix["actions"], choix["phrase"][:300], maintenant)
            if seule and dit.startswith(choix["phrase"][:300]) and self.memorisable(cle, choix):
                self.apprendre(cle, choix, phrase)
        elif choix["statut"] == "reponse":
            dit = choix["phrase"][:300]
        else:
            raise Refus("aucune action")
        self.precedent = (time.time(), phrase[:300], dit)
        return dit


class Maison(Fonction):
    nom, PAUSE = "maison", 10

    def __init__(self, reveil):
        super().__init__(reveil)
        self.centrale = self.serveur.partage("maison", lambda: Centrale(self.serveur.dossier))

    def passer(self, maintenant):
        if self.serveur.trouver() is self.reveil:  # un seul s'en occupe
            self.centrale.executer_minuteries(maintenant)

    # Telephone

    def telephone(self):
        return bool(self.centrale.jeton)

    def prevenir(self, titre, texte, discret, sujet):
        try:
            self.centrale.notifier(titre, texte, discret, sujet)
        except Injoignable as error:
            raise ConnectionError(f"Notification impossible : {error}")

    # Voix

    def phrases(self):
        return [(25, self.nommee), (95, self.inconnue)]

    def nommee(self, t, phrase, maintenant):
        """Avant « eteins », « temperature » ou « programme »."""
        if self.centrale.concerne(t) or self.centrale.suite(t, maintenant):
            return "", None, lambda: self.demander(phrase)
        return None

    def inconnue(self, t, phrase, maintenant):
        return ("", None, lambda: self.demander(phrase)) if self.centrale.prete() else None

    def demander(self, phrase):
        """Ce qui est impossible ou interdit recoit la reponse de HAL."""
        voix = self.reveil.f.voix
        voix.reponse("…")
        try:
            dit = self.centrale.demander(phrase)
        except Refus as refus:
            voix.reponse(f"impossible ({refus})")
            journal(f"Maison : refus, {refus}")
            return self.reveil.f.surprises.hal()
        except Injoignable as error:
            journal(f"Maison : {error}")
            dit = "Je n'arrive pas à joindre la maison."
        except Exception as error:
            journal(f"Maison en erreur : {error!r}")
            dit = "Désolé, je n'ai pas pu le faire."
        voix.reponse(dit)
        self.reveil.dire(dit)

    # Page

    def capacites(self):
        return ["ordres"] + (["telephone"] if self.centrale.jeton else [])

    def etat(self, maintenant):
        return {"ordres": self.centrale.phrases_connues()}

    def commandes(self):
        return {"oublier": lambda donnees: self.centrale.oublier_phrase(str(donnees["phrase"])),
                "telephone": self.essayer_telephone}

    def essayer_telephone(self, donnees):
        self.reveil.prevenir("Essai du réveil", "Les alertes de trajet arriveront ici.")
