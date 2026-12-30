"""Story file -> work/: voice, timings, map crops, flags, photos and plan.json, which is all the renderer reads.

python -m pipeline.build stories/x.json
"""
import argparse
import json
import math
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from PIL import Image

from . import audio
from .clips import clips
from .common import CACHE, CHANNEL, FLAG, WORK, capital, countries, fetch, locate, plain
from .media import photos
from .people import portrait

EARTH = "https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-topography-bathymetry/july/world.topo.bathy.200407.3x21600x10800.jpg"
PAUSE, STORY_PAUSE = 0.34, 0.9
INTRO = 1.3
# A caption line never ends on one of these: "site and a" says nothing.
WEAK = set("a an the and or but of in on at to for from by with as its his her their is are was were has have had that who than into over after".split())
SOUNDS = {"explosion": "boom", "missile": "launch", "strike": "launch", "rocket": "launch", "drone": "launch", "jet": "whoosh", "ring": "ping", "quake": "boom"}


def mainland(iso: str) -> list:
    return max((p[0] for p in countries()[iso]["polys"]), key=lambda r: (max(x for x, _ in r) - min(x for x, _ in r)) * (max(y for _, y in r) - min(y for _, y in r)))


def angle(a: tuple, b: tuple) -> float:
    la, lb, d = math.radians(a[0]), math.radians(b[0]), math.radians(a[1] - b[1])
    return math.degrees(math.acos(max(-1, min(1, math.sin(la) * math.sin(lb) + math.cos(la) * math.cos(lb) * math.cos(d)))))


@lru_cache
def parts(iso: str) -> tuple[int, ...]:
    """Which polygons are "the whole country": the mainland, its islands and Alaska, but not French Guiana."""
    polys, main = [p[0] for p in countries()[iso]["polys"]], mainland(iso)
    def middle(r): return ((max(y for _, y in r) + min(y for _, y in r)) / 2, (max(x for x, _ in r) + min(x for x, _ in r)) / 2)
    def radius(r): return max(angle(middle(r), (y, x)) for x, y in r)
    def area(r): return (max(x for x, _ in r) - min(x for x, _ in r)) * (max(y for _, y in r) - min(y for _, y in r))
    big = {i: (middle(r), radius(r)) for i, r in enumerate(polys) if area(r) > 0.004 * area(main)}
    taken, reach = {polys.index(main)}, 1.6 * radius(main)
    while more := {i for i, (m, size) in big.items() if i not in taken and any(angle(m, big[k][0]) - size - (big[k][1] if k != polys.index(main) else 0) < reach for k in taken)}:
        taken |= more
    return tuple(sorted(taken))


def outline(isos: list[str]) -> list[tuple]:
    return [(y, x) for iso in isos for i in parts(iso) for x, y in countries()[iso]["polys"][i][0]]


def frame(isos: list[str]) -> dict:
    """The camera that shows these countries completely in the free area between the captions and the card."""
    points = outline(isos)
    lon0 = countries()[isos[0]]["lon"]
    lons = [(x - lon0 + 180) % 360 - 180 for _, x in points]
    lat, lon = (min(y for y, _ in points) + max(y for y, _ in points)) / 2, lon0 + (min(lons) + max(lons)) / 2
    for _ in range(4):  # centre what is seen, not the numbers of the box
        east, north = zip(*(seen(lat, lon, y, x) for y, x in points))
        lat, lon = lat + (max(north) + min(north)) / 2, lon + (max(east) + min(east)) / 2 / max(0.3, math.cos(math.radians(lat)))
    span = max((max(east) - min(east)) * 1.22, (max(north) - min(north)) * 2.15)
    return {"lat": lat, "lon": (lon + 180) % 360 - 180, "span": round(min(100, max(7, span)), 2)}


def seen(lat: float, lon: float, y: float, x: float) -> tuple[float, float]:
    """Degrees to the right and up on the picture, for a camera above lat, lon."""
    a, b, d = math.radians(lat), math.radians(y), math.radians(x - lon)
    return math.degrees(math.cos(b) * math.sin(d)), math.degrees(math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(d))


def country(iso: str, at: float) -> dict:
    c = countries()[iso]
    return {"iso": iso, "lat": c["lat"], "lon": c["lon"], "at": at, "radius": min(80, max(angle((c["lat"], c["lon"]), p) for p in outline([iso])))}


def when(word: str | None, words: list[dict], default: float) -> float:
    """The moment a word is said."""
    key = plain(word or "").split(" ")[0]
    return next((w["t"] for w in words if key and plain(w["w"]).startswith(key)), default)


def chunks(words: list[dict], end: float) -> list[dict]:
    """Groups of up to four words, like the reference: break at punctuation, at a pause, or when the line gets long."""
    out, line = [], []
    for i, w in enumerate(words):
        line.append(w)
        size = len(" ".join(x["w"] for x in line))
        after = len(words[i + 1]["w"]) if i + 1 < len(words) else 99
        if i + 1 == len(words) or re.search(r"[.,:;?!]$", w["w"]) or len(line) == 4 or size + 1 + after > 20:
            rest = []
            while i + 1 < len(words) and len(line) > 1 and not re.search(r"[.,:;?!]$", line[-1]["w"]) and line[-1]["w"].lower() in WEAK:
                rest.insert(0, line.pop())
            out.append({"start": line[0]["t"], "words": line, "end": (rest or words[i + 1:])[0]["t"] - 0.05 if i + 1 < len(words) else end + 0.1})
            line = rest
    for c in out:
        c["words"] = [w | {"w": w["w"].rstrip(".,:;")} for w in c["words"]]
    return out


def crop(box: list[float], dest: Path, limit: int = 3840) -> None:
    earth = Image.open(CACHE / "earth.jpg")
    k = earth.width / 360
    left, top, w, h = round((box[0] + 180) * k), round((90 - box[3]) * k), round((box[2] - box[0]) * k), round((box[3] - box[1]) * k)
    left %= earth.width
    out = Image.new("RGB", (w, h))
    for shift in (0, earth.width):
        part = earth.crop((max(0, left - shift), top, min(earth.width, left - shift + w), top + h)) if left - shift + w > 0 else None
        if part and part.width > 0:
            out.paste(part, (max(0, shift - left), 0))
    out.thumbnail((limit, limit))
    out.save(dest, quality=93)


def build(script: dict) -> dict:
    (WORK / "flags").mkdir(parents=True, exist_ok=True)
    fetch(EARTH, CACHE / "earth.jpg")
    voice, sounds, captions, credits = [], [], [], []
    clock = INTRO

    def say(text: str, red: list[str] = ()) -> dict:
        nonlocal clock
        samples, starts = audio.speak(text)
        voice.append((clock, samples))
        hot = {k for r in red for k in plain(r).split()}
        words = [{"w": w, "t": round(clock + s, 3), "em": bool(re.search(r"\d", w)) and False or plain(re.sub(r"['’]s\b", "", w)) in hot} for w, s in zip(text.split(), starts)]
        start, clock = clock, clock + len(samples) / audio.RATE
        return {"start": start, "end": clock, "words": words}

    hook = say(CHANNEL["hook"], ["24", "hours"])
    sounds += [(0.0, "whoosh"), (0.25, "boom"), (INTRO - 0.55, "whoosh"), (hook["end"] - 0.1, "thump")]
    sounds += [(INTRO + 0.05 + 0.19 * i, "tick") for i in range(int((hook["end"] - INTRO) / 0.19))]
    clock += 0.95
    stories, teaser = [], []
    for n, s in enumerate(script["stories"]):
        isos = s["countries"][:3]
        begin, beats = clock, []
        if n:
            sounds += [(begin - 0.85, "whoosh"), (begin + 0.2, "thump")]
        footage = clips(s.get("clips", []), WORK / "clips", n)
        pictures = footage + photos([*s.get("photos", []), *(b["focus"] for b in s["beats"] if not locate(b["focus"], isos)["country"]), capital(isos[0])], isos, WORK / "photos", n, script["used"], 0 if len(footage) > 1 or sum(c["frames"] for c in footage) >= 240 else 1 if footage else 2)
        credits += [f"{p['title']}: {p['full_credit']} {p['page']}" for p in pictures]
        for i, b in enumerate(s["beats"]):
            red = [*b.get("red", []), *(w for iso in isos for w in [countries()[iso]["name"]])]
            beats.append(b | say(b["text"], red))
            captions += chunks(beats[-1]["words"], beats[-1]["end"])
            clock += STORY_PAUSE if i == len(s["beats"]) - 1 else PAUSE
        if not pictures:  # never a card with only words
            pictures = [{"title": countries()[isos[0]]["name"], "credit": "", "src": f"/work/flags/{isos[0]}.png"}]
        if len(teaser) < 3:
            teaser.append({k: pictures[0].get(k, 0) for k in ("src", "frames")} | {"first": 0, "name": countries()[isos[0]]["name"], "at": round(INTRO + 0.25 + 0.5 * len(teaser), 2)})
            sounds.append((teaser[-1]["at"], "pop"))
        played: dict[str, int] = {}
        told = " ".join([s["headline"], *(b["text"] for b in s["beats"]), *(countries()[iso]["name"] for iso in isos)])
        faces, faces_shown = {p: f for p in s.get("people", [])[:2] if (f := portrait(p, told, WORK / "people"))}, []
        credits += [f["credit"] for f in faces.values()]
        two = False
        end, shown, out = beats[-1]["end"] + 0.05, {}, []
        for i, b in enumerate(beats):
            start, stop = b["start"], beats[i + 1]["start"] if i + 1 < len(beats) else end
            place = locate(b["focus"], isos) or locate(isos[0])
            here = place["iso"] if place["iso"] in isos else isos[0]
            pair = [here, *(x for x in isos if x != here)][:2]
            # A second flag only with that whole country in the picture, and then it stays.
            two = two or len(pair) == 2 and frame(pair)["span"] <= 75 and bool(b.get("claims") or frame(pair)["span"] < 3 * frame([here])["span"] and (b.get("zoom") == "wide" or any(plain(countries()[pair[1]]["name"]).split()[0] == plain(re.sub(r"['’]s\b", "", w["w"])) for w in b["words"])))
            cam = frame(pair if two else [here])
            cam["span"] *= 1 if i % 2 else 1.07  # a slow push from beat to beat
            labels = []
            for iso in isos:
                name = countries()[iso]["name"]
                if iso not in shown and (iso == here or two and iso in pair):
                    shown[iso] = max(start - 0.15, when(name, b["words"], start) - 0.2) if i or iso != isos[0] else start - 0.25
                area = outline([iso])
                if iso == here or two and iso in pair:  # above the middle of the country
                    middle = frame([iso])
                    labels.append({"text": name.upper(), "lat": max(y for y, _ in area) if iso == here else countries()[iso]["lat"], "lon": middle["lon"] if iso == here else countries()[iso]["lon"],
                                   "at": max(start, shown[iso] + 0.2), "dy": -40 if iso == here else 0, "min": 505 if b.get("claims") else 385})
            if not place["country"]:
                labels.append({"text": place["name"].upper(), "city": "bare" if b.get("props") else "pin", "lat": place["lat"], "lon": place["lon"], "at": max(start, when(b["focus"], b["words"], start + 0.5)), "dy": 52 if b.get("props") else 0, "min": 0})
            props = []
            for p in b.get("props", []):
                spot = locate(p.get("place") or b["focus"], isos) or place
                item = {k: p[k] for k in ("type", "count", "heading", "size", "keep") if k in p}
                item |= {"at": max(start + 0.35, when(p.get("on"), b["words"], start + 0.5) - 0.1)}
                item["pos"] = [spot["lat"] + p.get("dlat", 0), spot["lon"] + p.get("dlon", 0)]
                if p["type"] in ("route", "strike"):
                    source = locate(p.get("from", ""), isos) or locate(isos[-1])
                    if angle((source["lat"], source["lon"]), item["pos"]) < 0.3:
                        continue
                    item |= {"from": [source["lat"], source["lon"]], "to": item["pos"]}
                deaths = re.search(r"\b(dead|died|dies|deaths?|kill(s|ed|ing)?)\b", b["text"], re.I)  # no thunder under the dead
                if (sound := SOUNDS.get(p["type"])) and not deaths:
                    sounds.append((item["at"], sound))
                if p["type"] == "strike" and not deaths:
                    sounds.append((item["at"] + 0.75, "boom"))
                props.append(item)
            cards = []
            if b.get("claims"):
                cards.append({"kind": "claims", "sides": b["claims"], "start": start + 0.5, "end": stop - 0.05})
            pic, more = pictures[i % len(pictures)], i + 1 < len(beats)
            card = {"kind": "news", "title": pic["title"], "credit": pic["credit"], "by": f"{pic.get('full_credit', '')} {pic.get('page', '')}".strip(), "src": pic["src"], "pan": 1 - 2 * (i % 2), "start": start + (0.02 if i else 0.3), "end": stop + 0.5 if more else stop - 0.05,  # stays until the next picture covers it
                    "headline": s.get("strap") or s["headline"], "source": s["source"], "lead": i == 0}
            if pic.get("frames"):  # a clip that comes back goes on where it stopped
                card |= {"frames": pic["frames"], "first": played.get(pic["src"], 0)}
                played[pic["src"]] = card["first"] + round((stop - card["start"]) * 30)
            if st := b.get("stat"):
                at = max(start + 0.4, when(st.get("on") or f"{st['value']:,}", b["words"], start + 0.4) - 0.15)
                card["stat"] = {"pre": "", "post": ""} | st | {"at": at, "until": stop}
                sounds.append((at, "thump"))
            for face in list(faces):  # pops up when the name is said, once in the story
                name = next((w for w in reversed(plain(face).split()) if len(w) > 2 and any(plain(re.sub(r"['’]s\b", "", x["w"])).split()[-1:] == [w] for x in b["words"])), None)
                if name:
                    at = min(stop - 1, max(start + 0.35, next(x["t"] for x in b["words"] if plain(re.sub(r"['’]s\b", "", x["w"])).split()[-1:] == [name]) - 0.05))
                    cards.append({"kind": "face", "start": at, "end": stop - 0.05 if stop - at > 2 or i + 1 == len(beats) else beats[i + 1]["end"], "side": len(faces_shown) % 2} | faces.pop(face))
                    faces_shown.append(face)
                    sounds.append((at, "pop"))
            cards.append(card)
            sounds.append((card["start"], "pop"))
            out.append({"start": start, "end": stop, "cam": cam, "labels": labels, "props": props, "cards": cards})
        for iso in isos:
            shown.setdefault(iso, None)
        cam = out[0]["cam"]
        mid = (cam["lat"], cam["lon"])
        half = min(66, max(21, *(b["cam"]["span"] * 1.0 + angle(mid, (b["cam"]["lat"], b["cam"]["lon"])) for b in out)))
        wide = min(120, half / math.cos(math.radians(min(70, abs(mid[0])))))
        south, north = max(-89.9, mid[0] - half * 1.1), min(89.9, mid[0] + half * 1.1)
        box = [round(v, 3) for v in (mid[1] - wide, south, mid[1] + wide, north)]
        crop(box, WORK / f"patch{n}.jpg")
        stories.append({"start": begin, "end": end, "countries": [country(iso, shown[iso]) for iso in isos if shown[iso] is not None], "patch": {"src": f"/work/patch{n}.jpg", "box": box}, "beats": out})
    outro = say(CHANNEL["outro"])
    sounds += [(outro["start"] - 0.5, "whoosh"), (outro["end"] + 0.1, "pop")]
    seconds = round(clock + 1.3, 2)
    for iso in {c["iso"] for s in stories for c in s["countries"]}:
        fetch(FLAG.format(iso.lower()), WORK / "flags" / f"{iso}.png")
    (WORK / "countries.json").write_text(json.dumps({iso: c["polys"] for iso, c in countries().items()}))
    earth = WORK / "earth.jpg"
    if not earth.exists():
        crop([-180, -90, 180, 90], earth, 8192)
    audio.mix(voice, sounds, seconds, WORK / "audio.wav")
    plan = {"fps": 30, "duration": seconds, "theme": CHANNEL["theme"], "intro": INTRO, "date": script["date"], "hook": hook, "teaser": teaser, "outro": outro, "captions": captions, "stories": stories,
            "parts": {c["iso"]: parts(c["iso"]) for x in stories for c in x["countries"]}}
    (WORK / "plan.json").write_text(json.dumps(plan))
    sources = [f"- {s['headline']} ({s['source']}) {s['url']}" for s in script["stories"]]
    title = ""
    for s in script["stories"]:  # as many headlines as fit in the 100 characters YouTube allows
        more = ", ".join(filter(None, [title, s.get("strap") or s["headline"]]))
        title = more if len(more) <= 74 else title
    (WORK / "description.md").write_text("\n".join([f"**Title:** {title or 'World news'} | {CHANNEL['name']} #shorts", "", f"{CHANNEL['name']}, {script['date']}", "", "Sources:", *sources, "", "Pictures:", *(f"- {c}" for c in credits), "",
        "Map: NASA Blue Marble, Natural Earth. Voice: Kokoro (synthetic). Pictures are file photos unless the title says otherwise."]))
    return plan


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("script", type=Path)
    a = args.parse_args()
    data = json.loads(a.script.read_text())
    data.setdefault("date", date.today().strftime("%d %b %Y").upper())
    data["used"] = set()
    Image.MAX_IMAGE_PIXELS = None
    plan = build(data)
    print(f"{plan['duration']} s, {len(plan['stories'])} stories")
