# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Une fonction = un fichier dans ce dossier, avec une classe qui hérite de `Fonction`.

Il suffit de le poser ici : le serveur le trouve tout seul. Il n'écrit que les méthodes dont il a besoin,
les autres ne font rien. Il y a une fonction de chaque sorte par réveil : `self.reveil`.

Exemple complet, une fonction qui répond « Pile ou face ? » :

    from . import Fonction

    class PileOuFace(Fonction):
        nom = "pile_ou_face"

        def phrases(self):
            return [(50, self.lancer_piece)]

        def lancer_piece(self, t, phrase, maintenant):
            if "pile ou face" in t:
                return random.choice(["Pile !", "Face !"]), None, None
"""
import importlib
import inspect
import os

from noyau.outils import journal


class Fonction:
    nom = ""    # aussi dans `self.reveil.f.<nom>`, pour que les fonctions se parlent
    PAUSE = 10  # secondes entre deux appels de `passer`

    def __init__(self, reveil):
        self.reveil, self.serveur = reveil, reveil.serveur

    # Réglages (le format est celui de la page, voir ../../web/README.md)
    def verifier(self, config):
        """Lève ValueError si ses réglages sont incorrects. Le texte est montré sur la page."""

    def verifier_alarme(self, alarme):
        """Pareil, pour chaque alarme."""

    def reglages_changes(self, anciens):
        """Les réglages viennent d'être enregistrés."""

    # Alarmes
    def muette(self, alarme, jour):
        """Vrai si cette alarme répétée ne doit pas sonner ce jour-là. Pour déplacer une sonnerie : `reveil.decider`."""
        return False

    def jour_de_conge(self, jour):
        """Vrai si ce jour ressemble à un week-end : la nuit finit plus tard."""
        return False

    # Vie du réveil
    def connexion(self):
        """Le réveil vient de se connecter."""

    def alarme_arretee(self):
        """Quelqu'un vient d'arrêter l'alarme."""

    def evenement(self, action, details):
        """Tout autre évènement interne du réveil."""

    def passer(self, maintenant):
        """Appelée toutes les PAUSE secondes, dans son propre fil : elle peut prendre son temps."""

    def surveille(self):
        return type(self).passer is not Fonction.passer

    # Matin
    RANG_MATIN = 50

    def au_matin(self, maintenant, routine):
        """Étapes à ajouter après l'alarme, dans l'ordre des RANG_MATIN. `routine` : celle de l'alarme, avec ses
        réglages (voir ../noyau/routines.py) ; `routine.get("ecran")` : montrer plutôt que dire."""
        return []

    # Voix
    def phrases(self):
        """[(rang, méthode)], essayées dans l'ordre des rangs. 0 à 39 : passe avant « stop » et « éteins ».
        50 : une question ordinaire. 90 : dernier recours.

        Méthode(phrase simplifiée, phrase, maintenant) -> None si elle ne la concerne pas, sinon
        (texte à dire, écran à montrer ou None, action à faire ensuite ou None)."""
        return []

    # Téléphone
    def telephone(self):
        """Vrai si cette fonction sait envoyer une notification, avec `prevenir`."""
        return False

    def prevenir(self, titre, texte, discret, sujet):
        raise NotImplementedError

    # Page
    def capacites(self):
        """Ce que la page peut montrer grâce à cette fonction."""
        return []

    def etat(self, maintenant):
        """Ce qu'elle ajoute à l'état lu par la page."""
        return {}

    def commandes(self):
        """{adresse après /api/ : méthode(données)}. Ce qu'elle rend est envoyé à la page ; None : l'état."""
        return {}

    def lectures(self):
        """Pareil pour les demandes GET : méthode({paramètre: texte})."""
        return {}


def charger():
    """Toutes les classes de fonctions de ce dossier."""
    classes = []
    for fichier in sorted(os.listdir(os.path.dirname(__file__))):
        if not fichier.endswith(".py") or fichier.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{fichier[:-3]}")
        except Exception as erreur:  # une fonction cassée n'empêche pas les alarmes de sonner
            journal(f"ERREUR : fonctions/{fichier} ne se charge pas ({erreur!r})")
            continue
        classes += [c for _, c in inspect.getmembers(module, inspect.isclass)
                    if issubclass(c, Fonction) and c.nom and c.__module__ == module.__name__]
    return classes
