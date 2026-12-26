# Connect the clock to your server

The clock always connects to `https://bonjour-main.bonjour.ws`, port 443. The address is built into its app, so you change where that name leads, on your own network.

## 1. Point two names to your server

In the DNS of your home (AdGuard Home, Pi-hole, dnsmasq, some routers):

| Name | Address |
|---|---|
| `bonjour-main.bonjour.ws` | your server, for example `192.168.1.10` |
| `holi.io` | the same server |

**Why `holi.io`?** The clock pings it to decide whether it has internet. Without an answer, it does not even try to connect, and a radio alarm falls back to a built-in sound. The real `holi.io` still answers today, but nobody can say for how long. Your server must answer pings, which is the default on Linux.

Then check two things:

- The clock really uses your DNS. Some routers also announce themselves as an IPv6 DNS server, and the clock may use that one.
- Port 443 of your server is free.

**Certificate:** on this connection, the clock accepts any certificate, including a self-signed one. The server creates one at its first start.

## 2. If the clock asks you to download the app

It has lost its Wi-Fi settings. The original app is not needed:

1. Press the top button. The screen shows a QR code, which contains `BONJOUR-xxxx|<password>|<serial number>`. Each time it appears, the network and its password are new.
2. Read it with your phone, then connect a computer to the `BONJOUR-xxxx` network with that password.
3. Run `python3 tools/setup_wifi.py`. It asks for your home Wi-Fi and sends it to the clock.
4. Stay on that network until the clock closes it. The clock then joins your Wi-Fi.

**Start your server first.** At the end of the setup, the clock looks for it.

<details><summary>What the script sends</summary>

```
GET http://192.168.43.1:8080/wifi/<ssid>/<password>/<token>/<time in ms>/<time zone>/wifi
```

- `ssid`, `password` and `time zone` (`Europe/Paris`) are in standard base64. In the address, `=` and `+` stay as they are, and `/` becomes `%2F`. With `=` written `%3D`, the setup fails.
- `token` can be any word, but not empty: a clock without a token resets itself.
- Port 8080 only opens a few seconds after you join the network.
- The clock answers `{ "success" : "true" }` to everything, even to a wrong request.
- Do not scan its ports or send it anything else before this request: it then drops its network.

</details>

## Buttons

| Gesture | Effect |
|---|---|
| Top button, short press | Speak. While an alarm rings: snooze |
| Top button, long press | Night mode. While an alarm rings: stop it |
| Both volume buttons, several seconds | Restart |
| **All three buttons, several seconds** | **Erases the settings**, back to "download the app" |
