#!/usr/bin/env python3
"""Phase 2: render a daily dossier's storyboard into a 1080p Nepali news bulletin MP4.

render_bulletin.py <dossier_dir> [--voice ne-NP-HemkalaNeural]

Per beat: edge-tts narration (Microsoft neural ne-NP voice) -> visual (B-roll clip, Ken Burns image, PDF page or
generated card) + Devanagari lower third -> one H.264 segment. Segments are concatenated losslessly.
Reads production/storyboard.json and the three manifests; writes production/bulletin_<date>.mp4. Raw assets are only read.
"""
import argparse
import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1920, 1080, 25
TAIL_SEC = 0.6                      # breath after each beat
FONT_DIRS = (Path("/usr/share/fonts/truetype/noto"), Path("/usr/share/fonts/opentype/noto"))
SCHEMA = Path(__file__).resolve().parent.parent / "sources/segments_schema.json"
CHANNEL_NE = "नेपाल समाचार २४"
NAVY, RED, WHITE, GOLD = (12, 27, 61), (200, 16, 46), (255, 255, 255), (245, 190, 60)
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")


def font(size, bold=False):
    name = f"NotoSansDevanagari-{'Bold' if bold else 'Regular'}.ttf"
    for folder in FONT_DIRS:
        if (folder / name).is_file():
            return ImageFont.truetype(str(folder / name), size, layout_engine=ImageFont.Layout.RAQM)  # RAQM shapes Devanagari conjuncts
    raise SystemExit(f"font {name} not found; install fonts-noto-core")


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


def duration(path):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).strip())


async def speak(text, voice, path):
    import edge_tts
    error = "empty audio"
    for attempt in range(4):
        try:
            await edge_tts.Communicate(text, voice).save(str(path))
            if path.stat().st_size > 1000:
                return
        except Exception as exc:  # network hiccups from the TTS service: retry with backoff
            error = exc
        await asyncio.sleep(2 ** attempt)
    raise RuntimeError(f"TTS failed for {path.name}: {error}")


def assets(dossier):
    found = {}
    for folder, key, prefix in (("images", "images", "img"), ("documents", "documents", "doc"), ("clips", "clips", "clip")):
        manifest = dossier / folder / "manifest.json"
        if manifest.is_file():
            for row in json.loads(manifest.read_text(encoding="utf-8")).get(key, []):
                found[row[f"{prefix}_id"]] = dossier / folder / row["filename"]
    return found


def visual_input(beat, files, work, label, today_ne):
    """-> (ffmpeg input args, video filter for input 0) producing a W x H stream; {D} is replaced by the beat length."""
    ref, kind = beat.get("asset_ref"), beat["visual_type"]
    src = files.get(ref) if ref else None
    cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    if kind == "BROLL_CLIP" and src and src.is_file():
        return ["-stream_loop", "-1", "-i", str(src)], f"{cover},fps={FPS}"
    if kind == "DOCUMENT_HIGHLIGHT" and src and src.suffix.lower() == ".pdf" and src.is_file():
        page = work / f"{beat['beat_id']}_page"
        run(["pdftoppm", "-png", "-r", "110", "-f", "1", "-l", "1", "-singlefile", str(src), str(page)])
        canvas = gradient((40, 40, 48), (15, 15, 20))
        doc = Image.open(f"{page}.png").convert("RGB")
        doc.thumbnail((W - 500, H - 120))
        canvas.paste(doc, ((W - doc.width) // 2, 60))
        bg = work / f"{beat['beat_id']}_docbg.png"
        canvas.save(bg)
        return ["-loop", "1", "-i", str(bg)], f"scale={W}:{H},fps={FPS}"
    if kind in ("IMAGE_PAN", "DOCUMENT_HIGHLIGHT") and src and src.is_file():
        # slow Ken Burns: cover a 10% larger frame, then drift the crop window across it
        big_w, big_h = int(W * 1.1) // 2 * 2, int(H * 1.1) // 2 * 2
        return ["-loop", "1", "-i", str(src)], (f"scale={big_w}:{big_h}:force_original_aspect_ratio=increase,crop={big_w}:{big_h},"
                                                f"fps={FPS},crop={W}:{H}:x='{big_w - W}*t/{{D}}':y='{big_h - H}*t/{{D}}'")
    still = work / f"{beat['beat_id']}_card.png"
    if kind == "SEGMENT_BUMPER":
        card(label or CHANNEL_NE, today_ne if beat["segment"] in ("open", "close") else "", still)
    else:  # DATA_CARD, or a missing asset
        card(beat.get("lower_third_title_ne") or label or CHANNEL_NE, beat.get("lower_third_source_ne", ""), still)
    return ["-loop", "1", "-i", str(still)], f"scale={W}:{H},fps={FPS}"


def render(dossier, voice):
    board = json.loads((dossier / "production/storyboard.json").read_text(encoding="utf-8"))
    labels = {k: v["label_ne"] for k, v in json.loads(SCHEMA.read_text(encoding="utf-8"))["segments"].items()}
    match = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)
    day = match.group(0) if match else date.today().isoformat()
    today_ne = day.translate(DEVANAGARI_DIGITS)
    files = assets(dossier)
    out = dossier / f"production/bulletin_{day}.mp4"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        print(f"TTS: {len(board)} beats with {voice}", flush=True)

        async def all_speech():
            sem = asyncio.Semaphore(4)

            async def one(beat):
                async with sem:
                    await speak(beat["narration_text_ne"], voice, work / f"{beat['beat_id']}.mp3")
            await asyncio.gather(*(one(b) for b in board))
        asyncio.run(all_speech())

        segments = []
        for beat in board:
            audio = work / f"{beat['beat_id']}.mp3"
            seconds = duration(audio) + TAIL_SEC
            label = labels.get(beat["segment"], "")
            inputs, vf = visual_input(beat, files, work, label, today_ne)
            layer = work / f"{beat['beat_id']}_overlay.png"
            overlay(beat, label, today_ne, layer, lower_third=beat["visual_type"] not in ("SEGMENT_BUMPER", "DATA_CARD"))
            seg = work / f"{beat['beat_id']}.mp4"
            run(["ffmpeg", "-y", "-v", "error", *inputs, "-loop", "1", "-i", str(layer), "-i", str(audio),
                 "-filter_complex", f"[0:v]{vf.replace('{D}', f'{seconds:.2f}')},format=yuv420p[base];"
                                    f"[1:v]format=rgba[ov];[base][ov]overlay=0:0,format=yuv420p[v];[2:a]apad,aresample=48000[a]",
                 "-map", "[v]", "-map", "[a]", "-t", f"{seconds:.2f}", "-r", str(FPS),
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "160k", "-ac", "2", str(seg)])
            segments.append(seg)
            print(f"  {beat['beat_id']} {beat['visual_type']:<18} {seconds:5.1f}s", flush=True)
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{s}'\n" for s in segments), encoding="utf-8")
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(out)])
    total = duration(out)
    print(f"Bulletin: {out} ({total / 60:.1f} min, {len(board)} beats)")
    return out, total


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    parser.add_argument("--voice", default="ne-NP-HemkalaNeural", help="edge-tts voice (ne-NP-HemkalaNeural or ne-NP-SagarNeural)")
    args = parser.parse_args()
    for tool in ("ffmpeg", "ffprobe", "pdftoppm"):
        if not shutil.which(tool):
            print(f"Error: {tool} not installed", file=sys.stderr)
            return 1
    render(args.dossier_dir.resolve(), args.voice)
    return 0


if __name__ == "__main__":
    sys.exit(main())
