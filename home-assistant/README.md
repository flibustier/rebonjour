# With Home Assistant

- **Talk to your home:** what you say to the clock goes to Assist, and the clock says the answer.
- **Morning routine:** when you stop the alarm, the clock says the time, shows the weather and today's events on its original screens, then plays a radio.
- **From Home Assistant:** make the clock speak, read its temperature and humidity.

## Install

[The server](../server/) must run first. On the same machine:

1. In Home Assistant, create a user for the clock (not an administrator), log in with it, and create a long-lived access token in its profile.
2. Copy `config.example.json` to `config.json`, and fill it in. The token can also be in the variable `HA_TOKEN`. Leave `weather`, `calendars` or `radio` empty to skip them.
3. Start the bridge: `python3 bridge.py`
4. In the `config.json` of the server, add these lines, then restart it:

```json
"ask_url": "http://127.0.0.1:8098/ask",
"routine_url": "http://127.0.0.1:8098/routine"
```

Only the entities exposed to Assist can be controlled by voice. `radio` is the id of a station in the server's configuration.

`agents` are tried in order until one understands: for example `["", "conversation.my_llm"]`, to keep the local sentences first.

`language` is `fr` or `en`. The clock speaks with the voice chosen in the [settings](../docs/actions.md#settings) of the server.

### Calendars

Any calendar of Home Assistant works. For Google Calendar, the simplest is the *Remote Calendar* integration, with the "Secret address in iCal format" of your calendar. Paste this address only in Home Assistant: it opens your whole calendar.

## From Home Assistant to the clock

If Home Assistant runs on the same machine, add this to its `configuration.yaml`:

```yaml
rest_command:
  clock_say:
    url: http://127.0.0.1:8099/say
    method: post
    content_type: application/json
    payload: '{{ {"text": text} | to_json }}'

rest:
  - resource: http://127.0.0.1:8099/state
    scan_interval: 60
    sensor:
      - name: Clock temperature
        value_template: "{{ value_json.sensor.temperature if value_json.sensor else none }}"
        device_class: temperature
        unit_of_measurement: "°C"
      - name: Clock humidity
        value_template: "{{ value_json.sensor.humidity if value_json.sensor else none }}"
        device_class: humidity
        unit_of_measurement: "%"
    binary_sensor:
      - name: Clock connected
        value_template: "{{ value_json.connected }}"
        device_class: connectivity
```

📖 This YAML is not tried yet: at home I use MQTT instead.

A message sent during the morning routine stops it.

## What was tried

On a real clock (firmware 20181025), with this bridge, this server and a real Home Assistant: an alarm stopped with the top button, then the time, the weather and a radio ✅. The calendar screen ran on the same clock with my own version of the bridge, and made-up events.

`python3 test_bridge.py` needs neither a clock nor Home Assistant.
