#!/usr/bin/env python3
"""Open-source news desk (no Claude): the day's segmented stories -> Nepali storyboard, narration and brief.

desk_open.py plan  <dossier>                  CPU. Deterministic beat plan (visuals, cues, asset refs) and one
                                               writing task per story -> production/plan.json (+ PDF page PNGs).
desk_open.py write <dossier> --model M.gguf   GPU. An open LLM (llama.cpp) writes each story's Nepali text under
                                               fact guards -> production/storyboard.json, narration_script_ne.txt,
                                               DAILY_BRIEF_NE.md. Same contract verify_dossier.py --mode daily_news checks.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SCHEMA = HERE / "sources/segments_schema.json"
CHANNEL_NE = "खुल्ला मञ्च"     # Khulla Manch, as the anchor says it (channel logo)
TARGET_WORDS = 1500            # ~15.6 min at the voice's measured 1.6 words/s; inside the 10-20 min window
BEAT_WORDS = (40, 95)          # per story beat, scaled by how many stories the day has
SOURCE_CHARS = 4500            # article text handed to the writer
THIN_WORDS = 60                # below this the source is a headline/summary only: one short beat, no padding
WORDS_PER_SEC = 1.6            # measured: 2,392 words voiced in 1,492 s (daily-2026-12-07); 2.2 under-estimated by 37%
PHOTO_SHARE = 0.45             # outlet photos + footage, share of airtime; verify_dossier fails above 0.50
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")
ASCII_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
SINGLE_SOURCE_LEAD = "प्रारम्भिक समाचार अनुसार,"
INTERNATIONAL_LEAD = "अब अन्तर्राष्ट्रिय खबर।"
OUTRO = (f"आजका मुख्य समाचार यति नै। {CHANNEL_NE} हेर्नुभएकोमा धन्यवाद। "
         "थप समाचारका लागि भोलि बिहान फेरि भेटौँला। "
         "यो बुलेटिनमा कृत्रिम बौद्धिकता (एआई) आवाज प्रयोग गरिएको छ। नमस्कार।")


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


def build_plan(data, schema):
    """-> (beats, tasks). Beats carry everything but the written Nepali; tasks are what the writer must write."""
    stories = [(b, s) for b in data["buckets"] for s in b["stories"]]
    words = max(BEAT_WORDS[0], min(BEAT_WORDS[1], round(TARGET_WORDS / max(1, 2 * len(stories)))))
    beats = [beat("open", None, "SEGMENT_BUMPER", None, "intro_sting", part="intro")]
    tasks = []
    for segment in schema["segment_order"]:
        buckets = [b for b in data["buckets"] if b["segment"] == segment and b["stories"]]
        if not buckets:
            continue
        beats.append(beat(segment, None, "SEGMENT_BUMPER", None, "segment_sting", part="bumper"))
        for bucket in buckets:
            embeds = {c["matched_story_id"]: c["clip_id"] for c in bucket["broll_clips"]}
            for i, story in enumerate(bucket["stories"]):
                sid, cue = story["story_id"], audio_cue(segment, story)
                first = visual_for(story, embeds.get(sid))
                second = visual_for(story, None, prefer_doc=story["official_tier1"])
                lead = INTERNATIONAL_LEAD if bucket["scope"] == "international" and i == 0 and len(buckets) > 1 else ""
                beats.append(beat(segment, bucket["scope"], *first, cue, part="story1", story_id=sid, lead=lead))
                beats.append(beat(segment, bucket["scope"], *second, cue, part="story2", story_id=sid))
                tasks.append({"story_id": sid, "segment": segment, "scope": bucket["scope"], "lang": story["lang"],
                              "headline": story["headline"], "outlets": story["corroborating_outlets"] or [story["outlet"]],
                              "published_npt": story["published_npt"], "url": story["url"], "official": story["official_tier1"],
                              "single_source": story["single_source_tier3"], "velocity": story["velocity_score"],
                              "related": [r["title"] for r in story.get("related", [])][:5], "words_per_beat": words})
    beats.append(beat("close", None, "SEGMENT_BUMPER", None, "outro_sting", part="outro"))
    for n, b in enumerate(beats, 1):
        b["beat_id"] = f"BEAT_{n:02d}"
    return beats, tasks


def budget(beats, tasks):
    """Thin sources (headline-only items) get one short beat sized to what they say; the word budget moves to rich stories."""
    thin = [t for t in tasks if len(t["source"].split()) < THIN_WORDS]
    for t in thin:
        t["single_beat"], t["words_per_beat"] = True, max(15, len(t["source"].split()))
    rich = [t for t in tasks if not t.get("single_beat")]
    left = TARGET_WORDS - sum(t["words_per_beat"] for t in thin)
    for t in rich:
        t["single_beat"] = False
        t["words_per_beat"] = max(BEAT_WORDS[0], min(BEAT_WORDS[1], round(left / max(1, 2 * len(rich))), len(t["source"].split()) // 2))
    single = {t["story_id"] for t in thin}
    beats[:] = [b for b in beats if not (b.get("part") == "story2" and b.get("story_id") in single)]
    for n, b in enumerate(beats, 1):
        b["beat_id"] = f"BEAT_{n:02d}"


def render_pdf_pages(dossier, beats):
    """First page of each referenced PDF -> production/pages/<doc_id>.png (derived; the renderer needs no poppler)."""
    import pymupdf
    rows = json.loads((dossier / "documents/manifest.json").read_text(encoding="utf-8")).get("documents", [])
    files = {r["doc_id"]: dossier / "documents" / r["filename"] for r in rows}
    out = dossier / "production/pages"
    for doc_id in {b["asset_ref"] for b in beats if b["visual_type"] == "DOCUMENT_HIGHLIGHT"}:
        pdf = files.get(doc_id)
        if pdf and pdf.suffix.lower() == ".pdf" and pdf.is_file():
            out.mkdir(parents=True, exist_ok=True)
            with pymupdf.open(pdf) as document:
                document[0].get_pixmap(dpi=130).save(out / f"{doc_id}.png")


def plan(dossier):
    data = json.loads((dossier / "facts/breaking_24h_segmented.json").read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    beats, tasks = build_plan(data, schema)
    stories = {s["story_id"]: s for b in data["buckets"] for s in b["stories"]}
    for task in tasks:
        task["source"] = source_text(dossier, stories[task["story_id"]])
    budget(beats, tasks)
    render_pdf_pages(dossier, beats)
    social = {f"{b['segment']}/{b['scope']}": b["social_posts"] for b in data["buckets"] if b["social_posts"]}
    day = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)   # the broadcast morning (run_daily_news.sh), not the scrape time
    out = {"generated_at_npt": data["generated_at_npt"], "broadcast_date": day.group(0) if day else data["generated_at_npt"][:10],
           "window": data["window"], "beats": beats, "tasks": tasks, "social": social}
    (dossier / "production").mkdir(parents=True, exist_ok=True)
    (dossier / "production/plan.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Plan: {len(beats)} beats, {len(tasks)} stories, ~{tasks[0]['words_per_beat'] if tasks else 0} words per story beat")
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

Return JSON with keys:
- headline_ne: lower-third headline, at most 55 characters, no full stop.
- source_ne: the OUTLETS names written in Devanagari, comma separated.
- beat1: first spoken paragraph, about {words} words: the core news (who, what, where, when).
- beat2: second spoken paragraph, about {words} words.
- brief: 2-3 written sentences summarising the story for the bulletin notes."""

SCHEMA_JSON = {"type": "object", "required": ["headline_ne", "source_ne", "beat1", "beat2", "brief"],
               "properties": {k: {"type": "string"} for k in ("headline_ne", "source_ne", "beat1", "beat2", "brief")}}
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


def problems(out, task):
    issues = []
    beats = ("beat1",) if task.get("single_beat") else ("beat1", "beat2")
    for key in ("headline_ne", "source_ne", *beats, "brief"):
        value = out.get(key, "")
        if not value.strip():
            issues.append(f"{key} is empty")
        elif devanagari_ratio(value) < 0.92 or LATIN_WORD.search(value) or "http" in value or "www" in value:
            issues.append(f"{key} must be Nepali in Devanagari only (no Latin letters or URLs)")
    if len(out.get("headline_ne", "")) > 60:
        issues.append("headline_ne is longer than 55 characters")
    for key in beats:
        if len(out.get(key, "").split()) < 0.5 * task["words_per_beat"]:
            issues.append(f"{key} is too short; write about {task['words_per_beat']} words using more facts from SOURCE")
    source = " ".join([task["source"], task["headline"], *task["related"]])
    bad = unsupported_numbers(" ".join(out.get(k, "") for k in ("headline_ne", "beat1", "beat2", "brief")), source)
    if bad:
        issues.append(f"these numbers are not in SOURCE, remove them: {', '.join(bad)}")
    return issues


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
    related = "\n".join(f"- {r}" for r in task["related"]) or "-"
    return (f"OUTLETS: {', '.join(task['outlets'])}\nPUBLISHED (NPT): {task['published_npt']}\nHEADLINE: {task['headline']}\n"
            f"RELATED HEADLINES:\n{related}\n{' '.join(flags)}\n\nSOURCE:\n{task['source']}")


def write_story(llm, task, attempts=3):
    messages = [{"role": "system", "content": SYSTEM.format(words=task["words_per_beat"])},
                {"role": "user", "content": user_prompt(task)}]
    out, issues = {}, ["no answer"]
    for _ in range(attempts):
        reply = llm.create_chat_completion(messages=messages, response_format={"type": "json_object", "schema": SCHEMA_JSON},
                                           temperature=0.35, top_p=0.9, repeat_penalty=1.05, max_tokens=1600)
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
    for key in ("beat1", "beat2", "brief"):
        out[key] = drop_unsupported(out.get(key, ""), source)
    if not out.get("source_ne") or devanagari_ratio(out["source_ne"]) < 0.92:
        out["source_ne"] = ", ".join(task["outlets"])            # outlet names may stay Latin; only the label must be Nepali
    headline = out.get("headline_ne", "")
    if len(headline) > 60:
        out["headline_ne"] = headline[:56].rsplit(" ", 1)[0]
    if task.get("single_beat"):
        out["beat2"] = ""
    remaining = [i for i in problems(out, task) if not i.startswith("source_ne") and "too short" not in i]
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
    labels = {k: v["label_ne"] for k, v in schema["segments"].items()}
    top = sorted((t for t in plan_data["tasks"] if t["story_id"] in written), key=lambda t: -t["velocity"])[:3]
    intro = (f"नमस्कार, {CHANNEL_NE} मा तपाईंलाई स्वागत छ। आज वि.सं. {bs_date(plan_data.get('broadcast_date', plan_data['generated_at_npt']))}। "
             "आजका मुख्य समाचार: " + " ".join(written[t["story_id"]]["headline_ne"].rstrip("।") + "।" for t in top))
    board, parts = [], []
    for b in plan_data["beats"]:
        sid = b.get("story_id")
        if sid and sid not in written:
            continue
        if b["part"] == "intro":
            text, title, source = intro, CHANNEL_NE, ""
        elif b["part"] == "bumper":
            text, title, source = f"अब {labels[b['segment']]}।", labels[b["segment"]], ""
        elif b["part"] == "outro":
            text, title, source = OUTRO, CHANNEL_NE, ""
        else:
            w = written[sid]
            text = w["beat1"] if b["part"] == "story1" else w["beat2"]
            text = f"{b.get('lead', '')} {text}"
            title, source = w["headline_ne"], f"स्रोत: {w['source_ne']}"
        text = spoken(text)
        board.append({"segment": b["segment"], "scope": b["scope"], "story_id": sid, "narration_text_ne": text,
                      "estimated_duration_sec": words_sec(text), "visual_type": b["visual_type"], "asset_ref": b["asset_ref"],
                      "lower_third_title_ne": spoken(title)[:60], "lower_third_source_ne": spoken(source), "audio_cue": b["audio_cue"]})
        parts.append(b["part"])
    cap_photos(board, parts)
    for n, row in enumerate(board, 1):
        board[n - 1] = {"beat_id": f"BEAT_{n:02d}", **row}
    return board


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
