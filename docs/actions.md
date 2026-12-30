# Actions

Every reply to the clock is a `response` event (see [the protocol](protocol.md)). The JSON below is what goes **inside the string**. `speech` can be added to most actions.

**Status:** ✅ tried on a real clock · 📖 read in the app, not tried.

## Alarms

| Action | Effect | |
|---|---|---|
| `99` | Add alarms, and show the first one on screen | ✅ |
| `100` | Replace **all** alarms with this list | ✅ |
| `101` | Add alarms silently, 10 s later | ✅ |
| `102` | Stop everything: ringing, radio, speech | ✅ |
| `103`, `104` | Cancel the listed alarms. **An empty list cancels everything** | ✅ 103, 📖 104 |
| `110` | Leave night mode | ✅ |
| `111` | Add music to an existing alarm | 📖 |
| `112` | Leave night mode and cancel the listed alarms | 📖 |
| `120` | Answer to `SNOOZE`: stop ringing, ring again at the given time | ✅ |
| `150` | Same as 99, for a nap or a timer | ✅ |

```json
{
  "action": 99,
  "speech": "Alarm set.",
  "alarms": [
    { "id": "a1-1798354800", "timestamp": 1798354800, "hasCondition": false, "default_sound": "sound_2" }
  ]
}
```

- `timestamp` is in seconds.
- Use a **new `id` for each ring**: with an old one, the clock finds the old time again.
- `default_sound` is `sound_1` to `sound_8`. An unknown name plays `sound_1`. To try one now: `{"sounds":[{"name":"sound_4"}]}` (📖).
- Add a `player` to wake up with a radio, see below. Any audio stream or file with an address should work the same way; I have only tried live radios in MP3 and an endless WAV.
- There are no repeated alarms in the clock: the server sends each ring.

**Do alarms survive without the server?** Yes ✅. I set two alarms, stopped the server and restarted the clock:

- the alarm due after the restart rang on time
- the alarm missed during the restart rang as soon as the clock was back
- an alarm with a radio rang with its `default_sound`: the clock does not store the radio

## Radio and music

| Action | Effect | |
|---|---|---|
| `78010` | Play a radio | ✅ |
| `78001` / `78002` | Pause / resume | ✅ |
| `78000` | Play music from Spotify or Deezer | 📖 |
| `78003` / `78004` | Next / previous track | 📖 |
| `77000` | Relaxation: video and sound of the sea | ✅ |

```json
{
  "action": 78010,
  "player": {
    "type": "webradio",
    "uri": "http://192.168.1.10:8080/radio/fip.txt",
    "metadata": { "type": "radio", "stationName": "FIP", "imageUrl": "http://192.168.1.10:8080/fip.jpg" }
  }
}
```

**`uri` is not the stream.** It is a text file, and its first line is the address of the stream. A `.pls` address in that file also works (📖). Lines that contain `400` are ignored, even when the 400 is part of a valid address. An `.m3u` file that starts with `#EXTM3U` does not work, because that is its first line.

⚠️ **`imageUrl` must not be empty.** The app crashes when the radio screen opens, and comes back alone a little later (found by pichto, seen here too). A missing key does the same (📖). An address that answers 404 is fine: the clock shows its own picture.

**The stream is requested again** after each volume change and each `speech` during a radio (found by pichto, seen here too). Nothing to do for a live radio. A file starts again from the beginning, unless your server remembers where it was.

**Playing a file**, not only a radio, works with `78010` too (reported by pichto): send the MP3 at playing speed, keep the connection open at the end, then send `102`.

**After `102`, the clock keeps the connection to the stream open** for minutes without playing it (200 s seen). Close it yourself: otherwise you relay a radio to nobody, and you cannot tell that it stopped.

Pictures: `imageUrl` accepts HTTPS, redirections and transparent PNG files ✅.

## Volume

| Action | Effect | |
|---|---|---|
| `78020` / `78021` | Up / down by 2 (out of 15) | ✅ |
| `78023` / `78024` | Maximum / minimum | 📖 78023, ✅ 78024 |
| `78022` | Set a percentage. **Broken**: it multiplies by 15 instead of taking a share of 15 | 📖 |

To change the volume, remember the last level you set and send only the steps you need, up or down. Each command shows the volume on the screen, and makes a playing radio reconnect. Going back to `78024` and climbing up again works, but you see and hear every step.

`78023` and `78024` do not depend on the current level. Use them at both ends: they correct your count, because the clock does not tell the server when someone uses its volume buttons.

**The app goes back to 7 out of 15 each time it starts** ✅, for example after a power cut. Nothing tells a restart from a new Wi-Fi connection, so consider the level unknown after each `REGISTER:`.

## Settings

```json
{
  "action": 79001,
  "language": "fr_FR",
  "clock": 1,
  "measurement": "metric",
  "timezone": "Europe/Paris",
  "luminosity": 100
}
```

✅ Language, time zone, clock face and brightness all tried.

⚠️ **Always send every key.** A missing one goes back to its default: English, clock 1, brightness 100.

- `language`: `fr_FR`, `fr_CA`, `en_GB` or `en_US`. It changes the screens, the voice and the speech recognition.
- `clock`: `1` for hands, `2` for digits.
- `measurement`: `metric` or `imperial`.
- `luminosity`: 0 to 100.

## Screens

| Action | Effect | |
|---|---|---|
| `400` | Weather | ✅ |
| `440` | Time in a city: `{"city":"Tokyo","timezone":"Asia/Tokyo"}` | ✅ |
| `50300` | Temperature: `{"thermostat":{"temperature":21}}`. The room always reads "Bedroom" | ✅ |
| `50330` | Humidity: `{"thermostat":{"humidity":45}}` | ✅ |
| `111001` | Image with a text: `{"image":"http://…","speech":"…"}` | ✅ |
| `110000` | Image, video or sound for a few seconds: `{"content":{"image":"http://…","speech":"…","timer":10}}` | 📖 |
| `280` | Calendar: `{"events":[{"date","day","time","event_name","speech","type"}]}`, see [below](#calendar) | ✅ |
| `600` | Traffic: `{"traffic":{"time_text","situation"}}` | 📖 |
| `80000` | Notification, read when you press the button: `{"notification":{"id":"1","speech":"…"}}` | 📖 |
| `80090` | Back to the clock | 📖 |
| `80100` | Morning routine: a `speech`, then `"routine":[…]` with other actions, one after the other, see [below](#morning-routine) | ✅ |
| `42000` | Easter egg: HAL, from *2001: A Space Odyssey* | ✅ |
| `42001` | Easter egg: the monologue of Otis, from *Astérix & Obélix : Mission Cléopâtre*, almost a minute. The original cloud sent it after « C'est une bonne situation, ça, scribe ? » (reported by pichto). The sound is already in the clock | ✅ |
| `98600` | "I did not understand" | 📖 |

Weather goes through the days and says each sentence:

```json
{
  "action": 400,
  "city": "Lyon",
  "data": [
    { "icon": "clouds_sun", "temp": 8, "min": 3, "max": 9, "speech": "Today, a few clouds." },
    { "icon": "rain", "temp": 6, "min": 4, "max": 7, "speech": "Tomorrow, rain." }
  ]
}
```

Icons: `sun`, `clouds_sun`, `few_clouds`, `clouds`, `shower_rain`, `rain`, `thunderstorm`, `snow`, `mist`. Without `data`, the screen stays black until the next action.

## Calendar

An animated screen that shows the events one by one and says each `speech`:

```json
{
  "action": 280,
  "events": [
    { "date": "28", "day": "Monday", "time": "09:30", "event_name": "Dentist", "speech": "At 9:30, dentist." },
    { "date": "28", "day": "Monday", "time": "12:15", "event_name": "Lunch", "speech": "At 12:15, lunch." }
  ]
}
```

All the values are plain text. Tried with three events ✅. An event with `"type": "end"` says its `speech`, then opens the microphone (📖).

## Morning routine

`80100` says its `speech`, then plays the actions of `routine`: the end of each sentence starts the next one, a second later. The clock paces itself, so you do not have to guess how long it speaks. The traps, all seen on a real clock:

- **Any message from the server stops the routine**, even settings or an empty alarm list. Say nothing until it ends.
- The calendar says one sentence per event, so it starts one step per event. Add empty steps after it, one less than the number of events. An unknown action such as `{"action": 1}` does nothing.
- The weather starts **one or two** steps, depending on the length of its sentence. Put `{"speech": "."}` twice after it: when both arrive together, the app ignores the second one (it refuses a sentence that is already being said, 📖); otherwise they pass one after the other ✅.
- A radio (`78010`) works as the last step. Nothing starts after it.

```json
{
  "action": 80100,
  "speech": "Good morning! It is 7:20.",
  "routine": [
    { "action": 400, "city": "Lyon", "data": ["…"] },
    { "speech": "." }, { "speech": "." },
    { "action": 280, "events": ["first event", "second event"] },
    { "action": 1 },
    { "speech": "Have a nice day!" },
    { "action": 78010, "player": {} }
  ]
}
```

To run it after an alarm, wait for the event `STOP_ALARM` ✅. [`server/`](../server/README.md#after-an-alarm) does it for you, and [`home-assistant/`](../home-assistant/) writes the routine.

## Night mode

`79030` ✅ turns the screen, the sound and **the Wi-Fi** off. The Wi-Fi comes back 30 minutes before the next alarm (📖), or after a long press. Without an alarm, it stays off until you press.

**To keep the Wi-Fi on:** the app only turns it off when the next alarm is more than 30 minutes away. Tried once, for about 20 seconds ✅:

1. Send `99` with a dummy alarm in 25 minutes.
2. 2 seconds later, send `79030`.
3. About 15 seconds later, send `103` with the same alarm.

None of them may contain `speech`: a `103` with `speech` brought the normal face back, still dark. Meanwhile the sound is off and the wake word does not work. `110` brings everything back ✅.

Not tried: a whole night, and an alarm ringing in this state. Test it during the day before you rely on it.

## Voice print

| Action | Effect | |
|---|---|---|
| `79010` | Learn a voice and the wake word: read aloud what the screen shows, four times | ✅ |
| `79011` | Cancel | 📖 |
| `79012` | **Delete the voice print** | 📖 |

The upload checks the certificate like any Android app, unlike the main connection, so it fails with a self-signed one (found by pichto). The wake word works anyway.

The screen always says "OK BONJOUR", but another phrase works: my clock answers to "Camarade". Everything is computed in the clock, which then sends the voice print to `POST /device/post/user/biometry`.

## Other

| Action | Effect | |
|---|---|---|
| `40100` to `40220` | Philips Hue and Holi SleepCompanion lights | 📖 |
| `50100`, `50200`, `50310` to `50321` | Nest alerts, cameras and thermostats | 📖 |
| `99200` | Look for an update | 📖 |
| `50320` | Set a temperature, like `50310` | 📖 |
| `64100` | Stop everything, like `102` | 📖 |
| `80080` | Show the notification sent with `80000` | 📖 |
| `99999` | The red "talking" screen, without a word | 📖 |
| `666` | A demo made for the TV channel TF1 | 📖 |
| `116666` | Restart the clock | 📖 |

## Do not send these

| Action | Why |
|---|---|
| **`99300`** | Resets the clock: Wi-Fi settings and voice print erased |
| **`99301`**, **`99302`** | Change to another server, **and erase the Wi-Fi settings** |
| **`79020`** | Opens the setup network and leaves your Wi-Fi |
| **`79012`** | Deletes the voice print: the wake word stops working |

If your server filters them, only accept whole numbers. The app also reads `"99300"`, `99300.5` or a number that is too big, and turns them into `99300` (📖).
