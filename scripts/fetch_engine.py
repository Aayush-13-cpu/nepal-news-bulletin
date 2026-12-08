#!/usr/bin/env python3
"""Four-tier escalating fetcher: HTTP impersonation -> JS render -> stealth browser -> Wayback.

Works under plain system python3 (urllib only, tiers 2-3 skipped) and fully under .venv
where scrapling and crawl4ai are installed.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import random
import re
import ssl
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from audit_logger import log

try:
    from scrapling.fetchers import Fetcher, StealthyFetcher
except ImportError:
    Fetcher = StealthyFetcher = None
try:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
except ImportError:
    AsyncWebCrawler = None

USER_AGENT = "NepalInvestigationArchive/1.0 (+evidence-preservation; contact=local)"
RETRY_STATUS = {429, 500, 502, 503, 504}
BLOCK_STATUS = {401, 403, 429, 503}
# not "challenge-platform": Cloudflare injects /cdn-cgi/challenge-platform/scripts/jsd/main.js into every normal page it serves
CHALLENGE = re.compile(rb"(?i)cf-chl|<title>just a moment|attention required! \| cloudflare|"
                       rb"checking your browser before|ddos-guard|_incapsula_resource|captcha-delivery|"
                       rb"web page blocked!|the url you requested has been blocked|attack id:\s*\d")  # last three: FortiWeb WAF (nrb.org.np, HTTP 500)
# shortcut: browsers render binaries as viewer HTML, so binary URLs skip tiers 2-3 and go straight to Wayback.
BINARY_SUFFIXES = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff", ".mp4"}
# Each tier-2/3 fetch starts a full headless Chromium (~300-500 MB). Callers fetch from 8+ threads, so without a cap
# the 2026-12-08 05:00 run opened browsers in parallel and was OOM-killed at 3.6 GB on a 7 GB machine.
BROWSERS = threading.BoundedSemaphore(max(1, int(os.environ.get("FETCH_MAX_BROWSERS", "2"))))


class FetchError(ValueError):
    pass


def is_gov_np(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "gov.np" or host.endswith(".gov.np")


def is_ssl_error(exc):
    return isinstance(getattr(exc, "reason", exc), ssl.SSLError) or bool(re.search(r"SSL|certificate|CERT_", str(exc)))


def js_shell(body):
    """An HTML page with almost no visible text is a JS app shell, not content."""
    text = re.sub(rb"(?is)<(script|style|noscript)\b.*?</\1>|<[^>]+>", b" ", body)
    return len(text.split()) < 20


def looks_blocked(result):
    body, ctype = result["content"], result["content_type"]
    small_html = ctype in ("text/html", "") and len(body) < 300_000
    if small_html and CHALLENGE.search(body):
        return True  # walls come with any status (FortiWeb uses 500)
    if result["status"] >= 400 and result["status"] not in BLOCK_STATUS:
        return False  # 404/410/500 without wall markers: the page is gone; skip browsers and go to Wayback
    if result["status"] in BLOCK_STATUS or not body.strip():
        return True
    return small_html and js_shell(body)


def _warn(dossier, intended, actual, fix):
    if dossier:
        log(Path(dossier), "fetch_engine", "WARNING", intended, actual, fix)
    print(f"WARNING: {actual}", file=sys.stderr)


def _http_get(url, verify):
    if Fetcher:
        page = Fetcher.get(url, impersonate="chrome", stealthy_headers=True, timeout=45, verify=verify, retries=1, follow_redirects=True)
        headers = {str(k).lower(): v for k, v in (page.headers or {}).items()}
        return page.status, page.body, headers.get("content-type", ""), page.url or url
    context = None if verify else ssl._create_unverified_context()
    try:
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=45, context=context) as response:
            return response.status, response.read(), response.headers.get("Content-Type", ""), response.geturl()
    except HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", ""), url


def tier1(url, dossier=None, attempts=3):
    """HTTP fetch with Chrome TLS impersonation, polite jitter and exponential backoff."""
    verify, insecure_tried = True, False
    attempt = 0
    while attempt < attempts:
        time.sleep(random.uniform(0.5, 1.5))
        try:
            status, body, ctype, final = _http_get(url, verify)
        except Exception as exc:  # curl_cffi, urllib and socket each raise their own types
            if is_ssl_error(exc):
                if is_gov_np(url) and not insecure_tried:
                    verify, insecure_tried = False, True
                    _warn(dossier, "Fetch with TLS verification", f"{url}: TLS verification failed ({exc}); retried once without verification",
                          "Broken .gov.np certificate chain; corroborate the hash against a Wayback copy")
                    continue
                raise FetchError(f"TLS error: {exc}") from exc
            attempt += 1
            if attempt >= attempts:
                raise FetchError(f"{type(exc).__name__}: {exc}") from exc
            time.sleep(2 ** attempt)
            continue
        attempt += 1
        if status in RETRY_STATUS and attempt < attempts:
            time.sleep(2 ** attempt)
            continue
        return {"status": status, "content": body or b"", "content_type": ctype.split(";")[0].strip().lower(),
                "final_url": final, "ssl_verified": verify}
    raise FetchError("retries exhausted")


def tier2(url):
    """Render JavaScript with crawl4ai and wait for network idle."""
    async def run():
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
            return await crawler.arun(url, config=CrawlerRunConfig(cache_mode=CacheMode.BYPASS, wait_until="networkidle",
                                                                    page_timeout=90000, verbose=False))
    result = asyncio.run(run())
    if not result.success:
        raise FetchError(f"crawl4ai: {result.error_message}")
    return {"status": result.status_code or 200, "content": (result.html or "").encode("utf-8"), "content_type": "text/html",
            "final_url": result.redirected_url or url, "ssl_verified": True}


def tier3(url):
    """Stealth Chrome that solves Cloudflare/Turnstile walls."""
    page = StealthyFetcher.fetch(url, headless=True, solve_cloudflare=True, block_webrtc=True, hide_canvas=True,
                                 network_idle=True, timeout=120000)
    return {"status": page.status, "content": page.body or b"", "content_type": "text/html", "final_url": page.url or url, "ssl_verified": True}


def cdx_latest(rows):
    """Return (timestamp, original) of the newest snapshot from a CDX JSON response."""
    if not isinstance(rows, list) or len(rows) < 2:
        raise FetchError("no archived HTTP 200 snapshot in Wayback")
    header, latest = rows[0], rows[-1]
    return latest[header.index("timestamp")], latest[header.index("original")]


def wayback(url, dossier=None):
    cdx = "https://web.archive.org/cdx/search/cdx?" + urlencode({"url": url, "output": "json", "filter": "statuscode:200", "limit": "-1"})
    index = tier1(cdx, dossier)
    if index["status"] != 200:
        raise FetchError(f"Wayback CDX returned HTTP {index['status']}")
    try:
        timestamp, original = cdx_latest(json.loads(index["content"] or b"[]"))
    except (json.JSONDecodeError, ValueError, IndexError) as exc:
        raise FetchError(f"Wayback CDX: {exc}") from exc
    snapshot_url = f"https://web.archive.org/web/{timestamp}id_/{original}"
    snapshot = tier1(snapshot_url, dossier)
    if snapshot["status"] != 200 or not snapshot["content"]:
        raise FetchError(f"Wayback snapshot returned HTTP {snapshot['status']}")
    return {**snapshot, "final_url": original, "wayback_url": snapshot_url}


def fetch(url, dossier=None, wayback_fallback=True):
    """Fetch url, escalating tiers; returns content plus provenance metadata or raises FetchError."""
    attempts = []

    def done(result, tier, via):
        return {**result, "tier": tier, "fetched_via": via, "wayback_url": result.get("wayback_url", ""), "attempts": attempts}

    escalate = False
    try:
        result = tier1(url, dossier)
        if not looks_blocked(result) and result["status"] < 400:
            return done(result, 1, "tier1_http")
        escalate = looks_blocked(result)
        attempts.append(f"tier1: {'blocked' if escalate else 'dead'} (HTTP {result['status']})")
    except FetchError as exc:
        attempts.append(f"tier1: {exc}")
    if escalate and Path(urlparse(url).path).suffix.lower() not in BINARY_SUFFIXES:
        for tier, via, available, run in ((2, "tier2_js", AsyncWebCrawler, tier2), (3, "tier3_stealth", StealthyFetcher, tier3)):
            if available is None:
                attempts.append(f"tier{tier}: engine not installed (run with .venv/bin/python)")
                continue
            try:
                with BROWSERS:
                    result = run(url)
            except Exception as exc:  # browser engines raise many unrelated types
                attempts.append(f"tier{tier}: {type(exc).__name__}: {exc}")
                continue
            if not looks_blocked(result) and result["status"] < 400:
                return done(result, tier, via)
            attempts.append(f"tier{tier}: blocked (HTTP {result['status']})")
    if wayback_fallback:
        try:
            result = wayback(url, dossier)
            _warn(dossier, "Fetch live source", f"{url}: live fetch failed ({'; '.join(attempts)}); preserved {result['wayback_url']}",
                  "Cite the Wayback snapshot; retry the live URL later")
            return done(result, 4, "wayback_fallback")
        except FetchError as exc:
            attempts.append(f"tier4: {exc}")
    raise FetchError("all fetch tiers failed: " + "; ".join(attempts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--dossier", type=Path, help="dossier dir for audit logging")
    parser.add_argument("--out", type=Path, help="write fetched bytes here")
    parser.add_argument("--no-wayback", action="store_true")
    args = parser.parse_args()
    try:
        result = fetch(args.url, args.dossier, not args.no_wayback)
    except FetchError as exc:
        if args.dossier:
            log(args.dossier, "fetch_engine", "ERROR", f"Fetch {args.url}", str(exc), "Check the URL, host status and Wayback availability")
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.out:
        args.out.write_bytes(result["content"])
    print(json.dumps({k: v for k, v in result.items() if k != "content"} | {"bytes": len(result["content"])}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
