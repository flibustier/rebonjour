# The server

Two Python files, no dependencies. It needs Python 3.9 or later, and `openssl` for its first start.

## Files

- `rebonjour.py`: the server
- `page.py`: what the [web page](../web/README.md) can ask to it
- `radios-fr.json`: French radios

## Install

On a machine that is always on:

```bash
cd server
cp config.example.json config.json
```

Edit `config.json`:

- `clocks`: the serial number of your clock. You do not know it? Start the server anyway: it shows the serial number of each clock it refuses.
- `public_url`: the address of this machine, as the clock sees it.
- `settings`: language, time zone, brightness ([details](../docs/actions.md#settings)).

Then:

```bash
sudo python3 rebonjour.py config.json
```

`sudo` is there for port 443, the only one the clock uses. To run it as a normal user, set `https_port` to `8443` and redirect the port:

```bash
sudo iptables -t nat -A PREROUTING -p tcp --dport 443 -j REDIRECT --to-port 8443
```

Then [lead the clock to it](../docs/connect.md). `clock connected` should appear.

### Radios

[`radios-fr.json`](radios-fr.json) lists 19 French stations: copy the ones you want into `radios`. `url` must be a live MP3 or AAC stream (Icecast), not an HLS address ending in `.m3u8`. `image` is optional: the clock downloads it and shows it in a circle, so a logo with text near the edges gets cropped.

The logos belong to the stations. This list only links to the pictures they publish, or to Wikimedia Commons.

### Web page

In a second terminal: `python3 ../web/serve.py`, then open `http://<this machine>:8088/`. The page is in French. It can also manage [several clocks](../web/README.md#several-clocks).

## Use

The local API answers on `127.0.0.1:8099`. It has no password, so it only listens on the machine itself.

```bash
J='Content-Type: application/json'; A=http://127.0.0.1:8099

curl $A/state
curl -H "$J" $A/say -d '{"text": "Hello!"}'

# every weekday at 7:30, with a radio
curl -H "$J" $A/alarms -d '{"time": "07:30", "days": [0,1,2,3,4], "radio": "fip"}'
# next time it is 9:00, with a built-in sound
curl -H "$J" $A/alarms -d '{"time": "09:00", "sound": "sound_3"}'
curl $A/alarms
curl -X DELETE $A/alarms/a1

# any other action
curl -H "$J" $A/response -d '{"action": 440, "city": "Tokyo", "timezone": "Asia/Tokyo"}'
```

`days` go from `0` (Monday) to `6` (Sunday). Alarm times use the time zone **of this machine**: check that it is the same as the clock's.

## Alarms when the server is down

The clock stores its alarms and rings alone. For repeated alarms, the server sends the rings of the next 7 days in advance, and refreshes them twice a day. After a longer absence, they stop.

A radio alarm needs the server. See [quirks](../docs/quirks.md#alarms).

## Plug in a brain

Set `ask_url`: what you say to the clock is sent there as `{"text": "…"}`, and the JSON you return goes to the clock. It can be a simple answer, `{"speech": "…"}`, or any [action](../docs/actions.md). Without `ask_url`, the clock repeats what it understood.

## After an alarm

Set `routine_url`: when someone stops an alarm, it receives `{"event": "alarm_stopped"}`, and the JSON you return goes to the clock. An empty object `{}` means nothing to do. It is made for the [morning routine](../docs/actions.md#morning-routine) of the clock, and the server then stays quiet until the routine ends.

For a radio, `{"action": 78010, "radio": "fip"}` is enough, also inside a routine: the server adds its address and picture.

[`home-assistant/`](../home-assistant/) answers both `ask_url` and `routine_url`.

## Tests

```bash
python3 test_rebonjour.py
```

It plays the role of a clock. The server has also been tried on a real one: connection, settings, repeated alarms, snooze, stop, radio, a radio that does not answer, the web page and the morning routine.
