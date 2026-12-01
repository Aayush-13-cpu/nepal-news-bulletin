# Nepal 24-Hour News Automation

This repository runs one automation: a last-24-hours Nepali news pipeline that scrapes, clusters and segments stories and harvests their assets.

## Run

- Harvest: `python3 news_24h/scripts/news_24h.py <dossier_dir> [--hours 24] [--max-clips 8]` (re-execs into `.venv`). Feeds live in `news_24h/sources/feeds_24h.json`; segment schema in `news_24h/sources/segments_schema.json`. Output: `facts/breaking_24h_segmented.json` plus `documents/`, `images/`, `clips/` manifests.
- Verify assets: `python3 scripts/verify_dossier.py --mode daily_assets <dossier_dir>`; full daily package: `--mode daily_news`.
- One-command daily run: `news_24h/run_daily_news.sh`. Unit tests: `.venv/bin/python -m unittest discover -s tests` (and `-s news_24h/tests`).

## Asset invariants

- `documents/`, `images/`, `clips/` hold immutable raw assets. Never edit, crop, annotate or overwrite them; derived output goes in `facts/` (PDF `.unicode.txt` sidecars are the one identified exception).
- Each folder's `manifest.json` lists every asset with its id (`doc-`/`img-`/`clip-<sha256>`), `filename`, `source_url`, `downloaded_at_utc` and `sha256`; the SHA-256 must match the bytes.
- Route ALL downloads through `scripts/media_harvester.py {doc|image|screenshot|clip|batch}` (backed by `scripts/fetch_engine.py`), never raw `curl`/`wget`/`yt-dlp`. This gives 4-tier escalation (HTTP impersonation → JS render → stealth Cloudflare bypass → Wayback), the `.gov.np`-only TLS fallback, bot-wall rejection, Preeti/OCR decoding and SHA-256 dedup.
- Call `python3 scripts/audit_logger.py log <dossier_dir> --stage <stage> --type <ERROR|INTENDED_NOT_DONE|WARNING> --intended "..." --actual "..." --fix "..."` whenever a download fails, a host is unreachable, a Preeti PDF cannot be decoded, or an intended step cannot be completed. Failures go to `facts/error_and_gap_log.md` and `logs/pipeline_errors.jsonl`.

