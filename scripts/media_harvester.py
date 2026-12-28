#!/usr/bin/env python3
"""Harvest documents, images, screenshots and video clips into a dossier.

Every network download goes through fetch_engine (4-tier escalation, .gov.np TLS fallback,
Wayback recovery); documents reuse source_harvester ingest (SHA-256 manifest, Preeti/OCR).
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_VENV_PY = ROOT / ".venv/bin/python"
if __name__ == "__main__" and sys.prefix == sys.base_prefix and _VENV_PY.exists():
    os.execv(_VENV_PY, [str(_VENV_PY), *sys.argv])  # scrapling/crawl4ai/pymupdf live in the project venv

import argparse
import hashlib
import json
import mimetypes
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlparse
from audit_logger import log
import fetch_engine
import source_harvester as sh

MAX_CLIP_SECONDS = 60
MIN_EXTRACT_PX = 300
CLIP_TIMEOUT_S = 900
MANIFEST_LOCK = threading.RLock()  # manifests are read-modify-write; callers may harvest from threads


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def store(dossier, folder, key, prefix, source, suffix, fields):
    """Copy bytes into <dossier>/<folder>/<sha><suffix> and record one manifest row; identical bytes are never stored twice."""
    directory = dossier / folder
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / "manifest.json"
    sha = sha256_file(source)
    with MANIFEST_LOCK:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {key: []}
        if not isinstance(manifest, dict) or not isinstance(manifest.get(key), list):
            raise ValueError(f"{manifest_path} must contain a {key} array")
        for row in manifest[key]:
            if row.get("sha256") == sha:
                print(f"Duplicate skipped: {row.get(prefix + '_id')}")
                return row
        dest = directory / (sha + suffix)
        with source.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        row = {f"{prefix}_id": f"{prefix}-{sha}", "filename": dest.name, "sha256": sha, "downloaded_at_utc": now(), **fields}
        manifest[key].append(row)
        sh.atomic_json(manifest_path, manifest)
    print(f"Stored {row[prefix + '_id']}: {dest}")
    return row


def store_image(dossier, source, suffix, **fields):
    fields = {"source_url": "", "wayback_url": "", **fields}
    return store(dossier, "images", "images", "img", source, suffix, fields)


# ---------- documents ----------

def pdf_extras(dossier, pdf, doc_row):
    """Tables -> facts/pdf_tables/<doc_id>.md (derived state); embedded charts/maps -> images/."""
    try:
        import pymupdf
    except ImportError:
        log(dossier, "media_harvester", "WARNING", "Extract PDF tables and images", f"{pdf.name}: PyMuPDF missing", "pip install pymupdf into .venv")
        return
    tables = []
    preeti = doc_row.get("encoding_detected") == "preeti"
    try:
        if preeti:
            raise ImportError("Docling reads Preeti glyphs as Latin; use per-cell conversion")
        from docling.document_converter import DocumentConverter
        tables = [DocumentConverter().convert(str(pdf)).document.export_to_markdown()]
    except ImportError:
        with pymupdf.open(pdf) as document:
            for number, page in enumerate(document, 1):
                for i, table in enumerate(page.find_tables().tables, 1):
                    rows = [[sh.markdown_cell(sh.legacy_font_text(page, cell).strip() if cell else "") for cell in row.cells] for row in table.rows]
                    if rows:
                        lines = ["| " + " | ".join(r) + " |" for r in rows]
                        tables.append(f"## Page {number}, table {i}\n\n" + "\n".join([lines[0], "|" + " --- |" * len(rows[0]), *lines[1:]]))
    if any(t.strip() for t in tables):
        out = dossier / "facts/pdf_tables" / f"{doc_row['doc_id']}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f"# Tables extracted from {doc_row['doc_id']}\n\nDerived output; cite the doc_id, not this file.\n\n" + "\n\n".join(tables), encoding="utf-8")
    with pymupdf.open(pdf) as document, tempfile.TemporaryDirectory() as tmp:
        for number, page in enumerate(document, 1):
            for xref, *_ in page.get_images(full=True):
                image = document.extract_image(xref)
                if not image or image["width"] <= MIN_EXTRACT_PX or image["height"] <= MIN_EXTRACT_PX:
                    continue
                path = Path(tmp) / f"x{xref}.{image['ext']}"
                path.write_bytes(image["image"])
                store_image(dossier, path, "." + image["ext"], source_url=doc_row["source_url"], wayback_url=doc_row.get("wayback_url", ""),
                            source_type="pdf_extract", parent_doc_id=doc_row["doc_id"], page=number, width=image["width"], height=image["height"])


def doc(dossier, job):
    registry = json.loads(sh.REGISTRY.read_text(encoding="utf-8"))
    if job.category not in registry or job.tier not in {s["tier"] for s in registry[job.category]}:
        raise ValueError("doc needs a registry --category and a --tier present in it")
    args = SimpleNamespace(dossier_dir=dossier, category=job.category, tier=job.tier, wayback=getattr(job, "wayback", ""))
    captured = sh.capture_url(args, registry, sh.canonical_url(job.url))
    manifest = json.loads((dossier / "documents/manifest.json").read_text(encoding="utf-8"))
    row = next(r for r in manifest["documents"] if r["doc_id"] == captured["doc_id"])
    if row["filename"].endswith(".pdf"):
        pdf_extras(dossier, dossier / "documents" / row["filename"], row)
    return captured["doc_id"]


# ---------- images ----------

def suffix_for(url, content_type):
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff", ".svg"} else mimetypes.guess_extension(content_type) or ".bin"


def image(dossier, job):
    if getattr(job, "gallery", False):
        tool = shutil.which("gallery-dl", path=f"{ROOT / '.venv/bin'}:{os.environ.get('PATH', '')}")
        if not tool:
            raise ValueError("gallery-dl not installed")
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([tool, "--retries", "5", "-D", tmp, job.url], capture_output=True, text=True)
            files = sorted(p for p in Path(tmp).rglob("*") if p.is_file())
            if run.returncode or not files:
                raise ValueError(f"gallery-dl failed: {run.stderr.strip()[-500:]}")
            return [store_image(dossier, p, p.suffix.lower(), source_url=job.url, source_type="gallery", fetched_via="gallery-dl")["img_id"] for p in files]
    fetched = fetch_engine.fetch(job.url, dossier)
    if not fetched["content_type"].startswith("image/"):
        raise ValueError(f"expected an image, got {fetched['content_type'] or 'unknown type'}")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "image"
        path.write_bytes(fetched["content"])
        return store_image(dossier, path, suffix_for(fetched["final_url"], fetched["content_type"]), source_url=job.url,
                           wayback_url=fetched["wayback_url"], source_type="direct", fetched_via=fetched["fetched_via"])["img_id"]


def walled(status, html):
    return fetch_engine.looks_blocked({"status": status, "content": html.encode("utf-8"), "content_type": "text/html"})


def screenshot(dossier, job):
    """Full-page PNG proof of an official web notice; bot-wall pages are escalated to the stealth browser, never archived."""
    from playwright.sync_api import Error as PlaywrightError, sync_playwright
    with tempfile.TemporaryDirectory() as tmp:
        path, via, blocked = Path(tmp) / "page.png", "playwright_fullpage", False
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for insecure in (False, True):
                    page = browser.new_page(viewport={"width": 1366, "height": 900}, ignore_https_errors=insecure)
                    try:
                        response = page.goto(job.url, wait_until="networkidle", timeout=90000)
                        blocked = walled(response.status if response else 0, page.content())
                        if not blocked:
                            page.screenshot(path=str(path), full_page=True)
                        break
                    except PlaywrightError as exc:
                        if insecure or not (fetch_engine.is_gov_np(job.url) and fetch_engine.is_ssl_error(exc)):
                            raise ValueError(f"screenshot failed: {exc}") from exc
                        log(dossier, "media_harvester", "WARNING", "Screenshot with TLS verification", f"{job.url}: {exc}; retried without verification",
                            "Broken .gov.np certificate chain")
                    finally:
                        page.close()
            finally:
                browser.close()
        if blocked:  # run after the Playwright context closes: scrapling drives its own browser
            if fetch_engine.StealthyFetcher is None:
                raise ValueError(f"{job.url}: bot wall and stealth engine not installed; nothing archived")
            result = fetch_engine.StealthyFetcher.fetch(job.url, headless=True, solve_cloudflare=True, block_webrtc=True, hide_canvas=True,
                                                        network_idle=True, timeout=120000,
                                                        page_action=lambda page: page.screenshot(path=str(path), full_page=True))
            if not path.is_file() or walled(result.status, (result.body or b"").decode("utf-8", "replace")):
                raise ValueError(f"{job.url}: bot wall persisted through stealth browser; nothing archived")
            via = "stealth_fullpage"
        return store_image(dossier, path, ".png", source_url=job.url, source_type="screenshot", fetched_via=via,
                           ssl_verified=not insecure)["img_id"]


# ---------- clips ----------

def seconds(value):
    """'90', '1:30' or '00:01:30.5' -> seconds."""
    parts = str(value).strip().split(":")
    if not 1 <= len(parts) <= 3 or not all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        raise ValueError(f"bad timestamp: {value!r}")
    total = 0.0
    for part in parts:
        total = total * 60 + float(part)
    return total


def clip(dossier, job):
    start, end = seconds(job.start), seconds(job.end)
    if not 0 < end - start <= MAX_CLIP_SECONDS:
        raise ValueError(f"clip must be 0-{MAX_CLIP_SECONDS}s long (got {end - start:g}s)")
    tool = shutil.which("yt-dlp", path=f"{ROOT / '.venv/bin'}:{os.environ.get('PATH', '')}")
    if not tool:
        raise ValueError("yt-dlp not installed")
    clips = dossier / "clips"
    with tempfile.TemporaryDirectory() as tmp:
        dateafter = getattr(job, "dateafter", "")
        # --ignore-errors: a subtitle HTTP 429 must not abort the video; a missing clip.mp4 is still a hard failure below.
        cmd = [tool, "--no-playlist", "--ignore-errors", "--retries", "5", "--fragment-retries", "5", "--download-sections", f"*{start:g}-{end:g}",
               "--force-keyframes-at-cuts", "--write-auto-subs", "--sub-langs", "en,ne", *(["--dateafter", dateafter] if dateafter else []),
               "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/bv*[height<=1080]+ba/b[height<=1080]",
               "--merge-output-format", "mp4", "-o", str(Path(tmp) / "clip.%(ext)s"), job.url]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=CLIP_TIMEOUT_S)
        video = Path(tmp) / "clip.mp4"
        if run.returncode or not video.is_file():
            raise ValueError(f"yt-dlp failed: {(run.stderr.strip() or run.stdout.strip())[-500:]}")
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(video)],
                               capture_output=True, text=True)
        info = json.loads(probe.stdout or "{}")
        if not any(s.get("codec_type") == "video" for s in info.get("streams", [])):   # yt-dlp's format fallback can land on audio only
            raise ValueError("yt-dlp returned audio only (no video stream)")
        subs = sorted(Path(tmp).glob("clip.*.vtt")) + sorted(Path(tmp).glob("clip.*.srt"))
        duration = round(float(info.get("format", {}).get("duration") or 0), 3)
        with MANIFEST_LOCK:
            row = store(dossier, "clips", "clips", "clip", video, ".mp4", {
                "source_url": job.url, "start": job.start, "end": job.end, "start_s": start, "end_s": end,
                "duration_s": duration, "duration_sec": duration, "subtitle_files": []})
            if not row["subtitle_files"] and subs:
                for sub in subs:
                    name = f"{row['sha256']}.{sub.name.split('.', 1)[1]}"
                    shutil.copyfile(sub, clips / name)
                    row["subtitle_files"].append(name)
                manifest = json.loads((clips / "manifest.json").read_text(encoding="utf-8"))
                next(r for r in manifest["clips"] if r["clip_id"] == row["clip_id"])["subtitle_files"] = row["subtitle_files"]
                sh.atomic_json(clips / "manifest.json", manifest)
        return row["clip_id"]


def listing(url, limit=30):
    """Newest videos of a social account, metadata only: [{url, title, timestamp}]."""
    tool = shutil.which("yt-dlp", path=f"{ROOT / '.venv/bin'}:{os.environ.get('PATH', '')}")
    if not tool:
        raise ValueError("yt-dlp not installed")
    run = subprocess.run([tool, "--flat-playlist", "-I", f"1:{limit}", "--dump-json", url], capture_output=True, text=True, timeout=90)
    rows = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
    if not rows:
        raise ValueError(f"yt-dlp listing failed: {run.stderr.strip()[-300:]}")
    return [{"url": r.get("webpage_url") or r["url"], "title": r.get("title") or "", "timestamp": r.get("timestamp")} for r in rows]


def subs(dossier, job):
    """Fetch auto subtitles only; these are derived matching evidence, never clip assets."""
    tool = shutil.which("yt-dlp", path=f"{ROOT / '.venv/bin'}:{os.environ.get('PATH', '')}")
    if not tool:
        raise ValueError("yt-dlp not installed")
    out = dossier / "facts/subs"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [tool, "--no-playlist", "--ignore-errors", "--retries", "5", "--skip-download",
               "--write-auto-subs", "--sub-langs", "en,ne", "--output", str(Path(tmp) / "%(id)s.%(ext)s"), job.url]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=CLIP_TIMEOUT_S)
        files = sorted(list(Path(tmp).glob("*.vtt")) + list(Path(tmp).glob("*.srt")))
        if run.returncode or not files:
            raise ValueError(f"yt-dlp subtitles failed: {(run.stderr.strip() or run.stdout.strip())[-500:]}")
        saved = []
        for path in files:
            target = out / path.name
            shutil.copyfile(path, target)
            saved.append(target)
        return saved


# ---------- batch queue ----------

COMMANDS = {"doc": doc, "image": image, "screenshot": screenshot, "clip": clip, "subs": subs}


def job_key(job):
    return "|".join((job.get("kind", ""), sh.canonical_url(job["url"]), str(job.get("start", "")), str(job.get("end", ""))))


def read_jobs(path, defaults):
    """Accept a text file (one URL per line), a JSON list of URLs/job objects, or a {"jobs": [...]} queue file."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        data = json.loads(text)
        items = data.get("jobs", []) if isinstance(data, dict) else data
    else:
        items = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    jobs = []
    for item in items:
        job = {**defaults, **({"url": item} if isinstance(item, str) else item)}
        if job.get("kind") not in COMMANDS or not job.get("url"):
            raise ValueError(f"bad job (needs url and kind in {sorted(COMMANDS)}): {item!r}")
        jobs.append({k: v for k, v in job.items() if k not in ("status", "error", "result", "updated_at_utc")})
    return jobs


def recorded_doc(dossier, url):
    """doc_id already captured from this URL; dynamic HTML hashes differ per fetch, so SHA alone cannot dedupe it."""
    path = dossier / "documents/manifest.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["documents"] if path.exists() else []
    return next((r["doc_id"] for r in rows if r.get("source_url") == sh.canonical_url(url)), None)


def batch(dossier, args):
    queue_path = dossier / "scrape_queue.json"
    queue = json.loads(queue_path.read_text(encoding="utf-8")) if queue_path.exists() else {"jobs": []}
    known = {job_key(j) for j in queue["jobs"]}
    for job in read_jobs(args.urls_file, {"kind": args.kind, "category": args.category, "tier": args.tier}):
        if job_key(job) not in known:
            queue["jobs"].append({**job, "status": "pending"})
            known.add(job_key(job))
    sh.atomic_json(queue_path, queue)
    for job in queue["jobs"]:
        if job["status"] == "done":
            continue
        try:
            existing = recorded_doc(dossier, job["url"]) if job["kind"] == "doc" else None
            job["result"] = existing or COMMANDS[job["kind"]](dossier, SimpleNamespace(**{"gallery": False, **job}))
            job["status"] = "done"
            job.pop("error", None)
        except (OSError, ValueError, subprocess.SubprocessError, StopIteration) as exc:
            job["status"], job["error"] = "failed", str(exc)
            log(dossier, "media_harvester", "ERROR", f"Harvest {job['kind']} {job['url']}", str(exc), "Rerun batch; failed jobs are retried")
        job["updated_at_utc"] = now()
        sh.atomic_json(queue_path, queue)  # checkpoint after every URL
    counts = {s: sum(j["status"] == s for j in queue["jobs"]) for s in ("done", "failed", "pending")}
    print(f"Batch: {counts} -> {queue_path}")
    return counts["failed"] == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("doc", help="fetch a document into documents/ (manifest, Preeti/OCR, tables, embedded images)")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True); p.add_argument("--wayback", default="")
    p.add_argument("--category", required=True); p.add_argument("--tier", type=int, choices=(1, 2, 3), required=True)
    p = sub.add_parser("image", help="download an image (or a gallery with --gallery) into images/")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True); p.add_argument("--gallery", action="store_true")
    p = sub.add_parser("screenshot", help="full-page PNG of a web page into images/")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True)
    p = sub.add_parser("clip", help=f"download a <= {MAX_CLIP_SECONDS}s video clip into clips/")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True)
    p.add_argument("--start", required=True); p.add_argument("--end", required=True)
    p = sub.add_parser("subs", help="download auto-subtitles only into facts/subs/")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True)
    p = sub.add_parser("batch", help="resumable queue; state checkpointed in <dossier>/scrape_queue.json")
    p.add_argument("dossier_dir", type=Path); p.add_argument("urls_file", type=Path)
    p.add_argument("--kind", choices=sorted(COMMANDS), default="doc", help="default kind for bare URLs")
    p.add_argument("--category", default=""); p.add_argument("--tier", type=int, default=1)
    args = parser.parse_args()
    try:
        if args.command == "batch":
            return 0 if batch(args.dossier_dir, args) else 1
        print(COMMANDS[args.command](args.dossier_dir, args))
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        log(args.dossier_dir, "media_harvester", "ERROR", f"Harvest {args.command} {getattr(args, 'url', '')}", str(exc), "Inspect the error and retry")
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
