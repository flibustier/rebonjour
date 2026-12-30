# Copyright (C) 2026 pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Les surprises d'origine. Leur son est déjà dans le réveil."""
import re

from . import Fonction


class Surprises(Fonction):
    nom = "surprises"

    def phrases(self):
        return [(20, self.repondre), (99, self.pas_compris)]

    def repondre(self, t, phrase, maintenant):
        if re.search(r"\botis\b|\bscribes?\b|\bbonne (situation|position) ca\b", t):
            return "", None, self.otis
        if re.search(r"\bhal\b", t):
            return "", None, self.hal
        return None

    def otis(self):
        """La tirade d'Astérix et Obélix : Mission Cléopâtre."""
        self.reveil.son.surprise(42001, "radio", 65)

    def hal(self):
        """« I'm sorry Dave, I'm afraid I can't do that », de 2001."""
        self.reveil.son.surprise(42000, "annonce", 8)

    def pas_compris(self, t, phrase, maintenant):
        return "", None, self.repondre_hal

    def repondre_hal(self):
        self.reveil.f.voix.reponse("pas compris")
        self.hal()
