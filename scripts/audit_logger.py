#!/usr/bin/env python3
"""Append pipeline errors and observable missing deliverables to both logs."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent


def log(dossier, stage, kind, intended, actual, fix):
    entry = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "dossier": str(dossier.resolve()),
             "stage": stage, "type": kind, "intended": intended, "actual": actual, "fix": fix}
    global_log = ROOT / "logs/pipeline_errors.jsonl"
    global_log.parent.mkdir(parents=True, exist_ok=True)
    with global_log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    report = dossier / "facts/error_and_gap_log.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    new = not report.exists() or report.stat().st_size == 0
    with report.open("a", encoding="utf-8") as f:
        if new:
            f.write("| UTC | Stage | Type | Intended | Actual | Fix |\n| --- | --- | --- | --- | --- | --- |\n")
        values = [entry[k] for k in ("timestamp_utc", "stage", "type", "intended", "actual", "fix")]
        f.write("| " + " | ".join(str(v).replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>").replace("\r", "") for v in values) + " |\n")


def audit_daily(dossier):
    """Daily news dossier: every empty bucket and every missing Phase 1 deliverable is an INTENDED_NOT_DONE gap."""
    def gap(intended, actual, fix):
        log(dossier, "audit_run", "INTENDED_NOT_DONE", intended, actual, fix)
    try:
        data = json.loads((dossier / "facts/breaking_24h_segmented.json").read_text(encoding="utf-8"))
        buckets = data["buckets"]
    except (OSError, ValueError, KeyError, TypeError):
        gap("Scrape last-24h stories", "facts/breaking_24h_segmented.json missing or invalid", "Run news_24h/scripts/news_24h.py")
        buckets = []
    for bucket in buckets:
        if isinstance(bucket, dict) and not bucket.get("stories"):
            gap(f"Fill bucket {bucket.get('segment')}/{bucket.get('scope')}", "0 stories in the 24h window", "Add or repair feeds for this bucket in news_24h/sources/feeds_24h.json")
    for name in ("DAILY_BRIEF_NE.md", "production/narration_script_ne.txt", "production/storyboard.json"):
        path = dossier / name
        if not path.is_file() or not path.stat().st_size:
            gap(f"Produce {name}", f"{name} missing or empty", "Rerun the news-desk agent")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("log"); p.add_argument("dossier", type=Path)
    p.add_argument("--stage", required=True); p.add_argument("--type", choices=("ERROR", "INTENDED_NOT_DONE", "WARNING"), required=True)
    p.add_argument("--intended", required=True); p.add_argument("--actual", required=True); p.add_argument("--fix", required=True)
    p = sub.add_parser("audit_run"); p.add_argument("dossier", type=Path)
    p.add_argument("--mode", choices=("daily_news",), default="daily_news")
    args = parser.parse_args()
    try:
        if args.command == "log": log(args.dossier, args.stage, args.type, args.intended, args.actual, args.fix)
        else: audit_daily(args.dossier)
    except OSError as exc:
        print(f"Audit logging failed: {exc}", file=sys.stderr); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
