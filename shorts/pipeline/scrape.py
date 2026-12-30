"""World news of the last 24 hours, grouped into stories and ranked by how many newsrooms carry them."""
import calendar
import json
import math
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.robotparser import RobotFileParser
from urllib.parse import urlsplit

import feedparser
import requests
import trafilatura

from .common import ROOT, WORK, countries, http, plain

HOURS, STORIES = 24, 24
STOP = set("the a an of in on at to for and or with after over from by as is are was were be has have had its his her their it that this who what why how says say said new more than first amid into out up not but us un will could would about people news year years day days live".split())
# Explainers, opinion and sport are not "what happened". Old wars get no bonus, only fresh coverage does.
SKIP = re.compile(r"\b(quiz|opinion|podcast|explained|fact check|photos|pictures|in maps|key moments|what we know|who is|cup final|review|recipe|appeal|mapped|live updates|tributes)\b|^(why|how|what|will|can)\b|\?$", re.I)


def read(source: dict) -> list[dict]:
    try:
        r = http.get(source["url"], timeout=25)
        r.raise_for_status()
    except requests.RequestException as e:
        print(f"{source['name']}: {e}")
        return []
    out = []
    for e in feedparser.parse(r.content).entries:
        stamp = e.get("published_parsed") or e.get("updated_parsed")
        age = (time.time() - calendar.timegm(stamp)) / 3600 if stamp else 999
        title = unescape(re.sub(r"<[^>]+>", "", e.get("title", ""))).strip()
        if -1 < age <= HOURS and title and not SKIP.search(title):
            summary = unescape(re.sub(r"<[^>]+>", " ", e.get("summary", "")))
            out.append({"source": source["name"], "title": title, "url": e.link, "age": round(age, 1), "summary": re.sub(r"\s+", " ", summary).strip()[:600]})
    return out


def tokens(item: dict) -> Counter:
    words = plain(item["title"] + " " + item["title"] + " " + item["summary"][:220]).split()
    return Counter(w[:7] for w in words if w not in STOP and len(w) > 2)


def cluster(items: list[dict]) -> list[list[dict]]:
    vectors = [tokens(i) for i in items]
    spread = Counter(w for v in vectors for w in v)
    weigh = [{w: c * math.log(1 + len(items) / spread[w]) for w, c in v.items()} for v in vectors]
    size = [math.sqrt(sum(x * x for x in v.values())) or 1 for v in weigh]
    groups: list[list[int]] = []
    for i in sorted(range(len(items)), key=lambda i: items[i]["age"]):
        def near(j): return sum(x * weigh[j].get(w, 0) for w, x in weigh[i].items()) / size[i] / size[j]
        best = max(groups, key=lambda g: sum(map(near, g)) / len(g), default=None)
        if best and sum(map(near, best)) / len(best) > 0.2:
            best.append(i)
        else:
            groups.append([i])
    return [[items[i] for i in g] for g in groups]


def allowed(url: str) -> bool:
    p = urlsplit(url)
    robots = RobotFileParser()
    try:
        r = http.get(f"{p.scheme}://{p.netloc}/robots.txt", timeout=10)
        robots.parse(r.text.splitlines() if r.ok else [])
        return robots.can_fetch(http.headers["User-Agent"], url)
    except requests.RequestException:
        return False


def article(item: dict) -> str:
    """The article text, or the feed summary if the site does not want bots."""
    try:
        if allowed(item["url"]) and (r := http.get(item["url"], timeout=25)).ok:
            text = (trafilatura.extract(r.text, include_comments=False) or "")[:3500]
            said, wanted = f" {plain(text)}", {w for w in plain(item["title"]).split() if len(w) > 3 and w not in STOP}
            return text if sum(f" {w[:5]}" in said for w in wanted) * 2 >= len(wanted) else ""  # not a cookie or browser notice
    except requests.RequestException as e:
        print(f"{item['url']}: {e}")
    return ""


def on_map(group: list[dict]) -> int:
    text = f" {plain(' '.join(i['title'] + ' ' + i['summary'] for i in group))} "
    return sum(any(f" {n} " in text for n in c["names"] if len(n) > 2) for c in countries().values())


def newest(group: list[dict]) -> list[dict]:
    """The latest article of each newsroom, newest first: a toll or an arrest changes within hours."""
    return sorted({i["source"]: i for i in sorted(group, key=lambda i: -i["age"])}.values(), key=lambda i: i["age"])


def main() -> None:
    sources = json.loads((ROOT / "sources.json").read_text())
    with ThreadPoolExecutor(8) as pool:
        items = [i for found in pool.map(read, sources) for i in found]
        if len({i["source"] for i in items}) < 3:
            raise SystemExit("fewer than 3 news sources answered, not enough to compare")
        groups = cluster(items)

        def score(g: list[dict]) -> float:
            return 2.5 * len({i["source"] for i in g}) + 0.4 * len(g) - 0.04 * min(i["age"] for i in g) - (3 if not on_map(g) else 0)
        top = sorted(groups, key=score, reverse=True)[:STORIES]
        out = []
        for g in top:
            unique = newest(g)[:4]
            for i, text in zip(unique, pool.map(article, unique)):
                i["text"] = text
            out.append({"newsrooms": len({i["source"] for i in g}), "items": unique})
    WORK.mkdir(exist_ok=True)
    (WORK / "news.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    for s in out:
        print(s["newsrooms"], s["items"][0]["title"], [len(i["text"]) for i in s["items"]])


if __name__ == "__main__":
    main()
