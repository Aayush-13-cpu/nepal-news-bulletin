#!/usr/bin/env python3
"""Phase 2: render a daily dossier's storyboard into a 1080p Nepali news bulletin MP4.

render_bulletin.py <dossier_dir> [--font-dir DIR]

Needs production/storyboard.json, production/audio/BEAT_xx.wav (voice_open.py) and the three manifests; PDF pages come
pre-rendered in production/pages/ (desk_open.py plan). Per beat: visual (B-roll clip, Ken Burns image, document page or
generated card) + Devanagari lower third + narration (+ synthesized sting on bumpers) -> one H.264 segment.
Segments are concatenated, then the programme loudness is normalised to -16 LUFS.
Writes production/bulletin_<date>.mp4; raw assets are only read. Only ffmpeg and Pillow (with raqm) are required.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1920, 1080, 25
TAIL_SEC = 0.5                      # breath after each beat
STING_LEAD = {"intro_sting": 1.6, "segment_sting": 0.7, "outro_sting": 0.0}   # narration starts this late over the sting
FONT_DIRS = [Path(p) for p in os.environ.get("NEWS_FONT_DIR", "").split(":") if p] + \
            [Path("/usr/share/fonts/truetype/noto"), Path("/usr/share/fonts/opentype/noto")]
SCHEMA = Path(__file__).resolve().parent.parent / "sources/segments_schema.json"
CHANNEL_NE = "नेपाल समाचार २४"
NAVY, RED, WHITE, GOLD = (12, 27, 61), (200, 16, 46), (255, 255, 255), (245, 190, 60)
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")
# bell-like rising arpeggio (C5 E5 G5 C6 over a C3 root); the segment sting is its first two notes
NOTE = "{a}*sin(2*PI*{f}*(t-{s}))*exp(-{d}*(t-{s}))*gte(t,{s})"
STINGS = {
    "intro_sting": ("+".join(NOTE.format(a=a, f=f, s=s, d=d) for a, f, s, d in
                             ((0.16, 130.81, 0, 1.4), (0.22, 523.25, 0, 3), (0.2, 659.25, 0.14, 3), (0.2, 783.99, 0.28, 3), (0.24, 1046.5, 0.42, 2.4))), 2.6),
    "segment_sting": ("+".join(NOTE.format(a=a, f=f, s=s, d=d) for a, f, s, d in ((0.2, 783.99, 0, 4), (0.24, 1046.5, 0.12, 3.5))), 1.2),
    "outro_sting": ("+".join(NOTE.format(a=a, f=f, s=s, d=d) for a, f, s, d in
                             ((0.24, 1046.5, 0, 2.4), (0.2, 783.99, 0.14, 3), (0.2, 659.25, 0.28, 3), (0.22, 523.25, 0.42, 2), (0.16, 130.81, 0.42, 1.2))), 3.0),
}


def font(size, bold=False):
    name = f"NotoSansDevanagari-{'Bold' if bold else 'Regular'}.ttf"
    for folder in FONT_DIRS:
        if (folder / name).is_file():
            return ImageFont.truetype(str(folder / name), size, layout_engine=ImageFont.Layout.RAQM)  # RAQM shapes Devanagari conjuncts
    raise SystemExit(f"font {name} not found in {FONT_DIRS}; install fonts-noto-core or pass --font-dir")


def wrap(text, fnt, width, max_lines):
    """Greedy word wrap measured with the real font; the last line gets an ellipsis when text overflows."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and fnt.getlength(trial) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip("।,") + " …"
    return lines


def gradient(top, bottom):
    img = Image.new("RGB", (W, H), top)
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        draw.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return img


def card(title, subtitle, path):
    """Full-screen card for bumpers and DATA_CARD beats."""
    img = gradient(NAVY, (30, 60, 120))
    draw = ImageDraw.Draw(img)
    big, small = font(92, True), font(48)
    lines = wrap(title, big, W - 300, 4)
    y = H // 2 - len(lines) * 65 - (40 if subtitle else 0)
    for line in lines:
        draw.text((W // 2, y), line, font=big, fill=WHITE, anchor="mt")
        y += 130
    if subtitle:
        draw.rectangle([W // 2 - 160, y + 10, W // 2 + 160, y + 16], fill=GOLD)
        draw.text((W // 2, y + 50), subtitle, font=small, fill=GOLD, anchor="mt")
    img.save(path)


def overlay(beat, label, today_ne, path, lower_third=True):
    """Transparent 1080p layer: channel bug, segment tag, date and the lower third."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bug = font(40, True)
    draw.rectangle([40, 36, 80 + int(bug.getlength(CHANNEL_NE)), 106], fill=RED)
    draw.text((60, 71), CHANNEL_NE, font=bug, fill=WHITE, anchor="lm")
    tag = font(34)
    right = f"{label}  |  {today_ne}" if label else today_ne
    tw = int(tag.getlength(right))
    draw.rectangle([W - 80 - tw, 40, W - 40, 100], fill=(*NAVY, 220))
    draw.text((W - 60, 70), right, font=tag, fill=WHITE, anchor="rm")
    if lower_third and beat.get("lower_third_title_ne"):
        title_font, src_font = font(54, True), font(36)
        lines = wrap(beat["lower_third_title_ne"], title_font, W - 260, 2)
        top = H - 110 - 72 * len(lines) - (52 if beat.get("lower_third_source_ne") else 0)
        draw.rectangle([0, top, W, H - 60], fill=(*NAVY, 235))
        draw.rectangle([0, top, 18, H - 60], fill=RED)
        y = top + 22
        for line in lines:
            draw.text((70, y), line, font=title_font, fill=WHITE)
            y += 72
        if beat.get("lower_third_source_ne"):
            draw.text((70, y + 4), beat["lower_third_source_ne"], font=src_font, fill=GOLD)
    img.save(path)


def run(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {result.stderr[-800:]}")
    return result.stdout


def wav_seconds(path):
    with wave.open(str(path)) as f:
        return f.getnframes() / f.getframerate()


def assets(dossier):
    found = {}
    for folder, key, prefix in (("images", "images", "img"), ("documents", "documents", "doc"), ("clips", "clips", "clip")):
        manifest = dossier / folder / "manifest.json"
        if manifest.is_file():
            for row in json.loads(manifest.read_text(encoding="utf-8")).get(key, []):
                found[row[f"{prefix}_id"]] = dossier / folder / row["filename"]
    return found


def visual_input(beat, n, files, dossier, work, label, today_ne):
    """-> (ffmpeg input args, video filter for input 0) producing a W x H stream; {D} is replaced by the beat length."""
    ref, kind = beat.get("asset_ref"), beat["visual_type"]
    src = files.get(ref) if ref else None
    cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    page = dossier / "production/pages" / f"{ref}.png" if ref else None
    if kind == "BROLL_CLIP" and src and src.is_file():
        return ["-stream_loop", "-1", "-i", str(src)], f"{cover},fps={FPS}"
    if kind == "DOCUMENT_HIGHLIGHT" and page and page.is_file():
        canvas = gradient((40, 40, 48), (15, 15, 20))
        doc = Image.open(page).convert("RGB")
        doc.thumbnail((W - 500, H - 120))
        canvas.paste(doc, ((W - doc.width) // 2, 60))
        still = work / f"{beat['beat_id']}_doc.png"
        canvas.save(still)
        return ["-loop", "1", "-i", str(still)], f"scale={W}:{H},fps={FPS}"
    if kind in ("IMAGE_PAN", "DOCUMENT_HIGHLIGHT") and src and src.is_file() and src.suffix.lower() != ".pdf":
        # slow Ken Burns over a 10% larger frame; direction alternates so consecutive images don't drift the same way
        big_w, big_h = int(W * 1.1) // 2 * 2, int(H * 1.1) // 2 * 2
        x = f"{big_w - W}*t/{{D}}" if n % 2 else f"{big_w - W}*(1-t/{{D}})"
        return ["-loop", "1", "-i", str(src)], (f"scale={big_w}:{big_h}:force_original_aspect_ratio=increase,crop={big_w}:{big_h},"
                                                f"fps={FPS},crop={W}:{H}:x='{x}':y='{big_h - H}*t/{{D}}'")
    still = work / f"{beat['beat_id']}_card.png"
    if kind == "SEGMENT_BUMPER":
        card(label or CHANNEL_NE, today_ne if beat["segment"] in ("open", "close") else "", still)
    else:  # DATA_CARD, or a missing asset
        card(beat.get("lower_third_title_ne") or label or CHANNEL_NE, beat.get("lower_third_source_ne", ""), still)
    return ["-loop", "1", "-i", str(still)], f"scale={W}:{H},fps={FPS}"


def render(dossier):
    board = json.loads((dossier / "production/storyboard.json").read_text(encoding="utf-8"))
    audio_dir = dossier / "production/audio"
    missing = [b["beat_id"] for b in board if not (audio_dir / f"{b['beat_id']}.wav").is_file()]
    if missing:
        raise SystemExit(f"narration audio missing for {len(missing)} beat(s): {', '.join(missing[:8])}; run voice_open.py first")
    labels = {k: v["label_ne"] for k, v in json.loads(SCHEMA.read_text(encoding="utf-8"))["segments"].items()}
    match = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)
    day = match.group(0) if match else date.today().isoformat()
    today_ne = day.translate(DEVANAGARI_DIGITS)
    files = assets(dossier)
    out = dossier / f"production/bulletin_{day}.mp4"
    total = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        segments = []
        for n, beat in enumerate(board, 1):
            audio = audio_dir / f"{beat['beat_id']}.wav"
            sting = STINGS.get(beat["audio_cue"])
            lead = STING_LEAD.get(beat["audio_cue"], 0.0)
            seconds = max(wav_seconds(audio) + lead + TAIL_SEC, sting[1] if sting else 0)
            label = labels.get(beat["segment"], "")
            inputs, vf = visual_input(beat, n, files, dossier, work, label, today_ne)
            layer = work / f"{beat['beat_id']}_overlay.png"
            overlay(beat, label, today_ne, layer, lower_third=beat["visual_type"] not in ("SEGMENT_BUMPER", "DATA_CARD"))
            ms = int(lead * 1000)
            voice = f"[2:a]aresample=48000,adelay={ms}|{ms},apad[nar]"
            if sting:
                inputs_audio = ["-f", "lavfi", "-i", f"aevalsrc='{sting[0]}':s=48000:d={sting[1]}"]
                mix = f"{voice};[3:a]volume=0.55,apad[st];[nar][st]amix=inputs=2:duration=longest:normalize=0[a]"
            else:
                inputs_audio, mix = [], voice.replace("[nar]", "[a]")
            seg = work / f"{beat['beat_id']}.mp4"
            run(["ffmpeg", "-y", "-v", "error", *inputs, "-loop", "1", "-i", str(layer), "-i", str(audio), *inputs_audio,
                 "-filter_complex", f"[0:v]{vf.replace('{D}', f'{seconds:.2f}')},format=yuv420p[base];"
                                    f"[1:v]format=rgba[ov];[base][ov]overlay=0:0,format=yuv420p[v];{mix}",
                 "-map", "[v]", "-map", "[a]", "-t", f"{seconds:.2f}", "-r", str(FPS),
                 "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(seg)])
            segments.append(seg)
            total += seconds
            print(f"  {beat['beat_id']} {beat['visual_type']:<18} {seconds:5.1f}s", flush=True)
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{s}'\n" for s in segments), encoding="utf-8")
        joined = work / "joined.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
        run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-c:v", "copy", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out)])
    print(f"Bulletin: {out} ({total / 60:.1f} min, {len(board)} beats)")
    return out, total


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    parser.add_argument("--font-dir", type=Path, help="folder holding NotoSansDevanagari-{Regular,Bold}.ttf")
    args = parser.parse_args()
    if args.font_dir:
        FONT_DIRS.insert(0, args.font_dir)
    if not shutil.which("ffmpeg"):
        print("Error: ffmpeg not installed", file=sys.stderr)
        return 1
    render(args.dossier_dir.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
