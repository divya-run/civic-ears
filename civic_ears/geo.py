"""Place events on the map. US Census geocoder first (free, no key), then
OpenStreetMap Nominatim for intersections and landmarks, then manual hints
from the manifest, then the city centre (flagged approximate)."""
from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

CACHE = Path(".geocache.json")
UA = "civic-ears-hackathon/0.1 (github.com/gpravi/civic-ears)"


def _get(url: str) -> dict | list | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _census(q: str):
    url = ("https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?" +
           urllib.parse.urlencode({"address": q, "benchmark": "Public_AR_Current", "format": "json"}))
    d = _get(url)
    try:
        m = d["result"]["addressMatches"][0]["coordinates"]
        return m["y"], m["x"]
    except Exception:
        return None


def _nominatim(q: str):
    time.sleep(1.1)  # Nominatim usage policy: max 1 request/second
    d = _get("https://nominatim.openstreetmap.org/search?" +
             urllib.parse.urlencode({"q": q, "format": "json", "limit": 1, "countrycodes": "us"}))
    if d:
        return float(d[0]["lat"]), float(d[0]["lon"])
    return None


def geocode(q: str, offline: bool = False):
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    if q in cache:
        return tuple(cache[q]) if cache[q] else None
    if offline:
        return None
    hit = _census(q) or _nominatim(q)
    cache[q] = list(hit) if hit else None
    CACHE.write_text(json.dumps(cache, indent=1))
    return hit


def place_events(events: list[dict], meetings: dict, offline: bool = False) -> None:
    for e in events:
        m = meetings.get(e["meeting_id"], {})
        hints = m.get("geo_hints", {})
        where = e.get("parcel_or_address") or e.get("location_text")
        hit, approx = None, False
        if where:
            for key, ll in hints.items():
                if key.lower() in where.lower():
                    hit = tuple(ll)
                    break
            if not hit:
                hit = geocode(f"{where}, {e['city']}", offline)
        if not hit and m.get("center"):
            hit, approx = tuple(m["center"]), True
        e["lat"], e["lon"] = (hit if hit else (None, None))
        e["approx_location"] = approx or not where


def miles(a: tuple, b: tuple) -> float:
    r = 3958.8
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))
