# The web page

Alarms, radios, volume, screen and wake word, from a phone or a computer. **The page is in French only** for now.

It was made by [pichto](../community/bonjour-pichto/) for its own server. The same `index.html` now works with several servers: each one says what it can do, and the page hides the rest.

![The page: next alarm, list of alarms, and the clock selector at the top right](../docs/images/page.png)

| Server | How the page is served |
|---|---|
| [`server/`](../server/) | `serve.py`, below |
| [`community/bonjour-pichto/`](../community/bonjour-pichto/) | by the server itself: nothing to do here |

## Install, with `server/`

Python 3.9 or later, no dependency. When `rebonjour.py` runs:

```bash
cd web
python3 serve.py
```

Then open `http://<this machine>:8088/`.

⚠️ **The page has no password.** Anyone on your network can change the alarms. Never expose it to the internet.

## Several clocks

Run one `rebonjour.py` per clock, each with its own `config.json`: its serial number, `data` folder, `http_port`, `public_url` and `api`. Copy `config.example.json` to `config.json` here, and list them. A selector appears at the top right.

The clocks always connect to port 443. For the second one, redirect its port to its own server:

```bash
sudo iptables -t nat -A PREROUTING -s <address of the clock> -p tcp --dport 443 -j REDIRECT --to-port 8443
```

📖 This redirection is not tried with this server: at home I use a reverse proxy that sorts the clocks by address.

If you open the page with a full name, such as `clock.example.org`, add it to `hosts`.

## Adding a radio

The `+` tile searches by name in [radio-browser.info](https://www.radio-browser.info/), a free directory that only receives the text you type. You can also paste the address of a stream. It must be live MP3 or AAC (AAC and AAC+ tried on a real clock ✅); playlists (`.pls`, `.m3u`) are followed, HLS is refused. Addresses on your home network are refused too.

The radios you add are sent to every clock. A radio cannot be removed while an alarm uses it.

## For another server

The page calls these addresses. `?reveil=<id>` is added when the server gives a list of clocks.

| Address | Body | |
|---|---|---|
| `GET /api/etat` | | The state, below. Every other address answers with it too |
| `POST /api/config` | the whole `config` | Header `X-Version`: the `version` it was made from. Answer 409, with the state, if it changed in between |
| `POST /api/parler` | `{"texte"}` | Speak |
| `POST /api/radio` | `{"jouer", "station"}` | Play or stop |
| `POST /api/essai` | `{"son"}` | Ring in 20 s with this sound, or in 1 min without |
| `POST /api/mot` | `{"commencer"}` | Learn the wake word, or cancel |
| `POST /api/voix` | `{"texte"}` | As if the sentence had been said |
| `GET /logo/<station>` | | Picture of a station |

An error is `{"erreur": "…"}`, shown as it is. Requests carry `X-Reveil: 1`: refuse them without it, so that another website cannot send them.

**State:** `connecte`, `version`, `config`, `sonneries` (next rings: `nom`, `instant`, `date`, `envoyee`), `stations` (`[[id, name]]`), `lecture` (radio playing: `station`, `nom`, `entendue`, `fin`), `mot` (true, false or null), `voix`, `decision`, `agendas`. Optional: `reveil` and `reveils` (the clocks), `mes_radios` (radios added from the page), `phrases` (examples to say), `capacites`.

**Config:** `reveils` (alarms: `nom`, `actif`, `heure`, `jours` or `date`, `son` 1 to 8, `radio`, `sauf`, `condition`), `volume`, `affichage`, `radio`, `annonce`, `rappel_minutes`.

**`capacites`:** without it, the page shows everything except the names below the table.

| Name | Shows |
|---|---|
| `matin` | Morning routine |
| `condition` | Alarms that depend on the weather |
| `meteo`, `journal` | Weather and news on demand |
| `commune`, `agenda-liens` | In the morning routine: town for the weather, links to calendars |
| `agenda-maison` | A single switch for the calendars that the server already knows (`agendas`), saved in `annonce.agenda` |
| `phrases` | Sentences to try |
| `volumes` | Three volumes. `volume-unique`: a single one |
| `nuit` | Automatic night display |
| `radio-minutes` | Radio switched off after a while |
| `alarme-radio` | Radios as alarm sounds |
| `radio-defaut` | Default radio |
| `ajout-radio` | The `+` tile |

`alarme-radio`, `radio-defaut`, `ajout-radio` and `agenda-maison` only appear when they are listed.

## Tests

```bash
python3 test_page.py
```

Two real servers, two pretend clocks, no internet needed.

## License

[AGPL-3.0](../LICENSE). Page: copyright 2026 pichto, modified by flibustier.
