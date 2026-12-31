![REBONJOUR: a white Holi Bonjour alarm clock showing the time](docs/images/banner.jpg)

**Your Holi Bonjour alarm clock is still alive !** Its cloud was switched off in 2019, but the stock system still works: it only needs a server to talk to. This repository gives it one, at home.

What works today on a stock clock (firmware 20181025, app version 61):

- alarms, repeated alarms, snooze, and alarms that ring even when the server is down
- web radios, also as an alarm
- the voice button, with the text sent to whatever you like (Home Assistant, a script…)
- the original morning routine: when you stop the alarm, the time, the weather, your events, then a radio
- alarms that follow the weather, your train, the traffic or the school holidays
- voice commands in French, understood at home
- weather, time, temperature and other original screens
- language, time zone, clock face and brightness
- a web page for your phone, in French, for one or several clocks

No need to open the clock, and nothing to install on it. Only the optional [speech recognition at home](speech/README.md) needs an app on the clock.

## Start here

1. [Connect the clock to your server](docs/connect.md)
2. [Run the server](server/README.md): no dependencies, and [one file per feature](server/ARCHITECTURE.md) if you want to add yours
3. [The web page](web/README.md): alarms, radios, volume, screen
4. [Connect Home Assistant](home-assistant/README.md): voice, morning routine, sensors
5. [The protocol](docs/protocol.md), if you write your own server
6. [Every action the clock understands](docs/actions.md), with example payloads
7. [Quirks and bugs of the stock app](docs/quirks.md): read it before you trust it with your mornings
8. [Your own speech recognition](speech/README.md), instead of Google (needs `adb` access)
9. [Community](community/README.md): servers and pages made by other owners, and how to add yours

## Root access

It is possible to get root on the stock system through the micro-USB port, without opening the clock. The guide is not here yet: my tools still contain values that belong to my own clock, and one wrong command in that mode can damage yours for good. It will come once the tools read everything from the clock itself and check it.

## What this repository does not contain

Holi's app, firmware, sounds or images. They belong to their owners. Everything here was written from scratch, from watching my own clock and reading how its app behaves.

This project is not affiliated with Holi.

## Privacy

Before you share logs, remove the clock's **serial number**, its **token** and your **Wi-Fi name**: all three are in the headers of each connection. A copy of the clock's storage is more sensitive: it contains your **Wi-Fi password in clear text**.

## Help wanted

Your server, your web page, your discoveries: [they have a place here](community/README.md). Other firmware versions, clocks sold in other languages and corrections are welcome too, in English or French.

## License

[AGPL-3.0](LICENSE)
