#!/usr/bin/env python3
# Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
"""L'oreille des réveils : reçoit le micro, trouve la fin de la phrase (Silero VAD) et la fait transcrire par un serveur Wyoming.

Protocole (TCP) : le réveil envoie « OREILLE1 fr_FR\n » (la langue est facultative) puis du PCM 16 bits mono 16 kHz ; il ferme son sens d'envoi pour dire « stop ».
Réponses, une par ligne : DEBUT (parole commencée), FIN (phrase finie, coupe le micro), puis une seule de
TEXTE <phrase> | SILENCE (personne n'a parlé) | RIEN (son sans parole comprise) | PANNE (transcription en échec).
Le journal ne contient jamais les phrases. OREILLE_CLIPS=<dossier> garde le son et le texte reconnu, tant qu'il reste LIBRE_GO sur le disque. Rien n'est gardé par défaut."""
import asyncio, datetime, os, shutil, time, wave
from pysilero_vad import SileroVoiceActivityDetector
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient

E = os.environ.get
ADRESSE, PORT = E("OREILLE_ADRESSE", "0.0.0.0"), int(E("OREILLE_PORT", "18320"))
CLIENTS = {x.strip() for x in E("OREILLE_CLIENTS", "").split(",") if x.strip()}      # vide : personne
STT_HOTE, STT_PORT = E("STT_HOTE", "127.0.0.1"), int(E("STT_PORT", "10300"))
LANGUE = E("OREILLE_LANGUE", "fr")               # si le réveil ne la donne pas
CLIPS, LIBRE_GO = E("OREILLE_CLIPS", ""), 5
RATE, TRAME = 16000, 1024                       # 512 échantillons = 32 ms
MS = 32
SEUIL, SEUIL_BAS = 0.5, 0.35
DEBUT_MS, FIN_MS = 96, int(E("OREILLE_FIN_MS", "800"))
ATTENTE_MS, MAX_MS = 5000, 15000                # comme Google : 5 s sans parole = on arrête
AVANT_MS = 2000                                 # son gardé avant le début détecté : à 400, un premier mot dit doucement était perdu


def note(*a): print(datetime.datetime.now().strftime("%d/%m %H:%M:%S"), *a, flush=True)


class Detecteur:
    """Une trame à la fois ; etat : attente, parole, fini (phrase terminée), silence (personne)."""
    def __init__(self):
        self.vad, self.etat, self.ms, self.suite, self.muet, self.debut, self.max = SileroVoiceActivityDetector(), "attente", 0, 0, 0, 0, 0.0

    def trame(self, b):
        p = self.vad(b); self.ms += MS; self.max = max(self.max, p)
        if self.etat == "attente":
            self.suite = self.suite + MS if p >= SEUIL else 0
            if self.suite >= DEBUT_MS: self.etat, self.debut = "parole", max(0, self.ms - self.suite - AVANT_MS)
            elif self.ms >= ATTENTE_MS: self.etat = "silence"
        elif self.etat == "parole":
            self.muet = 0 if p >= SEUIL_BAS else self.muet + MS
            if self.muet >= FIN_MS or self.ms - self.debut >= MAX_MS: self.etat = "fini"
        return self.etat


async def transcrire(pcm, langue):
    pcm = bytes(int(RATE * .3) * 2) + pcm + bytes(RATE * 2)          # un peu de silence autour : moins de mots seuls ratés
    async with AsyncTcpClient(STT_HOTE, STT_PORT) as c:
        await c.write_event(Transcribe(language=langue).event())
        await c.write_event(AudioStart(RATE, 2, 1).event())
        for i in range(0, len(pcm), 32000): await c.write_event(AudioChunk(RATE, 2, 1, pcm[i:i + 32000]).event())
        await c.write_event(AudioStop().event())
        while e := await c.read_event():
            if Transcript.is_type(e.type): return " ".join(Transcript.from_event(e).text.split())
    raise ConnectionError("transcription interrompue")


def garder(pcm, texte, qui):
    if shutil.disk_usage(CLIPS).free < LIBRE_GO * 1e9: return note(f"moins de {LIBRE_GO} Go libres : enregistrement non gardé")
    nom = os.path.join(CLIPS, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3])
    with wave.open(nom + ".wav", "wb") as w: w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE), w.writeframes(pcm)
    with open(os.path.join(CLIPS, "textes.tsv"), "a", encoding="utf-8") as f: f.write(f"{os.path.basename(nom)}\t{texte}\t{qui}\n")


async def ecouter(lire, ecrire):
    qui = ecrire.get_extra_info("peername")[0]
    async def dire(m): ecrire.write((m + "\n").encode()); await ecrire.drain()
    try:
        if qui not in CLIENTS: return note("refusé", qui)
        tete = (await asyncio.wait_for(lire.readline(), 5)).decode("ascii", "replace").split()
        if not tete or tete[0] != "OREILLE1": return note("en-tête inconnu", qui)
        langue = tete[1][:2].lower() if len(tete) > 1 else LANGUE
        d, son, etat = Detecteur(), bytearray(), "attente"
        while etat in ("attente", "parole"):
            try: b = await asyncio.wait_for(lire.readexactly(TRAME), 5)
            except asyncio.IncompleteReadError: break                # le réveil a dit stop
            son += b; avant, etat = etat, d.trame(b)
            if etat == "parole" and avant == "attente": await dire("DEBUT")
        entendu, t = d.etat in ("parole", "fini"), time.monotonic()
        texte, reponse = "", "SILENCE" if etat == "silence" else "RIEN"
        if entendu:
            await dire("FIN")
            try:
                texte = await asyncio.wait_for(transcrire(bytes(son[d.debut * 32:]), langue), 12)
                if any(x.isalnum() for x in texte): reponse = "TEXTE " + texte
            except Exception as e: reponse = "PANNE"; note("transcription :", type(e).__name__, e)
        await dire(reponse)
        note(qui, reponse.split()[0], f"son {len(son) / 32000:.1f} s, voix max {d.max:.2f}, transcription {time.monotonic() - t:.2f} s")
        if CLIPS and son:
            try: garder(bytes(son), texte or reponse, qui)
            except OSError as e: note("enregistrement :", e)
        # Vider ce que le réveil envoyait encore : fermer avant ferait un RST, et la réponse pourrait se perdre.
        try:
            async with asyncio.timeout(3):
                while await lire.read(65536): pass
        except TimeoutError: pass
    except (ConnectionError, asyncio.TimeoutError, ValueError) as e: note(qui, "coupé :", type(e).__name__)
    finally:
        ecrire.close()


async def main():
    if not CLIENTS: raise SystemExit("OREILLE_CLIENTS est vide : donne les adresses IP des réveils, séparées par des virgules")
    s = await asyncio.start_server(ecouter, ADRESSE, PORT)
    note("prête sur", f"{ADRESSE}:{PORT}", "transcription", f"{STT_HOTE}:{STT_PORT}", "clips gardés" if CLIPS else "")
    async with s: await s.serve_forever()

if __name__ == "__main__": asyncio.run(main())
