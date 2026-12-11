#!/usr/bin/env python3
"""YouTube package for a rendered daily bulletin, written offline into production/ (nothing is uploaded).

package_youtube.py <dossier_dir>

youtube_title.txt, youtube_description.md (summary, chapters from the real beat timings, a source link per story,
the AI-voice disclosure, corrections and credits), thumbnail.png (1280x720, the lead story's picture) and REVIEW.md, the
editor's checklist to sign before uploading. Chapters follow render_bulletin.plan over the narration audio, so they
match the MP4 to the frame; without production/audio they fall back to the storyboard estimates and say so.
"""
import argparse
import json
import re
import sys
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_bulletin as rb   # noqa: E402

CHANNEL = "खुल्ला मञ्च"
DISCLOSURE = "यो बुलेटिनमा कृत्रिम बौद्धिकता (एआई) आवाज प्रयोग गरिएको छ।"
TITLE_MAX, MIN_CHAPTER = 100, 10        # YouTube's title limit; a chapter must last at least 10 s


def stamp(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"


def chapters(board, starts, labels):
    """[(start_s, title)]: the open at 0:00, then each new story or segment; too-short ones merge into the previous."""
    by_story = any(b.get("story_id") for b in board)   # older boards carry no story_id: one chapter per segment
    marks, last = [], None
    for beat, t in zip(board, starts):
        if beat["segment"] == "open":
            key, title = "open", "मुख्य समाचार"
        elif beat.get("role") == "recap":
            key, title = "recap", "समाचार सारांश"
        elif beat["segment"] == "close":
            continue
        elif beat["visual_type"] == "SEGMENT_BUMPER" or not by_story:
            key, title = beat["segment"], labels.get(beat["segment"], beat.get("lower_third_title_ne", ""))
        else:
            key, title = beat["story_id"], beat.get("lower_third_title_ne", "")
        if title and key != last:
            marks.append((t, title))
        last = key
    out = []
    for i, (t, title) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else float("inf")
        if out and end - t < MIN_CHAPTER:
            continue                                  # too short to be its own chapter: the previous one runs on
        out.append((0.0 if not out else t, title))
    return out


def timings(dossier, board):
    audio = dossier / "production/audio"
    if all((audio / f"{b['beat_id']}.wav").is_file() for b in board):
        lengths = []
        for b in board:
            with wave.open(str(audio / f"{b['beat_id']}.wav")) as w:
                lengths.append(w.getnframes() / w.getframerate())
        return [p["start"] for p in rb.plan(board, lengths)], True
    starts, t = [], 0.0
    for b in board:
        starts.append(t)
        t += b["estimated_duration_sec"]
    return starts, False


def lead_beat(board):
    return (next((b for b in board if b.get("role") == "lead"), None)
            or next((b for b in board if b["visual_type"] != "SEGMENT_BUMPER"), board[0]))


def thumbnail(dossier, beat, day_ne, path):
    src = rb.assets(dossier).get(beat.get("asset_ref") or "")
    img = None
    if src and src.is_file() and beat["visual_type"] == "IMAGE_PAN":
        try:
            img = ImageOps.fit(Image.open(src).convert("RGB"), (1280, 720))
        except OSError:
            img = None
    img = (img or Image.new("RGB", (1280, 720), rb.NAVY)).convert("RGBA")
    shade = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    d = ImageDraw.Draw(shade)
    for y in range(300, 720):                          # dark bottom gradient so the headline reads on any photo
        d.line([(0, y), (1280, y)], fill=(*rb.NAVY, int(235 * (y - 300) / 420)))
    img = Image.alpha_composite(img, shade)
    d = ImageDraw.Draw(img)
    f = rb.font(78, True)
    lines = rb.wrap(beat.get("lower_third_title_ne", ""), f, 1160, 2)
    y = 690 - 96 * len(lines)
    d.rectangle([60, y - 26, 72, 690], fill=rb.YELLOW)
    for line in lines:
        d.text((92, y), line, font=f, fill=rb.WHITE)
        y += 96
    mark = rb.logo(150)
    img.alpha_composite(mark, (1280 - mark.width - 30, 24))
    tag = rb.font(36, True)
    d.rectangle([40, 30, 80 + int(tag.getlength(day_ne)), 86], fill=rb.YELLOW)
    d.text((60, 58), day_ne, font=tag, fill=rb.NAVY, anchor="lm")
    img.convert("RGB").save(path)


def package(dossier):
    board = json.loads((dossier / "production/storyboard.json").read_text(encoding="utf-8"))
    facts = dossier / "facts/breaking_24h_segmented.json"
    data = json.loads(facts.read_text(encoding="utf-8")) if facts.is_file() else {"buckets": []}
    stories = {s["story_id"]: s for b in data["buckets"] for s in b["stories"]}
    labels = {k: v["label_ne"] for k, v in json.loads(rb.SCHEMA.read_text(encoding="utf-8"))["segments"].items()}
    day = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name).group(0)
    try:
        from desk_open import bs_date
        from desk_open import edition
        day_ne = bs_date(day) + (f" ({edition(dossier.name)[0]})" if edition(dossier.name)[0] else "")
    except Exception:                                  # nepali_datetime missing: the AD date, in Devanagari digits
        day_ne = day.translate(rb.DEVANAGARI_DIGITS)
    out = dossier / "production"
    lead = lead_beat(board)

    headline = lead.get("lower_third_title_ne", "")
    room = TITLE_MAX - len(f" | {CHANNEL} | {day_ne}")
    title = f"{headline if len(headline) <= room else headline[:room - 1].rstrip() + '…'} | {CHANNEL} | {day_ne}"
    (out / "youtube_title.txt").write_text(title + "\n", encoding="utf-8")

    starts, exact = timings(dossier, board)
    marks = chapters(board, starts, labels)
    recap = next((b for b in board if b.get("role") == "recap"), None)
    summary = re.split(r"(?<=[।?!])\s+", recap["narration_text_ne"].strip())[1:] if recap else []
    if not summary:
        summary = list(dict.fromkeys(b["lower_third_title_ne"] for b in board if b.get("story_id")))[:3]
    lines = [f"{CHANNEL} — {rb.TAGLINE_NE.format(rb.window(dossier))}, {day_ne}।", "", *summary, "", "अध्यायहरू:",
             *[f"{stamp(t)} {name}" for t, name in marks]]
    if not exact:
        lines.append("(chapter times estimated: narration audio not found; regenerate after the render)")
    lines += ["", "स्रोतहरू:"]
    for sid in dict.fromkeys(b["story_id"] for b in board if b.get("story_id")):
        if sid in stories:
            s, beat = stories[sid], next(b for b in board if b.get("story_id") == sid)
            lines.append(f"• {beat['lower_third_title_ne']} — {', '.join(s.get('corroborating_outlets') or [s['outlet']])}: {s['url']}")
    lines += ["", DISCLOSURE, "समाचार सम्बन्धित सञ्चारमाध्यमका रिपोर्टमा आधारित छन्; तस्बिर र भिडियो स्क्रिनमा उल्लेख गरिएका स्रोतका हुन्।",
              "कुनै त्रुटि देखिए कमेन्टमा जानकारी दिनुहोस्; सच्याइ अर्को बुलेटिनमा सार्वजनिक गरिनेछ।"]
    (out / "youtube_description.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    thumbnail(dossier, lead, day_ne, out / "thumbnail.png")

    clips = [b for b in board if b["visual_type"] == "BROLL_CLIP"]
    review = [f"# Review before upload — {day}", "", "Tick every box; do not upload with an open box.", "",
              f"- [ ] Watch the whole video ({len(board)} beats): narration matches the pictures and lower thirds.",
              "- [ ] Every clip shows the same event as its story (evidence: facts/clip_matches.json):",
              *([f"  - [ ] {b['beat_id']} `{b['asset_ref']}` — {b['lower_third_title_ne']}" for b in clips] or ["  - (no clips today)"]),
              "- [ ] No dead, injured or grieving people shown; nothing graphic in the first 15 seconds.",
              "- [ ] Spot-check 3 numbers against the source articles (links in youtube_description.md).",
              "- [ ] Allegations are said as allegations; every story names its source.",
              "- [ ] Thumbnail (thumbnail.png) and title (youtube_title.txt) promise nothing the video does not show.",
              "- [ ] YouTube Studio: paste title and description, upload the thumbnail; Altered or synthetic content = **Yes** (AI voice);",
              "      category News & Politics; not made for kids.", "", "Signed: ____________  Date: ________"]
    (out / "REVIEW.md").write_text("\n".join(review) + "\n", encoding="utf-8")
    return title, marks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    args = parser.parse_args()
    title, marks = package(args.dossier_dir.resolve())
    print(f"YouTube package: {title} ({len(marks)} chapters)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
