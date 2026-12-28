#!/usr/bin/env python3
"""Last-24h international and Nepal news scraper and asset harvester (Phase 1).

news_24h.py <output_dossier_dir> [--hours 24] [--max-clips 8]

feeds -> strict NPT window -> URL + headline (rapidfuzz) clustering -> 8 buckets -> top stories ->
article text (trafilatura / newspaper4k over fetch_engine), lead images, official PDFs (Preeti/OCR), B-roll clips.
Writes facts/breaking_24h_segmented.json plus images/, documents/, clips/ manifests that Phase 2 reads as-is.
All downloads go through the shared scripts/fetch_engine.py and scripts/media_harvester.py.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # news_24h/
PROJECT = HERE.parent
_VENV_PY = PROJECT / ".venv/bin/python"
if __name__ == "__main__" and sys.prefix == sys.base_prefix and _VENV_PY.exists():
    os.execv(_VENV_PY, [str(_VENV_PY), *sys.argv])   # feedparser/trafilatura/rapidfuzz live in the project venv
sys.path.insert(0, str(PROJECT / "scripts"))

import argparse
import calendar
import html as htmllib
import io
import json
import math
import re
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import quote_plus, urljoin, urlparse

import feedparser
import trafilatura
from rapidfuzz import fuzz, process

from audit_logger import log
from verify_dossier import VICTIMS
import fetch_engine
import media_harvester as mh
import source_harvester as sh

NPT = timezone(timedelta(hours=5, minutes=45))
SCHEMA_PATH = HERE / "sources/segments_schema.json"
FEEDS_PATH = HERE / "sources/feeds_24h.json"
WORKERS = 8
SIMILARITY = 80                  # rapidfuzz token_sort_ratio threshold for "same story"
CONTAINED, CONTAINED_MIN_WORDS = 95, 5   # token_set_ratio: one headline (>= 5 shared words) inside the other is the same report
REPEAT_DAYS = 3                  # a story covered in any of the previous N daily dossiers is not run again
MIN_TEXT_CHARS = 300
IMG_TARGET_W, IMG_FLOOR_W = 600, 400
CLIP_START, CLIP_END = "5", "35"   # fallback window when no subtitle cue names the story
CLIP_STORIES_PER_BUCKET = 8   # clip attempts per bucket: its top stories
CLIPS_PER_STORY = 2           # one per story beat
SOCIAL_START, SOCIAL_END = "1", "26"   # short social videos start on the action
MIN_NAMES, MIN_NAME_WEIGHT = 2, 9.0    # names a video must share with its story, and how rare they must be today (sum of idf)
COMMON_TITLES = 4             # a token in this many of the run's headlines is an ordinary word, not a name
PDF_CATEGORY = "cat_3_money_corruption_and_corporate"   # registry category that approves nrb.org.np; *.gov.np is approved everywhere
PUNCT = re.compile(r"[\"'‘’“”!?,.:;()\[\]{}|।॥–—\-/]+")
YOUTUBE_ID = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=|shorts/)|youtu\.be/)([\w-]{11})")
SOCIAL_VIDEO = re.compile(r"https?://(?:www\.)?(?:(?:twitter|x)\.com/\w+/status/\d+|tiktok\.com/@[\w.]+/video/\d+|instagram\.com/reel/[\w-]+"
                          r"|facebook\.com/(?:reel/\d+|watch/?\?v=\d+|[\w.]+/videos/\d+)|bsky\.app/profile/[\w.:-]+/post/\w+)")
PDF_HREF = re.compile(r"""href=["']([^"'#?]+\.pdf)(?:[?#][^"']*)?["']""", re.I)
# Page titles that are never a reportable story (quote pages, AP photo slugs, live score centres, horoscopes); each one cost a bucket slot the desk had to write off
# Anchored to the exact page-title shapes seen, so stories *about* stock prices, score centres or horoscopes still pass.
NOT_NEWS = re.compile(r"\| stock price & latest news$|^aptopix\b|\bscore cent(?:re|er) - live\b|(?:साप्ताहिक|आजको|दैनिक|मासिक|वार्षिक) राशिफल\s*$", re.I)
# The article page's own publish time: a feed's date can be an *updated* stamp on an old article, so this is the strict 24h gate.
_TAG = r"""(?:property|name|itemprop)=["'](?:article:published_time|og:published_time|datePublished)["']"""
PAGE_DATE = [re.compile(_TAG + r"""[^>]*?content=["']([^"']+)""", re.I), re.compile(r"""content=["']([^"']+)["'][^>]*?""" + _TAG, re.I),
             re.compile(r""""datePublished"\s*:\s*"([^"]+)\"""")]
STAGE = "news_24h"
SOCIAL_PER_BUCKET = 5
ARCHIVE = re.compile(r"(?:\bfile footage\b|\barchive\b|फाइल)", re.I)
NAME_STOP = {"road", "accident", "crash", "vehicle", "bus", "kills", "three", "news", "today", "the", "and", "for", "with", "सडक", "दुर्घटना", "समाचार", "आज", "भएको", "मृत्यु", "भए"}


# ---------- feeds ----------

def feed_url(feed, templates):
    return feed.get("url") or templates[feed["lang"]].format(q=quote_plus(feed["q"]))


def strip_html(value):
    return " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", value or "")).split())


def to_item(entry, feed):
    """One feed entry -> item dict, or None when it carries no date (fail-closed: undated items cannot prove recency)."""
    stamp = entry.get("published_parsed") or entry.get("updated_parsed")
    if not stamp or not entry.get("link") or not entry.get("title"):
        return None
    title, outlet = strip_html(entry["title"]), feed["name"]
    if feed["kind"] == "google_news":
        outlet = (entry.get("source") or {}).get("title") or outlet
        title = title.removesuffix(f" - {outlet}").strip()
    return {"title": title, "url": entry["link"], "outlet": outlet, "feed_id": feed["id"], "kind": feed["kind"],
            "tier": feed["tier"], "lang": feed["lang"], "segment_hint": feed["segment"], "scope_hint": feed["scope"],
            "clip_ok": feed.get("clip_ok", False),
            "summary": strip_html(entry.get("summary"))[:600],
            "published": datetime.fromtimestamp(calendar.timegm(stamp), timezone.utc).astimezone(NPT)}


def bluesky_entries(body, actor):
    """Bluesky getAuthorFeed JSON -> feedparser-shaped entries (title, link, summary, published_parsed) so to_item works unchanged."""
    entries = []
    for row in json.loads(body).get("feed", []):
        post = row["post"]
        text, created = post["record"].get("text", "").strip(), post["record"].get("createdAt")
        if not text or not created:
            continue
        stamp = datetime.fromisoformat(created.replace("Z", "+00:00"))
        entries.append({"title": text.splitlines()[0][:200], "summary": text, "published_parsed": time.gmtime(stamp.timestamp()),
                        "link": f"https://bsky.app/profile/{actor}/post/{post['uri'].rsplit('/', 1)[-1]}"})
    return entries


def tiktok_entries(rows):
    """yt-dlp account listing -> feedparser-shaped entries; the caption is the title."""
    return [{"title": r["title"], "link": r["url"], "published_parsed": time.gmtime(r["timestamp"])} for r in rows if r["timestamp"]]


def poll(feed, templates, dossier):
    if feed["kind"] == "tiktok":
        try:
            return feed, tiktok_entries(mh.listing(feed["url"])), None
        except Exception as exc:
            return feed, [], f"{type(exc).__name__}: {exc}"
    if feed["kind"] == "bluesky":  # documented public AppView endpoint; search needs a login, author feeds do not
        url = f"https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor={feed['actor']}&limit=50&filter=posts_no_replies"
    else:
        url = feed_url(feed, templates)
    try:
        fetched = fetch_engine.fetch(url, dossier, wayback_fallback=False)  # an archived feed is not "last 24h"
        if feed["kind"] == "bluesky":
            return feed, bluesky_entries(fetched["content"], feed["actor"]), None
        parsed = feedparser.parse(fetched["content"])
        if parsed.bozo and not parsed.entries:
            raise fetch_engine.FetchError(f"unparseable feed: {parsed.bozo_exception}")
        return feed, parsed.entries, None
    except Exception as exc:  # one dead feed must never stop the run
        return feed, [], f"{type(exc).__name__}: {exc}"


# ---------- classify & cluster ----------

# a Nepali keyword counts only as a whole word plus case endings: "खेल" must not match खेलिरहेको (gambling), "सुन" not सुन्तला
NE_ENDINGS = r"\u094d?(?:हरू|हरु)?(?:को|का|की|मा|ले|लाई|बाट|सँग|संग|देखि|सम्म|भन्दा|द्वारा|पछि|अघि|भित्र|तर्फ|प्रति|माथि|बीच|विरुद्ध|कै|नै|मै)*"


def compile_schema(schema):
    rx = lambda words: re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b") if words else None
    ne_rx = lambda words: re.compile(r"(?<![\u0900-\u097f])(" + "|".join(re.escape(w) for w in words) + ")" + NE_ENDINGS + r"(?![\u0900-\u097f])") if words else None
    return {"segments": {name: (ne_rx(seg["keywords_ne"]), rx(seg["keywords_en"])) for name, seg in schema["segments"].items()},
            "order": schema["segment_order"], "national": schema["national_markers"], "foreign": schema["foreign_markers"]}


def hits(text, ne_rx, en_rx):
    return sum(len(set(r.findall(text))) for r in (ne_rx, en_rx) if r)


def classify(item, rules):
    """-> (segment, scope) or (None, None) when no segment keyword matches an 'auto' feed item."""
    text = f"{item['title']} {item['summary']}".lower()
    segment = item["segment_hint"]
    if segment == "auto":
        # a tie goes to sports: bank/brand names are often sponsors in sports titles ("Zenith Bank schools football")
        scores = [(hits(text, *rules["segments"][name]), name == "sports", -i, name) for i, name in enumerate(rules["order"])]
        best = max(scores)
        segment = best[3] if best[0] > 0 else None
    scope = item["scope_hint"]
    if scope == "auto":
        if any(m in text for m in rules["national"]):
            scope = "national"
        elif any(m in text for m in rules["foreign"]):
            scope = "international"
        else:
            scope = "national" if item["lang"] == "ne" else "international"
    elif scope == "national" and item.get("kind") == "google_news" and item["lang"] == "en" and not any(m in text for m in rules["national"]):
        scope = "international"   # a "Nepal" query also returns foreign items (pib.gov.in, BJP livestreams) that never name Nepal
    return (segment, scope) if segment else (None, None)


def normalize(title):
    return " ".join(PUNCT.sub(" ", title.lower()).split())


def named_tokens(text, common=frozenset()):
    """Distinctive tokens standing in for names: generic incident words and words in many of today's headlines
    (\u0917\u0930\u0947\u0915\u094b, \u092a\u0928\u093f, \u0938\u0930\u0915\u093e\u0930 ...) cannot prove that two texts are about the same event."""
    return {t for t in re.findall(r"[A-Za-z]{3,}|[\u0900-\u097f]{3,}|\d{2,}", normalize(text)) if t not in NAME_STOP and t not in common}


def common_tokens(titles):
    """Tokens in COMMON_TITLES or more of the run's headlines: ordinary words, not names."""
    counts = Counter(t for title in titles for t in named_tokens(title))
    return frozenset(t for t, n in counts.items() if n >= COMMON_TITLES)


def proper_names(text):
    """Words the running text always capitalises, also inside a sentence: names, not ordinary words."""
    inside = set(re.findall(r"(?<=[a-z,;] )[A-Z][A-Za-z'’]{2,}", text))
    lower = set(re.findall(r"\b[a-z]{3,}\b", text))
    return {re.sub(r"['’]s?$", "", w).lower() for w in inside if w.lower() not in lower}


def match_videos(stories, videos):
    """-> {story_id: [(weight, video, shared names)]}, best first; each video goes only to the story it fits best."""
    texts = {s["story_id"]: f"{s['headline']} {s['headline']}. {s.get('text_excerpt', '')}" for s in stories}
    names = {sid: proper_names(t) for sid, t in texts.items()}
    words = [set(normalize(f"{v['title']} {v['summary']}").split()) for v in videos]
    seen = Counter(w for ws in words for w in ws)
    out = {sid: [] for sid in texts}
    for video, ws in zip(videos, words):
        def fit(sid):
            shared = names[sid] & ws
            return sum(math.log((len(videos) + 1) / seen[w]) for w in shared), sorted(shared)
        sid = max(names, key=lambda s: fit(s)[0], default=None)
        if sid is not None:
            weight, shared = fit(sid)
            if len(shared) >= MIN_NAMES and weight >= MIN_NAME_WEIGHT:
                out[sid].append((round(weight, 1), video, shared))
    return {sid: sorted(rows, key=lambda r: -r[0]) for sid, rows in out.items()}


def transcript_text(paths):
    return " ".join(re.sub(r"^\d\d:\d\d:\d\d[.,]\d+.*$|^\d+$|^WEBVTT.*$", " ", p.read_text(encoding="utf-8", errors="replace"), flags=re.M) for p in paths)


def transcript_window(paths, names):
    """First named-token subtitle cue, centred in a <=30 second window; fallback is specified window."""
    for path in paths:
        body = path.read_text(encoding="utf-8", errors="replace")
        for cue in re.finditer(r"(\d\d):(\d\d):(\d\d)[.,]\d+\s+-->\s+(\d\d):(\d\d):(\d\d)[.,]\d+[^\n]*\n([^\n]+)", body):
            if named_tokens(cue.group(7)) & names:
                at = int(cue.group(1))*3600 + int(cue.group(2))*60 + int(cue.group(3))
                return f"{max(0, at - 15)}:{min(max(0, at - 15) + 30, at + 15)}"
    return CLIP_START + ":" + CLIP_END


def cluster(items):
    """Same canonical URL or headline similarity >= SIMILARITY to any member -> one cluster. token_sort (not token_set) so short headlines don't swallow long ones."""
    clusters, titles, owners, by_url = [], [], [], {}
    for item in sorted(items, key=lambda i: i["published"], reverse=True):
        key, title = sh.canonical_url(item["url"]), normalize(item["title"])
        index = by_url.get(key)
        if index is None and titles:
            match = process.extractOne(title, titles, scorer=fuzz.token_sort_ratio, score_cutoff=SIMILARITY)
            index = owners[match[2]] if match else None
        if index is None:
            clusters.append([])
            index = len(clusters) - 1
        clusters[index].append(item)
        titles.append(title)
        owners.append(index)
        by_url[key] = index
    return clusters


def fingerprint(title, urls):
    return {"headline": title, "title": normalize(title), "urls": {sh.canonical_url(u) for u in urls if u}}


def cluster_fingerprint(members):
    lead = primary(members)
    return fingerprint(lead["title"], [m["url"] for m in members])


def repeat_of(fp, seen):
    """-> the earlier story this one repeats: a shared URL, a near-identical headline, or one headline contained in the other.
    Deliberately literal: "same event, other words" is judged by the news desk, which reads the previous days' scripts
    (word-overlap rules merged different stories such as "Why is SentinelOne / PagerDuty stock surging today?")."""
    for old in seen:
        if fp["urls"] & old["urls"] or fuzz.token_sort_ratio(fp["title"], old["title"]) >= SIMILARITY or \
                fuzz.token_set_ratio(fp["title"], old["title"]) >= CONTAINED and \
                len(set(fp["title"].split()) & set(old["title"].split())) >= CONTAINED_MIN_WORDS:
            return old
    return None


def merge_repeats(clusters):
    """Same day: clusters that repeat each other (see repeat_of) become one story; every outlet still counts for velocity."""
    kept, prints = [], []
    for members in sorted(clusters, key=len, reverse=True):
        fp = cluster_fingerprint(members)
        old = repeat_of(fp, prints)
        if old is None:
            fp["index"] = len(kept)
            kept.append(list(members))
            prints.append(fp)
        else:
            kept[old["index"]].extend(members)
            old["urls"] |= fp["urls"]
    return kept


def previous_coverage(dossier, days):
    """Fingerprints of every story in the daily dossiers of the previous `days` days (siblings named daily-YYYY-MM-DD)."""
    match = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)
    if not match:
        return []
    today, seen = datetime.strptime(match.group(0), "%Y-%m-%d").date(), []
    for prev in dossier.parent.glob("daily-*"):
        found = re.search(r"\d{4}-\d{2}-\d{2}", prev.name)
        facts = prev / "facts/breaking_24h_segmented.json"
        # names sort by date then edition (-am < -pm), so an earlier name is earlier coverage, the same day's morning included
        if not found or prev.name >= dossier.name or (today - datetime.strptime(found.group(0), "%Y-%m-%d").date()).days > days or not facts.is_file():
            continue
        for bucket in json.loads(facts.read_text(encoding="utf-8")).get("buckets", []):
            for story in bucket.get("stories", []):
                fp = fingerprint(story["headline"], [story["url"], *(r["url"] for r in story.get("related", []))])
                seen.append({**fp, "day": prev.name})
    return seen


def primary(members):
    """Best member to read: a real article URL (not a Google News redirect), lowest tier, newest."""
    return min(members, key=lambda i: (i["kind"] == "google_news", i["tier"], -i["published"].timestamp()))


def news_value(story, now):
    """Running-order score for an international audience: coverage and official sources (velocity) and freshness;
    single-source wire copy ranks lower. The desk leads with the highest score whatever its segment."""
    age_h = (now - datetime.fromisoformat(story["published_npt"])).total_seconds() / 3600
    return (story["velocity_score"] + (age_h < 6) - story["single_source_tier3"]
            - 2 * (not story.get("text_file"))                        # headline only: the desk cannot write it truthfully
            - 2 * story["headline"].rstrip().endswith("?"))           # question headlines are mostly teasers, not news


def velocity(members):
    outlets = {m["outlet"].strip().lower() for m in members}
    return len(outlets) + 3 * any(m["tier"] == 1 for m in members) + any(m["tier"] == 2 for m in members), sorted({m["outlet"] for m in members})


# ---------- enrichment ----------

def is_official(url):
    host = (urlparse(url).hostname or "").lower()
    return fetch_engine.is_gov_np(url) or host == "nrb.org.np" or host.endswith(".nrb.org.np")


def extract(url, html):
    text, via, top_image = trafilatura.extract(html, url=url, favor_precision=True) or "", "trafilatura", ""
    try:
        from newspaper import Article
        article = Article(url)
        article.download(input_html=html)
        article.parse()
        top_image = article.top_image or ""
        if len(text) < MIN_TEXT_CHARS and len(article.text or "") > len(text):
            text, via = article.text, "newspaper4k"
    except Exception:  # newspaper4k is the fallback; trafilatura's result stands
        pass
    meta = trafilatura.extract_metadata(html, default_url=url)
    images = [urljoin(url, u) for u in (getattr(meta, "image", None), top_image) if u]
    return text.strip(), via, images


def page_published(html):
    """-> the page's first publish time with a clock time (head meta, then JSON-LD); None when absent or date-only."""
    for rx in PAGE_DATE:
        for raw in rx.findall(html):
            raw = raw.strip()
            try:
                stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if len(raw) <= 10:   # date only: cannot place it inside a 24h window
                continue
            # no offset (e.g. Ratopati JSON-LD): read it as UTC-12, its latest possible instant, so it is only "stale" in every zone
            return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone(timedelta(hours=-12)))
    return None


def image_size(data):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as img:
        img.verify()  # rejects truncated/broken thumbnails
    with Image.open(io.BytesIO(data)) as img:
        return img.size


def harvest_image(dossier, story, candidates):
    best = None
    for url in dict.fromkeys(candidates):
        try:
            fetched = fetch_engine.fetch(url, dossier, wayback_fallback=False)
            if not fetched["content_type"].startswith("image/"):
                continue
            width, height = image_size(fetched["content"])
        except Exception:  # broken or undecodable image: try the next candidate
            continue
        if width >= IMG_FLOOR_W and (best is None or width > best[1]):
            best = (url, width, height, fetched)
        if width >= IMG_TARGET_W:
            break
    if not best:
        return None
    url, width, height, fetched = best
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "img"
        path.write_bytes(fetched["content"])
        row = mh.store_image(dossier, path, mh.suffix_for(fetched["final_url"], fetched["content_type"]), source_url=url,
                             wayback_url=fetched["wayback_url"], source_type="lead_image", fetched_via=fetched["fetched_via"],
                             width=width, height=height, story_id=story["story_id"], article_url=story["url"])
    return row["img_id"]


def enrich(dossier, story, members, cutoff=None):
    """Text, lead image, official PDF links and embedded videos for one story. Never raises.
    A story whose read article page says it was published before `cutoff` gets `_stale` and no assets."""
    started = time.monotonic()
    text, via, images, pdfs, videos, read_url, read_published = "", "", [], [], [], "", None
    for member in [m for m in members if m["kind"] != "google_news"][:3]:
        url = member["url"]
        try:
            fetched = fetch_engine.fetch(url, dossier)
        except Exception as exc:
            log(dossier, STAGE, "WARNING", f"Fetch article {url}", str(exc)[:500], "Next corroborating outlet was tried")
            continue
        if fetched["content_type"] == "application/pdf" or url.lower().endswith(".pdf"):
            pdfs.append(url)
            continue
        html = fetched["content"].decode("utf-8", "replace")
        candidate, candidate_via, candidate_images = extract(url, html)
        if not images:
            images = candidate_images
        pdfs += [u for u in (urljoin(url, h) for h in PDF_HREF.findall(html)) if is_official(u)]
        videos += [f"https://www.youtube.com/watch?v={v}" for v in YOUTUBE_ID.findall(html)] + SOCIAL_VIDEO.findall(html)
        if len(candidate) > len(text):
            text, via, read_url, read_published = candidate, candidate_via, url, page_published(html)
        if len(text) >= MIN_TEXT_CHARS:
            break
    if cutoff and read_published and read_published < cutoff:
        story.update(_stale=read_published.astimezone(NPT).isoformat(), _seconds=time.monotonic() - started)
        return story
    if text:
        path = dossier / "facts/articles" / f"{story['story_id']}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{story['headline']}\n{read_url}\n\n{text}\n", encoding="utf-8")
        story.update(text_file=str(path.relative_to(dossier)), text_chars=len(text), text_excerpt=text[:1500], extraction_via=via)
    else:
        story.update(text_file=None, text_chars=0, text_excerpt=story["summary"], extraction_via="feed_summary")
        log(dossier, STAGE, "INTENDED_NOT_DONE", f"Extract article text for {story['story_id']}",
            f"no readable text from {len(members)} member URL(s) (Google News redirects are not readable)", "Story kept with feed summary only")
    story["img_ids"] = [i for i in [harvest_image(dossier, story, images)] if i]
    if not story["img_ids"] and images:
        log(dossier, STAGE, "WARNING", f"Lead image >= {IMG_TARGET_W}px for {story['story_id']}", f"no decodable image >= {IMG_FLOOR_W}px among {len(images)} candidate(s)", "Phase 2 falls back to a data card")
    story["_pdfs"] = list(dict.fromkeys(pdfs))[:2]
    story["_videos"] = list(dict.fromkeys(videos))
    story["_seconds"] = time.monotonic() - started
    return story


def harvest_pdfs(dossier, story):
    story["doc_ids"] = []
    for url in story.pop("_pdfs"):
        try:
            story["doc_ids"].append(mh.doc(dossier, SimpleNamespace(url=url, category=PDF_CATEGORY, tier=1, wayback="")))
        except Exception as exc:
            log(dossier, STAGE, "ERROR", f"Ingest official PDF {url}", str(exc)[:500], "Retry with media_harvester.py doc")


def clip_proof(story, video, tier, paths=(), common=frozenset()):
    """Proof row before downloading video. Tier A is article-attached; Tier B must prove identity."""
    title = video.get("title", "")
    description = video.get("summary", "")
    source = f"{story['headline']} {story.get('text_excerpt', '')[:300]}"
    names = named_tokens(source, common)
    shared = sorted(names & named_tokens(f"{title} {description}", common))
    transcript = transcript_text(paths) if paths else ""
    hits = sorted(names & named_tokens(transcript, common))
    score = fuzz.token_set_ratio(normalize(f"{title} {description}"), normalize(source)) if tier == "B" else None
    row = {"story_id": story["story_id"], "clip_id": None, "source_url": video["url"], "outlet": video.get("outlet", story["outlet"]),
           "tier": tier, "published_utc": video.get("published", story["published_npt"]).astimezone(timezone.utc).isoformat() if isinstance(video.get("published"), datetime) else story["published_npt"],
           "fuzz": score, "shared_names": shared, "transcript_hits": hits, "window": CLIP_START + ":" + CLIP_END, "decision": ""}
    if tier == "C":
        row.update(shared_names=video["names"], weight=video["weight"])
        if video.get("kind") == "tiktok":
            row["window"] = SOCIAL_START + ":" + SOCIAL_END
    if ARCHIVE.search(f"{title} {description} {transcript}"):
        row["decision"] = "rejected:archive"
    elif tier == "B" and score < 70:
        row["decision"] = "rejected:fuzz"
    elif tier == "B" and len(shared) < 2:
        row["decision"] = "rejected:shared_names"
    elif tier == "B" and paths and len(hits) < 2:
        row["decision"] = "rejected:transcript"
    elif tier == "B" and not paths and not (score >= 85 and len(shared) >= 3):
        row["decision"] = "rejected:transcript"
    else:
        row["decision"] = "accepted"
        if paths:
            row["window"] = transcript_window(paths, names)
    return row


def harvest_clip(dossier, bucket, pool, dateafter, common=frozenset(), subs_cache=None, matched=None):
    """Strict, per-story matching. A missing clip is safer than a topical near miss."""
    started = time.monotonic()
    matches = []
    errors = []
    subs_cache = {} if subs_cache is None else subs_cache
    for story in bucket["stories"][:CLIP_STORIES_PER_BUCKET]:
        if VICTIMS.search(story["headline"]):
            continue                                   # casualty stories never show footage (SKILL.md)
        done = 0
        candidates = [({"url": url, "outlet": story["outlet"]}, "A") for url in story["_videos"][:4]]
        candidates += [({**v, "names": names, "weight": weight}, "C") for weight, v, names in (matched or {}).get(story["story_id"], [])[:4]]
        candidates += [(v, "B") for v in pool if v.get("clip_ok", False) and v["lang"] == "ne" and abs((v["published"] - datetime.fromisoformat(story["published_npt"])).total_seconds()) <= 12 * 3600]
        accepted = False
        for video, tier in candidates:
            proof = clip_proof(story, video, tier, common=common)
            if tier == "B" and proof["decision"] == "accepted" or proof["decision"] == "rejected:transcript":   # metadata passed: now the transcript must confirm
                if video["url"] not in subs_cache:
                    try: subs_cache[video["url"]] = mh.subs(dossier, SimpleNamespace(url=video["url"]))
                    except Exception as exc:
                        subs_cache[video["url"]] = []
                        errors.append(f"subtitles {video['url']}: {str(exc)[-120:]}")
                proof = clip_proof(story, video, tier, subs_cache[video["url"]], common)
            if proof["decision"] != "accepted":
                matches.append(proof); continue
            try:
                start, end = proof["window"].split(":", 1)
                clip_id = mh.clip(dossier, SimpleNamespace(url=video["url"], start=start, end=end, dateafter=dateafter))
                proof["clip_id"] = clip_id
                bucket["broll_clips"].append({"clip_id": clip_id, "source_url": video["url"], "video_title": video.get("title", ""),
                                              "matched_story_id": story["story_id"], "match": {"A": "story_embed", "B": "outlet_match", "C": "name_match"}[tier]})
                matches.append(proof); accepted = True; done += 1
                if done == CLIPS_PER_STORY:
                    break
            except Exception as exc:
                proof["decision"] = "rejected:download"; matches.append(proof); errors.append(f"{video['url']}: {str(exc)[-200:]}")
        if not accepted:
            log(dossier, STAGE, "INTENDED_NOT_DONE", f"Harvest B-roll clip for {story['story_id']}",
                "; ".join(errors) or "no strict candidate", "Phase 2 uses IMAGE_PAN / DATA_CARD beats")
    bucket["_seconds"] += time.monotonic() - started
    return matches


# ---------- main ----------

def run(dossier, hours, max_clips):
    started = time.monotonic()
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    registry = json.loads(FEEDS_PATH.read_text(encoding="utf-8"))
    rules = compile_schema(schema)
    for folder, key in (("documents", "documents"), ("images", "images"), ("clips", "clips"), ("facts", None), ("production", None)):
        (dossier / folder).mkdir(parents=True, exist_ok=True)
        if key and not (dossier / folder / "manifest.json").exists():
            sh.atomic_json(dossier / folder / "manifest.json", {key: []})
    now = datetime.now(NPT)
    cutoff = now - timedelta(hours=hours)

    feeds = [f for f in registry["feeds"] if f.get("enabled", True)]
    with ThreadPoolExecutor(WORKERS) as pool:
        polled = list(pool.map(lambda f: poll(f, registry["google_news_templates"], dossier), feeds))
    stats = {"polled": len(feeds), "ok": 0, "dead": [], "entries": 0, "undated_dropped": 0, "outside_window_dropped": 0,
             "in_window": 0, "unclassified_dropped": 0, "not_news_dropped": 0}
    items, videos, social = [], [], []
    for feed, entries, error in polled:
        if error:
            stats["dead"].append({"id": feed["id"], "error": error[:300]})
            log(dossier, STAGE, "INTENDED_NOT_DONE", f"Poll feed {feed['id']}", error[:500], "Fix or disable the feed in news_24h/sources/feeds_24h.json")
            continue
        stats["ok"] += 1
        stats["entries"] += len(entries)
        for entry in entries:
            item = to_item(entry, feed)
            if item is None:
                stats["undated_dropped"] += 1
            elif not cutoff <= item["published"] <= now + timedelta(minutes=15):
                stats["outside_window_dropped"] += 1
            else:
                stats["in_window"] += 1
                target = {"youtube": videos, "tiktok": videos, "bluesky": social}.get(feed["kind"], items)
                if target is items and NOT_NEWS.search(item["title"]):   # story candidates only; B-roll and social pools are untouched
                    stats["not_news_dropped"] += 1
                else:
                    target.append(item)

    buckets = {(s, c): {"segment": s, "scope": c, "segment_label_ne": schema["segments"][s]["label_ne"],
                        "scope_label_ne": schema["segments"][s]["scopes"][c]["label_ne"], "stories": [], "broll_clips": [], "social_posts": [],
                        "_seconds": 0.0}
               for s in schema["segment_order"] for c in schema["scope_order"]}
    ranked = {key: [] for key in buckets}
    previous, repeats = previous_coverage(dossier, REPEAT_DAYS), []
    for members in merge_repeats(cluster(items)):
        old = repeat_of(cluster_fingerprint(members), previous)
        if old:
            repeats.append({"headline": primary(members)["title"], "covered_in": old["day"], "covered_as": old["headline"]})
            continue
        lead = primary(members)
        key = classify(lead, rules)
        if key not in buckets:
            stats["unclassified_dropped"] += len(members)
            continue
        score, outlets = velocity(members)
        ranked[key].append((score, max(m["published"] for m in members), lead, members, outlets))
    pools = {key: [] for key in buckets}
    for video in videos:
        key = classify(video, rules)
        if key in pools:
            pools[key].append(video)
    for post in sorted(social, key=lambda p: p["published"], reverse=True):  # public reaction only: never clustered or ranked as a story
        key = classify(post, rules)
        if key in buckets and len(buckets[key]["social_posts"]) < SOCIAL_PER_BUCKET:
            buckets[key]["social_posts"].append({"text": post["summary"], "url": post["url"], "outlet": post["outlet"],
                                                 "published_npt": post["published"].isoformat()})

    work = []
    for key, entries in ranked.items():
        entries.sort(key=lambda e: (e[0], e[1]), reverse=True)
        for rank, (score, latest, lead, members, outlets) in enumerate(entries[:schema["max_stories_per_bucket"]], 1):
            tier = min(m["tier"] for m in members)
            story = {"story_id": f"{key[0][:3]}-{key[1][:3]}-{rank}", "rank": rank, "headline": lead["title"], "lang": lead["lang"],
                     "url": lead["url"], "outlet": lead["outlet"], "tier": tier, "published_npt": lead["published"].isoformat(),
                     "latest_update_npt": latest.isoformat(), "velocity_score": score, "outlet_count": len(outlets),
                     "corroborating_outlets": outlets, "official_tier1": tier == 1, "single_source_tier3": len(outlets) == 1 and tier == 3,
                     "summary": lead["summary"],
                     "related": [{"title": m["title"], "url": m["url"], "outlet": m["outlet"], "tier": m["tier"],
                                  "published_npt": m["published"].isoformat()} for m in members if m is not lead][:8]}
            buckets[key]["stories"].append(story)
            work.append((key, story, members))
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(lambda w: enrich(dossier, w[1], w[2], cutoff), work))
    stale = []
    for key, story, _ in work:
        buckets[key]["_seconds"] += story.pop("_seconds")
        if "_stale" in story:   # the article page itself predates the window: not last-24h news, whatever the feed date said
            buckets[key]["stories"].remove(story)
            stale.append({"headline": story["headline"], "url": story["url"], "article_published_npt": story["_stale"]})
            continue
        story["news_value"] = news_value(story, now)
        harvest_pdfs(dossier, story)   # sequential: documents/manifest.json is written by source_harvester without the manifest lock

    dateafter = (cutoff.astimezone(timezone.utc) - timedelta(days=1)).strftime("%Y%m%d")  # yt-dlp upload_date is a UTC day; RSS already enforced the exact window
    targets = [b for b in buckets.values() if b["stories"]][:max_clips]
    common, subs_cache = common_tokens(i["title"] for i in items), {}
    matched = match_videos([s for b in buckets.values() for s in b["stories"]], [v for v in videos if v["clip_ok"] and v["lang"] == "en"])
    with ThreadPoolExecutor(4) as pool:
        clip_matches = [m for rows in pool.map(lambda b: harvest_clip(dossier, b, pools[(b["segment"], b["scope"])], dateafter, common, subs_cache, matched), targets)
                        for m in rows]
    sh.atomic_json(dossier / "facts/clip_matches.json", clip_matches)

    rows = []
    for bucket in buckets.values():
        for story in bucket["stories"]:
            story.pop("_videos", None)
        rows.append((bucket["segment"], bucket["scope"], len(bucket["stories"]), sum(len(s["img_ids"]) for s in bucket["stories"]),
                     len(bucket["broll_clips"]), bucket.pop("_seconds")))
    output = {"contract_version": 1, "generated_at_npt": now.isoformat(),
              "window": {"hours": hours, "start_npt": cutoff.isoformat(), "end_npt": now.isoformat(), "timezone": "Asia/Kathmandu (UTC+05:45)"},
              "feeds": {**stats, "disabled": [{"id": f["id"], "reason": f.get("disabled_reason", "")} for f in registry["feeds"] if not f.get("enabled", True)]},
              "repeats_dropped": repeats, "stale_dropped": stale, "buckets": list(buckets.values())}
    sh.atomic_json(dossier / "facts/breaking_24h_segmented.json", output)

    print(f"\nFeeds {stats['ok']}/{stats['polled']} ok, {len(stats['dead'])} dead | entries {stats['entries']} -> in window {stats['in_window']} "
          f"(undated {stats['undated_dropped']}, older {stats['outside_window_dropped']}, not news {stats['not_news_dropped']}, unclassified {stats['unclassified_dropped']})"
          f" | {len(repeats)} stories already covered in the last {REPEAT_DAYS} days dropped | {len(stale)} stale article pages dropped")
    print(f"{'Segment':<11}| {'Scope':<14}| Stories | Images | Clips | Runtime")
    print("-" * 62)
    for segment, scope, stories, images, clips, seconds in rows:
        print(f"{segment:<11}| {scope:<14}| {stories:>7} | {images:>6} | {clips:>5} | {seconds:>6.1f}s")
    print(f"Total wall time {time.monotonic() - started:.1f}s -> {dossier / 'facts/breaking_24h_segmented.json'}")
    return sum(r[2] for r in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--max-clips", type=int, default=12, help="B-roll clips to download (strictly matched per story); 0 disables")
    args = parser.parse_args()
    dossier = args.dossier_dir.resolve()
    try:
        stories = run(dossier, args.hours, args.max_clips)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        log(dossier, STAGE, "ERROR", "Run the 24h news scraper", str(exc), "Inspect the traceback and retry")
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not stories:  # fail closed: an empty bulletin must not reach the news desk
        log(dossier, STAGE, "ERROR", "Collect last-24h stories", "zero stories in all 8 buckets", "Check network and feed health")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
