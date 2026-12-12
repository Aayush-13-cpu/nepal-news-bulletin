#!/usr/bin/env python3
"""Open-source news desk (no Claude): the day's segmented stories -> Nepali storyboard, narration and brief.

desk_open.py plan  <dossier>                  CPU. Picks the day's stories under the SKILL.md caps (16 / 4 sports /
                                               40% international), lead and focus, one writing task per story with
                                               its visuals -> production/plan.json (+ PDF page PNGs).
desk_open.py write <dossier> --model M.gguf   GPU. An open LLM (llama.cpp) writes each story's Nepali text under
                                               fact guards -> production/storyboard.json, narration_script_ne.txt,
                                               DAILY_BRIEF_NE.md. Same contract verify_dossier.py --mode daily_news checks,
                                               including the professional running order (programme_checks).
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from verify_dossier import MAX_FOREIGN, MAX_SPORTS, MAX_STORIES, SECONDS, VALUE_KINDS, VICTIMS  # noqa: E402  one source for the format
SCHEMA = HERE / "sources/segments_schema.json"
CHANNEL_NE = "खुल्ला मञ्च"     # Khulla Manch, as the anchor says it (channel logo)
TARGET_WORDS = 1350            # ~12.5 min at the voice's measured 1.8 words/s: inside the 8-15 min format (480-900 s)
BEAT_WORDS = (30, 80)          # per story beat, scaled by how many stories the day has
SOURCE_CHARS = 4500            # article text handed to the writer
THIN_WORDS = 60                # below this the source is a headline/summary only: one short beat, no padding
THIN_CHARS = 400               # scraper's text_chars below this: headline-only item, used only to reach MIN_STORIES
MIN_STORIES = 10
WORDS_PER_SEC = 1.8            # measured: edge-tts Hemkala, 2,388 words in 1,335 s (daily-2026-12-10)
PHOTO_SHARE = 0.45             # outlet photos + footage, share of airtime; verify_dossier fails above 0.50
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")
ASCII_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
SINGLE_SOURCE_LEAD = "प्रारम्भिक समाचार अनुसार,"
INTERNATIONAL_LEAD = "अब अन्तर्राष्ट्रिय खबर।"
EDITIONS = {"am": ("बिहानको", "आज साँझ"), "pm": ("साँझको", "भोलि बिहान"), "": ("", "भोलि बिहान")}   # dossier suffix -> (edition, next bulletin)


def edition(name):
    match = re.search(r"\d{4}-\d{2}-\d{2}-(am|pm)\b", name or "")
    return EDITIONS[match.group(1) if match else ""]


def outro(next_time):
    return (f"आजका मुख्य समाचार यति नै। {CHANNEL_NE} हेर्नुभएकोमा धन्यवाद। "
            f"थप समाचारका लागि {next_time} फेरि भेटौँला। "
            "यो बुलेटिनमा कृत्रिम बौद्धिकता (एआई) आवाज प्रयोग गरिएको छ। नमस्कार।")


OUTRO = outro("भोलि बिहान")


# ---------- plan (CPU, deterministic) ----------

def source_text(dossier, story):
    if story.get("text_file"):
        path = dossier / story["text_file"]
        if path.is_file():
            body = path.read_text(encoding="utf-8").split("\n\n", 1)[-1]   # file = headline, url, blank line, text
            return " ".join(body.split())[:SOURCE_CHARS]
    return story.get("summary") or story["headline"]


def visual_for(story, clip=None, prefer_doc=False):
    if clip:
        return "BROLL_CLIP", clip
    if prefer_doc and story.get("doc_ids"):
        return "DOCUMENT_HIGHLIGHT", story["doc_ids"][0]
    if story.get("img_ids"):
        return "IMAGE_PAN", story["img_ids"][0]
    if story.get("doc_ids"):
        return "DOCUMENT_HIGHLIGHT", story["doc_ids"][0]
    return "DATA_CARD", None


def audio_cue(segment, story):
    if segment == "sports":
        return "bed_sports"
    return "bed_urgent" if story["official_tier1"] or story["outlet_count"] >= 3 else "bed_neutral"


def beat(segment, scope, visual, ref, cue, **extra):
    return {"segment": segment, "scope": scope, "visual_type": visual, "asset_ref": ref, "audio_cue": cue, **extra}


def select(pairs):
    """SKILL.md caps: at most 16 stories, 4 sports, 40% international; the lowest news_value goes first.
    Headline-only items (no article text) join only to reach MIN_STORIES."""
    nv = lambda p: p[1].get("news_value", 0)
    thin = lambda p: p[1].get("text_chars", 0) < THIN_CHARS
    foreign_cap = int(MAX_FOREIGN * MAX_STORIES)
    chosen = []
    for p in sorted(pairs, key=lambda p: (thin(p), -nv(p))):
        if len(chosen) >= MAX_STORIES or (thin(p) and len(chosen) >= MIN_STORIES):
            break
        count = lambda key, value: sum(b[key] == value for b, _ in chosen)
        if (p[0]["segment"] == "sports" and count("segment", "sports") >= MAX_SPORTS) or \
           (p[0]["scope"] == "international" and count("scope", "international") >= foreign_cap):
            continue
        chosen.append(p)
    while chosen and sum(b["scope"] == "international" for b, _ in chosen) > MAX_FOREIGN * len(chosen):
        chosen.remove(min((p for p in chosen if p[0]["scope"] == "international"), key=nv))
    return chosen


def build_tasks(data):
    """-> one writing task per chosen story, carrying its visuals and cue; compose() sets the running order."""
    chosen = select([(b, s) for b in data["buckets"] for s in b["stories"]])
    if not chosen:
        return []
    lead = max(chosen, key=lambda p: (p[1].get("news_value", 0), p[0]["scope"] == "national"))
    rich = [p for p in chosen if p is not lead and len(p[1]["corroborating_outlets"]) >= 2 and p[1].get("text_chars", 0) >= THIN_CHARS]
    focus = max(rich, key=lambda p: (len(p[1]["corroborating_outlets"]), p[1]["official_tier1"], len(p[1].get("related", [])),
                                     p[1].get("text_chars", 0)), default=None)
    tasks = []
    for bucket, story in chosen:
        embeds = {c["matched_story_id"]: c["clip_id"] for c in bucket["broll_clips"]}
        visuals = [visual_for(story, embeds.get(story["story_id"])), visual_for(story, None, prefer_doc=story["official_tier1"])]
        if focus is not None and story is focus[1]:
            visuals.append(("DATA_CARD", None))        # the analysis beat: a text card
        tasks.append({"story_id": story["story_id"], "segment": bucket["segment"], "scope": bucket["scope"], "lang": story["lang"],
                      "headline": story["headline"], "outlets": story["corroborating_outlets"] or [story["outlet"]],
                      "published_npt": story["published_npt"], "url": story["url"], "official": story["official_tier1"],
                      "single_source": story["single_source_tier3"], "velocity": story["velocity_score"],
                      "news_value": story.get("news_value", 0), "focus": focus is not None and story is focus[1],
                      "visuals": visuals, "cue": audio_cue(bucket["segment"], story),
                      "related": [r["title"] for r in story.get("related", [])][:5], "words_per_beat": BEAT_WORDS[0]})
    return tasks


def budget(tasks):
    """Thin sources (headline-only items) get one short beat sized to what they say; the word budget moves to rich stories."""
    thin = [t for t in tasks if len(t["source"].split()) < THIN_WORDS]
    for t in thin:
        t["single_beat"], t["focus"], t["words_per_beat"] = True, False, max(15, len(t["source"].split()))
    rich = [t for t in tasks if not t.get("single_beat")]
    left = TARGET_WORDS - sum(t["words_per_beat"] for t in thin)
    beats = sum(3 if t["focus"] else 2 for t in rich)
    for t in rich:
        t["single_beat"] = False
        t["words_per_beat"] = max(BEAT_WORDS[0], min(BEAT_WORDS[1], round(left / max(1, beats)), len(t["source"].split()) // 2))


def render_pdf_pages(dossier, tasks):
    """First page of each referenced PDF -> production/pages/<doc_id>.png (derived; the renderer needs no poppler)."""
    import pymupdf
    rows = json.loads((dossier / "documents/manifest.json").read_text(encoding="utf-8")).get("documents", [])
    files = {r["doc_id"]: dossier / "documents" / r["filename"] for r in rows}
    out = dossier / "production/pages"
    for doc_id in {ref for t in tasks for kind, ref in t["visuals"] if kind == "DOCUMENT_HIGHLIGHT"}:
        pdf = files.get(doc_id)
        if pdf and pdf.suffix.lower() == ".pdf" and pdf.is_file():
            out.mkdir(parents=True, exist_ok=True)
            with pymupdf.open(pdf) as document:
                document[0].get_pixmap(dpi=130).save(out / f"{doc_id}.png")


def plan(dossier):
    data = json.loads((dossier / "facts/breaking_24h_segmented.json").read_text(encoding="utf-8"))
    tasks = build_tasks(data)
    stories = {s["story_id"]: s for b in data["buckets"] for s in b["stories"]}
    for task in tasks:
        task["source"] = source_text(dossier, stories[task["story_id"]])
    budget(tasks)
    render_pdf_pages(dossier, tasks)
    social = {f"{b['segment']}/{b['scope']}": b["social_posts"] for b in data["buckets"] if b["social_posts"]}
    day = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)   # the broadcast morning (run_daily_news.sh), not the scrape time
    out = {"edition_id": dossier.name, "generated_at_npt": data["generated_at_npt"], "broadcast_date": day.group(0) if day else data["generated_at_npt"][:10],
           "window": data["window"], "tasks": tasks, "social": social}
    (dossier / "production").mkdir(parents=True, exist_ok=True)
    (dossier / "production/plan.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Plan: {len(tasks)} stories, ~{max((t['words_per_beat'] for t in tasks), default=0)} words per story beat")
    return out


# ---------- write (GPU, open LLM) ----------

SYSTEM = """You are the chief editor of a Nepali television news bulletin. You write formal, natural broadcast Nepali in Devanagari, the way an anchor on Nepal Television or Kantipur TV reads the news.

Hard rules:
1. Use ONLY facts stated in SOURCE (and HEADLINE / RELATED). Never add names, numbers, dates, quotes, causes, reactions or consequences that are not in SOURCE. If SOURCE is thin, write less; never pad.
2. Translate English faithfully into fluent Nepali. Spell Nepali names the Nepali way; give foreign names their standard Nepali transliteration.
3. Spoken style: clear sentences of 8-20 words, each ending with "।". Attribute claims ("... ले बताए", "... अनुसार").
4. Output Nepali only: no Latin letters, no English words, no URLs, no hashtags, no emoji, no markdown, no lists.
5. Write numbers as digits exactly as they appear in SOURCE (do not convert units, currencies or calendar dates).
6. beat2 continues beat1: details, context, who said what, what happens next. It must not repeat beat1.
7. tease_ne teases the story for the opening headlines: who/what and why it matters, without giving the whole outcome and never promising more than the story says.
8. value_ne is one sentence of the story's own value, from the input only. value_kind says which: "why" (why it matters, only as SOURCE states it), "compare" (a figure against an earlier one in SOURCE), "primary" (what the official source or document itself says), "data" (the key figure in SOURCE), "context" (background from RELATED HEADLINES).

Return JSON with keys:
- headline_ne: lower-third headline, at most 55 characters, no full stop.
- source_ne: the OUTLETS names written in Devanagari, comma separated.
- beat1: first spoken paragraph, about {words} words: the core news (who, what, where, when).
- beat2: second spoken paragraph, about {words} words.
- tease_ne: one headline sentence of at most 10 words, ending with "।".
- recap_ne: the whole story in one sentence of at most 15 words, ending with "।".
- value_kind: one of why, compare, primary, data, context.
- value_ne: the value sentence, ending with "।".
- brief: 2-3 written sentences summarising the story for the bulletin notes."""

TEXT_KEYS = ("headline_ne", "source_ne", "beat1", "beat2", "beat3", "tease_ne", "recap_ne", "value_ne", "brief")
SCHEMA_JSON = {"type": "object", "required": ["headline_ne", "source_ne", "beat1", "beat2", "tease_ne", "recap_ne", "value_kind", "value_ne", "brief"],
               "properties": {**{k: {"type": "string"} for k in TEXT_KEYS}, "value_kind": {"type": "string", "enum": list(VALUE_KINDS)}}}
FOCUS_RULE = ("This is today's analysis story (खुल्ला मञ्च विश्लेषण): also return beat3, about {words} words: the background from "
              "RELATED HEADLINES and how the OUTLETS report it differently, only differences visible in the input; never speculate.")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
LATIN_WORD = re.compile(r"[A-Za-z]{2,}")


def devanagari_ratio(text):
    letters = [c for c in text if c.isalpha()]
    return sum("ऀ" <= c <= "ॿ" for c in letters) / max(1, len(letters))


def numbers(text):
    return {n.replace(",", "") for n in NUMBER.findall(text.translate(ASCII_DIGITS))}


def unsupported_numbers(text, source):
    """Digits in the written text that never appear in the source; 0-10 are exempt (spelled-out small numbers)."""
    allowed = numbers(source)
    return sorted(n for n in numbers(text) if n not in allowed and not (n.isdigit() and int(n) <= 10))


def nepali_only(value):
    return devanagari_ratio(value) >= 0.92 and not LATIN_WORD.search(value) and "http" not in value and "www" not in value


def one_sentence(text):
    return re.sub(r"[।?!]", "", text).strip() + "।"


def already_said(line, text):
    """The line adds nothing to the text: one sentence there holds 60% of its words (first 5 letters, so case endings do not
    count) and the text has all its numbers. On 3 real editions every repeat was a value line, at 0.62-1.00."""
    words = lambda s: {w[:5] for w in re.findall(r"[\u0900-\u097f]+", s) if len(w) > 3}
    new = words(line)
    return bool(new) and numbers(line) <= numbers(text) and any(len(new & words(s)) >= 0.6 * len(new) for s in re.split(r"[।?!]", text))


def core_problems(out, task):
    issues = []
    beats = ("beat1",) if task.get("single_beat") else ("beat1", "beat2")
    for key in ("headline_ne", "source_ne", *beats, "brief"):
        value = out.get(key, "")
        if not value.strip():
            issues.append(f"{key} is empty")
        elif not nepali_only(value):
            issues.append(f"{key} must be Nepali in Devanagari only (no Latin letters or URLs)")
    if len(out.get("headline_ne", "")) > 60:
        issues.append("headline_ne is longer than 55 characters")
    for key in beats:
        if len(out.get(key, "").split()) < 0.5 * task["words_per_beat"]:
            issues.append(f"{key} is too short; write about {task['words_per_beat']} words using more facts from SOURCE")
    source = " ".join([task["source"], task["headline"], *task["related"]])
    bad = unsupported_numbers(" ".join(out.get(k, "") for k in TEXT_KEYS if k != "source_ne"), source)
    if bad:
        issues.append(f"these numbers are not in SOURCE, remove them: {', '.join(bad)}")
    return issues


def extra_problems(out, task):
    """The running-order fields; salvage() falls back for these instead of dropping the story."""
    issues = []
    tease, recap = out.get("tease_ne", ""), out.get("recap_ne", "")
    if not tease.strip() or not nepali_only(tease) or len(tease.split()) > 10 or re.search(r"[।?!]", tease.rstrip("।?! ")):
        issues.append("tease_ne must be one Nepali sentence of at most 10 words")
    if not recap.strip() or not nepali_only(recap) or len(recap.split()) > 18:
        issues.append("recap_ne must be one Nepali sentence of at most 15 words")
    if out.get("value_kind") not in VALUE_KINDS or not out.get("value_ne", "").strip() or not nepali_only(out.get("value_ne", "")):
        issues.append(f"value_kind must be one of {', '.join(VALUE_KINDS)} and value_ne one Nepali sentence")
    if task.get("focus") and (len(out.get("beat3", "").split()) < 0.5 * task["words_per_beat"] or not nepali_only(out.get("beat3", ""))):
        issues.append(f"beat3 (analysis) must be about {task['words_per_beat']} words of Nepali")
    return issues


def problems(out, task):
    return core_problems(out, task) + extra_problems(out, task)


def drop_unsupported(text, source):
    """Last resort after retries: remove any sentence carrying a number absent from the source."""
    kept = [s for s in re.split(r"(?<=।)\s*", text) if s.strip() and not unsupported_numbers(s, source)]
    return " ".join(kept)


def user_prompt(task):
    flags = []
    if task["single_source"]:
        flags.append(f'Only one unverified outlet reports this: beat1 must begin with "{SINGLE_SOURCE_LEAD}".')
    if task["official"]:
        flags.append("An official source (ministry / central bank) is involved: attribute facts to it.")
    if task.get("single_beat"):
        flags.append(f"SOURCE is only a headline/summary: write beat1 of at most {task['words_per_beat']} words and set beat2 to an empty string.")
    if task.get("focus"):
        flags.append(FOCUS_RULE.format(words=task["words_per_beat"]))
    related = "\n".join(f"- {r}" for r in task["related"]) or "-"
    return (f"OUTLETS: {', '.join(task['outlets'])}\nPUBLISHED (NPT): {task['published_npt']}\nHEADLINE: {task['headline']}\n"
            f"RELATED HEADLINES:\n{related}\n{' '.join(flags)}\n\nSOURCE:\n{task['source']}")


def write_story(llm, task, attempts=3):
    messages = [{"role": "system", "content": SYSTEM.format(words=task["words_per_beat"])},
                {"role": "user", "content": user_prompt(task)}]
    out, issues = {}, ["no answer"]
    for _ in range(attempts):
        reply = llm.create_chat_completion(messages=messages, response_format={"type": "json_object", "schema": SCHEMA_JSON},
                                           temperature=0.35, top_p=0.9, repeat_penalty=1.05, max_tokens=2400)
        content = reply["choices"][0]["message"]["content"]
        try:
            out = json.loads(content)
        except json.JSONDecodeError:
            issues = ["answer was not valid JSON"]
            continue
        issues = problems(out, task)
        if not issues:
            return out, []
        messages += [{"role": "assistant", "content": content},
                     {"role": "user", "content": "Fix these problems and return the full JSON again:\n- " + "\n- ".join(issues)}]
    return salvage(out, task, issues)


def salvage(out, task, issues):
    """After the retries: fix what code can fix safely; anything else (non-Nepali text, empty fields) is fatal."""
    source = " ".join([task["source"], task["headline"], *task["related"]])
    for key in ("beat1", "beat2", "beat3", "tease_ne", "recap_ne", "value_ne", "brief"):
        out[key] = drop_unsupported(out.get(key, ""), source)
    if not out.get("source_ne") or devanagari_ratio(out["source_ne"]) < 0.92:
        out["source_ne"] = ", ".join(task["outlets"])            # outlet names may stay Latin; only the label must be Nepali
    headline = out.get("headline_ne", "")
    if len(headline) > 60:
        out["headline_ne"] = headline[:56].rsplit(" ", 1)[0]
    if task.get("single_beat"):
        out["beat2"] = ""
    extra = extra_problems(out, task)
    if any(i.startswith("tease_ne") for i in extra):
        out["tease_ne"] = " ".join(out.get("headline_ne", "").split()[:10])
    if any(i.startswith("recap_ne") for i in extra):
        out["recap_ne"] = re.split(r"(?<=।)\s*", out.get("beat1", ""))[0]
    if any(i.startswith("value_kind") for i in extra):
        out["value_kind"], out["value_ne"] = "", ""   # no value line rather than an invented one
    if any(i.startswith("beat3") for i in extra):
        out["beat3"] = ""                              # compose() then runs it as an ordinary story
    remaining = [i for i in core_problems(out, task) if not i.startswith("source_ne") and "too short" not in i]
    return out, issues + [f"FATAL: {i}" for i in remaining]


def spoken(text):
    return " ".join(text.translate(DEVANAGARI_DIGITS).split())


def words_sec(text):
    return max(3.0, round(len(text.split()) / WORDS_PER_SEC * 2) / 2)


def bs_date(iso):
    import nepali_datetime
    day = datetime.fromisoformat(iso).date()
    return nepali_datetime.date.from_datetime_date(day).strftime("%K %N %D, %G")


def compose(plan_data, written, schema):
    """SKILL.md running order: open (greeting + 4 headlines), lead, segments by news_value (bumper only before 2+
    stories), focus analysis, recap, close. Over 900 s, the lowest news_value story outside the headlines goes first."""
    nv = lambda t: t.get("news_value", 0)
    tasks = [t for t in plan_data["tasks"] if t["story_id"] in written]
    lead = max(tasks, key=lambda t: (nv(t), t["scope"] == "national"))
    top = [lead] + sorted((t for t in tasks if t is not lead), key=lambda t: -nv(t))[:3]
    keep = list(tasks)
    while True:
        board, parts = running_order(plan_data, written, schema, keep, lead, top)
        total = sum(r["estimated_duration_sec"] for r in board)
        spare = [t for t in keep if t not in top]
        if total <= SECONDS[1] - 20 or not spare:
            break
        keep.remove(min(spare, key=nv))
    cap_photos(board, parts)
    for n, row in enumerate(board, 1):
        board[n - 1] = {"beat_id": f"BEAT_{n:02d}", **row}
    return board


def running_order(plan_data, written, schema, keep, lead, top):
    labels = {k: v["label_ne"] for k, v in schema["segments"].items()}
    nv = lambda t: t.get("news_value", 0)
    board, parts = [], []

    def add(part, segment, scope, sid, text, visual, title, source, cue, **extra):
        text = spoken(text)
        board.append({"segment": segment, "scope": scope, "story_id": sid, "narration_text_ne": text,
                      "estimated_duration_sec": words_sec(text), "visual_type": visual[0], "asset_ref": visual[1],
                      "lower_third_title_ne": spoken(title)[:60], "lower_third_source_ne": spoken(source), "audio_cue": cue,
                      **{k: v for k, v in extra.items() if v}})
        parts.append(part)

    def story(t, lead_in=""):
        w, sid = written[t["story_id"]], t["story_id"]
        texts = [w["beat1"], w.get("beat2", ""), w.get("beat3", "") if t.get("focus") and t is not lead else ""]
        rows = [(i, text) for i, text in enumerate(texts) if text.strip()]
        role = "lead" if t is lead else "focus" if len(rows) == 3 else None
        victims = VICTIMS.search(" ".join([w["headline_ne"], *texts]))
        line = one_sentence(w["value_ne"]) if w.get("value_kind") and w.get("value_ne") else ""
        told = next((n for n, (_, text) in enumerate(rows) if already_said(line, text)), None)   # the beat that already says it
        for n, (i, text) in enumerate(rows):
            value = line and n == (len(rows) - 1 if told is None else told)
            visual = ("DATA_CARD", None) if victims else tuple(t["visuals"][min(i, len(t["visuals"]) - 1)])
            title = ("विश्लेषण: " if role == "focus" else "") + w["headline_ne"]
            add(f"story{i + 1}", t["segment"], t["scope"], sid,
                f"{lead_in if n == 0 else ''} {text} {line if value and told is None else ''}",
                visual, title, f"स्रोत: {w['source_ne']}", t["cue"], role=role, value_kind=w["value_kind"] if value else None)

    date = bs_date(plan_data.get("broadcast_date", plan_data["generated_at_npt"]))
    name, next_time = edition(plan_data.get("edition_id"))
    welcome = f"{CHANNEL_NE}को {name} समाचारमा" if name else f"{CHANNEL_NE}मा"
    open_text = f"नमस्कार, {welcome} स्वागत छ, आज वि.सं. {date}। " + " ".join(one_sentence(written[t["story_id"]]["tease_ne"]) for t in top)
    add("intro", "open", None, None, open_text, ("SEGMENT_BUMPER", None), CHANNEL_NE, "", "intro_sting")
    story(lead)
    for segment in schema["segment_order"]:
        group = sorted((t for t in keep if t["segment"] == segment and t is not lead), key=lambda t: (t["scope"] == "international", -nv(t)))
        if len(group) >= 2:
            add("bumper", segment, None, None, f"अब {labels[segment]}।", ("SEGMENT_BUMPER", None), labels[segment], "", "segment_sting")
        for i, t in enumerate(group):
            switch = t["scope"] == "international" and i > 0 and group[i - 1]["scope"] == "national"
            story(t, INTERNATIONAL_LEAD if switch else "")
    recap = "अहिलेसम्मका मुख्य समाचार। " + " ".join(one_sentence(written[t["story_id"]]["recap_ne"]) for t in top[:3])
    add("recap", "close", None, None, recap, ("SEGMENT_BUMPER", None), "मुख्य समाचार", "", "segment_sting", role="recap")
    add("outro", "close", None, None, outro(next_time), ("SEGMENT_BUMPER", None), CHANNEL_NE, "", "outro_sting")
    return board, parts


def cap_photos(board, parts):
    """Outlet pictures under PHOTO_SHARE of the airtime: second beats give theirs up first, later stories before the lead."""
    total = sum(r["estimated_duration_sec"] for r in board)
    shown = lambda: sum(r["estimated_duration_sec"] for r in board if r["visual_type"] in ("BROLL_CLIP", "IMAGE_PAN"))
    for part in ("story2", "story1"):
        for row, p in reversed(list(zip(board, parts))):
            if shown() <= PHOTO_SHARE * total:
                return
            if p == part and row["visual_type"] == "IMAGE_PAN":
                row["visual_type"], row["asset_ref"] = "DATA_CARD", None


def brief_md(plan_data, written, schema):
    labels = {k: (v["label_ne"], {s: v["scopes"][s]["label_ne"] for s in v["scopes"]}) for k, v in schema["segments"].items()}
    lines = [f"# दैनिक समाचार सार — वि.सं. {bs_date(plan_data.get('broadcast_date', plan_data['generated_at_npt']))}", ""]
    for segment in schema["segment_order"]:
        lines += [f"## {labels[segment][0]}", ""]
        for scope in schema["scope_order"]:
            lines += [f"### {labels[segment][1][scope]}", ""]
            tasks = [t for t in plan_data["tasks"] if t["segment"] == segment and t["scope"] == scope and t["story_id"] in written]
            if not tasks:
                lines += ["यस अवधिमा यो खण्डमा समाचार फेला परेन।", ""]
            for t in tasks:
                w = written[t["story_id"]]
                flag = " [विकासोन्मुख - अप्रमाणित]" if t["single_source"] else ""
                lines += [f"**{w['headline_ne']}**{flag}", "", spoken(w["brief"]), "",
                          f"स्रोत: {w['source_ne']} | प्रकाशित: {t['published_npt']} | {t['url']}", ""]
            for post in plan_data["social"].get(f"{segment}/{scope}", [])[:2]:
                lines += [f"> सामाजिक सञ्जालमा ({post['outlet']}): {post['text'][:200]}", ""]
    return "\n".join(lines)


def write(dossier, model_path, limit=None):
    from llama_cpp import Llama
    plan_data = json.loads((dossier / "production/plan.json").read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    llm = Llama(model_path=str(model_path), n_gpu_layers=-1, n_ctx=8192, flash_attn=True, n_threads=os.cpu_count(), verbose=False)   # CPU runners: all cores, not half
    written, gaps = {}, []
    for i, task in enumerate(plan_data["tasks"][:limit], 1):
        started = datetime.now()
        out, issues = write_story(llm, task)
        if any(i.startswith("FATAL") for i in issues) or len(out.get("beat1", "").split()) < min(12, task["words_per_beat"]):
            gaps.append(f"{task['story_id']}: dropped ({'; '.join(issues)})")
            continue
        if issues:
            gaps.append(f"{task['story_id']}: kept after cleanup ({'; '.join(issues)})")
        written[task["story_id"]] = out
        print(f"  [{i}/{len(plan_data['tasks'])}] {task['story_id']} {out['headline_ne']} ({(datetime.now() - started).seconds}s)", flush=True)
    if not written:
        raise SystemExit("writer produced no usable story")
    board = compose(plan_data, written, schema)
    on_air = {b["story_id"] for b in board}
    gaps += [f"{sid}: cut to keep the bulletin under {SECONDS[1]} s" for sid in written if sid not in on_air]
    written = {sid: w for sid, w in written.items() if sid in on_air}   # a dropped story stays out of the brief too
    production = dossier / "production"
    (production / "storyboard.json").write_text(json.dumps(board, ensure_ascii=False, indent=1), encoding="utf-8")
    (production / "narration_script_ne.txt").write_text("".join(f"[{b['beat_id']}]\n{b['narration_text_ne']}\n" for b in board), encoding="utf-8")
    (dossier / "DAILY_BRIEF_NE.md").write_text(brief_md(plan_data, written, schema), encoding="utf-8")
    (production / "desk_gaps.txt").write_text("\n".join(gaps) + "\n", encoding="utf-8")
    total = sum(b["estimated_duration_sec"] for b in board)
    print(f"Desk: {len(written)}/{len(plan_data['tasks'])} stories, {len(board)} beats, ~{total / 60:.1f} min; {len(gaps)} gap(s)")
    return board


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan").add_argument("dossier_dir", type=Path)
    w = sub.add_parser("write")
    w.add_argument("dossier_dir", type=Path)
    w.add_argument("--model", type=Path, required=True, help="GGUF model file")
    w.add_argument("--limit", type=int, help="write only the first N stories (testing)")
    args = parser.parse_args()
    dossier = args.dossier_dir.resolve()
    if args.command == "plan":
        plan(dossier)
    else:
        write(dossier, args.model, args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
