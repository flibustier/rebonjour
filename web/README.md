# The web page

Alarms, radios, volume, screen and wake word, from a phone or a computer. **The page is in French only** for now.

It was made by [pichto](../community/bonjour-pichto/). The same `index.html` works with several servers: each one says what it can do, and the page hides the rest.

![The page: next alarm, list of alarms, and the clock selector at the top right](../docs/images/page.png)

[`server/`](../server/) and [`community/bonjour-pichto/`](../community/bonjour-pichto/) serve it themselves: there is nothing to do here. With several clocks, a selector appears at the top right.

⚠️ **The page has no password.** Anyone on your network can change the alarms. Never expose it to the internet.

## Adding a radio

The `+` tile searches by name in [radio-browser.info](https://www.radio-browser.info/), a free directory that only receives the text you type. You can also paste the address of a stream. It must be live MP3 or AAC (AAC and AAC+ tried on a real clock ✅); playlists (`.pls`, `.m3u`) are followed, HLS is refused. Addresses on your home network are refused too.

The radios you add are sent to every clock. A radio cannot be removed while an alarm or a routine uses it.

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
| `POST /api/trains` | `{"gare", "destination", "jour", "heure"}` | Journeys after this time. Answers `{"trains": [{"depart", "arrivee", "gare", "destination", "a_pied", "changements", "marche", "arret"}]}` |
| `POST /api/voiture` | the same | Travel time by car. Answers `{"minutes", "habituelle", "km", "via", "douteux"}` |
| `POST /api/routine` | `{"id"}` | Start a routine now |
| `POST /api/telephone` | `{}` | Send a test alert to the phone |
| `POST /api/vacances` | `{"region"}` | Change the holiday calendar; empty for none |
| `POST /api/oublier` | `{"phrase"}` | Forget a learned order |
| `POST /api/voix` | `{"texte"}` | As if the sentence had been said |
| `GET /logo/<station>` | | Picture of a station |

An error is `{"erreur": "…"}`, shown as it is. Requests carry `X-Reveil: 1`: refuse them without it, so that another website cannot send them.

**State:** `connecte`, `version`, `config`, `sonneries` (next rings: `nom`, `instant`, `date`, `envoyee`), `stations` (`[[id, name]]`), `lecture` (radio playing: `station`, `nom`, `entendue`, `fin`), `mot` (true, false or null), `voix`, `decision`, `agendas`. Optional: `reveil` and `reveils` (the clocks), `mes_radios` (radios added from the page), `phrases` (examples to say), `ordres` (learned orders: `[[key, sentence, effect]]`), `vacances` (`[[first day, back to school, name]]`), `vacances_region`, `vacances_regions` (`[[id, name]]`), `vacances_verifiees` (time of the last check), `voiture` (false when the key for travel times is missing), `capacites`.

**Config:** `reveils` (alarms: `nom`, `actif`, `heure`, `jours` or `date`, `son` 1 to 8, `radio`, `sauf`, `condition`, `hors_vacances`, `routine` (its id; nothing follows without it), `routine_sauf` (days when the clock only rings), and `train` or `voiture`: `gare`, `destination`, `heure`), `volume`, `affichage`, `radio`, `annonce`, `silence` (days without a routine after the alarm), `routines` (`id`, `nom`, `pour`: `moi`, `autre` or `nous`, `mots`: other ways to say it, `annonce`, `prenom`, `ecran`, `agendas`: ids, `journal`, `radio`, `station`), `routine_defaut` (id of the routine used when nobody is named), `rappel_minutes`.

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
| `train`, `voiture` | An alarm that follows a journey by public transport, or by car |
| `vacances` | Alarms that stay silent during school holidays, and the choice of the calendar |
| `routines` | Several morning routines, chosen by each alarm. Replaces the single one of `matin`, and `silence` |
| `routine-defaut` | The choice of `routine_defaut`, with several routines. A single one is always used, unless its `pour` is `autre` |
| `silence` | Mornings without a routine |
| `telephone` | The button for a test alert, in the journey of an alarm |
| `ordres` | Orders learned by the server, with « Oublier » |

`alarme-radio`, `radio-defaut`, `ajout-radio`, `agenda-maison` and the last seven lines of the table only appear when they are listed.

## License

[AGPL-3.0](../LICENSE). Page: copyright 2026 pichto, modified by flibustier.
