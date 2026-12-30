# Copyright (C) 2026 flibustier et pichto. SPDX-License-Identifier: AGPL-3.0-only
"""Petits outils communs : journal, fichiers, refus."""
import json
import os
import threading
import time

_VERROU = threading.Lock()


class Refus(Exception):
    """Demande refusée. Le texte est montré tel quel sur la page."""

    def __init__(self, texte, code=400):
        super().__init__(texte)
        self.code = code


def journal(message):
    with _VERROU:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


def lire(chemin, defaut=None):
    """Contenu d'un fichier JSON. Un fichier abîmé est mis de côté, jamais écrasé."""
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return defaut
    except ValueError:
        copie = f"{chemin}.illisible-{int(time.time())}"
        os.replace(chemin, copie)
        journal(f"ATTENTION : {chemin} est illisible, mis de côté dans {os.path.basename(copie)}")
        return defaut


def ecrire(chemin, contenu, droits=0o600):
    """Écrit un fichier en entier ou pas du tout : une coupure de courant ne l'abîme pas."""
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    provisoire = chemin + ".tmp"
    with os.fdopen(os.open(provisoire, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, droits), "wb") as f:
        if not isinstance(contenu, bytes):
            contenu = (contenu if isinstance(contenu, str)
                       else json.dumps(contenu, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        f.write(contenu)
        f.flush()
        os.fsync(f.fileno())
    os.replace(provisoire, chemin)


def lancer(fonction, *arguments):
    threading.Thread(target=fonction, args=arguments, daemon=True).start()
