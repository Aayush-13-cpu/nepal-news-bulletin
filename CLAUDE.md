@AGENTS.md

Read `README.md` before changing the pipeline: stages, file map, data contracts, where to change each thing, troubleshooting.

# Claude Code specifics

- Downloads: use `python3 scripts/media_harvester.py` (see AGENTS.md). Never `curl`, `wget`, or ad-hoc scripts.
  - `doc <dossier> --url U --category C --tier N` — document → `documents/` + manifest, `.unicode.txt`, tables in `facts/pdf_tables/`, embedded charts/maps (>300 px) → `images/`.
  - `image <dossier> --url U [--gallery]` · `screenshot <dossier> --url U` · `clip <dossier> --url U --start 1:05 --end 1:50`
  - `batch <dossier> <urls.txt|jobs.json> [--kind doc --category C --tier N]` — resumable; rerun after interruptions.
- Quick probe of a URL without saving: `.venv/bin/python scripts/fetch_engine.py <url> [--dossier D]`.
- Scraper skills (`scrapling`, `crawl4ai`, `web-scraping`, `media-clip-harvester`) live in `.agents/skills/`; `.claude/skills` is a symlink to it.
- Subagent: `.claude/agents/media-harvester.md`.
