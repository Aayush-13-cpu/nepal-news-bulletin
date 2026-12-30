"""The day's news posts, from the same stories and pictures as the video: work/posts.json for engine/post.html, and the captions to paste.

python -m pipeline.posts stories/x.json      after pipeline.build
"""
import json
import re
import sys
from pathlib import Path

from .common import CHANNEL, FLAG, ROOT, WORK, countries, fetch, plain

MOST, NUMBERS = 10, 2


def picture(card: dict) -> dict:
    """A clip gives its best frame in full size."""
    src = card["src"] + "/still.jpg" if card.get("frames") else card["src"]
    return {"src": src, "credit": card["credit"], "by": card["by"]}


def amount(stat: dict) -> str:
    return f"{stat['prefix']}{stat['value']:,.{stat['decimals']}f}{stat['suffix']}"


def hot(title: str, story: dict) -> list[str]:
    """The words of the headline in a red box: a number, else the longest word that is red in the video too."""
    red = {k for b in story["beats"] for r in b.get("red", []) for k in plain(r).split()}
    words = title.split()
    return [w for w in words if re.search(r"\d", w)][:1] or sorted((w for w in words if plain(w) in red), key=len)[-1:]


def where(title: str, isos: list[str]) -> list[str]:
    """The one or two countries of a story, in the order the headline names them."""
    said = f" {plain(title)} "
    return sorted(isos, key=lambda i: min((said.find(f" {n} ") for n in countries()[i]["names"] if f" {n} " in said), default=999))[:2]


def posts(plan: dict, script: dict) -> list[dict]:
    """A cover, one post for each story, and the biggest numbers. Four stories, the least a video has, still make five."""
    out, extra = [], []
    for s, made in zip(script["stories"], plan["stories"]):
        cards = [c for b in made["beats"] for c in b["cards"]]
        pictures = list({c["src"]: picture(c) for c in cards if c["kind"] == "news"}.values())
        title = re.sub(r"\s+([:;,.?!])", r"\1", s.get("strap") or s["headline"])
        isos = where(title, s["countries"][:3])
        names = [countries()[i]["name"] for i in isos]
        post = {"kind": "story", "title": title, "hot": hot(title, s), "text": s["beats"][0]["text"], "places": [{"name": n, "flag": f"/work/flags/{i}.png"} for n, i in zip(names, isos)], "source": s["source"],
                "face": next(({"src": c["src"], "name": c["name"]} for c in cards if c["kind"] == "face"), None), **pictures[0],
                "caption": "\n\n".join([title, " ".join(b["text"] for b in s["beats"]), f"Source: {s['source']} {s['url']}"]), "tags": names}
        out.append(post)
        if b := next((b for b in s["beats"] if b.get("stat") and b["stat"]["value"] >= 10), None):
            extra.append(post | pictures[-1] | {"kind": "number", "number": amount(b["stat"]), "text": b["text"], "face": None,
                                                "caption": f"{b['text']}\n\nSource: {s['source']} {s['url']}"})
    cover = {"kind": "cover", "stories": [{"title": p["title"], "flag": p["places"][0]["flag"]} for p in out], "pictures": [p["src"] for p in out[:3]], "credit": " + ".join(re.sub(r" · \d\d [A-Z]{3}$", "", p["credit"]) for p in out[:3]), "by": "; ".join(p["by"] for p in out[:3] if p["by"]),
             "caption": "\n".join(["The world in 24 hours:", "", *(f"{i}. {p['title']}" for i, p in enumerate(out, 1))]), "tags": list(dict.fromkeys(p["tags"][0] for p in out[:3]))}
    made = [cover, *out, *extra[:NUMBERS]][:MOST]
    return [p | {"file": f"post-{i:02d}-{p['kind']}.jpg"} for i, p in enumerate(made, 1)]


def caption(post: dict) -> str:
    tags = " ".join("#" + re.sub(r"\W", "", t) for t in [CHANNEL["name"], *post["tags"], "WorldNews", "News"])
    return "\n\n".join(filter(None, [post["caption"], f"Picture: {post['by']}" if post["by"] else "", f"Watch the full video on our channel and follow {CHANNEL['name']}.", tags]))


if __name__ == "__main__":
    plan, script = json.loads((WORK / "plan.json").read_text()), json.loads(Path(sys.argv[1]).read_text())
    made = posts(plan, script)
    for p in made:
        for place in p.get("places", []):  # the video fetches only the flags that it shows
            flag = ROOT / place["flag"].lstrip("/")
            fetch(FLAG.format(flag.stem.lower()), flag)
        for src in p.get("pictures") or [p["src"]]:
            if not (ROOT / src.lstrip("/")).is_file():
                raise SystemExit(f"{p['file']}: the picture {src} is missing")
    (WORK / "posts.json").write_text(json.dumps({"theme": CHANNEL["theme"], "date": plan["date"], "posts": made}, ensure_ascii=False))
    (WORK / "post-captions.txt").write_text("\n\n\n".join(f"===== {p['file']} =====\n\n{caption(p)}" for p in made) + "\n")
    print(len(made), "posts")
