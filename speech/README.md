# Your own speech recognition

What you say after the wake word or the button normally goes to Google. This folder keeps it at home: a very small Android app on the clock, and a server that turns the sound into text with the engine you like.

⚠️ **You need `adb` access to the clock**, and a stock clock does not give it: see [Root access](../README.md#root-access). Once `adb` works, the commands below do not need root. Holi's app is not modified, and you can go back to Google at any time.

Both of my clocks have used it since 31 December 2026. It is young: keep a way to stop your alarms that is not your voice (the button).

## How the stock clock listens

1. **The wake word** is found inside the clock, by a Sensory engine. Nothing leaves the clock.
2. **Your sentence** goes to the default speech service of Android. The app only calls the standard `SpeechRecognizer`, without naming a service. On the clock, the default is the Google app of 2018 (version 7.12).
3. **The text** comes back to Holi's app, which sends it to [your server](../docs/protocol.md#voice).

**Does the sound go to Google? Almost certainly.** I compared the bytes sent by the Google app with the number of times the clock listened, in slots of two hours over three days:

- the two follow each other closely (correlation: 0.97)
- about 2.6 kB per slot when nobody speaks, up to 425 kB when we use the clock a lot
- it sends about three times more than it receives

I did not decrypt the traffic. A French offline model of 2018 is also in the clock, and I do not know if it takes over without internet.

Since the app names no service, **changing one Android setting is enough** to replace Google.

## How this one works

```
Holi's app → Oreille (app/, on the clock) → oreille.py (server/) → any Wyoming speech-to-text server
```

- `app/` is an Android `RecognitionService` of 13 kB. It sends the microphone to the server, and gives the answer to Holi's app.
- `server/oreille.py` finds where the sentence ends with Silero VAD, then asks a [Wyoming](https://github.com/OHF-Voice/wyoming) server for the text. Home Assistant uses the same protocol, so you may already have one, such as [wyoming-faster-whisper](https://github.com/rhasspy/wyoming-faster-whisper).

It stops listening after 0.8 s of silence, after 5 s if nobody speaks, and after 15 s in any case.

## Install

### 1. The server

On a machine that is always on, with a Wyoming speech-to-text server on port 10300:

```bash
cd speech/server
docker build -t oreille .
docker run -d --name oreille --restart unless-stopped --network host \
  -e OREILLE_CLIENTS=192.168.1.50 oreille
```

`OREILLE_CLIENTS` is the IP address of your clock, or several with commas. Every other address is refused. Without Docker: `pip install -r requirements.txt`, then `python3 oreille.py` with the same variables.

| Variable | Default | |
|---|---|---|
| `OREILLE_CLIENTS` | | Required: addresses of the clocks |
| `OREILLE_ADRESSE`, `OREILLE_PORT` | `0.0.0.0`, `18320` | Where the clock connects |
| `STT_HOTE`, `STT_PORT` | `127.0.0.1`, `10300` | The Wyoming server |
| `OREILLE_LANGUE` | `fr` | Used if the clock does not give its language |
| `OREILLE_FIN_MS` | `800` | Silence that ends a sentence |
| `OREILLE_CLIPS` | | A folder where every recording is kept. Empty: nothing is kept |

### 2. The app

With a JDK (17 or later) and the Android SDK:

```bash
speech/app/build.sh
adb install -r -g speech/app/build/oreille.apk
adb shell settings put global oreille 192.168.1.10:18320
adb shell settings put secure voice_recognition_service ovh.cracking.oreille/.Oreille
adb shell "settings put secure voice_interaction_service ''"
adb reboot
```

**Check after the restart**, or the sound may still go to Google without a sign:

```bash
adb shell settings get secure voice_recognition_service    # must say ovh.cracking.oreille/.Oreille
```

The empty `voice_interaction_service` (Google's assistant) is needed. At each start, before the user's data is unlocked, Android checks that both services exist. It does not see Google's assistant yet, so it puts both settings back to Google. For the same reason, the app is declared `directBootAware`. The first version of this page did not have these two things: the clock went back to Google at the first restart. If you installed version 2 of the app, install version 3 and do the steps again.

`192.168.1.10` is your server. `-g` gives the microphone permission. Restart the clock when no alarm is near.

Then speak to the clock and look at `docker logs oreille`. The log shows the length of the sound and the time taken, never your words.

### Back to Google

```bash
adb shell settings put secure voice_recognition_service com.google.android.googlequicksearchbox/com.google.android.voicesearch.serviceapi.GoogleRecognitionService
adb reboot
```

## Which engine?

I tested several on my own voice: 67 real requests in French, from a phone and from a camera across the living room, on a small computer (Intel N100, no graphics card).

| Engine | Wrong words | Perfect sentences | Time after the sentence |
|---|---|---|---|
| Cohere Transcribe 2 Nano (Q8), trained on my home | 0.4 % | 65/67 | 0.57 s |
| **Cohere Transcribe 2 Nano (Q8)** | **4.3 %** | **53/67** | **0.58 s** |
| [TinyASR](https://github.com/dkaraush/tinyasr) (Telegram), with a list of names | 8.6 % | 39/67 | 0.15 s |
| Kroko, streaming | 11.0 % | 35/67 | 0.09 s |

In an earlier test on nearly the same recordings, Parakeet TDT v3 made 35 % of errors, partly because it switched to English, and Qwen3-ASR 0.6B made 32 %.

One voice, one home, and some of the reference texts come from the engines that agreed with each other: read this as an order, not as exact figures. The time of TinyASR is measured without Wyoming, which helps it a little.

**On the clocks**, with the trained engine, about 36 of the first 40 sentences were right. I had no written list to compare with, so this comes from what we were doing at the time. The mistakes:

- « Mets France Inter » heard as « Mets 30 % »: my training had many percentages and no radio
- « sur séjour » (the name of a speaker) heard as « sur ses jours »
- a first word lost, because of a bug fixed since ([see below](#if-you-write-your-own))
- one sentence I cannot explain

I do not share the trained model, because it learned from my voice.

**Speed:** about 3 s between the wake word and the text, sentence included. Google took 3 s on short sentences and 4 s on longer ones, but I only have nine examples of it.

## Good to know

- **Your server must accept digits and words**: `7h30`, `sept heures trente`, `7 heures 30`. Engines do not write numbers like Google does. They also add punctuation.
- **If this server is down, the clock no longer understands you.** It does not go back to Google by itself. Alarms and buttons do not depend on it.
- **The wake word is often missed while the clock plays a radio.** It was already so with Google. The microphone probably hears the clock's own speaker, and nothing removes that sound. Press the button.
- **The sound crosses your network in clear.** Keep port 18320 away from the internet.
- **If you keep recordings**, tell the people who live with you and your guests: everything said after the wake word is there.

## If you write your own

Two traps, both found the hard way:

- **The first listening must fail.** When it starts, Holi's app opens a listening, stops it at once, and waits for `onError` before it accepts anything else. Always answer, even without sound.
- **Keep the sound from before the detected start.** I kept 0.4 s, and a first word said softly was lost: « Ouvre le volet » became « Le volet ». With 2 s, no word was lost.

The app and the server talk over TCP. The clock sends `OREILLE1 fr_FR` and a line feed, then 16-bit mono PCM at 16 kHz, and closes its side to stop. The server answers with one line each: `DEBUT` (speech started), `FIN` (stop the microphone), then one of `TEXTE <sentence>`, `SILENCE`, `RIEN` (nothing understood) or `PANNE` (the engine failed).
