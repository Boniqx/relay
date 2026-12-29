"""Bound the browser's image permission to a single, keyless HTTPS tile origin."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

OSM = dict(
    template="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    credit="© OpenStreetMap contributors",
    copyright="https://www.openstreetmap.org/copyright",
)
CUSTOM = Path(__file__).with_name("raster-provider.json")


def configuration():
    choice = os.getenv("RELAY_MAP_PROVIDER", "osm")
    if choice == "off":
        return {}, ""
    if choice == "osm":
        return OSM.copy(), "https://tile.openstreetmap.org"
    if choice != "custom":
        raise ValueError("Choose osm, off or custom for RELAY_MAP_PROVIDER.")
    # No user-controlled URLs, proxy, credentials, query strings or mutable origins.
    try:
        provider = json.loads(CUSTOM.read_text(encoding="utf-8"))
        if not isinstance(provider, dict) or set(provider) != set(OSM):
            raise ValueError
        for key in ("template", "copyright"):
            if not re.fullmatch(
                r"https://(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}/[a-zA-Z0-9./_{}-]+", provider[key]
            ):
                raise ValueError
        template = provider["template"]
        for token in ("{z}", "{x}", "{y}"):
            if template.count(token) != 1:
                raise ValueError
            template = template.replace(token, "1")
        if any(c in template + provider["copyright"] for c in "{}") or ".." in template:
            raise ValueError
        host = urlsplit(template).hostname
        if host == 'openstreetmap.org' or host.endswith('.openstreetmap.org'):
            raise ValueError  # OSM attribution and endpoint are fixed by the built-in option.
        if not isinstance(provider["credit"], str) or not 1 <= len(provider["credit"].strip()) <= 72:
            raise ValueError
        return provider, "https://" + host
    except (OSError, TypeError, ValueError, UnicodeError):
        raise ValueError("Supply a keyless HTTPS relay/raster-provider.json with template, credit and copyright.") from None
