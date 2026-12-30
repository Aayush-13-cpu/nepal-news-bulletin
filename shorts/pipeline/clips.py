"""Fresh videos and pictures from the X, Telegram and Bluesky accounts in accounts.json, for the card under the map.

The list holds accounts that publish their own material. Reposts are skipped: nobody can tell who filmed them, or when.
"""
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import lxml.html
import requests
from PIL import Image, ImageStat

from .common import ROOT, http

HOURS, SECONDS, FPS = 48, 12, 30
MAX_BYTES = 80_000_000
HOSTS = re.compile(r"(^|\.)(twimg\.com|telesco\.pe|telegram-cdn\.org|cdn-telegram\.org|bsky\.app)$")
# State broadcasters, and accounts that passed AI pictures off as news.
BLOCKED = {"hispantv.bsky.social", "www.cgtn.com", "cgtn.com", "rt.com", "theparagonsocial.bsky.social", "pop-celeb-news.bsky.social"}
SITES = {"x": "X", "telegram": "Telegram", "bluesky": "Bluesky"}
BROWSER = {"User-Agent": "Mozilla/5.0 (compatible; news-short-bot/1.0)"}


def from_x(page: str) -> list[dict]:
    data = json.loads(re.search(r'__NEXT_DATA__" type="application/json">(.*?)</script>', page, re.S)[1])
    out = []
    for entry in data["props"]["pageProps"]["timeline"]["entries"]:
        t = entry.get("content", {}).get("tweet")
        if not t or t.get("retweeted_status") or t.get("full_text", t.get("text", "")).startswith("RT @"):
            continue
        media = []
        for m in t.get("extended_entities", {}).get("media", []):
            if m["type"] == "photo":
                media.append({"kind": "photo", "url": m["media_url_https"]})
            elif files := [v for v in m["video_info"]["variants"] if v.get("content_type") == "video/mp4"]:
                small = [v for v in files if v.get("bitrate", 0) <= 2_600_000] or files
                media.append({"kind": "video", "url": max(small, key=lambda v: v.get("bitrate", 0))["url"]})
        out.append({"url": f"https://x.com/{t['user']['screen_name']}/status/{t['id_str']}", "time": parsedate_to_datetime(t["created_at"]).isoformat(), "text": t.get("full_text", t.get("text", "")), "media": media})
    return out


def from_telegram(page: str) -> list[dict]:
    out = []
    for m in lxml.html.fromstring(page).xpath('//div[contains(@class,"tgme_widget_message ") and @data-post]'):
        stamp = m.xpath('.//a[contains(@class,"tgme_widget_message_date")]//time/@datetime')
        if not stamp or m.xpath('.//*[contains(@class,"tgme_widget_message_forwarded_from")]'):
            continue
        media = [{"kind": "video", "url": u} for u in m.xpath('.//video[not(contains(@class,"blured"))]/@src')]
        for style in m.xpath('.//a[contains(@class,"tgme_widget_message_photo_wrap")]/@style'):
            if u := re.search(r"url\('([^']+)'\)", style):
                media.append({"kind": "photo", "url": u[1]})
        text = " ".join(m.xpath('.//div[contains(@class,"tgme_widget_message_text")]//text()'))
        out.append({"url": f"https://t.me/{m.get('data-post')}", "time": stamp[0], "text": text, "media": media})
    return out


def bluesky_post(p: dict) -> dict:
    e = p.get("embed", {})
    e = e.get("media", e)
    media = [{"kind": "photo", "url": i["fullsize"]} for i in e.get("images", [])]
    if "playlist" in e:
        media.append({"kind": "video", "url": e["playlist"]})
    return {"url": f"https://bsky.app/profile/{p['author']['handle']}/post/{p['uri'].split('/')[-1]}", "time": p["indexedAt"].replace("Z", "+00:00"), "text": p["record"].get("text", ""), "media": media}


def from_bluesky(page: str) -> list[dict]:
    return [bluesky_post(item["post"]) for item in json.loads(page)["feed"] if "reason" not in item]


def search(queries: list[str]) -> list[dict]:
    """Posts about one incident by anybody: videos, and photos from verified accounts. Verified accounts come first."""
    since = (datetime.now(UTC) - timedelta(hours=HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {}
    for q in queries:
        try:
            r = http.get("https://api.bsky.app/xrpc/app.bsky.feed.searchPosts", params={"q": q, "limit": 100, "sort": "top", "since": since}, timeout=45)
            r.raise_for_status()
            found = r.json()["posts"]
        except (requests.RequestException, KeyError, ValueError) as e:
            print(f"search {q!r}: {type(e).__name__} {str(e)[:80]}")
            continue
        for p in found:
            post, sure = bluesky_post(p), (p["author"].get("verification") or {}).get("verifiedStatus") == "valid"
            if p["author"]["handle"] not in BLOCKED and any(m["kind"] == "video" or sure for m in post["media"]):
                out[post["url"]] = post | {"text": re.sub(r"\s+", " ", post["text"]).strip(), "name": "@" + p["author"]["handle"].removesuffix(".bsky.social"), "site": "bluesky", "countries": [], "sure": sure}
    return sorted(out.values(), key=lambda p: (not p["sure"], p["media"][0]["kind"] != "video"))


def posts() -> list[dict]:
    """Everything with a video or photo that the accounts posted lately, newest first."""
    def read(a: dict) -> list[dict] | None:
        url, parse = {"x": ("https://syndication.twitter.com/srv/timeline-profile/screen-name/", from_x), "telegram": ("https://t.me/s/", from_telegram),
                      "bluesky": ("https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?filter=posts_with_media&limit=40&actor=", from_bluesky)}[a["site"]]
        try:
            r = http.get(url + a["handle"], headers=BROWSER, timeout=25)
            if r.status_code == 429:
                print(f"{a['site']} {a['handle']}: too many requests, the rest of this site is skipped")
                return None
            r.raise_for_status()
            found = parse(r.text)
        except (requests.RequestException, KeyError, TypeError, ValueError) as e:  # a changed page must not stop the video
            print(f"{a['site']} {a['handle']}: {type(e).__name__} {str(e)[:80]}")
            return []
        return [p | {"text": re.sub(r"\s+", " ", p["text"]).strip(), "name": a["name"], "site": a["site"], "countries": a["countries"]} for p in found if p["media"] and p["text"]]

    def one_by_one(accounts: list[dict]) -> list[dict]:  # X answers 429 to a burst
        out = []
        for a in accounts:
            if (found := read(a)) is None:
                break
            out += found
            time.sleep(1.5)
        return out

    since = datetime.now(UTC) - timedelta(hours=HOURS)
    accounts = json.loads((ROOT / "accounts.json").read_text())
    with ThreadPoolExecutor(3) as pool:
        found = [p for ps in pool.map(one_by_one, [[a for a in accounts if a["site"] == site] for site in SITES]) for p in ps]
    return sorted((p for p in found if datetime.fromisoformat(p["time"]) > since), key=lambda p: p["time"], reverse=True)


def fetch_media(url: str, dest: Path) -> None:
    if urlsplit(url).scheme != "https" or not HOSTS.search(urlsplit(url).hostname or ""):
        raise ValueError(f"unexpected media host in {url[:80]}")
    if url.endswith(".m3u8"):  # Bluesky serves its videos in pieces
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-protocol_whitelist", "https,tls,tcp,crypto", "-t", "20", "-i", url, "-c", "copy", "-f", "matroska", str(dest)], check=True, timeout=90)
        return
    size = 0
    with http.get(url, headers=BROWSER, timeout=60, stream=True) as r, dest.open("wb") as f:
        r.raise_for_status()
        for part in r.iter_content(1 << 18):
            size += len(part)
            if size > MAX_BYTES:
                raise ValueError("the clip is too large")
            f.write(part)


def flat(picture: Path) -> bool:
    """One plain colour, like a logo card or a colour swipe between two scenes."""
    with Image.open(picture) as im:
        return max(ImageStat.Stat(im.resize((81, 45)).crop((22, 0, 59, 45))).stddev) < 4


def cut(source: Path, folder: Path, still: bool, trim: list[float] | None = None, best: float = 0.5) -> int:
    """The clip as numbered pictures, so every frame of the film is exact. Upright phone videos get a blurred backdrop."""
    folder.mkdir(parents=True, exist_ok=True)
    start = 0.0
    if not still:
        length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source)], check=True, capture_output=True, text=True).stdout)
        start = max(0.0, min(length * 0.15, 4, length - SECONDS))  # past the title card that many clips open with
        start, most = (trim[0], round((trim[1] - trim[0]) * FPS)) if trim else (start, SECONDS * FPS)
    w, h = map(int, subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(source)], check=True, capture_output=True, text=True).stdout.strip().split("x")[:2])
    # Night footage filmed on a phone is close to black in a small card.
    light = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-i", str(source), "-frames:v", "1", "-vf", "scale=32:32,format=gray", "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    gamma = ",eq=gamma=1.5" if sum(light) < 40 * len(light) else ""
    look = (f"[0:v]{'' if still else f'fps={FPS},'}split[a][b];[a]scale=972:544:force_original_aspect_ratio=increase,crop=972:544,boxblur=24:2,eq=brightness=-0.12[back];"
            f"[b]scale=-2:{1000 if h > 1.4 * w else 734},crop=min(iw\\,972):544:(iw-ow)/2:(ih-oh)*0.4[front];[back][front]overlay=(W-w)/2:(H-h)/2{gamma},format=yuvj420p[v]")
    wide = f"[0:v]{'' if still else f'fps={FPS},'}scale=972:544:force_original_aspect_ratio=increase,crop=972:544{gamma},format=yuvj420p[v]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-i", str(source), "-filter_complex", wide if w > 1.25 * h else look, "-map", "[v]",
                    "-frames:v", "1" if still else str(most), "-q:v", "4", str(folder / "%04d.jpg")], check=True, timeout=180)
    count = len(list(folder.glob("*.jpg")))
    count = next((max(90, i - 12) for i in range(90, count) if flat(folder / f"{i + 1:04d}.jpg")), count)  # the swipe to it takes a moment
    if count:  # one moment in full size, for the news posts
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start + (count - 1) * best / FPS:.2f}", "-i", str(source), "-frames:v", "1", "-vf", f"scale='min(1920,iw)':-2{gamma}", "-q:v", "2", str(folder / "still.jpg")], check=True, timeout=60)
    return count


def clips(wanted: list[dict], folder: Path, story: int) -> list[dict]:
    """Downloads the picked posts. Videos come first."""
    out = []
    for i, p in enumerate(sorted(wanted, key=lambda p: p["media"][0]["kind"] != "video")):
        m = next((m for m in p["media"] if m["kind"] == "video"), p["media"][0])
        place = folder / f"{story}_{i}"
        place.mkdir(parents=True, exist_ok=True)
        raw = place / "source"
        try:
            fetch_media(m["url"], raw)
            count = cut(raw, place, m["kind"] == "photo", p.get("trim"), p.get("best", 0.5))
        except (requests.RequestException, OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"clip failed {p['url']}: {str(e)[:120]}")
            continue
        finally:
            raw.unlink(missing_ok=True)
        if count:
            day = datetime.fromisoformat(p["time"]).strftime("%d %b").upper()
            out.append({"src": f"/work/clips/{place.name}", "frames": count, "title": p.get("title", ""), "credit": f"{p['name'].split('.')[0]} / {SITES[p['site']]} · {day}".upper(),
                        "full_credit": f"{p['name']} on {SITES[p['site']]}, {day}", "page": p["url"]})
    return out


if __name__ == "__main__":
    for p in posts():
        print(p["time"][5:16], p["name"], [m["kind"] for m in p["media"]], p["text"][:150], p["url"])
