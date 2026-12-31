# The protocol

Observed on firmware 20181025 with app version 61, and checked against the behaviour of the app.

## Transport

Socket.IO over Engine.IO **v3**, HTTPS port 443, path `/socket.io/?EIO=3&transport=polling`.

Headers sent by the clock:

| Header | Content |
|---|---|
| `serial` | serial number |
| `token` | the token given during the setup |
| `bv`, `fv` | app version (`61`), firmware (`20181025`) |
| `wifi-ssid` | name of your Wi-Fi |
| `wifi-pw` | always the text `My secret password`, not your real password |

Long polling is enough: answer the handshake with `"upgrades": []`. WebSocket also connects (reported by pichto).

**Never hold a request for 10 seconds.** The clock's HTTP client gives up after 10 s without an answer. When there is nothing to send, answer a noop (`6`) after about 5 s. A `pingInterval` of 5000 ms works too (found by pichto).

## Opening a session

```
clock  → GET  /socket.io/?EIO=3&transport=polling
server → 0{"sid":"abc","upgrades":[],"pingInterval":25000,"pingTimeout":60000}
server → 40
server → 42["authenticated","local"]
clock  → 42["REGISTER:","F0:85:C1:XX:XX:XX"]
clock  → 42["INTERNAL:","{\"DEVICE\":\"…\",\"INTERNAL\":{\"SET\":\"false\"},\"ACTION\":\"BIOMETRY\"}"]
```

`authenticated` is what the clock waits for. Without it, it hangs up after 10 s. Its argument **must be a string**: an object, a boolean, `null` or nothing makes it hang up at once.

> If that string is JSON, the clock reads it as settings, in the format of [action 79001](actions.md#settings). I have not tried this. A plain word leaves the settings alone.

Never send `unauthorized`: the clock erases its token, and a clock without a token resets itself.

## From the server: `response`

There is one event for everything, and its argument is a **string that contains JSON**:

```
42["response","{\"speech\":\"Hello!\"}"]
```

An object instead of a string crashes the app, which comes back alone after 10 to 90 s.

| Key | Meaning |
|---|---|
| `speech` | text to say |
| `action` | number, see [actions](actions.md) |
| `prompt` | `true`: listen again right after speaking |

## From the clock

| Event | Argument |
|---|---|
| `REGISTER:` | MAC address, as text |
| `ASR:` | what you said, as a JSON string |
| `INTERNAL:` | everything else, as a JSON string: `DEVICE`, `ACTION`, `INTERNAL` (details) |

The colon is part of the event name. An `ASR:` looks like this:

```json
{"SCORE":"0.871","DEVICE":"…","AGENT":"…","ASR":"what time is it","BV":"61","FW":20181025}
```

`SCORE` is how well the wake word matched the voice print. It is text in the language of the clock: `"0,871"` with a comma in French (reported by pichto). After a press on the button, it was `nul`.

Values of `ACTION` in `INTERNAL:`

| `ACTION` | When |
|---|---|
| `TRIGGER_WORD_DETECT_WITH_BUTTON` | top button pressed (sent twice) |
| `TRIGGER_WORD_DETECT` | wake word heard |
| `TRIGGER_WORD_DETECT_PROMPT` | listening again after `"prompt": true` |
| `TRIGGER_WORD_TIMEOUT` | nothing heard, or nothing understood |
| `SNOOZE` | short press while ringing, alarm `id` in `INTERNAL.uuid`. **Answer with action 120, or it keeps ringing** |
| `STOP_ALARM` | long press while ringing. The clock has already stopped by itself |
| `ALARM_IS_RINGING` | the connection came back while an alarm rings |
| `SENSOR` | every minute: `{"TEMPERATUR":"24.77","HUMIDITY":"44.205"}` |
| `BIOMETRY` | after each connection: state of the voice print |

About `SENSOR`: the name really has no final E. The decimals are thousandths without their zeros, so `24.77` means 24.077 °C. The temperature reads a few degrees too high, because the clock warms itself. Some clocks send empty values.

## Voice

The clock turns speech into text itself, with the Google app installed in its system, and only sends you the text. It works in French and English. The sound almost certainly goes to Google: the clock uploads more each time it listens, and almost nothing otherwise. With `adb` access, you can [replace it with your own speech recognition](../speech/README.md).

The spoken voice also comes from the clock. The wake word is recognised inside the clock, and needs a voice print recorded first ([action 79010](actions.md#voice-print)).
