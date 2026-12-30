#!/usr/bin/env python3
# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""Tous les essais à la fois, un processus par groupe : python3 essais/tout.py. Moins d'une minute."""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ICI = os.path.dirname(os.path.abspath(__file__))


def groupes():
    for fichier in sorted(f for f in os.listdir(ICI) if re.fullmatch(r"test_\w+\.py", f)):
        with open(os.path.join(ICI, fichier), encoding="utf-8") as f:
            for classe in re.findall(r"^class (\w+)\((?:Essai|unittest\.TestCase)\):", f.read(), re.M):
                if classe != "Essai":
                    yield fichier, classe


def jouer(groupe):
    fait = subprocess.run([sys.executable, os.path.join(ICI, groupe[0]), groupe[1]], capture_output=True, text=True,
                          timeout=120, cwd=ICI)
    nombre = re.search(r"Ran (\d+) tests?", fait.stderr)
    return groupe, fait.returncode, int(nombre[1]) if nombre else 0, fait.stderr


def main():
    debut, total, rates = time.time(), 0, 0
    with ThreadPoolExecutor(8) as fils:
        for (fichier, classe), code, nombre, sortie in fils.map(jouer, groupes()):
            total += nombre
            if code or not nombre:
                rates += 1
                print(f"\n=== {fichier} {classe}\n{sortie}")
    print(f"{total} essais en {time.time() - debut:.0f} s : {'tout va bien' if not rates else f'{rates} groupes en échec'}")
    sys.exit(bool(rates))


if __name__ == "__main__":
    main()
