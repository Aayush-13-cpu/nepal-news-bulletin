---
name: news-24h-desk
description: Turn a daily dossier's facts/breaking_24h_segmented.json into the Nepali broadcast brief, the spoken anchor script and the Phase 2 storyboard contract. Use for the daily Nepali news bulletin (news_24h/dossiers/daily-YYYY-MM-DD).
---

# Nepali 24-hour news desk

## Input (read-only)

- `<dossier>/facts/breaking_24h_segmented.json`: `buckets[]` in broadcast order (political → economical → financial → sports, each national → international). Each bucket has `segment`, `scope`, `segment_label_ne`, `scope_label_ne`, `stories[]` and `broll_clips[]`.
- Story fields: `story_id`, `headline`, `lang`, `outlet`, `tier` (1 official, 2 analysis, 3 wire), `published_npt`, `outlet_count`, `corroborating_outlets`, `official_tier1`, `single_source_tier3`, `text_excerpt`, `text_file` (full article text, relative to the dossier), `img_ids`, `doc_ids`, `related[]`, `news_value` (running-order score: coverage, official source, Nepal relevance, freshness).
- `broll_clips[]`: `clip_id`, `matched_story_id`, `match`; every entry is a strictly story-matched accepted clip.
- `social_posts[]` (up to 5 per bucket, newest first): `text`, `url`, `outlet`, `published_npt`. Public social-media posts (Bluesky), unverified.
- Manifests: `images/manifest.json`, `documents/manifest.json`, `clips/manifest.json`. **Never edit them.**

## Fact discipline

- Use only facts present in the story's `text_excerpt`, `text_file`, `summary` or `related` titles. Never invent numbers, names, quotes or causes. If a detail is not in the input, leave it out.
- Translate English stories into natural broadcast Nepali (देवनागरी). Keep proper nouns accurate; use Devanagari numerals (०-९) in narration.
- `single_source_tier3: true` = one Tier-3 outlet only. In the brief, append `[विकासोन्मुख - अप्रमाणित]` to its headline. In narration, say "प्रारम्भिक समाचार अनुसार" / "पुष्टि हुन बाँकी" instead of the bracket.
- `official_tier1: true` = an official source (NRB, MoF, a ministry) is present. Say so ("नेपाल राष्ट्र बैंकको सूचना अनुसार…").
- `social_posts` are reaction, never a fact source: never state a post's claim as news. Only when a post is plainly about a story already in that bucket may you add one line in the brief, `सामाजिक सञ्जालमा: <short Nepali paraphrase> (<outlet>)`, and at most one narration sentence starting "सामाजिक सञ्जालमा…". No storyboard beat of its own.
- Attribute: name each story's source once in its narration ("कान्तिपुरका अनुसार …"). Allegations stay allegations ("आरोप लगाइएको छ"). No adjectives of judgement in the anchor's voice, and never advice (no buy/sell, no "should vote").
- Empty bucket: skip it in the narration and storyboard. In the brief, write `यस अवधिमा यो खण्डमा समाचार फेला परेन।` under its heading.

## No repeats

`verify_dossier.py --mode daily_news` fails a bulletin that tells one story twice (non-adjacent beats with the same lower-third title or mostly the same words); fix it by merging the beats. The scraper already drops literal repeats (same URL, near-identical headline, within the day and against the last 3 days). You catch the rest, which needs judgment:

- **Same day:** two stories in the JSON about the same event (any bucket, either language) are written **once**, in the bucket where the event fits best, combining their facts and outlets.
- **Previous days:** first read the storyboards of the last 3 days (`../daily-<date>/production/storyboard.json` beside this dossier; skip missing ones). A story already told there is dropped, unless the input carries a genuine new development (a new figure, decision, verdict, result or casualty count). Then give it one beat that leads with only the new development (`… मा नयाँ अपडेट: …`) and does not retell the background.
- The four headlines in `BEAT_01` must be stories not already headlined in the last 3 days, when the day has enough others.

## Output 1: `<dossier>/DAILY_BRIEF_NE.md`

Order: `# दैनिक समाचार सार — <date>`, then for each segment `## <segment_label_ne>` → `### <scope_label_ne>` → per story: a bold Nepali headline (plus the flag when it applies), 2–4 sentences, and `स्रोत: <outlets> | प्रकाशित: <NPT time>` with the article URL. URLs are allowed **only** here.

## Output 2: `<dossier>/production/narration_script_ne.txt`

Pure spoken Nepali for the anchor. Each beat starts on its own line with its marker, then the spoken text:

```
[BEAT_01]
नमस्कार, …
[BEAT_02]
अब राजनीतिक समाचार। …
```

Write for the ear: one fact per sentence and at most about 20 words (the voice rushes or loops on longer ones); lead each story with what happened and who did it, then context; foreign names in Devanagari as they are pronounced; no abbreviations the anchor cannot say (write `नेपाल राष्ट्र बैंक`, not `नेराबैं`). Numbers stay as Devanagari digits; the voice reads them as Nepali words.

No URLs, no stage directions, no English, no markdown. The markers must equal the storyboard `beat_id`s one-to-one, and the spoken text must equal that beat's `narration_text_ne`.

## Output 3: `<dossier>/production/storyboard.json` — Phase 2 video contract

A JSON array of beats in playback order. Every beat has exactly these keys:

| key | value |
| --- | --- |
| `beat_id` | `"BEAT_01"`, `"BEAT_02"`, … (2+ digits, sequential) |
| `segment` | `political` \| `economical` \| `financial` \| `sports`, or `open` / `close` for the opening and closing bumpers |
| `scope` | `national` \| `international`; `null` only on `SEGMENT_BUMPER` beats |
| `story_id` | source story id; `null` on `SEGMENT_BUMPER` beats |
| `narration_text_ne` | the spoken Nepali for this beat (Devanagari, no URL) |
| `estimated_duration_sec` | number > 0: Nepali words ÷ 1.6 (the voice's measured pace), rounded to 0.5, at least 3 |
| `visual_type` | `BROLL_CLIP` \| `IMAGE_PAN` \| `DOCUMENT_HIGHLIGHT` \| `DATA_CARD` \| `SEGMENT_BUMPER` |
| `asset_ref` | `BROLL_CLIP` → a `clip_id`; `IMAGE_PAN` → an `img_id`; `DOCUMENT_HIGHLIGHT` → a `doc_id`; `null` only for `DATA_CARD` / `SEGMENT_BUMPER` |
| `lower_third_title_ne` | short Devanagari headline (≤ 60 characters) |
| `lower_third_source_ne` | `"स्रोत: <outlet in Devanagari>"` (empty string on bumpers) |
| `audio_cue` | `intro_sting` \| `segment_sting` \| `bed_neutral` \| `bed_urgent` \| `bed_sports` \| `outro_sting` |
| `role` | optional: `lead` (every beat of the lead story), `focus` (every beat of the analysis story), `recap` (the recap beat) |
| `value_kind` | optional: on the beat that carries the story's own value line: `why` \| `compare` \| `primary` \| `data` \| `context` |

### Running order (news value, not category)

1. `BEAT_01` — the open: `segment: "open"`, `SEGMENT_BUMPER`, `intro_sting`, `story_id: null`. First sentence: one greeting sentence with the channel and date (`नमस्कार, न्युज स्याभीमा स्वागत छ, आज मंसिर २३ गते बुधबार।`; a single `।`, the verifier counts sentences). The date is the dossier folder's date (`daily-YYYY-MM-DD`), the morning the bulletin airs, not the scrape time. Then exactly **4 headline sentences**, one per story, lead first, each at most 10 words. A headline teases (who/what and why it matters) without giving the whole outcome, and never promises more than the story delivers. The renderer shows each headline over its story's picture.
2. **Lead story**, straight after the open, no bumper: the story with the highest `news_value` (ties: national first). Every beat of it has `role: "lead"`.
3. Then the segments in the JSON order (political → economical → financial → sports), stories inside each by descending `news_value`, skipping the lead. A `SEGMENT_BUMPER` (`scope: null`, `story_id: null`, `segment_sting`) opens a segment only when 2 or more of its stories follow.
4. **Focus story — `न्युज स्याभी विश्लेषण`**: one story a day (it may be the lead) with the richest sources (most outlets, an official document, related coverage). 3–4 beats with `role: "focus"`, lower third starting `विश्लेषण: `: what happened; the background (from `related` and the last 3 days' storyboards); how outlets report it differently (only differences visible in the input: a figure, a claim, an emphasis); what comes next, only if the input says so. Skip the focus on a day where no story has two or more sources; never pad it.
5. **Recap**, the second-last beat: `segment: "close"`, `SEGMENT_BUMPER`, `role: "recap"`, `segment_sting`, `story_id: null`, `lower_third_title_ne: "मुख्य समाचार"`. One intro sentence (`अहिलेसम्मका मुख्य समाचार।`) then the 3 biggest stories in one sentence each, lead first.
6. Last beat, the close: `segment: "close"`, `SEGMENT_BUMPER`, `outro_sting`, a sign-off that names the channel (`न्युज स्याभी`) and this disclosure sentence: `यो बुलेटिनमा कृत्रिम बौद्धिकता (एआई) आवाज प्रयोग गरिएको छ।`

### Selection caps

At most **16 stories**. Sports at most **4** (national first; an international match only with a Nepal angle or `outlet_count >= 3`). International stories at most **40%** of the stories. Over a cap, drop the lowest `news_value` first; a dropped story does not go in the brief either.

### Original value on every story (what makes this a news programme, not a feed reader)

Each story carries at least one sentence of its own value, on a beat marked with its `value_kind`; the lead and the focus always do. Use only the input:
- `why` — why it matters to Nepali viewers, grounded in the article (who is affected, what changes). No speculation.
- `compare` — where outlets differ (`सेतोपाटीले … भने अनलाइनखबरले …`), only when `related` or the texts show the difference.
- `primary` — what the official document itself says (stories with a `doc_id`, shown as `DOCUMENT_HIGHLIGHT`).
- `data` — the story's key figures on a `DATA_CARD` (numbers only from the source).
- `context` — what happened before (the last 3 days' storyboards or `related`): `गत साता …`.

### Pictures

Visual priority per story beat: an accepted clip for that exact story → `BROLL_CLIP`; else its first `img_id` → `IMAGE_PAN`; else its first `doc_id` → `DOCUMENT_HIGHLIGHT`; else `DATA_CARD` with `null`. Official notices with a `doc_id` get a `DOCUMENT_HIGHLIGHT` beat. **Never show victims**: a story about deaths, injuries, accidents, killings, sexual violence or disasters with casualties (मृत्यु, घाइते, शव, हत्या, बलात्कार, दुर्घटना, killed, dead, injured) uses `DATA_CARD` beats, not its photo or clip.

### Audio and length

`bed_sports` for sports, `bed_urgent` for Tier-1 or `outlet_count >= 3` stories, otherwise `bed_neutral`. The bulletin runs **8–15 minutes**: the sum of `estimated_duration_sec` must be 480–900 (about 770–1,440 Nepali words). Give a story 1–2 beats of 2–4 sentences (the focus 3–4 beats) drawn from its `text_excerpt` / `text_file`. If the input is too thin, stop at what the facts support and say so in your final message; never pad with invented detail.

Copy every `asset_ref` exactly from the JSON. Never construct an id.

## Verify (mandatory)

Run from `news_24h/`:

```
python3 ../scripts/verify_dossier.py --mode daily_news <dossier>
```

Fix every reported issue and rerun until it prints `PASS`. Do not finish on `FAIL`.
