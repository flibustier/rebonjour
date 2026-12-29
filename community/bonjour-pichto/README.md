# A home server and web page for the Holî Bonjour, in French

This server replaces the Holî cloud for the stock system of the clock (tested with firmware `20181025`). It comes with a settings page for phones and computers. **The page, the voice and the voice commands are in French only.**

It relies on the protocol documented by [rebonjour](../../README.md). Start there: it explains how the clock works and how to lead it to your server.

*Version française : [LISEZMOI.md](LISEZMOI.md)*

![The settings page](page.png)

## What it does

- **Alarms:** repeated or for one date, eight built-in sounds, snooze, "skip this one".
- **Weather conditions:** if it rains, snows or freezes, ring earlier, later, or not at all.
- **Commute:** an alarm can follow a journey by public transport in Switzerland, changes included, or by car. First train cancelled: the alarm moves with the next journey. Busy road: it rings earlier, by 45 minutes at most. Delays are sent to your phone.
- **School holidays:** a repeated alarm can stay silent during them. Official calendars: canton of Vaud (Switzerland), France zones A, B and C.
- **Morning routine:** time, weather and calendar read aloud, weather on the screen, hourly news from RTS (Swiss radio), then a radio. On the "silent mornings" you choose, the clock rings and says nothing more.
- **Voice commands:** about fifty ways to ask for alarms, weather, calendar, radio and volume. The analysis is local; the speech recognition is done by the clock.
- **Home by voice (optional):** heaters, dehumidifiers and switches of Home Assistant. Simple orders are understood on your machine, the others go to an AI API that can only choose from your list of devices.
- **Radio:** ten Swiss and French stations, relayed by the server.
- **Clock settings:** volumes for alarm, voice and radio (the alarm level is set again 2 minutes before each ring, in case someone used the buttons), dial and brightness by day, automatic night display (another dial, dim screen, back to normal just before the alarm), custom wake word.

The clock receives the alarms of the next 7 days in advance. It rings even if the server is down.

## Install

You need Python 3.9 or later and `openssl`, on a Linux machine that is always on. There is no other dependency, except for home orders.

```bash
cd community/bonjour-pichto
sudo useradd --system --no-create-home reveil
sudo mkdir /opt/reveil
sudo cp bonjour_* /opt/reveil/
sudo cp ../../web/index.html /opt/reveil/bonjour_web.html
sudo cp reveil.service /etc/systemd/system/
sudo install -d -o reveil -g reveil /var/lib/reveil
sudo install -o reveil -g reveil -m 644 reveils.exemple.json /var/lib/reveil/reveils.json
sudo systemctl enable --now reveil
```

Then:

1. [Lead the clock to your server](../../docs/connect.md).
2. If a firewall separates them, let the clock reach TCP ports 443 (server) and 8081 (radio).
3. Open `http://<server address>:8080/`.

The server uses the time zone of the machine it runs on.

## Options

Everything works without them.

- **School holidays:** choose your calendar in the page, under « Réglages ». It is checked every week. The French calendars hold the school holidays, not every public holiday.
- **Journey by car:** needs a Google Maps key with the Routes API. Without it, the alarm rings at its normal time. `sudo python3 /opt/reveil/bonjour_voiture.py --cle`. Write the postcode or the country in the addresses: many towns share a name. When it is unclear, Google prefers France if you chose a French holiday calendar, and Switzerland otherwise.
- **Alerts on your phone:** need Home Assistant and its phone app. Copy `maison.exemple.json` to `/var/lib/reveil/maison.json`, then type an access token: `sudo python3 /opt/reveil/bonjour_maison.py --cles`. Leave the AI key empty if you only want the alerts. Then restart the service: `sudo systemctl restart reveil`.
- **Home by voice:** also list your devices in `maison.json`, put the name of the AI model in `modele`, then install the library for the service and type the key of the AI API:

```bash
sudo python3 -m venv /opt/reveil/venv
sudo /opt/reveil/venv/bin/pip install anthropic
sudo /opt/reveil/venv/bin/python /opt/reveil/bonjour_maison.py --cles
sudo sed -i 's|/usr/bin/python3|/opt/reveil/venv/bin/python|' /etc/systemd/system/reveil.service
sudo systemctl daemon-reload && sudo systemctl restart reveil
```

`min`, `max` and `arret_minutes` (switches a heater off after a while) are checked by the server, whatever the AI answers.

## Privacy and safety

- **The page has no password.** Anyone on your network can change the alarms. Never expose port 8080 to the internet.
- The log contains the serial number of the clock, the name of your Wi-Fi and the sentences you say. Remove them before sharing it.
- Calendar links are secret. They are kept in `agenda.json`, readable by the service only.
- The server contacts Open-Meteo (weather and towns), your calendar host, the RTS podcast feed and the radio you choose. If you use them: search.ch or Google Maps (departure, arrival and time of your journey), and the website of the holiday calendar.
- With home orders, a sentence that names a device or is not understood is sent to the AI API, with the list and state of your devices.

## Optional files

They are not included, because they belong to their owners. Put them in `/opt/reveil`:

- `bonjour_logo_<station>.jpg`: a square picture shown on the round screen and on the page. The station names are the keys of `STATIONS` in `bonjour_radio.py`. Without it, the clock shows a plain colour.

## Original Easter eggs

Their sounds are in the clock, found by flibustier: "C'est une bonne situation, ça, scribe ?" plays the monologue of Otis (`42001`). When a sentence is not understood, HAL answers (`42000`).

## Things we learned

- During a radio, each volume command and each `speech` makes the clock ask for the stream again. A server that plays a **file** must resume where it was, or the file starts over.
- To play a file, send it at playback speed, keep the connection open at the end, then send action `102`.
- An empty `imageUrl` in action `78010` crashed the app.

## What was tried

On one real clock, firmware `20181025`, with the server on a Raspberry Pi 5:

- alarms, snooze, stop, and alarms that ring with the server off, even after the clock was unplugged
- spoken announcement with weather and calendar, weather on the screen, radio, hourly news
- voice commands with the button and with a custom wake word
- volumes, both dials, brightness, the switch to the night display in the evening and back
- home orders for a heater and a switch, and a test alert on the phone

Only with a simulated clock so far:

- alarms moved or cancelled by the weather
- alarms moved by a cancelled train or a busy road, and delay alerts. The timetable, the travel times and the four holiday calendars were read for real
- the volume set again before an alarm

Not known yet: how it behaves after several weeks.

## Tests

```bash
python3 test_bonjour.py
```

## Limits

- One clock per server.
- The clock's own night mode (long press) turns the Wi-Fi off, according to rebonjour. With it, an alarm moved 30 minutes earlier or more may ring at its normal time. The automatic night display of this server keeps the Wi-Fi on.

## License

[AGPL-3.0](../../LICENSE), like rebonjour. This project is not affiliated with Holî.
