# news_24h — daily Nepali news bulletin (Phase 1)

The daily contract is `.claude/skills/news-24h-desk/SKILL.md`; the editor agent is `.claude/agents/news-desk.md`.

- One command: `./run_daily_news.sh` → `dossiers/daily-YYYY-MM-DD/` (NPT broadcast date: now + 8 h).
- Schedule: systemd user timer `nepal-news-daily.timer`, daily 21:00 NPT, building the next morning's bulletin (dossier named for that morning) so the MP4 is ready by 05:00 (`Persistent=true`). Sources in `systemd/`; after editing them: `install -m 644 systemd/* ~/.config/systemd/user/ && systemctl --user daemon-reload`. Status: `systemctl --user list-timers nepal-news-daily.timer`; logs: `journalctl --user -u nepal-news-daily` and `../logs/daily-*.log`.
- Social: `kind: "bluesky"` feeds (`actor` = handle) → per-bucket `social_posts[]`, reaction only, never stories.
- Scraper: `../.venv/bin/python scripts/news_24h.py <dossier> [--hours 24] [--max-clips 8]` → `facts/breaking_24h_segmented.json`, `facts/articles/`, `images/`, `documents/`, `clips/` manifests.
- Feeds and buckets: `sources/feeds_24h.json`, `sources/segments_schema.json`. Set `"enabled": false` plus `disabled_reason` instead of deleting a dead feed.
- Downloads go through `../scripts/media_harvester.py` / `../scripts/fetch_engine.py` only. Never use `curl` or `wget`.
- Verify: `python3 ../scripts/verify_dossier.py --mode daily_assets|daily_news <dossier>`. Gaps: `python3 ../scripts/audit_logger.py audit_run --mode daily_news <dossier>`.
- Phase 2 (video) reads only `production/storyboard.json`, `production/narration_script_ne.txt` and the three manifests.
- Tests: `../.venv/bin/python -m unittest discover -s tests`.
