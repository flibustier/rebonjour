// Copyright (C) 2026 flibustier. SPDX-License-Identifier: AGPL-3.0-only
package ovh.cracking.oreille;

import android.content.Intent;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Bundle;
import android.os.RemoteException;
import android.provider.Settings;
import android.speech.RecognizerIntent;
import android.speech.RecognitionService;
import android.speech.SpeechRecognizer;
import android.util.Log;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.ArrayList;
import java.util.Collections;

/** Reconnaissance vocale d'Android : envoie le micro à notre serveur, qui trouve la fin de la phrase et la transcrit.
 *  Adresse du serveur : adb shell settings put global oreille 192.168.1.10:18320 */
public class Oreille extends RecognitionService {
    static final String TAG = "Oreille";
    static final int PORT = 18320, RATE = 16000;
    private Ecoute ecoute;

    @Override protected void onStartListening(Intent i, Callback cb) {
        if (ecoute != null) ecoute.annuler();
        String adresse = Settings.Global.getString(getContentResolver(), "oreille");
        String langue = i.getStringExtra(RecognizerIntent.EXTRA_LANGUAGE);
        ecoute = new Ecoute(cb, adresse, langue);
        ecoute.start();
    }
    @Override protected void onStopListening(Callback cb) { if (ecoute != null) ecoute.micro = false; }
    @Override protected void onCancel(Callback cb) { if (ecoute != null) ecoute.annuler(); }
    @Override public void onDestroy() { if (ecoute != null) ecoute.annuler(); super.onDestroy(); }

    static class Ecoute extends Thread {
        final Callback cb;
        final Socket prise = new Socket();
        volatile boolean micro = true, rendu = false;

        final String adresse, langue;

        Ecoute(Callback cb, String adresse, String langue) {
            super("ecoute");
            this.cb = cb;
            this.adresse = adresse;
            this.langue = langue != null && langue.matches("[A-Za-z]{2}([_-][A-Za-z]{2})?") ? langue : "";
        }

        /** « hôte » ou « hôte:port ». */
        InetSocketAddress serveur() throws IOException {
            if (adresse == null || adresse.trim().isEmpty()) throw new IOException("réglage « oreille » absent");
            String[] p = adresse.trim().split(":");
            try { return new InetSocketAddress(p[0], p.length > 1 ? Integer.parseInt(p[1]) : PORT); }
            catch (IllegalArgumentException e) { throw new IOException("réglage « oreille » illisible"); }
        }

        void annuler() { synchronized (this) { rendu = true; } micro = false; fermer(); }
        void fermer() { try { prise.close(); } catch (IOException e) { /* déjà fermée */ } }

        /** Une seule réponse finale, jamais après une annulation. */
        synchronized void rendre(int erreur, String texte) {
            if (rendu) return;
            rendu = true;
            Log.i(TAG, texte != null ? "texte reçu" : "erreur " + erreur);
            try {
                if (texte == null) { cb.error(erreur); return; }
                Bundle b = new Bundle();
                b.putStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION, new ArrayList<>(Collections.singletonList(texte)));
                b.putFloatArray(SpeechRecognizer.CONFIDENCE_SCORES, new float[] {1f});
                cb.results(b);
            } catch (RemoteException e) { Log.w(TAG, "appli partie"); }
        }

        /** Le mot de réveil vient de lâcher le micro : on insiste un peu. */
        AudioRecord ouvrir() throws InterruptedException {
            int min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            for (int n = 0; n < 5 && micro; n++) {
                AudioRecord r = null;
                try {
                    r = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO,
                            AudioFormat.ENCODING_PCM_16BIT, Math.max(min, RATE * 4));       // 2 s d'avance pendant la connexion
                    if (r.getState() == AudioRecord.STATE_INITIALIZED) {
                        r.startRecording();
                        if (r.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) return r;
                    }
                } catch (RuntimeException e) { Log.w(TAG, "micro : " + e); }
                if (r != null) r.release();
                Thread.sleep(100);
            }
            return null;
        }

        @Override public void run() {
            AudioRecord r = null;
            try {
                r = ouvrir();
                if (r == null) { rendre(micro ? SpeechRecognizer.ERROR_AUDIO : SpeechRecognizer.ERROR_NO_MATCH, null); return; }
                cb.readyForSpeech(new Bundle());
                prise.connect(serveur(), 1500);
                prise.setTcpNoDelay(true);
                prise.setSoTimeout(30000);
                Thread lecteur = new Thread(this::lire, "reponses");
                lecteur.start();
                OutputStream o = prise.getOutputStream();
                o.write(("OREILLE1 " + langue + "\n").getBytes("US-ASCII"));
                byte[] b = new byte[1024];
                while (micro) {
                    int n = r.read(b, 0, b.length);
                    if (n < 0) { rendre(SpeechRecognizer.ERROR_AUDIO, null); return; }
                    if (n > 0) o.write(b, 0, n);
                }
                r.stop(); r.release(); r = null;                    // rend le micro sans attendre la transcription
                if (!prise.isClosed()) prise.shutdownOutput();
                lecteur.join(15000);
                rendre(SpeechRecognizer.ERROR_NETWORK_TIMEOUT, null);
            } catch (IOException e) {
                // Le serveur a pu répondre et fermer pendant un envoi : lire() a alors déjà rendu la réponse.
                Log.w(TAG, "réseau : " + e);
                rendre(SpeechRecognizer.ERROR_NETWORK, null);
            } catch (InterruptedException | RemoteException e) {
                rendre(SpeechRecognizer.ERROR_CLIENT, null);
            } finally {
                if (r != null) r.release();
                fermer();
            }
        }

        void lire() {
            try {
                BufferedReader l = new BufferedReader(new InputStreamReader(prise.getInputStream(), "UTF-8"));
                for (String s; (s = l.readLine()) != null; ) {
                    if (s.equals("DEBUT")) { if (!rendu) cb.beginningOfSpeech(); continue; }
                    micro = false;
                    if (s.equals("FIN")) { if (!rendu) cb.endOfSpeech(); continue; }
                    if (s.startsWith("TEXTE ")) rendre(0, s.substring(6));
                    else if (s.equals("SILENCE")) rendre(SpeechRecognizer.ERROR_SPEECH_TIMEOUT, null);
                    else if (s.equals("RIEN")) rendre(SpeechRecognizer.ERROR_NO_MATCH, null);
                    else rendre(SpeechRecognizer.ERROR_SERVER, null);
                }
            } catch (IOException | RemoteException e) { Log.w(TAG, "réponse : " + e); }
            micro = false;
            rendre(SpeechRecognizer.ERROR_NETWORK, null);
        }
    }
}
