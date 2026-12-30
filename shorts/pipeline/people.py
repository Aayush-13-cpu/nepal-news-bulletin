"""Portraits of the leaders in a story, cut out like a sticker, to pop up when they are named.

A wrong face is worse than none: only living people who hold or held an office, whose article names a country of the story, and only openly licensed photos.
"""
import re
import time
from io import BytesIO
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageFilter

from .common import CACHE, countries, fetch, http, plain
from .media import OPEN, text

CUTTER = ("https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net_human_seg.onnx", "01eb6a29a5c4d8edb30b56adad9bb3a2a0535338e480724a213e0acfd2d1c73c")
_cutter = None


def api(site: str, **params) -> dict:
    for wait in (1, 5, 15):
        time.sleep(wait)
        r = http.get(f"https://{site}/w/api.php", timeout=30, params={"action": "query", "format": "json", "formatversion": 2} | params)
        if r.status_code != 429:
            break
    r.raise_for_status()
    return r.json()


def fits(article: dict, claims: dict, name: str, told: str) -> bool:
    """Is this article about the person in the story, and not about a namesake?"""
    intro, story = f" {plain(article.get('extract', ''))}", f" {plain(told)} "
    named = {n for c in countries().values() if any(f" {n} " in story for n in c["names"] if len(n) > 3) for n in c["names"] if len(n) > 3}
    return "P39" in claims and "P570" not in claims and plain(name).split()[-1] in plain(article["title"]) and any(f" {n}" in intro for n in named)


def cut_out(photo: Image.Image) -> Image.Image:
    """Head and shoulders on a clear background with a white sticker edge."""
    global _cutter
    if _cutter is None:
        import onnxruntime
        _cutter = onnxruntime.InferenceSession(str(fetch(CUTTER[0], CACHE / "cutout" / "u2net_human_seg.onnx", CUTTER[1])), providers=["CPUExecutionProvider"])
    x = np.asarray(photo.resize((320, 320), Image.LANCZOS), np.float32)
    x = (x / max(1, x.max()) - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    y = _cutter.run(None, {_cutter.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    y = np.clip(((y - y.min()) / (np.ptp(y) + 1e-6) - 0.25) * 2, 0, 1)
    mask = Image.fromarray((y * 255).astype(np.uint8)).resize(photo.size, Image.LANCZOS)
    left, top, right, bottom = mask.point(lambda v: 255 * (v > 128)).getbbox() or (0, 0, *photo.size)
    bottom = min(bottom, top + round(1.12 * (right - left)))  # a standing person becomes head and shoulders
    if bottom - top < 150 or right - left < 0.25 * photo.width:
        raise ValueError("no clear portrait")
    k, edge = 440 / (bottom - top), 9
    size = (round((right - left) * k), 440)
    face, mask = (i.crop((left, top, right, bottom)).resize(size, Image.LANCZOS) for i in (photo, mask))
    wide = Image.new("L", (size[0] + 2 * edge, 440 + edge))
    wide.paste(mask, (edge, edge))
    out = Image.new("RGBA", wide.size, "white")
    out.putalpha(wide.filter(ImageFilter.MaxFilter(2 * edge - 1)).filter(ImageFilter.GaussianBlur(1)))
    out.paste(face, (edge, edge), mask)
    return out


def portrait(name: str, told: str, folder: Path) -> dict | None:
    """The cut-out portrait of a leader named in the story, or None."""
    try:
        article = api("en.wikipedia.org", titles=name, redirects=1, prop="pageprops|extracts|pageimages", exintro=1, explaintext=1, piprop="name")["query"]["pages"][0]
        item = article.get("pageprops", {}).get("wikibase_item")
        if not item or "disambiguation" in article["pageprops"]:
            return None
        claims = api("www.wikidata.org", action="wbgetentities", ids=item, props="claims")["entities"][item]["claims"]
        if not fits(article, claims, name, told):
            print(f"  no portrait of {name}: not surely the person in the story")
            return None
        files = [article.get("pageimage"), *(c["mainsnak"].get("datavalue", {}).get("value") for c in claims.get("P18", []))]
        for file in dict.fromkeys(f.replace("_", " ") for f in files if f):
            info = api("commons.wikimedia.org", titles=f"File:{file}", prop="imageinfo", iiprop="url|extmetadata", iiurlwidth=960)["query"]["pages"][0].get("imageinfo", [None])[0]
            if not info or not OPEN.match(text(info["extmetadata"], "LicenseShortName")):
                continue
            r = http.get(info["thumburl"], timeout=60)
            r.raise_for_status()
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / (re.sub(r"\W+", "_", plain(name)) + ".png")
            cut_out(Image.open(BytesIO(r.content)).convert("RGB")).save(dest)
            return {"src": f"/work/people/{dest.name}", "name": (article["title"] if len(article["title"]) <= 14 else article["title"].split()[-1]).upper(), "credit": f"{article['title']} (cut out): {text(info['extmetadata'], 'Artist')[:60] or 'unknown'}, {text(info['extmetadata'], 'LicenseShortName')} {info['descriptionurl']}"}
        print(f"  no openly licensed portrait of {name}")
    except (requests.RequestException, OSError, KeyError, IndexError, ValueError) as e:
        print(f"  portrait of {name} failed: {type(e).__name__} {str(e)[:80]}")
    return None
