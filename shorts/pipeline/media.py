"""Photos from Wikimedia Commons, only with a license that allows reuse in a video."""
import hashlib
import re
import time
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageOps

from .common import CACHE, countries, fetch, http, locate, plain

# CC BY-SA is left out on purpose: its share-alike rule could reach the whole video.
OPEN = re.compile(r"^(cc0|pd|public domain|cc[ -]by[ -]\d)", re.I)
BAD = re.compile(r"blood|stretcher|ambulance|hospital|morgue|injur|wounded|victim|corpse|logo|icon|map|flag|coat of arms|diagram|chart|locator|seal|stamp|poster|painting|refugee|famil|child|portrait|wedding|funeral|settlement|fish|bird|insect|species|\bsecretary\b|\bminister\b|\bpresident\b|ambassador|\barrives?\b|\bmeets?\b|\(genus|\.svg", re.I)


# "Singapore" alone also finds cakes and people: a search for just a place has to show the place.
VIEW = re.compile(r"\b(skyline|cityscape|panorama|aerial|view|street|avenue|boulevard|square|building|palace|parliament|bridge|port|harbou?r|waterfront|malecon|downtown|station|border|airport|tower|stadium|mosque|cathedral|city hall)s?\b", re.I)


def text(meta: dict, key: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(meta.get(key, {}).get("value", "")))).strip()


def in_country(meta: dict, about: str, isos: tuple[str, ...]) -> bool:
    """There is a Havana in Illinois: the file has to name the country, and its GPS position has to be there."""
    named = [i for i in isos if any(f" {n}" in f" {about} {plain(text(meta, 'Categories').replace('|', ' '))}" for n in countries()[i]["names"] if len(n) > 2)]
    try:
        lat, lon = float(text(meta, "GPSLatitude")), float(text(meta, "GPSLongitude"))
    except ValueError:
        return bool(named)
    rings = [p[0] for i in isos for p in countries()[i]["polys"]]
    return any(min(x for x, _ in r) - 0.5 <= lon <= max(x for x, _ in r) + 0.5 and min(y for _, y in r) - 0.5 <= lat <= max(y for _, y in r) + 0.5 for r in rings)


def near(meta: dict, place: dict | None) -> bool:
    """A photo with a position has to be from that city, not from its namesake."""
    try:
        lat, lon = float(text(meta, "GPSLatitude")), float(text(meta, "GPSLongitude"))
    except ValueError:
        return True
    return not place or place["country"] or (abs(lat - place["lat"]) < 1 and abs(lon - place["lon"]) < 1.5)


busy = 0  # searches given up in a row


def article_pictures(title: str) -> list[dict]:
    """The pictures in the Wikipedia article about a place. Works while the search of Wikimedia is overloaded."""
    params = {"action": "query", "format": "json", "formatversion": 2, "generator": "images", "titles": title, "redirects": 1, "gimlimit": 50, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1280}
    out, more = [], {}
    for _ in range(6):
        time.sleep(1)
        r = http.get("https://en.wikipedia.org/w/api.php", timeout=30, params=params | more)
        r.raise_for_status()
        out += [p | {"index": len(out) + i} for i, p in enumerate(r.json().get("query", {}).get("pages", [])) if re.search(r"\.jpe?g$", p["title"], re.I) and p.get("imageinfo")]
        if not (more := r.json().get("continue")):
            break
    return out


@lru_cache
def search(query: str, isos: tuple[str, ...]) -> list[dict]:
    global busy
    query = "Washington, D.C." if plain(query) == "washington" else query
    params = {
        "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrnamespace": 6, "gsrlimit": 50,
        "gsrsearch": f"{query} filemime:image/jpeg filew:>1000 haslicense:attribution|unrestricted", "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1280}
    for wait in (1, 4, 10, 20, 40) if busy < 2 else (1, 5):  # one request a second keeps Wikimedia from answering 429
        time.sleep(wait)
        r = http.get("https://commons.wikimedia.org/w/api.php", timeout=30, params=params)
        if r.status_code != 429 and "error" not in r.json():  # "search is too busy" comes with status 200
            break
    r.raise_for_status()
    just_place = locate(query, isos) or all(locate(w, isos) for w in query.split())
    if "error" in r.json():
        busy += 1
        if not just_place:
            raise requests.RequestException(r.json()["error"].get("code"))
        pages, article = article_pictures(query), True
    else:
        busy, article, pages = 0, False, r.json().get("query", {}).get("pages", [])
    out = []
    for page in sorted(pages, key=lambda p: p["index"]):
        info = page["imageinfo"][0]
        meta, title = info["extmetadata"], page["title"]
        about = plain(title + " " + text(meta, "ImageDescription"))
        year = re.search(r"\b(19|20)\d\d\b", text(meta, "DateTimeOriginal"))
        if (OPEN.match(text(meta, "LicenseShortName")) and not BAD.search(f"{title} {about}") and info["width"] > 1.2 * info["height"]
                and (article or plain(query).split()[0] in plain(title)) and all(w[:5] in about for w in plain(query).split()) and ("headquarters" not in plain(query) or plain(query) in about) and (article or in_country(meta, about, isos)) and (not just_place or VIEW.search(title + " " + about) and near(meta, locate(query, isos))) and year and int(year[0]) >= 2005):
            out.append({"image": info["thumburl"], "page": info["descriptionurl"], "year": int(year[0]),
                        "artist": text(meta, "Artist")[:60] or "unknown", "license": text(meta, "LicenseShortName")})
    return sorted(out, key=lambda p: -(p["year"] // 6))


def photos(queries: list[str], isos: list[str], folder: Path, story: int, used: set[str], most: int = 3) -> list[dict]:
    """One picture for each query that has a good match, up to `most`."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for q in dict.fromkeys(queries):
        if len(out) >= most:
            break
        place = next((p for n in (q, *q.split()) if (p := locate(n, isos))), None)
        where = (place["iso"],) if place and place["iso"] in countries() else tuple(isos)
        try:
            for p in [p for p in search(q, where) if p["image"] not in used][:3]:
                dest = folder / f"{story}_{len(out)}.jpg"
                ImageOps.fit(Image.open(fetch(p["image"], CACHE / "photos" / (hashlib.sha256(p["image"].encode()).hexdigest()[:20] + ".jpg"))).convert("RGB"), (1296, 724), centering=(0.5, 0.4)).save(dest, quality=92)
                used.add(p["image"])
                out.append({"src": f"/work/photos/{dest.name}", "title": q, "credit": f"FILE {p['year']} · {p['artist'][:16].upper()}",
                            "full_credit": f"{p['artist']}, {p['license']}, {p['year']}", "page": p["page"]})
                break
            else:
                print(f"no free photo for {q!r}")
        except (requests.RequestException, OSError, KeyError) as e:
            print(f"photo search failed for {q!r}: {e}")
    return out
