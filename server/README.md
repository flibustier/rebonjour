# The server

One server for the whole house: alarms, web page, radios, weather, calendars, commute, school holidays, voice. It joins the first server of this repository and [the one made by pichto](../community/bonjour-pichto/). Python 3.9 or later and `openssl`, nothing else to install.

**The page and the voice are in French only.** With another `language`, the clock, its alarms and the [local API](#use) still work, and you can [plug in your own program](#plug-in-your-own-program) to answer.

Want to change it or add something? Start with [ARCHITECTURE.md](ARCHITECTURE.md) (in French): one feature, one file.

## Install

On a machine that is always on:

```bash
cd server
cp config.example.json config.json
sudo python3 rebonjour.py
```

- `clocks`: the serial number of each clock, and the name you give it. You do not know it? Start the server anyway: it shows the serial number of each clock it refuses.
- `page`: where the web page answers. Then open `http://<this machine>:8088/`.

⚠️ **The page has no password.** Anyone on your network can change the alarms. Never expose it to the internet.

`sudo` is there for port 443, the only one the clock uses. To run it as a service with a normal user, see `rebonjour.service`:

```bash
sudo useradd --system --no-create-home rebonjour
sudo cp -r .. /opt/rebonjour
sudo install -d -o rebonjour -g rebonjour -m 700 /var/lib/rebonjour
sudo install -o rebonjour -g rebonjour -m 600 config.json /var/lib/rebonjour/      # add "data": "/var/lib/rebonjour/data"
sudo cp rebonjour.service /etc/systemd/system/
sudo systemctl enable --now rebonjour
```

Then [lead the clock to it](../docs/connect.md). `Réveil connecté` should appear. If a firewall separates them, let the clock reach TCP ports 443 and 8080.

### You already have a server

`migrer.py` copies your settings from `bonjour-pichto` or from the previous version of this folder. It only reads the old ones. Stop the old server, write `config.json`, then:

```bash
sudo python3 migrer.py /var/lib/reveil
```

With the previous version of this folder: `page.py` and `web/serve.py` are gone, the server shows the page itself, and several clocks no longer need several servers.

## Settings

Everything about your mornings is on the page. `config.json` holds the rest:

| Name | Default | |
|---|---|---|
| `clocks` | | `{"serial number": "name"}`, or a list of serial numbers |
| `page` | `127.0.0.1:8088` | The web page. `0.0.0.0:8088` for the whole house, empty for none |
| `hosts` | `[]` | Names you use to open the page, such as `clock.example.org`. IP addresses and local names always work |
| `api` | `127.0.0.1:8099` | Local API, no password: keep it on this machine |
| `https_port` | `443` | The clock always connects to port 443 |
| `http_port` | `8080` | Radios, read by the clock |
| `public_url` | found alone | How the clock reaches `http_port`, for example `http://192.168.1.10:8080`. Set it in a container |
| `data` | `data` | Alarms, keys, certificate |
| `settings` | | Language, time zone, clock face, brightness ([details](../docs/actions.md#settings)). The page changes the last two |
| `radios` | `radios.json` | Your own list replaces the 23 French and Swiss stations |
| `ask_url`, `routine_url` | | [Your own program](#plug-in-your-own-program) |

Alarm times use the time zone **of this machine**.

### Optional keys

`python3 cles.py`, with the same user as the server, asks for them without showing them:

- **Home Assistant**: alerts on your phone (delays, busy roads), and orders for your home. List your devices in `data/maison.json`, like [this example](../community/bonjour-pichto/maison.exemple.json).
- **AI API**: for the orders that are not simple. It needs `pip install anthropic`, and the name of the model in `maison.json`. The AI only picks from your list of devices; the limits are checked here.
- **Google Maps** (Routes API): travel time by car.

### Radios

`url` must be a live MP3 or AAC stream (Icecast), not an HLS address ending in `.m3u8`. `image` is optional: the clock shows it in a circle, so a logo with text near the edges gets cropped. You can also put `data/images/<station>.jpg`. The logos belong to the stations: `radios.json` only links to the pictures they publish, or to Wikimedia Commons.

## Use

The local API answers on `127.0.0.1:8099`. With several clocks, add `?clock=<name>`; without it, the first one answers.

```bash
J='Content-Type: application/json'; A=http://127.0.0.1:8099

curl $A/state
curl -H "$J" $A/say -d '{"text": "Bonjour !"}'

# every weekday at 7:30, with a radio
curl -H "$J" $A/alarms -d '{"time": "07:30", "days": [0,1,2,3,4], "radio": "fip"}'
# next time it is 9:00, with a built-in sound
curl -H "$J" $A/alarms -d '{"time": "09:00", "sound": "sound_3"}'
curl $A/alarms
curl -X DELETE $A/alarms/<id>

# any other action
curl -H "$J" $A/response -d '{"action": 440, "city": "Tokyo", "timezone": "Asia/Tokyo"}'
```

`days` go from `0` (Monday) to `6` (Sunday). `{"timestamp": …}`, in seconds, rings once at this exact time, without a morning routine: made for timers. The other alarms get the [default routine](#after-an-alarm); `"routine": "<id>"` chooses another one, and `null` none.

## Plug in your own program

- `ask_url`: what you say is sent there as `{"text": "…", "clock": "…"}`, and the JSON you return goes to the clock: `{"speech": "…"}` or any [action](../docs/actions.md). Return `{}` to let the server understand the sentence itself.
- `routine_url`: when someone stops an alarm, it receives `{"event": "alarm_stopped", "clock": "…"}`, and your answer replaces the morning routine of the page. `{}` means nothing to do.

For a radio, `{"action": 78010, "radio": "fip"}` is enough, also inside a routine. [`home-assistant/`](../home-assistant/) answers both.

## After an alarm

Each alarm can have a **routine**, which starts when you stop it: the time, the weather, your events, your commute, the RTS news, then a radio. Make one for each person and one for both of you, in the « Matin » tab. An alarm without a routine only rings, and you can also leave out some days: the clock then says nothing at all, and the state of your commute goes to your phone.

By voice, name the person: « réveille Camille demain à 7 heures », « réveille-nous à 8 heures », « réveille-moi à 7 heures avec ma routine », « sans routine ». « Lance ma routine » starts it now. The clock cannot tell who is speaking: « ma routine » is always the one marked « Moi » on the page.

If you name nobody, a single routine is used as it is. With several, choose the default one on the page, or none.

Settings from before these routines are converted when the server starts: one routine, given to every alarm, so that nothing changes in the morning. The old file is kept in `reveils.json.avant-routines`.

## When the server is down

The clock stores its alarms and rings alone, 7 days ahead. A radio alarm needs the server. See [quirks](../docs/quirks.md#alarms).

## Privacy

- The server contacts Open-Meteo if you choose a town, your calendar host, the radio you play, and the RTS podcast for the news. If you use them: search.ch or Google Maps (departure, arrival and time of your journey), the site of your holiday calendar, and radio-browser.info when you search for a radio.
- With the AI key, a sentence that names a device or is not understood is sent to the AI API, with the list and state of your devices.
- The log does not contain what you say. It contains the serial number of the clocks it refuses.
- Calendar links are secret: they stay in `data/`, and are never sent to the page.

## Tests

```bash
python3 essais/tout.py
```

Less than a minute, no internet and no clock needed: pretend clocks connect to a real server.

**Tried on one real clock** (firmware 20181025), for a quarter of an hour:

- alarms added, skipped, moved and removed, stop and snooze with the button
- radio on demand, as an alarm, and a dead radio (beeps)
- the three volumes, checked against the real level
- the morning routine: time, weather, two made-up events, then a radio; the RTS news, which resumes after a volume change
- the night display and back, restarts of the server
- voice commands sent from the page, not spoken

**Not tried on a real clock:** two clocks at once, commute, weather conditions, orders for the home, a whole night. pichto's server, where most of these come from, has its own list.

## License

[AGPL-3.0](../LICENSE). Copyright 2026 flibustier and pichto.
