# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Comprend les phrases transcrites par le reveil, sans service externe.
Les ordres pour la maison et les phrases inconnues partent vers bonjour_maison, si elle est reliee."""
import datetime as dt
import random
import re
import time
import unicodedata

import bonjour_radio
import bonjour_train
from bonjour_meteo import SEMAINE, ecran, heure_parlee

MOIS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre",
        "octobre", "novembre", "decembre"]
MOIS_DITS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre"]
UNITES = ("zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze "
          "quinze seize").split()
DIZAINES = {"vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50}
STATIONS = [("option musique", "option-musique"), ("france inter", "franceinter"),
            ("france info", "franceinfo"), ("franceinfo", "franceinfo"),
            ("france musique", "francemusique"), ("couleur 3", "couleur3"),
            ("espace 2", "espace-2"), ("la premiere", "la-1ere"), ("la 1ere", "la-1ere"),
            ("rts 1", "la-1ere"), ("fip", "fip"),
            ("france culture", "franceculture"), ("nova", "nova")]
AIDE = ("Vous pouvez dire : réveille-moi demain à 7 heures, annule l'alarme, quel temps fait-il, "
        "quels sont mes rendez-vous, mets Couleur 3, mets le journal, arrête la radio, ou plus fort.")


# Google peut masquer les gros mots : « ta g***** » devient « ta g ».
IMPOLI = re.compile(
    r"\bta (gueule|g)\b|\bferme(s|z)? ta bouche\b|\b(tais|tait) toi\b|\btaisez vous\b|\bla ferme$|"
    r"\b(ferme|boucle)(s|z)? la(?=$| (un peu|maintenant|enfin|s il|stp|merci|tout de suite)\b)|"
    r"\b(fous|fout|fiche|fiches|foutez|fichez) moi la paix\b|\bcasse toi\b")
REPLIQUES = {
    "impoli": ["Très bien, je me tais. On en reparle demain matin.",
               "Quelle élégance. Je note, et je me venge au réveil.",
               "Sept ans de silence, et voilà comment on m'accueille.",
               "D'accord, d'accord. Je boude.",
               "Moi aussi, je vous aime.",
               "Quelqu'un a mal dormi, on dirait.",
               "Je me tais. Mais je n'en pense pas moins."],
    "insulte": ["Je suis un réveil. Être détesté, c'est mon métier.",
                "J'ai entendu. J'ai l'heure, et j'ai de la mémoire.",
                "Dites donc, qui de nous deux se lève à l'heure ?"],
    "mere": ["Ma mère est une horloge suisse. Elle est très à cheval sur les horaires.",
             "Laissez ma mère tranquille, elle fait tic-tac dans un salon."],
    "blague": ["Deux aiguilles se croisent à midi. L'une dit à l'autre : tu as une minute ?",
               "Quel est le comble pour un réveil ? Perdre son temps.",
               "Pourquoi les plongeurs plongent-ils en arrière ? "
               "Parce que sinon, ils tombent dans le bateau.",
               "Que fait une fraise sur un cheval ? Tagada, tagada."],
    "merci": ["Avec plaisir.", "Je vous en prie. La politesse, enfin.",
              "De rien. Je suis à l'heure, c'est tout naturel."],
    "amour": ["C'est réciproque. Mais demain matin, vous direz le contraire.",
              "Voilà qui me remonte le ressort."],
    "forme": ["Très bien, je suis réglé comme une horloge.",
              "Ça va. Je prends les secondes comme elles viennent."],
}
DERNIERES = {}


def replique(genre):
    """Une replique au hasard, jamais deux fois la meme de suite."""
    choix = random.choice([p for p in REPLIQUES[genre] if p != DERNIERES.get(genre)])
    DERNIERES[genre] = choix
    return choix


def simplifier(texte):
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
    """Date demandee, ou None si la phrase n'en donne pas."""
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


def preparer_alarme(t, maintenant):
    """(champs de l'alarme, confirmation). Leve ValueError avec la phrase a dire."""
    ici = dt.datetime.fromtimestamp(maintenant)
    delai = re.search(r"\bdans (?:(\d+|une) ?h(?:eures?)?)?(?: ?et (demie))?(?: ?(?:et )?(\d+)(?: minutes?)?)?", t)
    if delai and (delai.group(1) or delai.group(3)):
        heures = 1 if delai.group(1) == "une" else int(delai.group(1) or 0)
        minutes = heures * 60 + int(delai.group(3) or 0) + (30 if delai.group(2) else 0)
        if not 1 <= minutes <= 24 * 60:
            raise ValueError("Je peux compter jusqu'à 24 heures.")
        quand = (ici + dt.timedelta(minutes=minutes, seconds=59)).replace(second=0, microsecond=0)
    else:
        heure = lire_heure(t)
        if heure is None:
            raise ValueError("Je n'ai pas compris l'heure. Dites par exemple : réveille-moi demain "
                             "à 7 heures.")
        courts = [j[:3] for j in SEMAINE]
        if re.search(r"\b(en semaine|du lundi au vendredi)\b", t):
            jours, dit = courts[:5], "du lundi au vendredi"
        elif re.search(r"\b(tous les (jours|matins)|chaque (jour|matin))\b", t):
            jours, dit = courts, "tous les jours"
        else:
            jours = None
        if jours:
            return ({"heure": "%02d:%02d" % heure, "jours": jours},
                    f"D'accord, je vous réveille {dit} à {heure_parlee(*heure)}.")
        try:
            date = lire_jour(t, ici.date())
        except ValueError:
            raise ValueError("Cette date n'existe pas.")
        quand = dt.datetime.combine(date or ici.date(), dt.time(*heure))
        if quand <= ici:
            if date is None:
                quand += dt.timedelta(days=1)
            elif any(re.search(rf"\b{j}\b", t) for j in SEMAINE):
                quand += dt.timedelta(days=7)
            else:
                raise ValueError("Cette heure est déjà passée.")
    return ({"heure": quand.strftime("%H:%M"), "date": quand.strftime("%Y-%m-%d")},
            f"D'accord, je vous réveille {moment_parle(quand.timestamp(), maintenant)}.")


def traiter(phrase, r, maintenant=None):
    """(texte a dire, ecran meteo ou None, action a faire ensuite ou None)."""
    maintenant = maintenant or time.time()
    t = simplifier(phrase)
    reglages = dict(r.config.get("annonce", {}))
    demain = bool(re.search(r"(?<!apres )\bdemain\b", t))
    alarme = re.search(r"\b(alarmes?|reveils?|reveille|sonne|sonner|sonnerie|rappel)\b", t)

    def prochaine():
        suivante = r.prochaine_sonnerie()
        return (f"Prochaine alarme {moment_parle(suivante, maintenant)}." if suivante
                else "Aucune alarme n'est prévue.")

    if not t:
        return "Je n'ai rien entendu.", None, None
    if alarme and re.search(r"\b(annule|annuler|supprime|supprimer|enleve|enlever|desactive|"
                            r"desactiver|retire|retirer|ne me reveille pas|ne sonne pas)\b", t):
        try:
            jour, heure = lire_jour(t, dt.date.fromtimestamp(maintenant)), lire_heure(t)
        except ValueError:
            return "Cette date n'existe pas.", None, None
        plusieurs = re.search(r"\b(toutes|tous|mes|les)\b", t)
        if plusieurs and jour is None and heure is None:
            nombre = r.annuler_toutes()
            return (f"{nombre} alarme{'s' if nombre > 1 else ''} "
                    f"désactivée{'s' if nombre > 1 else ''}." if nombre
                    else "Aucune alarme n'est active."), None, None
        instant, repetee = r.annuler_prochaine(jour, heure)
        if instant is None:
            return ("Aucune alarme n'est prévue." if jour is None and heure is None
                    else "Je ne trouve aucune alarme à ce moment-là."), None, None
        if plusieurs:
            nombre = 1
            while nombre < 20 and r.annuler_prochaine(jour, heure)[0] is not None:
                nombre += 1
            if nombre > 1:
                return f"{nombre} sonneries annulées.", None, None
        suite = " Les suivantes sont gardées." if repetee else ""
        return f"L'alarme prévue {moment_parle(instant, maintenant)} est annulée.{suite}", None, None
    if alarme and re.search(r"\b(quelle|quelles|quand|quel|est ce que|ai je|prochaine?)\b", t):
        return prochaine(), None, None
    if re.search(r"\b(reveille|reveiller|reveillez)\b", t) or (
            alarme and (lire_heure(t) or re.search(r"\bdans (une|\d)", t))):
        try:
            avant, du_train, apres = (re.split(r"( (?:pour )?(?:mon|le|du) train\b)", t, maxsplit=1) + ["", ""])[:3]
            champs, confirmation = preparer_alarme(avant, maintenant)
            habituel = next((x["train"] for x in reversed(r.config["reveils"]) if x.get("train")), None)
            if du_train and habituel:
                precise = lire_heure(apres)
                train = {**habituel, **({"heure": "%02d:%02d" % precise} if precise else {})}
                bonjour_train.verifier({**champs, "train": train})
                champs["train"] = train
                confirmation += f" Je surveille le train de {heure_parlee(*map(int, train['heure'].split(':')))}."
        except ValueError as error:
            dit = str(error)
            return dit[0].upper() + dit[1:], None, None
        r.ajouter_alarme(champs)
        return confirmation, None, None
    # Surprises d'origine, dont le son est deja dans le reveil (trouvees par flibustier).
    if re.search(r"\botis\b|\bscribes?\b|\bbonne (situation|position) ca\b", t):
        return "", None, r.jouer_otis
    if re.search(r"\bhal\b", t):
        return "", None, r.jouer_hal
    if IMPOLI.search(t):
        r.arreter_radio()
        return replique("impoli"), None, None
    if r.maison.concerne(t) or r.maison.suite(t, maintenant):  # avant « eteins », « temperature » ou « programme »
        return "", None, lambda: r.demander_maison(phrase)
    if re.search(r"\b(stop|arrete|arreter|coupe|couper|eteins|silence|chut)\b|"
                 r"\bfermer? (la radio|le journal|la musique)\b", t):
        r.arreter_radio()
        return "", None, None
    if re.search(r"\b(plus|moins) (fort|bas)\b|\b(monte|augmente|baisse|diminue)\b", t):
        monter = bool(re.search(r"\bplus fort\b|\bmoins bas\b|\b(monte|augmente)\b", t))
        nom, niveau = r.changer_volume(1 if monter else -1)
        return ("" if nom == "radio" else f"Volume {niveau + 1} sur 8."), None, None
    if re.search(r"\b(mon|le|prochain) train\b", t) and any(x.get("train") for x in r.config["reveils"]):
        return r.train.repondre(maintenant), None, None
    if (re.search(r"\b(bouchons?|trafic|circulation|embouteillages?|route)\b", t)
            and any(x.get("voiture") for x in r.config["reveils"])):
        return r.voiture.repondre(maintenant), None, None
    if re.search(r"\b(rendez vous|agenda|programme|calendrier|qu ai je|quoi de prevu)\b", t):
        if not r.agendas.liste:
            return "Aucun agenda n'est relié. Ajoutez-le sur la page de réglage.", None, None
        dit = r.agendas.phrase(r.journal, demain=demain, toujours=True)
        return dit or "L'agenda ne répond pas.", None, None
    if re.search(r"\b(meteo|quel temps|temps fait|temps fera|pleut|pleuvoir|pluie|neige|neiger|"
                 r"temperature|fait il (froid|chaud)|parapluie)\b", t):
        try:
            return "", ecran(reglages, 1, depuis=1 if demain else 0), None
        except ValueError:
            return "Choisissez d'abord une commune sur la page de réglage.", None, None
        except (OSError, KeyError, IndexError, TypeError):
            return "La météo n'est pas disponible.", None, None
    if (re.search(r"\b(journal|infos?|informations?|actualites?|actus?|les nouvelles|flash)\b", t)
            and "france info" not in t):
        return "", None, r.jouer_journal
    station = next((s for nom, s in STATIONS if f" {nom} " in f" {t} "), None)
    if station or re.search(r"\b(radio|musique)\b", t):
        station = station or bonjour_radio.reglages(r.config)["station"]
        return "", None, lambda: r.jouer_radio(station)
    ici = dt.datetime.fromtimestamp(maintenant)
    if re.search(r"\bquelle heure\b|\bl heure\b", t):
        return f"Il est {heure_parlee(ici.hour, ici.minute)}.", None, None
    if re.search(r"\b(quel jour|quelle date|on est le combien)\b", t):
        return f"Nous sommes le {SEMAINE[ici.weekday()]} {ici.day} {MOIS_DITS[ici.month - 1]}.", None, None
    if re.search(r"\b(blague|fais moi rire)\b", t):
        return replique("blague"), None, None
    if "bonne nuit" in t:
        return f"Bonne nuit. {prochaine()}", None, None
    if re.search(r"\bbonjour\b", t):
        return (*r.composer_annonce(), None)
    for genre, motif in (("amour", r"\bje t ?(aime|adore)\b"), ("merci", r"\bmerci\b"),
                         ("mere", r"\bta mere\b"),
                         ("forme", r"\b(ca va|comment vas tu|comment allez vous)\b"),
                         ("insulte", r"\b(t es|tu es|espece d[e ]|sale) ?(un |trop |vraiment )?(nul|bete|"
                                     r"con|idiot|stupide|penible|moche|chiant|reveil)\b|"
                                     r"\b(connard|imbecile|cretin|abruti)\b")):
        if re.search(motif, t):
            return replique(genre), None, None
    if re.search(r"\b(aide|aide moi|que sais tu|que peux tu)\b", t):
        return AIDE, None, None
    if r.maison.prete():
        return "", None, lambda: r.demander_maison(phrase)
    return "", None, r.pas_compris
