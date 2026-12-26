#!/usr/bin/env python3
"""Gives your Wi-Fi settings to a clock that shows "download the app". See ../docs/connect.md.
Join the clock's BONJOUR-xxxx network first, then: python3 setup_wifi.py [clock address, default 192.168.43.1]"""
import base64, getpass, sys, time, urllib.parse, urllib.request


def address(host, ssid, password, zone, token="local", now=None):
    b = lambda s: urllib.parse.quote(base64.b64encode(s.encode()).decode(), safe="=+")
    return f"http://{host}:8080/wifi/{b(ssid)}/{b(password)}/{token}/{now or int(time.time() * 1000)}/{b(zone)}/wifi"


if __name__ == "__main__":
    ssid = input("Name of your home Wi-Fi: ")
    password = getpass.getpass("Its password (not displayed): ")
    zone = input("Time zone [Europe/Paris]: ") or "Europe/Paris"
    url = address(sys.argv[1] if len(sys.argv) > 1 else "192.168.43.1", ssid, password, zone)
    for _ in range(40):                 # the clock opens its port a few seconds after you join its network
        try:
            with urllib.request.urlopen(url, timeout=15) as f: f.read()
        except OSError:
            time.sleep(1); continue
        sys.exit("Sent. Stay on this network until the clock closes it, then watch its screen.")
    sys.exit("The clock did not answer. Are you connected to its BONJOUR-xxxx network?")
