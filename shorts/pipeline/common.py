import hashlib
import json
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CACHE, WORK = ROOT / ".cache", ROOT / "work"
CHANNEL = json.loads((ROOT / "channel.json").read_text())
http = requests.Session()
http.headers["User-Agent"] = "news-short-bot/1.0 (automated news video builder)"


def fetch(url: str, dest: Path, sha256: str = "") -> Path:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        for attempt in range(4):
            r = http.get(url, timeout=120)
            if r.status_code not in (429, 500, 502, 503):
                break
            time.sleep(5 * (attempt + 1))
        r.raise_for_status()
        if sha256 and hashlib.sha256(r.content).hexdigest() != sha256:
            raise ValueError(f"checksum mismatch for {url}")
        part.write_bytes(r.content)
        part.rename(dest)
    return dest


FLAG = "https://flagcdn.com/w1280/{}.png"
NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("’", "'"))
    return re.sub(r"[^a-z0-9 ]", "", "".join(c for c in text if not unicodedata.combining(c)).lower().replace("-", " ")).strip()


@lru_cache
def countries() -> dict[str, dict]:
    """ISO code -> name, label point and polygons."""
    data = json.loads(fetch(NE + "ne_50m_admin_0_countries.geojson", CACHE / "countries.geojson").read_text())
    out = {}
    for f in data["features"]:
        p, g = f["properties"], f["geometry"]
        if re.fullmatch("[A-Z]{2}", p["ISO_A2_EH"]) and p["ISO_A2_EH"] not in out:
            polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            out[p["ISO_A2_EH"]] = {"names": {plain(p[k]) for k in ("NAME", "NAME_EN", "ADMIN", "NAME_LONG")},
                                   "name": p["NAME_EN"], "lat": p["LABEL_Y"], "lon": p["LABEL_X"], "polys": polys}
    for iso, extra in {"US": "us usa america united states", "GB": "uk britain", "AE": "uae", "CD": "dr congo", "TR": "turkey",
                       "CN": "china", "CZ": "czech republic", "PS": "gaza", "KR": "south korea", "KP": "north korea"}.items():
        out[iso]["names"] |= {extra, *(extra.split() if iso in ("US", "GB") else [])} - {"united", "states"}
    out["US"]["names"].add("united states")
    for iso, name in {"US": "United States", "CN": "China", "CD": "DR Congo", "TR": "Turkey", "GB": "United Kingdom"}.items():
        out[iso]["name"] = name
    return out


@lru_cache
def places() -> dict[str, list[dict]]:
    data = json.loads(fetch(NE + "ne_10m_populated_places_simple.geojson", CACHE / "places.geojson").read_text())
    out: dict[str, list[dict]] = {}
    for f in data["features"]:
        p = f["properties"]
        for name in {plain(p["name"]), plain(p["name"].split(",")[0]), plain(p["nameascii"] or ""), plain(p["namealt"] or "")} - {""}:
            out.setdefault(name, []).append(p)
    return out


def locate(name: str, inside: list[str] = ()) -> dict | None:
    """Coordinates of a country or city. `inside` lists the ISO codes to prefer."""
    key = plain(name)
    for iso, c in countries().items():
        if key in c["names"] or name == iso:
            return {"name": c["name"], "lat": c["lat"], "lon": c["lon"], "iso": iso, "country": True}
    found = places().get(key, [])
    found = [p for p in found if p["iso_a2"] in inside] or found
    if not found:
        return None
    p = max(found, key=lambda p: p["pop_max"])
    return {"name": name, "lat": p["latitude"], "lon": p["longitude"], "iso": p["iso_a2"], "country": False}


def capital(iso: str) -> str:
    found = [p for group in places().values() for p in group if p["iso_a2"] == iso]
    return max(found, key=lambda p: (p["adm0cap"], p["pop_max"]))["nameascii"] if found else countries()[iso]["name"]
