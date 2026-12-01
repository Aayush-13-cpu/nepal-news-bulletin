#!/usr/bin/env python3
"""Create source search plans and ingest immutable dossier assets."""
import argparse
import functools
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib import robotparser
from audit_logger import log
import fetch_engine

REGISTRY = Path(__file__).resolve().parent.parent / "sources/source_registry.json"
USER_AGENT = "NepalInvestigationArchive/1.0 (+evidence-preservation; contact=local)"
DOCUMENT_SUFFIXES = {".pdf", ".html", ".htm", ".txt", ".csv", ".json", ".doc", ".docx", ".xlsx"}


class LinkCollector(HTMLParser):
    """Collect links and visible anchor text without executing page content."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._href = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join(" ".join(self._text).split())))
            self._href = None
            self._text = []


def is_preeti_encoded(text):
    markers = ("g]kfn", "ljb]zL", "k|", "x¿", "÷", "«", "@)", "df ", "sf] ")
    compact = sum(not c.isspace() for c in text)
    devanagari = sum("\u0900" <= c <= "\u097f" for c in text)
    hits = sum(text.count(marker) for marker in markers)
    return compact > 0 and devanagari / compact < 0.01 and hits >= 2 and hits / compact >= 0.005


LEGACY_NEPALI_FONTS = {"preeti": "Preeti", "kantipur": "Kantipur", "sagarmatha": "Sagarmatha",
                       "fontasy himali": "FONTASY_HIMALI_TT", "pcs nepali": "PCS NEPALI"}


@functools.lru_cache(maxsize=1)
def _font_mapper():
    import npttf2utf
    return npttf2utf.FontMapper(str(Path(npttf2utf.__file__).with_name("map.json")))


def legacy_font_text(page, clip=None):
    """Text of a PyMuPDF page (or clip rect), converting only spans set in legacy Nepali fonts so Latin text and digits survive."""
    lines = []
    for block in page.get_text("dict", clip=clip)["blocks"]:
        for line in block.get("lines", []):
            parts = []
            for span in line["spans"]:
                base = span["font"].split("+", 1)[-1].lower()
                font = next((name for key, name in LEGACY_NEPALI_FONTS.items() if key in base), None)
                parts.append(_font_mapper().map_to_unicode(span["text"], from_font=font) if font else span["text"])
            lines.append("".join(parts))
    return "\n".join(lines)


def extract_pdf(dossier, pdf):
    errors = []
    raw = ""
    if shutil.which("pdftotext"):
        result = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, errors="replace")
        if result.returncode: errors.append("pdftotext: " + result.stderr.strip())
        else: raw = result.stdout
    else:
        try:
            import pymupdf
            with pymupdf.open(pdf) as document: raw = "\f".join(page.get_text() for page in document)
        except ImportError: errors.append("pdftotext and PyMuPDF unavailable")
    preeti = is_preeti_encoded(raw)
    encoding = "preeti" if preeti else "unicode" if raw.strip() else "scanned"
    clean = raw if encoding == "unicode" else ""
    if preeti:
        try:
            import pymupdf  # font-aware: whole-text conversion would turn Latin digits into Devanagari letters
            with pymupdf.open(pdf) as document: candidate = "\f".join(legacy_font_text(page) for page in document)
            if not isinstance(candidate, str) or not any("\u0900" <= c <= "\u097f" for c in candidate): raise ValueError("converter returned no Devanagari")
            clean = candidate
        except (ImportError, ValueError, TypeError, AttributeError, KeyError) as exc:
            errors.append(f"Preeti conversion unavailable: {exc}")
    if not clean.strip() and encoding in ("preeti", "scanned"):
        if not shutil.which("pdftoppm") or not shutil.which("tesseract"):
            errors.append("OCR requires pdftoppm and tesseract with nep+eng language data")
        else:
            with tempfile.TemporaryDirectory() as tmp:
                prefix = str(Path(tmp) / "page")
                render = subprocess.run(["pdftoppm", "-png", "-r", "250", str(pdf), prefix], capture_output=True, text=True, errors="replace")
                pages = sorted(Path(tmp).glob("page-*.png"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))
                if render.returncode or not pages: errors.append("PDF rendering failed: " + render.stderr.strip())
                else:
                    texts = []
                    for page in pages:
                        result = subprocess.run(["tesseract", str(page), "stdout", "-l", "nep+eng"], capture_output=True, text=True, errors="replace")
                        if result.returncode: errors.append(f"OCR failed on {page.name}: {result.stderr.strip()}")
                        else: texts.append(result.stdout)
                    if len(texts) == len(pages): clean = "\n\f\n".join(texts)
    output = pdf.with_name(pdf.name + ".unicode.txt")
    if clean.strip():
        output.write_text(clean, encoding="utf-8")
    else:
        encoding = "failed" if encoding != "preeti" else "preeti"
    if errors:
        log(dossier, "ingest", "WARNING" if clean.strip() else "ERROR", "Extract readable Unicode PDF text", f"{pdf.name}: {'; '.join(errors)}", "Install poppler-utils, tesseract-ocr and tesseract-ocr-nep; retry extraction")
    return encoding, output.name if clean.strip() else ""


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
            temp = f.name
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def markdown_cell(value):
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def write_table(path, headers, rows, intro=""):
    """Write a compact human-readable report alongside machine JSON outputs."""
    lines = ([intro, ""] if intro else [])
    lines.extend([
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ])
    lines.extend("| " + " | ".join(markdown_cell(value) for value in row) + " |" for row in rows)
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def normalized_host(url):
    return urlparse(url).netloc.lower().removeprefix("www.").split(":", 1)[0]


def approved_hosts(registry, category):
    return {normalized_host(source["url"]) for source in registry.get(category, [])}


def is_approved_source(url, registry, category):
    host = normalized_host(url)
    return host in approved_hosts(registry, category) or host == "gov.np" or host.endswith(".gov.np")


def canonical_url(url):
    parsed = urlparse(url)
    query = "&".join(part for part in parsed.query.split("&") if part and not part.lower().startswith(("utm_", "fbclid=", "gclid=")))
    path = parsed.path.rstrip("/") or "/"
    return parsed._replace(scheme=parsed.scheme.lower(), netloc=normalized_host(url), path=path, query=query, fragment="").geturl()


def robots_allowed(url, dossier):
    parsed = urlparse(url)
    parser = robotparser.RobotFileParser()
    parser.set_url(f"{parsed.scheme}://{parsed.netloc}/robots.txt")
    try:
        parser.read()
    except (OSError, URLError, HTTPError) as exc:
        # An unreachable robots.txt means the host is down or has broken TLS; fetch_engine escalates to Wayback.
        log(dossier, "archivist", "WARNING", "Check robots.txt", f"{url}: could not retrieve robots.txt ({exc})", "Proceeding via fetch_engine tiers/Wayback")
        return
    if not parser.can_fetch(USER_AGENT, url):
        raise ValueError("robots.txt disallows this URL for the evidence collector")


def suffix_for(url, content_type):
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in DOCUMENT_SUFFIXES:
        return suffix
    return {"application/pdf": ".pdf", "text/html": ".html", "text/plain": ".txt", "application/json": ".json"}.get(content_type, ".bin")


def capture_url(args, registry, url):
    """Download one allowed URL, then ingest its exact bytes through the manifest path."""
    if not is_approved_source(url, registry, args.category):
        raise ValueError("URL host is not registered for this category and is not a Nepal government domain")
    robots_allowed(url, args.dossier_dir)
    fetched = fetch_engine.fetch(url, args.dossier_dir)
    content, content_type, final_url = fetched["content"], fetched["content_type"], fetched["final_url"]
    if not is_approved_source(final_url, registry, args.category):
        raise ValueError(f"redirected to an unapproved host: {normalized_host(final_url)}")
    with tempfile.NamedTemporaryFile(suffix=suffix_for(final_url, content_type), delete=False) as temporary:
        temporary.write(content)
        temporary_path = Path(temporary.name)
    try:
        ingest(SimpleNamespace(dossier_dir=args.dossier_dir, category=args.category, tier=args.tier, file_path=temporary_path, url=url,
                               wayback=fetched["wayback_url"] or getattr(args, "wayback", ""), fetched_via=fetched["fetched_via"]), registry)
    finally:
        temporary_path.unlink(missing_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    return {"url": url, "final_url": final_url, "content_type": content_type, "sha256": digest, "doc_id": "doc-" + digest, "bytes": content,
            "fetched_via": fetched["fetched_via"], "wayback_url": fetched["wayback_url"]}


def plan(args, registry):
    matrix = {}
    for category, sources in registry.items():
        matrix[category] = []
        for source in sources:
            host = urlparse(source["url"]).netloc
            matrix[category].append({"source_id": source["id"], "queries": [
                f"site:{host} {args.en}", f"site:{host} {args.ne}",
                f"site:{host} {args.en} {args.ne}"],
                "wayback_cdx_url": "https://web.archive.org/cdx/search/cdx?" + urlencode({
                    "url": host + "/*", "output": "json", "filter": "statuscode:200"})})
    atomic_json(args.dossier_dir / "search_matrix.json", matrix)
    write_plan_table(args.dossier_dir, matrix)
    print(f"Created search matrix for {len(matrix)} categories")


def write_plan_table(dossier_dir, matrix):
    table_rows = []
    for category, entries in matrix.items():
        for entry in entries:
            table_rows.append((category, entry["source_id"], "<br>".join(entry["queries"]), entry["wayback_cdx_url"]))
    write_table(dossier_dir / "search_matrix.md", ("Category", "Source", "Exact queries", "Wayback CDX"), table_rows,
                "# Search discovery matrix\n\nEvery row is a reproducible source/query route. JSON remains the machine-readable source of this plan.")


def ingest(args, registry):
    if args.category not in registry:
        raise ValueError(f"unknown category: {args.category}")
    if args.tier not in {source["tier"] for source in registry[args.category]}:
        raise ValueError("tier is not present in the selected category")
    source = args.file_path.resolve(strict=True)
    if not source.is_file():
        raise ValueError("asset must be a file")
    docs = args.dossier_dir / "documents"
    docs.mkdir(parents=True, exist_ok=True)
    manifest_path = docs / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"documents": []}
    if not isinstance(manifest, dict) or not isinstance(manifest.get("documents"), list):
        raise ValueError("manifest must contain a documents array")
    digest = hashlib.sha256()
    with source.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    sha = digest.hexdigest()
    dest = docs / (sha + source.suffix.lower())
    doc_id = "doc-" + sha
    for row in manifest["documents"]:
        if row.get("doc_id") == doc_id or row.get("filename") == dest.name:
            # Identical bytes are already immutable evidence.  Do not create a
            # second listing that would later be mistaken for separate news.
            print(f"Duplicate skipped: {doc_id} is already recorded in manifest")
            return doc_id
    if dest.exists():
        raise ValueError(f"destination already exists: {dest}")
    # Exclusive creation avoids overwriting raw assets even if another ingest races.
    with source.open("rb") as src, dest.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    row = {"doc_id": doc_id, "filename": dest.name, "source_url": args.url,
           "wayback_url": args.wayback, "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
           "sha256": sha, "category": args.category, "tier": args.tier}
    if getattr(args, "fetched_via", ""):
        row["fetched_via"] = args.fetched_via
    manifest["documents"].append(row)
    atomic_json(manifest_path, manifest)
    if source.suffix.lower() == ".pdf":
        row["encoding_detected"], row["extracted_text_file"] = extract_pdf(args.dossier_dir, dest)
        atomic_json(manifest_path, manifest)
    print(f"Ingested {doc_id}: {dest}")
    return doc_id


def discover(args, registry):
    """Discover and preserve linked documents from an approved index page."""
    seed = canonical_url(args.url)
    seed_capture = capture_url(args, registry, seed)
    if seed_capture["content_type"] != "text/html":
        raise ValueError("discovery URL did not return HTML; use fetch for a direct document")
    parser = LinkCollector()
    parser.feed(seed_capture["bytes"].decode("utf-8", errors="replace"))
    terms = tuple(part.casefold() for part in (args.en, args.ne) if part.strip())
    candidates, seen = [], {seed}
    for href, label in parser.links:
        absolute = canonical_url(urljoin(seed, href))
        parsed = urlparse(absolute)
        haystack = f"{label} {absolute}".casefold()
        document_like = Path(parsed.path).suffix.lower() in DOCUMENT_SUFFIXES
        relevant = not terms or any(term in haystack for term in terms)
        if parsed.scheme not in {"http", "https"} or absolute in seen or not (document_like or relevant):
            continue
        seen.add(absolute)
        candidates.append({"url": absolute, "label": label, "approved": is_approved_source(absolute, registry, args.category)})
    results, captured_count = [], 0
    for candidate in candidates:
        if not candidate["approved"]:
            results.append({**candidate, "status": "SKIPPED_UNAPPROVED_HOST", "doc_id": "", "detail": "outside selected source scope"})
        elif captured_count >= args.max_links:
            results.append({**candidate, "status": "NOT_CAPTURED_LIMIT", "doc_id": "", "detail": f"max-links={args.max_links}"})
        else:
            try:
                captured = capture_url(args, registry, candidate["url"])
                captured_count += 1
                results.append({**candidate, "status": "CAPTURED", "doc_id": captured["doc_id"], "detail": captured["content_type"]})
            except ValueError as exc:
                log(args.dossier_dir, "archivist", "WARNING", "Capture a discovered authoritative document", f"{candidate['url']}: {exc}", "Record the URL and retry after resolving access or robots restrictions")
                results.append({**candidate, "status": "FAILED", "doc_id": "", "detail": str(exc)})
    report = {"schema_version": 1, "seed": {key: value for key, value in seed_capture.items() if key != "bytes"},
              "generated_at_utc": datetime.now(timezone.utc).isoformat(), "results": results}
    limited = sum(1 for item in results if item["status"] == "NOT_CAPTURED_LIMIT")
    if limited:
        log(args.dossier_dir, "archivist", "WARNING", "Capture every discovered authoritative document",
            f"{limited} approved candidate URL(s) were deferred by max-links={args.max_links}",
            "Rerun discover with a larger --max-links value; the table report preserves every deferred URL")
    atomic_json(args.dossier_dir / "facts" / "discovery_results.json", report)
    write_table(args.dossier_dir / "facts" / "discovery_report.md", ("Anchor text", "URL", "Authenticity scope", "Capture status", "doc_id / detail"),
                [(item["label"], item["url"], "approved" if item["approved"] else "outside scope", item["status"], item["doc_id"] or item["detail"]) for item in results],
                "# Discovery and document capture\n\nEvery candidate found on the selected index page is recorded. Raw captured assets are listed in the manifest; skipped or failed candidates remain visible here.")
    print(f"Discovery completed: {len(results)} candidate link(s); results saved in facts/discovery_results.json and facts/discovery_report.md")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--en", required=True); p.add_argument("--ne", required=True)
    p = sub.add_parser("ingest")
    p.add_argument("dossier_dir", type=Path); p.add_argument("file_path", type=Path)
    p.add_argument("--url", required=True); p.add_argument("--wayback", default="")
    p.add_argument("--category", required=True); p.add_argument("--tier", type=int, choices=(1, 2, 3), required=True)
    p = sub.add_parser("fetch", help="download an approved source URL and ingest its immutable bytes")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True); p.add_argument("--wayback", default="")
    p.add_argument("--category", required=True); p.add_argument("--tier", type=int, choices=(1, 2, 3), required=True)
    p = sub.add_parser("discover", help="scrape an approved index page and capture relevant document links")
    p.add_argument("dossier_dir", type=Path); p.add_argument("--url", required=True); p.add_argument("--en", default=""); p.add_argument("--ne", default="")
    p.add_argument("--category", required=True); p.add_argument("--tier", type=int, choices=(1, 2, 3), required=True)
    p.add_argument("--max-links", type=int, default=100)
    p = sub.add_parser("render-search-table", help="render the existing JSON search matrix as a Markdown table")
    p.add_argument("dossier_dir", type=Path)
    args = parser.parse_args()
    try:
        registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        if args.command in {"ingest", "fetch", "discover"}:
            if args.category not in registry:
                raise ValueError(f"unknown category: {args.category}")
            if args.tier not in {source["tier"] for source in registry[args.category]}:
                raise ValueError("tier is not present in the selected category")
        if args.command == "plan": plan(args, registry)
        elif args.command == "ingest": ingest(args, registry)
        elif args.command == "fetch": capture_url(args, registry, canonical_url(args.url))
        elif args.command == "discover":
            if args.max_links < 1: raise ValueError("max-links must be at least 1")
            discover(args, registry)
        else:
            existing = json.loads((args.dossier_dir / "search_matrix.json").read_text(encoding="utf-8"))
            if not isinstance(existing, dict): raise ValueError("search_matrix.json must be an object")
            write_plan_table(args.dossier_dir, existing)
            print("Rendered search_matrix.md")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        try:
            log(args.dossier_dir, args.command, "ERROR", "Complete source harvesting", str(exc), "Inspect the input and retry")
        except OSError as log_exc:
            print(f"Error logging failed: {log_exc}", file=sys.stderr)
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
