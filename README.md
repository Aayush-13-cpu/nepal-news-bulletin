# News Savy: automated Nepali news bulletin

One terminal command scrapes the last 12 hours of Nepali and world news, writes a professional Nepali bulletin, voices it, renders a 1080p video and gives you an MP4 with its YouTube title, description, chapters and thumbnail.

The heavy work runs on free GitHub runners, so an ordinary laptop is enough. No paid service and no Claude subscription is needed to make a video. Uploading to YouTube is always done by hand.

```bash
news_24h/bulletin.sh
```

**Contents:** [Make your first video](#1-make-your-first-video) · [Daily use](#2-daily-use) · [How the pipeline works](#3-how-the-pipeline-works) · [File map](#4-file-map) · [Data contracts](#5-data-contracts) · [Change things](#6-change-things) · [Work on it locally](#7-work-on-it-locally) · [Troubleshooting](#8-troubleshooting) · [Rules for Claude and other agents](#9-rules-for-claude-and-other-agents) · [Before you publish](#10-before-you-publish)

---

## One command for everything

```bash
python3 generate.py                   # the long bulletin and the daily reel with its posts, side by side
python3 generate.py long --hours 24   # only the bulletin (12 hours by default); --redo ID renders one again
python3 generate.py short             # only the reel and posts; --story F renders shorts/stories/F
```

Both are built on GitHub's runners and downloaded here: the bulletin into its dossier's `production/`, the reel and posts into `shorts/output/<release>/`. The reel lives in [`shorts/`](shorts/README.md) (workflow `news-short.yml`); everything below is about the long bulletin. `news_24h/bulletin.sh` still works and calls `generate.py long`.

---

## 1. Make your first video

You need a GitHub account, `git`, the [GitHub CLI `gh`](https://cli.github.com) and `bash` (Linux, macOS, or WSL on Windows). You do **not** need Python or ffmpeg for this section.

1. **Fork** this repository on GitHub. The build commits to the repository and creates releases, so it must be your own copy. Keep the fork public: GitHub's standard runners are free for public repositories.
2. In your fork, open the **Actions** tab and enable workflows. GitHub switches them off in new forks.
3. Clone your fork and sign in. The history is large (old dossiers with photos), so take only the latest commit:

   ```bash
   gh auth login
   git clone --depth 1 https://github.com/<your-user>/nepal-news-bulletin.git
   cd nepal-news-bulletin
   gh repo set-default <your-user>/nepal-news-bulletin
   ```

   Do not skip `gh repo set-default`. In a fork, `gh` may otherwise talk to the original repository.
4. Build:

   ```bash
   news_24h/bulletin.sh
   ```

It prints the link of the run, waits (about 75 to 100 minutes), then downloads the video and prints its path. You can also start the build from the Actions tab (**daily-bulletin → Run workflow**) and take the MP4 from the **Releases** page.

No secrets are required. The optional repository secret `HF_TOKEN` (a Hugging Face read token) is passed to the model download; the default writing model is not gated.

## 2. Daily use

| Command (from the repository root) | Result |
| --- | --- |
| `news_24h/bulletin.sh` | 12-hour edition, the default |
| `news_24h/bulletin.sh 24` | 24-hour bulletin |
| `REDO=2026-12-12-am news_24h/bulletin.sh` | Voices and renders an existing script again, without scraping or writing |

**Two editions a day.** Nepal time (NPT, UTC+5:45) decides the name: the build takes the time three hours from now.

| Start the build | Edition id | Meant for |
| --- | --- | --- |
| About 02:30 NPT (any time 21:00–09:00) | `YYYY-MM-DD-am` | 05:00 upload |
| About 14:30 NPT (any time 09:00–21:00) | `YYYY-MM-DD-pm` | 17:00 upload |

A 24-hour bulletin is named `YYYY-MM-DD`, for the date eight hours from now.

**What you get**, in `news_24h/dossiers/daily-<id>/production/`:

| File | Use |
| --- | --- |
| `khullamunch_daily_<id>.mp4` | The video. It is not in git; it lives on the release `bulletin-<id>` |
| `youtube_title.txt`, `youtube_description.md`, `thumbnail.png` | Paste and upload in YouTube Studio |
| `REVIEW.md` | Checklist to go through before uploading |

**Upload:** watch the video, go through `REVIEW.md`, upload by hand, and set *Altered or synthetic content* to **Yes** because the voice is AI.

**Run it on a timer (optional, Linux).** `news_24h/systemd/` holds a timer for 02:30 and 14:30 NPT. The service file contains the original author's paths, so replace them while installing:

```bash
mkdir -p ~/.config/systemd/user
sed -e "s|/home/sisyphus/Music/live/news channel|$PWD|g" -e "s|/home/sisyphus|$HOME|g" news_24h/systemd/nepal-news-daily.service > ~/.config/systemd/user/nepal-news-daily.service
cp news_24h/systemd/nepal-news-daily.timer ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now nepal-news-daily.timer
```

The computer must be on and online. GitHub's own cron is not used because it once fired 14.5 hours late.

## 3. How the pipeline works

```
bulletin.sh (your terminal)
   │  gh workflow run daily-bulletin.yml
   ▼
JOB desk ──────────────────────────────────────────────  ubuntu-latest, CPU
   news_24h.py          scrape feeds, cluster, score, download assets
   verify_dossier.py    --mode daily_assets   (every file matches its SHA-256)
   desk_open.py plan    choose stories, lead, focus, pictures
   desk_open.py write   Gemma 4 writes the Nepali script
   verify_dossier.py    --mode daily_news     (running order, storyboard contract)
   commit + push        news_24h/dossiers/daily-<id>/
   ▼
JOB voice ─────────────────────────────────────────────  ubuntu-latest
   voice_open.py        one WAV + sentence timings per beat  → artifact audio-0
   ▼
JOB render ────────────────────────────────────────────  ubuntu-24.04
   render_bulletin.py   1080p video, music, loudness
   package_youtube.py   title, description, chapters, thumbnail, REVIEW.md
   commit + push, then release bulletin-<id> with the MP4
   ▼
bulletin.sh pulls the commit and downloads the MP4
```

`.github/workflows/daily-bulletin.yml` defines the jobs. `news_24h/run_daily_news.sh` is the working part of the `desk` job.

### Scrape: `news_24h/scripts/news_24h.py` (plain code, no LLM)

- Reads the enabled feeds in `news_24h/sources/feeds_24h.json`: RSS, Google News queries, YouTube channels and Bluesky accounts.
- Keeps only items published inside the window, in Nepal time.
- Merges reports of the same event by URL and headline similarity, and drops stories already covered in the previous three days' dossiers. This is why recent dossiers must stay in git.
- Sorts stories into four segments (political, economical, financial, sports), each national and international, using the keywords in `segments_schema.json`.
- Gives each story a `news_value` score from coverage, official sources, Nepal relevance and freshness.
- Downloads article text, lead images, official PDFs (with Preeti font and OCR decoding) and strictly matched clips. `scripts/fetch_engine.py` tries four ways in turn: normal HTTP, JavaScript browser, stealth browser, Wayback Machine.

### Write: `news_24h/scripts/desk_open.py`

- `plan` applies the programme caps and gives each story a writing task, a word budget and its visuals.
- `write` runs Gemma 4 26B-A4B (GGUF, 13.6 GB) with llama.cpp on the runner's CPU.
- Code, not the model, guards the facts. Answers with Latin letters or numbers missing from the source are tried up to three times, then cleaned or dropped. Every repair is listed in `production/desk_gaps.txt`.
- Most stories end with one "value line" (why it matters, a comparison, the key figure). `already_said()` leaves it out when the story has already said the same thing.
- Code also assembles the running order: four-headline open → lead story → segments → recap → sign-off with the AI-voice disclosure. One story can get a longer analysis (विश्लेषण).

The editorial rules are in `news_24h/.claude/skills/news-24h-desk/SKILL.md`. `programme_checks()` in `scripts/verify_dossier.py` enforces the measurable ones: at most 16 stories, 4 sports and 40% international; a value line marked on at least 80% of stories; 8 to 15 minutes; no photos or clips on casualty stories.

### Voice: `news_24h/scripts/voice_open.py`

- Uses Microsoft's Nepali neural voice `ne-NP-HemkalaNeural` through `edge-tts`. It is free and needs no key, but it is an online service and not open source. `--engine parler` selects the open-source Indic Parler-TTS, which needs a GPU, extra packages and access to a gated model, and sounds less fluent.
- `say_text()` turns written text into spoken text: numbers into Nepali words, currency after the amount, ordinals, case endings, abbreviations from `lexicon_ne.json`.
- `breaths()` adds short breaths in long sentences. `TONES` shifts rate and pitch for headlines, sombre stories, sports and the close. `pace()` sets the pauses between sentences.
- These changes are only for the ear. The on-screen text and the script stay as written.

### Render: `news_24h/scripts/render_bulletin.py`

- Cuts pictures on sentence boundaries using the voice timings. Adds lower thirds, ticker, data cards, camera moves and brand wipes.
- `soundtrack()` arranges the track in `bgm/`: theme on the open and segment bumpers, quieter beds under speech, softer under sombre stories, and the track's final hit near the very end.
- Masters to −14 LUFS with true peak at or below −1 dBTP.

### Package: `news_24h/scripts/package_youtube.py`

Writes the title, the description (chapters from the real timings, a source link for each story, disclosure), the thumbnail and the review checklist.

## 4. File map

| Path | What it is |
| --- | --- |
| `news_24h/bulletin.sh` | The command you run |
| `news_24h/run_daily_news.sh` | Scrape → verify → write → verify → push |
| `.github/workflows/daily-bulletin.yml` | The three GitHub jobs |
| `.github/workflows/tests.yml` | Unit tests on every push |
| `news_24h/scripts/` | Pipeline steps, described above. `kaggle_job.py` is the older Kaggle GPU route |
| `news_24h/sources/feeds_24h.json` | News sources |
| `news_24h/sources/segments_schema.json` | Segments, Nepali labels, sorting keywords |
| `news_24h/sources/lexicon_ne.json` | Pronunciation fixes |
| `news_24h/sources/brand/` | Channel logo |
| `bgm/` | Background music (one MP3) |
| `scripts/fetch_engine.py`, `media_harvester.py`, `source_harvester.py` | All downloading, manifests, PDF decoding |
| `scripts/verify_dossier.py` | Asset and programme checks; standard library only |
| `scripts/audit_logger.py` | Error and gap log |
| `sources/source_registry.json` | Approved document sources |
| `news_24h/dossiers/daily-<id>/` | One folder per bulletin |
| `news_24h/tests/`, `tests/` | Unit tests |
| `news_24h/kaggle/`, `improvement/` | Kaggle kernel and notes from earlier improvement rounds; not used by the daily build |
| `AGENTS.md`, `CLAUDE.md`, `news_24h/CLAUDE.md` | Instructions for coding agents |
| `requirements.txt` | Python packages and system tools for local work |

## 5. Data contracts

Each step talks to the next only through files in the dossier, so any step can be rerun or replaced alone.

```
news_24h/dossiers/daily-<id>/
├── documents/ images/ clips/       raw assets, each with manifest.json (id, filename, source_url, sha256)
├── facts/breaking_24h_segmented.json   scraper output: buckets[] → stories[]
├── facts/articles/                 full article texts
├── facts/error_and_gap_log.md      what failed or is missing
├── DAILY_BRIEF_NE.md               written summary with source links
└── production/
    ├── plan.json                   desk plan: one task per story
    ├── storyboard.json             THE contract between script, voice and video
    ├── narration_script_ne.txt     the same text for a human reader
    ├── audio/BEAT_xx.wav + .json   narration and sentence timings (not in git)
    └── video, title, description, thumbnail, REVIEW.md
```

`storyboard.json` is an array of beats in playing order. Each beat has these keys:

| Key | Meaning |
| --- | --- |
| `beat_id` | `BEAT_01`, `BEAT_02`, … |
| `segment`, `scope` | `political`, `economical`, `financial`, `sports`, `open` or `close`; `national`, `international` or null |
| `story_id` | The scraper's story id; null on bumpers |
| `narration_text_ne` | The spoken text |
| `estimated_duration_sec` | Planned length |
| `visual_type`, `asset_ref` | `BROLL_CLIP`, `IMAGE_PAN`, `DOCUMENT_HIGHLIGHT`, `DATA_CARD` or `SEGMENT_BUMPER`, and the asset id |
| `lower_third_title_ne`, `lower_third_source_ne` | On-screen text |
| `audio_cue` | Music choice: `intro_sting`, `segment_sting`, `bed_neutral`, `bed_urgent`, `bed_sports` or `outro_sting` |
| `role`, `value_kind` | Optional: `lead`, `focus` or `recap`; the kind of value line |

The full specification is in `SKILL.md`.

## 6. Change things

After any change, run the tests ([section 7](#7-work-on-it-locally)), commit, and push to `main`. The build always uses the code on GitHub's `main`, not your local files.

| I want to… | Edit |
| --- | --- |
| Add or stop a news source | `feeds_24h.json`. To stop one, set `"enabled": false` and a `disabled_reason`; do not delete it |
| Fix which segment a story lands in | Keywords in `segments_schema.json` |
| Fix how a word or abbreviation is pronounced | `lexicon_ne.json` |
| Change the voice | `NEWS_EDGE_VOICE` default in `voice_open.py` (the male voice is `ne-NP-SagarNeural`) |
| Change speed or pitch | `EdgeVoice.TONES` in `voice_open.py` |
| Change pauses and breaths | `pace()` and `BREATH_WORDS` in `voice_open.py` |
| Change music volume | `BED_LEVEL`, `THEME_LEVEL` and `GRAVE` in `render_bulletin.py` |
| Replace the music | See below |
| Change colours, logo, on-screen brand, tagline | `NAVY`, `BLUE`, `RED`, `TINT` (how dark photos behind text are), `LOGO`, `BRAND` and `TAGLINE` in `render_bulletin.py`; the image in `sources/brand/` |
| Change the spoken channel name, greeting, sign-off | `CHANNEL_NE`, `running_order()` and `outro()` in `desk_open.py` |
| Change the writing style | `SYSTEM` in `desk_open.py`. Update `SKILL.md` to match |
| Use another writing model | `OPEN_DESK_REPO` and `OPEN_DESK_FILE` defaults in `run_daily_news.sh` |
| Change story counts or length | Caps in `scripts/verify_dossier.py` **and** `TARGET_WORDS`, `BEAT_WORDS`, `MIN_STORIES` in `desk_open.py` **and** `SKILL.md` |
| Change title, description, thumbnail | `package_youtube.py` |

**Replacing the music.** Keep exactly one MP3 in `bgm/`. The cut points at the top of `render_bulletin.py` (`BGM_SECONDS`, `BGM_HIT`, `BGM_FINAL_HIT`, `BGM_BEDS`) are measured in seconds for the current recording. For a new track, set its length, its first and last big hits, and calm or driving sections for the beds. If the length does not match, the renderer prints a warning and uses synthesized music, so the video still builds.

**Try a voice, music or design change cheaply.** Push it, then run `REDO=<an existing id> news_24h/bulletin.sh`. This skips scraping and writing. It replaces the MP4 on that id's release; to keep the old one, start the workflow by hand with your own tag and take the MP4 from the Releases page:

```bash
gh workflow run daily-bulletin.yml -f date=<id> -f release_tag=voice-test
```

## 7. Work on it locally

Only needed to develop or test. Use Python 3.13, the version the build uses.

```bash
# Ubuntu / Debian / WSL
sudo apt-get install -y ffmpeg poppler-utils tesseract-ocr tesseract-ocr-nep fonts-noto-core python3-venv
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/crawl4ai-setup          # browsers for the JavaScript and stealth fetchers
.venv/bin/scrapling install
```

Run the tests. They need no network, model or GPU:

```bash
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m unittest discover -s news_24h/tests
```

Run steps one at a time:

```bash
D=news_24h/dossiers/daily-test
.venv/bin/python news_24h/scripts/news_24h.py $D --hours 12
.venv/bin/python scripts/verify_dossier.py --mode daily_assets $D
.venv/bin/python news_24h/scripts/desk_open.py plan $D
.venv/bin/python news_24h/scripts/desk_open.py write $D --model <model.gguf>   # see below
.venv/bin/python scripts/verify_dossier.py --mode daily_news $D
.venv/bin/python news_24h/scripts/voice_open.py $D
.venv/bin/python news_24h/scripts/render_bulletin.py $D
.venv/bin/python news_24h/scripts/package_youtube.py $D
```

- **Writing** needs `llama-cpp-python` and a 13.6 GB model, so leave it to GitHub unless your machine has well over 16 GB of RAM.
- **Voicing** an existing dossier works on any laptop and takes a few minutes.
- **Rendering** a full bulletin is slow on a laptop. On Linux, cap its memory so it cannot freeze the desktop: `systemd-run --user --scope -p MemoryMax=3G -p MemorySwapMax=1G <command>`. Avoid ffmpeg 8.0, which ran out of memory here; 7.1 works.
- To hear a change quickly, copy a dossier, cut its `storyboard.json` down to a few beats, then voice and render the copy.
- Do not commit test dossiers.

## 8. Troubleshooting

Start with `gh run view <run-id> --log-failed`, then read `facts/error_and_gap_log.md` in the dossier and the run's `desk-logs` artifact.

| Symptom | Cause and fix |
| --- | --- |
| `workflow run did not start`, or HTTP 403/404 from `gh` | Actions is disabled in the fork, or `gh` points at the original repository. Redo steps 2 and 3 of [section 1](#1-make-your-first-video) |
| Push is rejected in `desk` | `main` moved during the build. The script rebases and tries three times. If it still fails, two commits changed the same dossier; start the build again |
| `daily_news` verification fails | The message names the rule and often the beat. Fix the cause in `desk_open.py`; do not weaken the verifier |
| Few stories, or a segment is missing | Quiet news window or dead feeds; see the gap log. Many feeds failing together usually means a network problem |
| `edge-tts failed 5 times` | The Microsoft service was unavailable or `edge-tts` is outdated. Run again with `REDO=<id>`; if it persists, raise the version in **both** `requirements.txt` and `daily-bulletin.yml` |
| Render is killed or runs out of memory | Keep the render job on `ubuntu-24.04`; the 26.04 image ships ffmpeg 8.0 |
| `is not the measured track` warning | The file in `bgm/` changed. Update the cut points ([section 6](#6-change-things)) |
| A word is mispronounced | Add it to `lexicon_ne.json` |
| Voice succeeded but render failed | `gh workflow run daily-bulletin.yml -f date=<id> -f audio_run=<run-id>` reuses that run's audio |
| Boxes instead of Nepali letters in a local render | Install `fonts-noto-core`, or pass `--font-dir` |

## 9. Rules for Claude and other agents

Open Claude Code in the repository root. It loads `CLAUDE.md` and `AGENTS.md` by itself; this README gives the whole picture. Good first requests: "read README.md and explain the pipeline", "add this RSS feed to the financial segment", "make the sports voice slower and run the tests".

1. **Assets are immutable.** Never edit or overwrite anything in a dossier's `documents/`, `images/` or `clips/`. Derived files go in `facts/` or `production/`.
2. **Download only through** `scripts/media_harvester.py` or `scripts/fetch_engine.py`. Never use `curl`, `wget` or `yt-dlp` directly.
3. **Never invent news.** Every fact, number and quote comes from the dossier's sources. Never publish test or made-up stories.
4. **Never weaken a check to make a build pass.** Fix what it caught.
5. **Log failures** with `scripts/audit_logger.py` (syntax in `AGENTS.md`).
6. **Keep the programme rules in step:** `SKILL.md`, `desk_open.py` and `verify_dossier.py` describe the same format.
7. **Run both test suites before committing,** and add a test for new logic.
8. **Never commit secrets,** and never automate the YouTube upload.
9. Pushing to `main` changes the next bulletin. Check for a running build first: `gh run list --workflow daily-bulletin.yml --limit 1`.

`CLAUDE.md` mentions extra scraper skills in `.agents/skills/`. They are third-party, not in this repository, and not needed.

## 10. Before you publish

- **Everything in a public fork is public:** scripts, photos, releases and logs.
- **Rights are your responsibility.** News photos and clips belong to their publishers; the description credits sources, but credit is not permission. The music file is labelled "no copyright" by its uploader and this project has not confirmed that. Upload the first video as *Private* or *Unlisted* and read YouTube's copyright check.
- **The voice is a Microsoft online service** reached through an unofficial client. Check its terms for your use; it can change or stop without notice.
- **A model writes the script.** The guards catch invented numbers and broken structure, not every mistake in meaning. Watch every video before uploading.
- **No licence file is included,** so ask the repository owner before reusing the code outside your fork.
