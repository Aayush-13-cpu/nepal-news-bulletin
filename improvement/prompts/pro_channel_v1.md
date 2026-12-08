# Implementation prompt: Khulla Manch v1 (professional, monetizable, story-matched clips)

You are the implementing engineer for the Nepal 24-hour news pipeline in this repository. Make the daily bulletin read and sound like a professional news programme. Make the channel eligible for YouTube monetization. Add real video clips that show the exact story being told. Ship in small phases. Each phase is a tested, reviewed commit on its own branch.

Read `AGENTS.md`, `CLAUDE.md`, `news_24h/CLAUDE.md`, `news_24h/.claude/skills/news-24h-desk/SKILL.md` and `improvement/state.json` before writing code.

---

## 0. Hard constraints (non-negotiable)

1. **No new APIs.**
   - Add no paid or keyed services: no cloud TTS, no OpenAI/ElevenLabs/Google APIs, no YouTube Data API, no new API keys.
   - Everything new runs in one of three places:
     - an open-source model inside the existing Kaggle job (`news_24h/kaggle/kernel.py`);
     - locally on the CPU;
     - public web pages fetched through `scripts/fetch_engine.py` / `scripts/media_harvester.py`.
   - The existing news-desk agent step and the Kaggle push/pull stay as they are.
   - Uploading to YouTube stays manual.
2. **Downloads go only through `scripts/media_harvester.py {doc|image|screenshot|clip|batch}`.** Never use raw `curl`, `wget` or `yt-dlp`. If you need a new capability, such as fetching subtitles without the video, add it as a media_harvester subcommand. Derived output goes to `facts/`.
3. **Raw assets are immutable.**
   - `documents/`, `images/` and `clips/`, together with their manifests, keep their current fields.
   - Do not add fields to the manifests. Put new metadata in new files under `facts/` or `production/`.
4. **Log every failure and every skipped intended step** with `scripts/audit_logger.py log … --type ERROR|INTENDED_NOT_DONE|WARNING`.
5. **Accuracy beats coverage.** A missing clip is acceptable. A clip from a different story is a release-blocking defect. If you are not certain, leave it out and fall back to graphics.
6. **Never publish anything automatically.** The pipeline ends at "ready for human review".
7. **Work rules:**
   - Use a git worktree and branch (`improve/iter-NN-<topic>`).
   - Never merge to `main`, and never touch unrelated uncommitted user changes.
   - Never store secrets in the repo, `improvement/` or logs.
8. **Keep the daily run green.** Every phase must leave `news_24h/run_daily_news.sh` working end to end. Gate new behaviour so that a missing new input degrades to today's behaviour and is logged.
9. **Keep the change small.** Reuse the existing helpers (`fuzz`, `normalize`, `cluster`, `page_published`, `chunks`, `say_numbers`, `title_card`, `lower_third`, `ticker_strip`, `plan`). No speculative abstraction, no new dependencies unless a phase below names one.

---

## 1. Why these changes (context for decisions)

- **YouTube's monetization policy** (support.google.com/youtube/answer/1311392, clarified July 2026) is judged on the whole channel. It names several things as not monetizable, and the current format does several of them:
  - "readings of … text from websites or news feeds";
  - "image slideshows, templated storylines … with minimal or no narrative, commentary, or educational value";
  - content "copied from another online source without any substantive modifications";
  - AI personas presented as human experts on finance or politics.
- **What monetizes is significant original value.** That means comparison, context, primary-source reading, original data, and a format that varies with the news.
- **Disclosure is required.** YouTube requires disclosure of realistic synthetic content, including AI voiceover, and labels news more prominently. Disclosure does not reduce monetization.
- **News-production norms:**
  - Lead with the most important story, not a fixed category order.
  - Headlines tease and do not tell everything.
  - Repeat the top stories before sign-off.
  - Every visual must match its words.
- **Today's facts (2026-12-08, 50 beats, about 20 min):**
  - Visuals: 29 IMAGE_PAN beats of outlet photos, only 1 BROLL_CLIP.
  - Sports has 11 beats, including an English FA Cup lower-league match.
  - Segment order is fixed: political → economical → financial → sports.
  - The ticker repeats the same headlines as the lower thirds.
  - The fallback clip match (`news_24h.py: harvest_clip`, `"bucket_topic"`) ranks a feed's videos by title similarity to the lead headline alone. It can attach a video about a different event. **Remove that path.**

---

## 2. Phases

Do them in order. Each phase has a goal, the changes to make and the acceptance tests.

### Phase 1: Story-matched real clips (highest priority)

**Goal:** every `BROLL_CLIP` on screen shows the same event the narration describes, on the same day, with proof recorded.

**Candidate sources, in trust order:**

- **A. Embedded in the story's own article** (`story["_videos"]`, already collected in `enrich`): the outlet put this video on this story.
  - Accept it after the time check below.
  - Also accept videos embedded in the articles of the same cluster's corroborating outlets.
- **B. The outlet's own YouTube channel** (the `kind: "youtube"` feeds: NTV, Kantipur TV, News of Nepal, YoHo, BBC Nepali, Onlinekhabar, Reuters). Accept only if **all** of these hold:
  1. **Time:** the video was published inside the run window and within ±12 h of the story's `published_npt`.
  2. **Metadata match:** `fuzz.token_set_ratio(normalize(video title + description), normalize(story headline + first 300 chars of text)) >= 70`.
  3. **Shared names:** at least **2 shared named tokens**: people, places, organisations or numbers, in Devanagari or Latin script. For a Nepali video and an English story, reuse whatever transliteration the scraper already has. If there is none, require 3 shared Latin or number tokens.
  4. **Transcript confirmation:**
     - Fetch the auto-subtitles without the video. Add `media_harvester.py subs <dossier> --url U` to write `facts/subs/<video_id>.<lang>.vtt`.
     - Require the transcript to contain at least 2 of the story's named tokens.
     - If there are no subtitles, B is accepted only when checks 1–3 are all far above the thresholds (fuzz ≥ 85, ≥ 3 shared names). Otherwise reject.
  5. **Archive check:** reject the video if its title, description or transcript says फाइल / file footage / archive, or if it is older than the story.
- **C. Never accept:**
  - generic or stock footage;
  - videos matched on headline similarity alone (delete the `bucket_topic` path);
  - a video about a similar but different event (for example, another accident or another match);
  - footage from a feed not marked `"clip_ok": true` in `feeds_24h.json`. Add this field. The channel owner sets it per outlet after securing permission, and it defaults to false.

**Clip window:**

- Stop cutting a fixed `0:10–0:40`.
- If a transcript exists, centre a ≤ 30 s window on the first cue that contains a story name. Otherwise use 0:05–0:35.
- On screen, use 6–15 s per beat. A clip may span at most 2 beats of its own story.

**Proof file:** write `facts/clip_matches.json`, one entry per candidate considered, with these fields:

- `story_id`, `clip_id` (or null), `source_url`, `outlet`, `tier` (A or B), `published_utc`
- `fuzz`, `shared_names[]`, `transcript_hits[]`, `window`
- `decision` (`accepted` or `rejected:<reason>`)

**Storyboard contract:**

- Add `story_id` to every beat (`null` on bumpers).
- Update `SKILL.md`, `desk_open.compose`, `verify_dossier` and `test_compose_matches_contract`.
- A `BROLL_CLIP` beat's `asset_ref` must be an accepted `clip_id` whose `story_id` equals the beat's `story_id`.

**On screen:**

- Every clip carries a small top-right credit, `भिडियो: <outlet in Nepali>`, for its full duration.
- Natural sound plays ducked about 20 dB under the voice. When there is no narration, it rises to −24 LUFS for 1–2 s.
- Optional, only if trivial after the rest is done: a sound bite (the original speaker at full level, with a name lower third). Allow it only when the transcript contains the quoted words and the video's title or description names the speaker. Otherwise skip it.

**Budget:** third-party footage is at most 25% of runtime, and outlet photos plus footage together at most 50%. Measure both in the verifier.

**Volume:** raise the `--max-clips` default to 12. Candidates are now per story rather than per bucket, starting with the top story of each bucket, then the focus story (Phase 2).

**Acceptance:**

1. Unit test, wrong story with a similar headline: two different road-accident stories on the same day. A video about accident X must be rejected for story Y, and `clip_matches.json` must show the reason.
2. Unit test: an archive video ("फाइल") is rejected.
3. Unit test: a tier-A embed is accepted with no transcript.
4. The verifier fails a storyboard whose BROLL_CLIP `story_id` mismatches its accepted match, and one that exceeds the footage budget.
5. Real run: on today's dossier, every accepted clip shows the story's event. Check by eye: extract one frame per clip with ffmpeg and look at it.
6. Rejected candidates are logged as `INTENDED_NOT_DONE` only when a story ends up with no clip.

### Phase 2: Running order and programme structure

**Goal:** a programme shaped by news value, with a recognisable, professional rhythm.

**Target running order** (main bulletin 10–14 min; drop to fewer stories rather than stretch):

| # | Element | Length | Notes |
|---|---|---|---|
| 1 | Cold open | 8–12 s | The lead story's best clip or picture and one hook sentence. No greeting yet. |
| 2 | Title sting | 4 s | Logo animation and sting. This is the existing `title_card(mark=True)`. |
| 3 | Headlines | 30–45 s | 4 teasers of at most 10 words each, each on its own picture. Teasers raise a question and do not give the outcome. |
| 4 | Greeting and date | 5 s | "नमस्कार, खुल्ला मञ्चमा स्वागत छ। आज …" |
| 5 | Lead story | 60–90 s | The highest news value, whatever its category. |
| 6 | Main block | — | The remaining stories by descending news value. Group adjacent stories of the same category under a short bumper only when 3 or more are in a row. |
| 7 | Focus story ("खुल्ला मञ्च विश्लेषण") | 90–150 s | One story a day: what happened, background, how the outlets reported it differently, what to watch next. Original data or primary documents wherever they exist. |
| 8 | Markets card | 20–30 s | NEPSE index and change, NRB USD/INR buying and selling rates, gold and silver. Only from official public pages via `fetch_engine`. Skip any figure not fetched today and log it. |
| 9 | Sports round | ≤ 90 s | At most 4 stories: national first, international only if it involves Nepal or is a top global event (`outlet_count >= 3`). |
| 10 | Recap | 20–30 s | The top 3 stories in one line each. |
| 11 | Corrections | when needed | Correct any error in earlier bulletins. Read from `facts/corrections.json` when it exists. |
| 12 | Sign-off | 8 s | Channel, AI-voice disclosure line and the next bulletin's time. |

**News value score** (put it in `news_24h.py`, next to `velocity`, as one function with a test):

- **Positive weights:**
  - `outlet_count`
  - official tier-1 source
  - Nepal relevance: a national scope, or an international story whose text matches `national_markers` in the schema
  - recency
- **Negative weights:**
  - single-source tier 3
  - international sports with no Nepal angle
  - celebrity, lifestyle or markets-trivia stories
- **Caps:**
  - total stories 14–18;
  - international stories at most 35%;
  - sports at most 4;
  - financial plus economical at most 6, merged into one "अर्थ" block led by its strongest story.

**Variety:**

- Running order follows the score each day, so no two days share a skeleton.
- Saturday runs a weekly review: the week's top 5, with follow-ups.
- The focus story rotates by category over the week, and is skipped if nothing qualifies.

**Accuracy and fairness rules** (write them into the desk SKILL.md):

- Attribute every claim to its source ("कान्तिपुरका अनुसार …").
- A single-source story is said to be single-source.
- Never present allegations as fact.
- Numbers come from the source, as `desk_open.unsupported_numbers` already enforces.
- No adjectives of judgement in the anchor's voice.

**Acceptance:**

- Unit tests:
  - lead-story selection beats category order;
  - the caps hold;
  - the sports filter drops a foreign lower-league fixture.
- The verifier checks:
  - the cold open comes before the sting;
  - there are 4 headlines;
  - a recap exists;
  - total duration is in range.

### Phase 3: Original value layer (the monetization core)

**Goal:** every story shows something the source articles alone do not. A YouTube reviewer must be able to see the "meaningful difference" from the sources.

Pick, per story, at least one of these. The desk chooses, and the verifier counts.

1. **Why it matters** (`महत्त्व`): one sentence on the effect for Nepali viewers, grounded in the article text. No speculation.
2. **Outlet comparison:** the cluster already has `corroborating_outlets`. When two outlets differ on a figure or framing, say so plainly ("सेतोपाटीले … भने अनलाइनखबरले …").
3. **Primary source:** for stories with a `doc_id`, quote the official document and show the highlighted passage (`DOCUMENT_HIGHLIGHT`).
4. **Original data card:** a simple chart or number card built from numbers in the sources. Examples: a NEPSE 5-day line from stored daily markets data in `facts/markets_history.json`, a budget split, a match score table. Rendered with Pillow; no new dependency.
5. **Context line:** a previous-coverage link, using the existing `previous_coverage(dossier, days)`, such as "गत साता … भएको थियो".

**Storyboard:**

- Add an optional beat field `value_kind` (`why|compare|primary|data|context`).
- The verifier requires `value_kind` on at least 80% of stories and on 100% of the lead and focus stories.

**Visual sourcing shift:**

- Prefer, in this order:
  1. an accepted story clip (Phase 1);
  2. an original data or document card;
  3. an outlet photo, with a credit `तस्बिर: <outlet>`.
- Outlet photos may not exceed the Phase 1 budget.
- Never show graphic imagery: dead bodies, blood, injured people's faces. For crime and accident stories, use a data or map card instead of the outlet photo. Add a keyword list in the desk rules.

**Acceptance:**

- Unit tests for the `value_kind` rule and the credit rendering.
- A sample render shows a compare beat and a data card.

### Phase 4: Voice (open-source, accurate Nepali)

Keep Indic Parler-TTS "Amrita". Make the reading more accurate and more natural.

1. **Pronunciation lexicon:** `news_24h/sources/lexicon_ne.json`, mapping written form → spoken form. Apply it in `say_numbers`' sibling `say_text()` before chunking. Captions keep the written form. Seed it with:
   - abbreviations: रु. → रुपैयाँ, डा. → डाक्टर, नं. → नम्बर, कि.मी. → किलोमिटर, प्रा. → प्राध्यापक;
   - acronyms spelled the way Nepali anchors say them: NEPSE → नेप्से, NRB → एनआरबी, IMF → आईएमएफ, FIFA → फिफा;
   - Latin-script names → Devanagari (for example, Notts County → नट्स काउन्टी);
   - symbols: `–` between scores → "विरुद्ध" or "को", `/` → "प्रति", `$` → "डलर" placed after the number;
   - frequent names the model mispronounces (add them as you hear them).

   Test: table-driven, one row per entry.
2. **ASR round-trip check** (open source, inside the Kaggle job after voicing):
   - Transcribe each beat with faster-whisper `large-v3` (Nepali, GPU).
   - Compute the character error rate (CER) against the spoken text.
   - Regenerate any sentence with CER > 0.25 using a new seed, up to 2 more attempts.
   - Write `production/voice_qc.json` with the per-beat CER.
   - Fail the render if more than 5% of sentences stay above 0.35.

   The length check in `plausible()` stays.
3. **Delivery:**
   - Speed: measure words per second per beat, and adjust `SENTENCE_PAUSE` and `CLAUSE_PAUSE` so the programme averages 1.6–1.8 words/s.
   - Lead and focus stories may be 5% slower; headlines may be 5% faster.
   - Keep the speaker description fixed and the seed deterministic per sentence, so the same text sounds the same.
4. **Mix:**
   - Integrated loudness **−14 LUFS**, true peak ≤ −1 dBTP, loudness range ≤ 6 LU.
   - Voice EQ: high-pass at 80 Hz and a gentle de-esser.
   - Bed: −26 dB under voice. Stings must not mask speech.
   - Change the constant in `render_bulletin.py` and update the docstring and tests.
5. **Disclosure line:**
   - The close says "यो बुलेटिनमा कृत्रिम बौद्धिकता (एआई) आवाज प्रयोग गरिएको छ।"
   - The anchor never claims to be a person or an expert.
   - The anchor never gives financial or political advice.

**Acceptance:**

- Lexicon and `say_text` tests pass.
- `voice_qc.json` exists, with median CER reported in `run.json`.
- ebur128 on the final MP4 gives −14 ±1 LUFS and true peak ≤ −1 dBTP.

### Phase 5: On-screen graphics and the ticker

**Layout** (1920×1080):

- Keep text inside the 90% title-safe area.
- Animations use one timing everywhere: 10-frame ease-in-out, already in `ease()`.

**Channel bug:** the existing logo, top-left, at 85% opacity during stories and hidden during full-screen titles.

**Top-right:** `segment · date` as now. Add a small `एआई आवाज` tag for the first 10 s of the programme.

**Lower third:**

- Two lines at most: line 1 is the story title (≤ 38 characters), line 2 is `स्रोत: <outlets>`.
- In on beat 1 of a story, out after 6 s, and back for 4 s on each new beat of the same story.
- The location tag (`काठमाडौं`) is optional when the article states it.

**Credits:** `भिडियो: …` / `तस्बिर: …` small, top-right of the picture, whenever third-party media is on screen.

**Ticker** (bottom band, 64 px, one line):

- **Label box at the left**, gold on teal: `मुख्य समाचार` during stories and `बजार` while market items scroll.
- **Content:** a rotation with `◆` separators:
  1. upcoming stories' headlines, never the story currently on screen (compute from the beat index);
  2. the markets line: NEPSE, USD rate, gold, each with an arrow ▲▼ and colour (green or red) for change;
  3. sports results of the day;
  4. the date in BS and AD.
- **Speed:** constant, about 150 px/s at 1080p. Tune it so a 40-character item stays on screen at least 6 s.
- **Visibility:** hidden on the cold open, title sting and full-screen data cards. Visible everywhere else, continuous across cuts. Today a strip restarts per segment, so offset it by programme time so the crawl never jumps.
- **Rendering:** render once as a long strip, as now; only the content and offset logic change.

**Data cards:** one template family. A big number with a unit, one short label, a source line and an optional small chart. Devanagari numerals throughout. The same palette as the logo.

**Bumpers:** reduce to category changes only when 3 or more stories follow. Each is 2.5 s, without narration beyond the category name.

**Acceptance:**

- Unit tests:
  - the ticker excludes the current story;
  - the ticker offset is continuous across segments.
- A visual check of frames at 0:05, 0:20, a story start, a clip and a data card. Extract them with ffmpeg and look at them.

### Phase 6: YouTube package, generated offline as files

Write these into `production/`:

1. **`youtube_title.txt`:** Nepali, at most 70 characters, `<lead story hook> | खुल्ला मञ्च | <BS date>`. No shock words and no all-caps. Use the lead's facts only.
2. **`youtube_description.md`:**
   - 2-line summary;
   - **chapters** from real beat start times: first `0:00`, at least 3, each at least 10 s, ascending, using the plan's frame starts;
   - per-story source links, from `url` and `corroborating_outlets`;
   - the AI-voice disclosure;
   - the corrections policy line;
   - footage credits.
3. **`thumbnail.png`** (1280×720):
   - the lead story's accepted clip frame, else an original card, else the outlet photo with credit;
   - a headline of 3–5 words;
   - the logo and the date;
   - nothing graphic.
4. **Shorts (`short_01..03.mp4`, 1080×1920, 45–60 s):**
   - The top 3 stories, re-cut from the same beats' audio and visuals with a vertical layout and burned captions.
   - Each must still have a `value_kind` line, so it is not a bare reading.
5. **`REVIEW.md`:** a checklist for the human editor:
   - every clip matches its story (with thumbnails of each clip frame);
   - no graphic images;
   - attributions;
   - numbers spot-check;
   - YouTube Studio steps: enable "altered or synthetic content" disclosure, category News & Politics, and do not tick "made for kids".

**Channel About text** (write once, as `news_24h/sources/brand/about_ne.md`):

- who edits;
- how stories are chosen;
- sources;
- the AI-voice disclosure;
- the corrections contact.

**Acceptance:**

- Unit tests:
  - chapter rules;
  - title length;
  - the description contains the disclosure and one link per story.
- The Shorts render in under 10 min on Kaggle.

### Phase 7: Verifier gates (all in `scripts/verify_dossier.py --mode daily_news`)

Add these errors to the existing checks:

1. A BROLL_CLIP is not accepted for its `story_id` (Phase 1).
2. The third-party footage or photo budget is exceeded.
3. The structure is incomplete: cold open, 4 headlines, lead, recap, close with disclosure.
4. `value_kind` coverage is below the rule.
5. Duration is outside 9–15 min.
6. Voice QC fails (Phase 4).
7. Chapters are invalid (Phase 6).

Warnings only:

- markets figures missing;
- no clip for the lead story;
- the focus story is skipped.

Keep the existing `repeated_stories` check.

---

## 3. Process for each phase

1. Restate the phase's goal and list every file it touches: callers, tests, schema, SKILL.md, kernel, verifier.
2. Write the failing tests first, then the smallest code that passes them.
3. Run both suites and the verifier on 3 saved dossiers (`daily-2026-12-05`, `-07`, `-08`):
   - `.venv/bin/python -m unittest discover -s tests`
   - `.venv/bin/python -m unittest discover -s news_24h/tests`
   - `python3 scripts/verify_dossier.py --mode daily_news <dossier>`

   Old dossiers may fail only the new gates, and the failure messages must name the gate.
4. Do one real end-to-end run on a fresh dossier. For visual phases, do a Kaggle render and inspect frames and loudness.
5. Have Codex review it. Wrap the call in `timeout 1800 codex exec -s workspace-write -C <worktree> --ephemeral -o <file> "<neutral review prompt>"`.
   - Never ask Codex to approve.
   - A timeout is recorded as BLOCKED, not PASS.
6. Record the iteration in `improvement/state.json`: goal, evidence, review result, decision.
7. Stop and ask the channel owner before any of these:
   - merging to `main`;
   - changing the `clip_ok` allowlist;
   - changing the disclosure wording;
   - anything that publishes.

## 4. Out of scope (do not build)

- Auto-upload or the YouTube Data API.
- A cloned human voice, an on-screen AI avatar, or a "human expert" persona.
- Paid stock footage, music libraries or cloud services.
- Translation of the whole bulletin into other languages.

## 5. Definition of done (whole programme)

A fresh daily run produces all of the following, with no manual edits:

- a 10–14 min bulletin at −14 LUFS, whose every clip is proven to match its story in `facts/clip_matches.json`;
- original value on at least 80% of stories, with credits on all third-party media;
- a continuous ticker that never shows the current story;
- a running order driven by news value;
- a title, description with chapters, thumbnail and 3 Shorts;
- a `REVIEW.md` that a human signs off before upload.

The verifier passes, and Codex has reviewed every phase.
