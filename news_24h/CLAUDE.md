# news_24h — daily Nepali news bulletin (Phase 1)

The daily contract is `.claude/skills/news-24h-desk/SKILL.md`; the editor agent is `.claude/agents/news-desk.md`.

- One command (laptop terminal): `news_24h/bulletin.sh [12|24]` from the repo root. It starts `.github/workflows/daily-bulletin.yml` on free GitHub runners, waits, pulls the dossier and downloads the MP4 into `dossiers/daily-<id>/production/`. `REDO=<id>` re-voices and re-renders a pushed dossier.
- Editions: 12 h (default) -> `daily-YYYY-MM-DD-am` (02:30 run, 05:00 upload) and `-pm` (14:30 run, 17:00 upload); 24 h -> `daily-YYYY-MM-DD` (broadcast morning, now + 8 h). Release tag `bulletin-<id>`.
- Pipeline, no paid service: `RENDER=github ./run_daily_news.sh` (scrape, open-source desk Gemma 4 26B-A4B on CPU following the SKILL.md running order and `programme_checks`, dossier push) -> Microsoft Nepali neural voice (edge-tts, `voice_open.py --engine edge`; `--engine parler` keeps Indic Parler-TTS) -> render on ubuntu-24.04 + package -> public release. `USE_CLAUDE=1` tries the Claude desk first (laptop only). Secret: `HF_TOKEN`.
- Schedule: systemd user timer `nepal-news-daily.timer` (02:30 and 14:30 NPT) runs `bulletin.sh 12`; GitHub has no cron (it fired 14.5 h late on 2026-12-10). Sources in `systemd/`; after editing: `install -m 644 systemd/* ~/.config/systemd/user/ && systemctl --user daemon-reload`. Logs: `journalctl --user -u nepal-news-daily`.
- Delivery and music: `voice_open.py` (`TONES`, `breaths()`, `pace()`, `say_text()`) shapes speech only, never the script; `render_bulletin.py` (`soundtrack()`, `BGM_*` cut points measured for the one MP3 in `../bgm/`) arranges the music. Full map of what to change where: `../README.md`.
- Social: `kind: "bluesky"` feeds (`actor` = handle) → per-bucket `social_posts[]`, reaction only, never stories.
- Scraper: `../.venv/bin/python scripts/news_24h.py <dossier> [--hours 24] [--max-clips 8]` → `facts/breaking_24h_segmented.json`, `facts/articles/`, `images/`, `documents/`, `clips/` manifests.
- Feeds and buckets: `sources/feeds_24h.json`, `sources/segments_schema.json`. Set `"enabled": false` plus `disabled_reason` instead of deleting a dead feed.
- Downloads go through `../scripts/media_harvester.py` / `../scripts/fetch_engine.py` only. Never use `curl` or `wget`.
- Verify: `python3 ../scripts/verify_dossier.py --mode daily_assets|daily_news <dossier>`. Gaps: `python3 ../scripts/audit_logger.py audit_run --mode daily_news <dossier>`.
- Phase 2 (video) reads only `production/storyboard.json`, `production/narration_script_ne.txt` and the three manifests.
- Tests: `../.venv/bin/python -m unittest discover -s tests`.
