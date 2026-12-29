#!/usr/bin/env python3
"""Phase 2: render a daily dossier's storyboard into a 1080p Nepali news bulletin MP4 (News Savy).

render_bulletin.py <dossier_dir> [--font-dir DIR]

Needs production/storyboard.json, production/audio/BEAT_xx.wav (voice_open.py; its BEAT_xx.json sentence timings are
used when present, else sentence gaps are found in the audio) and the three manifests; PDF pages come pre-rendered in
production/pages/ (desk_open.py plan).
Picture: photos or clips run behind everything from the first frame, tinted navy under titles and cards; every beat is cut on its sentences: the open shows each headline's own picture as it is read, data cards bring
each sentence in as it is spoken, a story running over several beats keeps one continuous camera move. Lower thirds
slide in, a ticker scrolls, and a navy/red brand wipe (with a whoosh) covers every change of story.
Sound: one programme-long narration track (EQ, gentle compression) over the channel's news music (bgm/*.mp3; else a synthesized bed) that ducks under the
voice, with stings on the open, segment bumpers and close; -14 LUFS with a true peak no higher than -1 dBTP. Segments are encoded silent and the single audio
track is laid on at the end, so picture and voice stay frame-exact over the whole bulletin.
Writes production/khullamunch_daily_<date>.mp4; raw assets are only read. Requires ffmpeg, numpy and Pillow (with raqm).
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
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

W, H, FPS, SR = 1920, 1080, 25, 48000
TICKER_LABEL, AI_NOTICE, AI_NOTICE_SECS = "TOP STORIES", "AI voice", 10.0
TARGET_LUFS, TRUE_PEAK_DBTP = -14, -1
SUPER = 2                            # camera moves are cropped at 2x and scaled down: half-pixel steps, no stutter
WIPE_IN, WIPE_OUT, XFADE = 0.45, 0.35, 0.4
FONT_DIRS = [Path(p) for p in os.environ.get("NEWS_FONT_DIR", "").split(":") if p] + \
            [Path("/usr/share/fonts/truetype/noto"), Path("/usr/share/fonts/opentype/noto")]
SCHEMA = Path(__file__).resolve().parent.parent / "sources/segments_schema.json"
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from verify_dossier import SENTENCE_END, VICTIMS  # noqa: E402
BGM = sorted((Path(__file__).resolve().parents[2] / "bgm").glob("*.mp3"))   # the channel's news music; none -> synthesized beds
# The track is a whole news package at 150 BPM; these are its bar lines in seconds (measured 2026-12-12).
# shortcut: they fit this recording only; another file (other length) falls back to the synthesized beds until re-measured
BGM_SECONDS, BGM_HIT, BGM_FINAL_HIT = 104.28, 1.65, 99.25
BGM_BEDS = {"bed_neutral": ((25.65, 38.45), (64.05, 76.85)), "bed_urgent": ((12.85, 25.65), (25.65, 38.45)), "bed_sports": ((38.45, 64.05),)}
# music RMS (under speech, in the clear): ~19 dB under the voice and steady, so it neither masks words nor pumps in pauses
BED_LEVEL, THEME_LEVEL, GRAVE = (0.022, 0.05), (0.03, 0.16), 0.5
BRAND = ("NEWS", "SAVY")
TAGLINE = "The last {} hours in world news"   # 12 for the -am/-pm editions, 24 otherwise (window())


def window(dossier):
    return "12" if re.search(r"-(am|pm)$", dossier.name) else "24"
# News Savy theme, sampled from the channel logo: near-black navy field, red accents, white text
NAVY, BLUE, RED, WHITE = (0, 11, 33), (10, 28, 62), (252, 4, 23), (252, 252, 252)
TINT = 165                           # 0-255: navy over a photo or clip that runs behind text
LOGO = Path(__file__).resolve().parent.parent / "sources/brand/news_savy_logo.png"   # shipped to Kaggle with news_24h/sources
BACKDROP = LOGO.parent / "world_backdrop.jpg"
STINGS = ("intro_sting", "segment_sting", "outro_sting")
BEDS = {   # bpm, chords (MIDI), kick on 1 and 3
    "bed_neutral": (100, [(50, 57, 62, 65), (46, 53, 58, 62), (53, 57, 60, 65), (48, 55, 60, 64)], False),
    "bed_urgent": (116, [(48, 55, 60, 63), (44, 51, 56, 60), (51, 55, 58, 63), (46, 53, 58, 62)], True),
    "bed_sports": (126, [(50, 57, 62, 66), (55, 59, 62, 67), (47, 54, 59, 62), (45, 52, 57, 61)], True),
}
HOLD = f"loop=loop=-1:size=1,setpts=N/({FPS}*TB)"   # decode a still once and repeat it (-loop 1 re-reads the file every frame)
SENTENCE = SENTENCE_END        # same split as voice_open, so its timings line up


def font(size, bold=False):
    name = f"NotoSans-{'Bold' if bold else 'Regular'}.ttf"
    for folder in FONT_DIRS:
        if (folder / name).is_file():
            return ImageFont.truetype(str(folder / name), size, layout_engine=ImageFont.Layout.RAQM)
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
        lines[-1] = lines[-1].rstrip(".।,") + " …"
    return lines


def wordmark(size):
    """Channel bug, as in the logo: white NEWS and red SAVY on navy."""
    f = font(size, True)
    first, pad, h = f"{BRAND[0]} ", size // 3, int(size * 1.5)
    w = int(f.getlength(first + BRAND[1])) + 2 * pad
    img = Image.new("RGBA", (w, h), (*NAVY, 255))
    d = ImageDraw.Draw(img)
    d.text((pad, h // 2), first, font=f, fill=WHITE, anchor="lm")
    d.text((pad + f.getlength(first), h // 2), BRAND[1], font=f, fill=RED, anchor="lm")
    return img


def logo(height):
    """The channel logo (emblem + name) on transparency; None when the asset is missing."""
    if not LOGO.is_file():
        return None
    img = Image.open(LOGO).convert("RGBA")
    return img.resize((round(img.width * height / img.height), height), Image.LANCZOS)


def big_size():
    return int(W * 1.12) // 2 * 2 * SUPER, int(H * 1.12) // 2 * 2 * SUPER


def brand_background(path):
    """Satellite world map under navy with diagonal light bands and a faint wordmark, for what has no picture of its own; panned like a photo."""
    bw, bh = big_size()
    img = ImageOps.fit(Image.open(BACKDROP).convert("RGB"), (bw, bh))
    img = Image.blend(img, Image.new("RGB", (bw, bh), NAVY), TINT / 255).convert("RGBA")
    layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i, x in enumerate(range(-bh, bw, bw // 7)):
        d.polygon([(x, bh), (x + bh, 0), (x + bh + bw // 28, 0), (x + bw // 28, bh)], fill=(255, 255, 255, 10 + 6 * (i % 2)))
    d.rectangle([0, bh - 18 * SUPER, bw, bh], fill=(*RED, 200))
    mark = wordmark(150 * SUPER)
    mark.putalpha(mark.getchannel("A").point(lambda a: a * 9 // 255))   # faint: the open card shows the real logo over it
    layer.alpha_composite(mark, ((bw - mark.width) // 2, (bh - mark.height) // 2))
    img.alpha_composite(layer)
    img.convert("RGB").save(path)


def prepare_still(src, path):
    """Photo -> 1.12x frame at 2x scale; odd aspect ratios sit on a blurred copy of themselves instead of being cropped."""
    bw, bh = big_size()
    img = Image.open(src).convert("RGB")
    ratio = img.width / img.height
    cover = img.resize((bw, int(bw / ratio)) if ratio < bw / bh else (int(bh * ratio), bh), Image.LANCZOS)
    cover = cover.crop(((cover.width - bw) // 2, (cover.height - bh) // 2, (cover.width - bw) // 2 + bw, (cover.height - bh) // 2 + bh))
    if 1.55 <= ratio <= 2.0:
        cover.save(path)
        return
    back = cover.filter(ImageFilter.GaussianBlur(40 * SUPER)).point(lambda v: v * 0.55)
    fit = img.resize((int(bh * 0.94 * ratio), int(bh * 0.94)) if ratio < bw / bh else (int(bw * 0.94), int(bw * 0.94 / ratio)), Image.LANCZOS)
    back.paste(fit, ((bw - fit.width) // 2, (bh - fit.height) // 2))
    back.save(path)


def crop_layer(img, path):
    """Save only the drawn part of a full-frame RGBA layer -> its (x, y) on screen."""
    box = img.getbbox() or (0, 0, 2, 2)
    img.crop(box).save(path)
    return box[:2]


def draw_rich(draw, xy, line, fnt, fill, anchor="la"):
    """Draw a line word by word; words carrying digits are highlighted in red."""
    x, y = xy
    if anchor == "ma":
        x -= fnt.getlength(line) / 2
    space = fnt.getlength(" ")
    for word in line.split():
        draw.text((x, y), word, font=fnt, fill=RED if re.search(r"[0-9०-९]", word) else fill)
        x += fnt.getlength(word) + space


def text_layer(lines_spec, path):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    lines_spec(ImageDraw.Draw(img))
    return crop_layer(img, path)


def sentence_card(text, path):
    """Spoken sentence on a data card: big white text with a red rule, numbers highlighted."""
    f = font(66, True)
    lines = wrap(text, f, W - 420, 5)
    top = 560 - len(lines) * 48

    def paint(d):
        d.rectangle([150, top - 10, 162, top + len(lines) * 96 - 20], fill=RED)
        for i, line in enumerate(lines):
            draw_rich(d, (210, top + i * 96), line, f, WHITE)
    return text_layer(paint, path)


def heading_card(title, source, path):
    def paint(d):
        f, s = font(46, True), font(34)
        t = wrap(title, f, W - 380, 1)[0]
        d.rectangle([150, 150, 150 + int(f.getlength(t)) + 60, 236], fill=RED)
        d.text((180, 193), t, font=f, fill=WHITE, anchor="lm")
        if source:
            d.text((150, 868), source, font=s, fill=WHITE)
    return text_layer(paint, path)


def lower_third(title, source, path):
    def paint(d):
        f, s = font(54, True), font(34)
        lines = wrap(title, f, W - 300, 2)
        bottom = H - 96
        top = bottom - 40 - 72 * len(lines) - (50 if source else 0)
        d.rectangle([60, top, W - 60, bottom], fill=(*BLUE, 240))
        d.rectangle([60, top, 76, bottom], fill=RED)
        d.rectangle([60, bottom - 6, W - 60, bottom], fill=RED)
        y = top + 20
        for line in lines:
            draw_rich(d, (110, y), line, f, WHITE)
            y += 72
        if source:
            d.text((110, y + 2), source, font=s, fill=WHITE)
    return text_layer(paint, path)


def headline_banner(text, path):
    """Open: the headline being read, over its own picture."""
    def paint(d):
        tag, f = font(36, True), font(58, True)
        lines = wrap(text, f, W - 320, 3)
        bottom = H - 70
        top = bottom - 40 - 80 * len(lines)
        d.rectangle([60, top - 64, 60 + int(tag.getlength(TICKER_LABEL)) + 50, top], fill=RED)
        d.text((85, top - 32), TICKER_LABEL, font=tag, fill=WHITE, anchor="lm")
        d.rectangle([60, top, W - 60, bottom], fill=(*NAVY, 235))
        for i, line in enumerate(lines):
            draw_rich(d, (100, top + 22 + i * 80), line, f, WHITE)
    return text_layer(paint, path)


def title_card(title, subtitle, path, mark=False):
    """Bumper / open / close: wordmark or segment name, a red rule and a subtitle."""
    def paint(d):
        y = H // 2 - 80
        emblem = logo(470) if mark else None
        if emblem:   # logo + subtitle centred as one block
            top = (H - emblem.height - 110) // 2
            d._image.paste(emblem, ((W - emblem.width) // 2, top), emblem)
            y = top + emblem.height - 50
        elif mark:
            img = wordmark(110)
            d._image.paste(img, ((W - img.width) // 2, y - img.height + 40), img)
        else:
            d.text((W // 2, y), title, font=font(110, True), fill=WHITE, anchor="ms")
        if not emblem:
            d.rectangle([W // 2 - 180, y + 40, W // 2 + 180, y + 50], fill=RED)
        if subtitle:
            d.text((W // 2, y + 90), subtitle, font=font(50), fill=WHITE, anchor="mt")
    return text_layer(paint, path)


def tint_layer(path):
    """Navy over the whole frame: text stays readable on any photo or clip."""
    return text_layer(lambda d: d.rectangle([0, 0, W, H], fill=(*NAVY, TINT)), path)


def subtitle_card(text, path):
    def paint(d):
        f = font(48, True)
        for i, line in enumerate(wrap(text, f, W - 400, 2)):
            d.text((W // 2, H // 2 + 120 + i * 66), line, font=f, fill=WHITE, anchor="mt")
    return text_layer(paint, path)


def corner_tag(text, y, path):
    """Small right-aligned tag under the channel chrome: media credit (Photo/Video: outlet) or the AI-voice notice."""
    def paint(d):
        f = font(28)
        tw = int(f.getlength(text))
        d.rectangle([W - 90 - tw, y, W - 50, y + 46], fill=(*NAVY, 200))
        d.text((W - 70, y + 23), text, font=f, fill=WHITE, anchor="rm")
    return text_layer(paint, path)


def upcoming(titles, current):
    """Ticker content for a story: the stories still to come, then the earlier ones; never the one on screen."""
    if current not in titles:
        return titles
    i = titles.index(current)
    return titles[i + 1:] + titles[:i]


def chrome(label, today_ne, path):
    """Channel bug top left, segment and date top right, ticker label bottom left."""
    def paint(d):
        mark = wordmark(34)
        d._image.paste(mark, (50, 40), mark)
        tag = font(34)
        right = f"{label}  |  {today_ne}" if label else today_ne
        tw = int(tag.getlength(right))
        d.rectangle([W - 90 - tw, 40, W - 50, 40 + mark.height], fill=(*NAVY, 220))
        d.rectangle([W - 90 - tw, 40 + mark.height - 5, W - 50, 40 + mark.height], fill=RED)
        d.text((W - 70, 40 + mark.height // 2), right, font=tag, fill=WHITE, anchor="rm")
        lab = font(32, True)
        d.rectangle([0, H - 64, int(lab.getlength(TICKER_LABEL)) + 60, H], fill=RED)
        d.text((30, H - 32), TICKER_LABEL, font=lab, fill=WHITE, anchor="lm")
    return text_layer(paint, path)


def ticker_strip(titles, path):
    f = font(34)
    gap = 90
    width = int(sum(f.getlength(t) + gap for t in titles)) + gap
    img = Image.new("RGBA", (max(width, 2), 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x = gap // 2
    for t in titles:
        d.rectangle([x - 50, 26, x - 38, 38], fill=RED)
        d.text((x, 32), t, font=f, fill=WHITE, anchor="lm")
        x += int(f.getlength(t)) + gap
    img.save(path)
    return img.width


def wipe_panel(path):
    pw = W + 200
    img = Image.new("RGB", (pw, H), BLUE)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 60, H], fill=RED)
    d.rectangle([pw - 60, 0, pw, H], fill=RED)
    d.rectangle([60, H // 2 + 90, pw - 60, H // 2 + 100], fill=RED)
    mark = wordmark(90)
    img.paste(mark, ((pw - mark.width) // 2, (H - mark.height) // 2), mark)
    img.save(path)


# ---------------------------------------------------------------- timing

def sentences(text):
    return [s.strip() for s in SENTENCE.split(text) if s.strip()]


def wav_float(path, channels=1):
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", str(channels), "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(out, np.float32)
    return audio if channels == 1 else audio.reshape(-1, channels)


def sentence_bounds(audio, parts, sidecar=None):
    """-> n+1 cut points (seconds in the voice) between n sentences: voice_open's timings; else, for each break the text
    length predicts, the nearest pause shaped like voice_open's sentence gap (~0.32 s; colons and breaths run longer);
    else that prediction."""
    total = len(audio) / SR
    n = len(parts)
    if n <= 1:
        return [0.0, total]
    if sidecar and len(sidecar) == n:
        return [0.0] + [(a[1] + b[0]) / 2 for a, b in zip(sidecar, sidecar[1:])] + [total]
    weights = np.cumsum([0] + [len(p) for p in parts])
    expected = list(weights / weights[-1] * total)
    hop = SR // 100
    rms = np.sqrt(np.mean(audio[: len(audio) // hop * hop].reshape(-1, hop) ** 2, axis=1))
    quiet = np.concatenate([[0], (rms < 0.04 * (rms.max() or 1)).astype(int), [0]])
    edges = np.flatnonzero(np.diff(quiet))
    gaps = [((a + b) / 200, (b - a) / 100) for a, b in zip(edges[::2], edges[1::2]) if b - a >= 15 and a > 0 and b < len(rms)]
    bounds = [0.0]
    for i in range(1, n):
        window = max(1.5, 0.3 * (expected[i + 1] - expected[i - 1]) / 2)
        near = [(abs(c - expected[i]) + (0 if 0.26 <= d <= 0.4 else window), c) for c, d in gaps if bounds[-1] + 0.5 < c and abs(c - expected[i]) <= window]
        bounds.append(min(near)[1] if near else expected[i])
    return bounds + [total]


def tokens(text):
    return {w.lower().strip(".।,:;\"'‘’“”()–-") for w in text.split() if len(w) > 3}


def plan(board, voice_len):
    """Per beat: lead (silence/animation before the voice), length in frames, wipe in/out, and the continuous camera
    run it belongs to (beats sharing one picture keep one camera move)."""
    out = []
    for i, beat in enumerate(board):
        prev, nxt = (board[i - 1] if i else None), (board[i + 1] if i + 1 < len(board) else None)
        same = lambda a, b: bool(a and b and a.get("asset_ref") and a.get("asset_ref") == b.get("asset_ref")
                                 and a["visual_type"] == b["visual_type"] != "SEGMENT_BUMPER")
        cont_in, cont_out = same(prev, beat), same(beat, nxt)
        cue = beat["audio_cue"]
        lead = 3.0 if cue == "intro_sting" else 1.0 if cue in STINGS else 0.15 if cont_in else 0.5
        tail = 3.0 if nxt is None else 0.25 if cont_out else 0.5
        frames = round((lead + voice_len[i] + tail) * FPS)
        out.append({"lead": lead, "frames": frames, "wipe_in": i > 0 and not cont_in, "wipe_out": nxt is not None and not cont_out})
    start = 0
    for i, p in enumerate(out):
        p["start"] = start / FPS
        start += p["frames"]
    i = 0
    while i < len(out):          # camera runs
        j = i
        while j + 1 < len(out) and not out[j]["wipe_out"] and not out[j + 1]["wipe_in"]:
            j += 1
        run = sum(out[k]["frames"] for k in range(i, j + 1)) / FPS
        for k in range(i, j + 1):
            out[k].update(run=run, run_offset=out[k]["start"] - out[i]["start"], run_index=i)
        i = j + 1
    return out


# ---------------------------------------------------------------- picture

def ease(t0, d):
    return f"(1-pow(1-clip((t-{t0:.3f})/{d:.3f},0,1),3))"


def camera(n, run, offset):
    """Slow pan across the 1.12x still; direction alternates by story."""
    bw, bh = big_size()
    p = f"clip((t+{offset:.3f})/{run:.3f},0,1)"
    if n % 2:
        p = f"(1-{p})"
    return (f"{HOLD},crop={W * SUPER}:{H * SUPER}:x='{bw - W * SUPER}*{p}':y='{bh - H * SUPER}*{p}',"
            f"scale={W}:{H}:flags=area,setsar=1,format=yuv420p")


def render_segment(shots, items, p, chrome_png, ticker, panel, n, out, tint=None):
    """tint: (full-frame png, end_s) over the picture, under everything else. shots: [(start_s, still or ('clip', path))]; items: [(png, (x, y), start, end, motion)] motion: up|left|None."""
    secs = p["frames"] / FPS
    inputs, graph = [], []
    for k, (t0, src) in enumerate(shots):
        t1 = shots[k + 1][0] if k + 1 < len(shots) else secs
        c0 = 0 if k == 0 else t0 - XFADE / 2
        c1 = secs if k + 1 == len(shots) else t1 - XFADE / 2
        length = c1 - c0 + (XFADE if k + 1 < len(shots) else 0)
        if isinstance(src, tuple):   # B-roll clip
            inputs += ["-stream_loop", "-1", "-i", str(src[1])]
            # the whole frame over its own blurred copy: phone video is portrait and a 16:9 crop would cut heads off
            vf = (f"split[a{k}][b{k}];[a{k}]scale={W // 8}:{H // 8}:force_original_aspect_ratio=increase,crop={W // 8}:{H // 8},gblur=6,"
                  f"scale={W}:{H},eq=brightness=-0.12[a{k}s];[b{k}]scale={W}:{H}:force_original_aspect_ratio=decrease[b{k}s];"
                  f"[a{k}s][b{k}s]overlay=(W-w)/2:(H-h)/2,fps={FPS},setsar=1,format=yuv420p")
        else:
            inputs += ["-i", str(src)]
            span, off = (p["run"], p["run_offset"]) if len(shots) == 1 else (length, 0)
            vf = camera(n + k, span, off)
        graph.append(f"[{k}:v]{vf},trim=duration={length:.3f},setpts=PTS-STARTPTS,fps={FPS}[s{k}]")
    acc = "s0"
    for k in range(1, len(shots)):
        graph.append(f"[{acc}][s{k}]xfade=transition=smoothleft:duration={XFADE}:offset={shots[k][0] - XFADE / 2:.3f}[x{k}]")
        acc = f"x{k}"
    idx = len(shots)

    def add(png):
        nonlocal idx
        inputs.extend(["-i", str(png)])
        graph.append(f"[{idx}:v]{HOLD}[L{idx}]")
        idx += 1
        return f"L{idx - 1}"

    if tint:
        k = add(tint[0])
        graph.append(f"[{acc}][{k}]overlay=0:0:enable='lt(t,{tint[1]:.3f})':shortest=1[tn]")
        acc = "tn"
    if ticker:
        strip, width = ticker
        graph.append(f"[{acc}]drawbox=x=0:y={H - 64}:w={W}:h=64:color=0x{BLUE[0]:02x}{BLUE[1]:02x}{BLUE[2]:02x}@0.95:t=fill[tb]")
        k = add(strip)
        graph.append(f"[tb][{k}]overlay=x='{W}-mod((t+{p['start']:.3f})*110,{width + W})':y={H - 64}:shortest=1[tk]")
        acc = "tk"
    if chrome_png:
        k = add(chrome_png)
        graph.append(f"[{acc}][{k}]overlay=0:0:shortest=1[ch]")
        acc = "ch"
    for m, (png, (x, y), t0, t1, motion) in enumerate(items):
        k = add(png)
        fades = []
        if motion:
            fades.append(f"fade=in:st={t0:.3f}:d=0.3:alpha=1")
        if t1 < secs - 0.05:
            fades.append(f"fade=out:st={t1 - 0.25:.3f}:d=0.25:alpha=1")
        graph.append(f"[{k}]format=rgba{''.join(',' + f for f in fades)}[i{m}]")
        ox = f"{x}-({x}+overlay_w)*(1-{ease(t0, 0.55)})" if motion == "left" else str(x)
        oy = f"{y}+40*(1-{ease(t0, 0.45)})" if motion == "up" else str(y)
        graph.append(f"[{acc}][i{m}]overlay=x='{ox}':y='{oy}':enable='between(t,{t0:.3f},{t1:.3f})':shortest=1[o{m}]")
        acc = f"o{m}"
    if panel and (p["wipe_in"] or p["wipe_out"]):
        k = add(panel)
        graph.append(f"[{k}]split[pa][pb]")
        if not p["wipe_in"]:
            graph.append("[pa]nullsink")
        smooth = lambda t0, d: f"(clip((t-{t0:.3f})/{d:.3f},0,1)*clip((t-{t0:.3f})/{d:.3f},0,1)*(3-2*clip((t-{t0:.3f})/{d:.3f},0,1)))"
        if p["wipe_in"]:
            graph.append(f"[{acc}][pa]overlay=x='-100+{W + 100}*{smooth(0, WIPE_IN)}':y=0:enable='lte(t,{WIPE_IN})':shortest=1[wi]")
            acc = "wi"
        if p["wipe_out"]:
            t0 = secs - WIPE_OUT
            graph.append(f"[{acc}][pb]overlay=x='-{W + 200}+{W + 100}*{smooth(t0, WIPE_OUT)}':y=0:enable='gte(t,{t0:.3f})':shortest=1[wo]")
            acc = "wo"
        else:
            graph.append("[pb]nullsink")
    graph.append(f"[{acc}]format=yuv420p[v]")
    run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]",
         "-frames:v", str(p["frames"]), "-r", str(FPS), "-an",
         "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p", str(out)])


# ---------------------------------------------------------------- sound

def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def env_tone(freq, dur, decay, amp, harmonics=(1.0, 0.35, 0.12)):
    t = np.arange(int(dur * SR)) / SR
    wave_ = sum(a * np.sin(2 * np.pi * freq * (h + 1) * t) for h, a in enumerate(harmonics))
    return (amp * wave_ * np.exp(-decay * t) * np.minimum(1, t / 0.004)).astype(np.float32)


def noise_sweep(dur, f0, f1, seed=7):
    """Noise through a one-pole low-pass whose cutoff glides f0 -> f1 (whoosh / riser body)."""
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(dur * SR)).astype(np.float32)
    cut = np.geomspace(f0, f1, len(x))
    a = 1 - np.exp(-2 * np.pi * cut / SR)
    y, acc = np.empty_like(x), 0.0
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y - np.convolve(y, np.ones(48) / 48, mode="same")   # drop the rumble


def mix_at(track, clip, at):
    i = int(at * SR)
    if i < 0:
        clip, i = clip[-i:], 0
    j = min(len(track), i + len(clip))
    if j > i:
        track[i:j] += clip[: j - i]


def hit(chord, ring):
    """Impact: falling sub boom + noise crack + chord stab with a bright top."""
    t = np.arange(int(ring * SR)) / SR
    boom = 0.55 * np.sin(2 * np.pi * np.cumsum(np.geomspace(95, 38, len(t))) / SR) * np.exp(-4.5 * t)
    crack = np.random.default_rng(3).standard_normal(len(t)) * np.exp(-28 * t) * 0.18
    out = (boom + crack).astype(np.float32)
    for k, n in enumerate(chord):
        mix_at(out, env_tone(midi(n), ring, 2.2 + 0.4 * k, 0.11), 0)
    mix_at(out, env_tone(midi(chord[-1] + 12), ring, 3.5, 0.06, (1.0,)), 0.0)
    return out


def sting(kind):
    """Intro: 1.2 s riser into the hit; segment: 0.35 s riser into a lighter hit; outro: hit and a falling arpeggio."""
    if kind == "intro_sting":
        rise = noise_sweep(1.2, 300, 9000) * np.linspace(0, 1, int(1.2 * SR)) ** 2 * 0.35
        body = hit((50, 57, 62, 66, 69), 3.6)
        out = np.zeros(len(rise) + len(body), np.float32)
        mix_at(out, rise, 0)
        mix_at(out, body, 1.2)
        return out
    if kind == "segment_sting":
        rise = noise_sweep(0.35, 800, 9000) * np.linspace(0, 1, int(0.35 * SR)) ** 2 * 0.3
        body = hit((62, 66, 69, 74), 1.8) * 0.8
        out = np.zeros(len(rise) + len(body), np.float32)
        mix_at(out, rise, 0)
        mix_at(out, body, 0.35)
        return out
    out = hit((50, 57, 62, 66), 4.0)
    for k, n in enumerate((74, 69, 66, 62)):
        mix_at(out, env_tone(midi(n), 2.0, 3.0, 0.07), 0.35 + 0.18 * k)
    return out


def whoosh():
    up = noise_sweep(0.8, 400, 7000, seed=11) * np.concatenate([np.linspace(0, 1, int(0.5 * SR)) ** 2, np.linspace(1, 0, int(0.3 * SR)) ** 1.5])
    thump = env_tone(70, 0.5, 9, 0.35, (1.0,))
    out = (up * 0.22).astype(np.float32)
    mix_at(out, thump, 0.5)
    return out


def bed_loop(cue):
    """Four bars of news bed: pumping pad, plucked arpeggio, bass, hats (+ kick for urgent/sports)."""
    bpm, chords, kick = BEDS[cue]
    beat = 60 / bpm
    bar = int(4 * beat * SR)
    out = np.zeros(bar * len(chords), np.float32)
    rng = np.random.default_rng(5)
    t_bar = np.arange(bar) / SR
    pump = 0.55 + 0.45 * np.minimum(1, (t_bar % (beat / 2)) / (beat / 2) * 2.5)   # 8th-note sidechain feel
    for b, chord in enumerate(chords):
        o = b * bar
        pad = sum(np.sin(2 * np.pi * midi(n + 12) * t_bar) + 0.3 * np.sin(2 * np.pi * midi(n + 12) * 1.003 * t_bar) for n in chord[1:])
        out[o:o + bar] += (0.035 * pad * pump * np.minimum(1, t_bar / 0.08)).astype(np.float32)
        for s in range(8):
            mix_at(out, env_tone(midi(chord[1 + s % 3] + 24), beat, 9, 0.05), (o / SR) + s * beat / 2)
        for s in (0, 2) if not kick else (0, 1.5, 2, 3.5):
            mix_at(out, env_tone(midi(chord[0] - 12), beat * 1.5, 3.5, 0.16, (1.0, 0.25)), o / SR + s * beat)
        for s in range(16):
            hat = np.diff(rng.standard_normal(int(0.05 * SR)), prepend=0) * np.exp(-np.arange(int(0.05 * SR)) / SR * 90)
            mix_at(out, (hat * (0.03 if s % 2 else 0.014)).astype(np.float32), o / SR + s * beat / 4)
        if kick:
            for s in (0, 2):
                t = np.arange(int(0.35 * SR)) / SR
                mix_at(out, (0.3 * np.sin(2 * np.pi * np.cumsum(np.geomspace(120, 45, len(t))) / SR) * np.exp(-9 * t)).astype(np.float32),
                       o / SR + s * beat)
    return out / (np.abs(out).max() or 1) * 0.5


def bgm():
    """The channel's news music in stereo, or None (no file, or not the recording the bar lines were measured on)."""
    if not BGM:
        return None
    music = wav_float(BGM[0], 2)
    if abs(len(music) / SR - BGM_SECONDS) > 0.5:
        print(f"WARNING: {BGM[0].name} is not the measured track; using the synthesized beds", flush=True)
        return None
    return music


def at_level(audio):
    return audio / (float(np.sqrt(np.mean(audio ** 2))) or 1)


def bed(music, cue, n):
    """n samples of the cue's quiet sections, looped on the bar line (20 ms overlap: no click, no lost beat)."""
    x = int(0.02 * SR)
    ramp = np.linspace(0, 1, x, dtype=np.float32)[:, None]
    parts = []
    for a, b in BGM_BEDS[cue]:
        part = at_level(music[int(a * SR) - x:int(b * SR)])
        part[:x] *= ramp
        part[-x:] *= ramp[::-1]
        parts.append(part)
    out, at, k = np.zeros((n + len(parts[0]) * 2, 2), np.float32), 0, 0
    while at < n:
        part = parts[k % len(parts)]
        end = min(len(out), at + len(part))
        out[at:end] += part[:end - at]
        at, k = at + len(part) - x, k + 1
    return out[:n]


def fade(audio, fade_in, fade_out):
    for seconds, side in ((fade_in, slice(None)), (fade_out, slice(None, None, -1))):
        n = min(len(audio) // 2, int(seconds * SR))
        audio[side][:n] *= np.linspace(0, 1, n, dtype=np.float32)[:, None] ** 2
    return audio


def talk_curve(plans, voices, n):
    """1 while the anchor speaks, 0 in the clear: down 0.35 s before the first word, back up over 0.5 s. Gaps under
    1.2 s stay down, so the music holds still through a story instead of jumping at every pause."""
    spans = []
    for p, voice in zip(plans, voices):
        a = p["start"] + p["lead"]
        b = a + len(voice) / SR
        if spans and a - spans[-1][1] < 1.2:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    points = [(0.0, 0.0)]
    for a, b in spans:
        points += [(max(a - 0.35, points[-1][0]), 0.0), (a, 1.0), (b, 1.0), (b + 0.5, 0.0)]
    return np.interp(np.arange(n) / SR, *zip(*points)).astype(np.float32)[:, None]


def soundtrack(board, plans, voices, total):
    """-> (voice, stereo music & effects) programme tracks at SR. Music: the theme opens the programme and each segment, a
    quiet section fitting the story runs under it, and the track's own ending closes the programme on its last hit."""
    n = int(total * SR) + SR
    voice, mfx = np.zeros(n, np.float32), np.zeros((n, 2), np.float32)
    swoosh, loops, music = whoosh()[:, None], {}, bgm()
    level = None
    if music is not None:
        talk = talk_curve(plans, voices, n)
        level = lambda a, b, pair: pair[1] * (pair[0] / pair[1]) ** talk[a:b]
    grave = {b["story_id"] for b in board if b.get("story_id") and VICTIMS.search(b["narration_text_ne"])}
    kind = lambda b: (b["audio_cue"], b.get("story_id") in grave)
    ending = next((i for i, b in enumerate(board) if b["segment"] == "close"), len(board))

    def play(audio, start, pair, fade_in, fade_out):
        a = max(0, int(start * SR))
        b = min(n, a + len(audio))
        mfx[a:b] += fade(audio[:b - a].copy(), fade_in, fade_out) * level(a, b, pair)

    run_start = None
    for i, (beat, p) in enumerate(zip(board, plans)):
        mix_at(voice, voices[i], p["start"] + p["lead"])
        cue, length = beat["audio_cue"], p["frames"] / FPS
        if music is None and cue in STINGS:
            mix_at(mfx, sting(cue)[:, None] * 0.9, p["start"])       # impact lands as the title item finishes sliding in
        elif p["wipe_in"]:
            same_story = beat.get("story_id") and board[i - 1].get("story_id") == beat["story_id"]
            mix_at(mfx, swoosh * (0.35 if same_story else 0.7), p["start"] - 0.5)   # a new picture is softer than a new story
        if music is not None and cue == "intro_sting":     # riser, then the theme's hit as the logo lands; ducked under the headlines
            play(at_level(music[int((BGM_HIT - 1.2) * SR):int((BGM_HIT - 1.2 + length + 0.4) * SR)]), p["start"], THEME_LEVEL, 0.05, 1.2)
        elif music is not None and i == ending:            # recap and close: ends on the track's final hit, just after the last word
            src = BGM_FINAL_HIT - (total - 2.5 - p["start"])
            play(at_level(music[max(0, int(src * SR)):]), p["start"] + max(0.0, -src), THEME_LEVEL, 1.0, 0.3)
        elif music is not None and cue in STINGS and i < ending:
            play(at_level(music[int((BGM_HIT - 0.35) * SR):int((BGM_HIT + 0.4 + length) * SR)]), p["start"], THEME_LEVEL, 0.05, 1.2)
        if cue in BEDS:
            run_start = p["start"] if run_start is None else run_start
            if i + 1 == len(board) or kind(board[i + 1]) != kind(beat):   # end of a run of one kind of bed
                end = p["start"] + length
                if music is not None:             # 0.4 s over each edge: neighbouring beds crossfade
                    start = max(0.0, run_start - 0.4)
                    sombre = kind(beat)[1]
                    pair = tuple(x * (GRAVE if sombre else 1) for x in BED_LEVEL)
                    play(bed(music, "bed_neutral" if sombre else cue, int((end + 0.4 - start) * SR)), start, pair, 0.8, 0.8)
                else:
                    a, b = int(run_start * SR), int(end * SR)
                    mfx[a:b] += fade(np.resize(loops.setdefault(cue, bed_loop(cue)), b - a)[:, None] * np.full(2, 0.5, np.float32), 0.8, 0.8)
                run_start = None
    return voice, mfx


def mix_filter(voice, mfx, arranged):
    """ffmpeg graph -> [a]. Arranged music is already levelled around the speech (talk_curve) and only makes room for
    consonants; the synthesized beds need the compressor's duck."""
    duck = (f"[sc]anullsink;[{mfx}:a]equalizer=f=2200:t=o:w=2:g=-4[duck];" if arranged
            else f"[{mfx}:a][sc]sidechaincompress=threshold=0.02:ratio=7:attack=20:release=450[duck];")
    return (f"[{voice}:a]highpass=f=75,afftdn=nr=6:nf=-42,equalizer=f=220:t=q:w=1.2:g=-2,equalizer=f=3200:t=q:w=1:g=2.5,"
            f"acompressor=threshold=-20dB:ratio=3:attack=6:release=120:makeup=2,pan=stereo|c0=c0|c1=c0,asplit=2[vo][sc];{duck}"
            f"[vo][duck]amix=inputs=2:normalize=0,loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK_DBTP}:LRA=11,aresample=48000[a]")


def write_wav(path, audio):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1 if audio.ndim == 1 else audio.shape[1])
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


# ---------------------------------------------------------------- assembly

def run(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {result.stderr[-1500:]}")
    return result.stdout


def assets(dossier):
    found = {}
    for folder, key, prefix in (("images", "images", "img"), ("documents", "documents", "doc"), ("clips", "clips", "clip")):
        manifest = dossier / folder / "manifest.json"
        if manifest.is_file():
            for row in json.loads(manifest.read_text(encoding="utf-8")).get(key, []):
                found[row[f"{prefix}_id"]] = dossier / folder / row["filename"]
    return found


def has_video(path):
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True)
    return "video" in probe.stdout


def picture(beat, files, dossier, work, cache):
    """-> still (or ('clip', path)) for a story beat, or None when it has no usable asset."""
    ref, kind = beat.get("asset_ref"), beat["visual_type"]
    src = files.get(ref) if ref else None
    if kind == "BROLL_CLIP" and src and src.is_file() and has_video(src):   # an audio-only clip falls through to a card
        return ("clip", src)
    page = dossier / "production/pages" / f"{ref}.png" if ref else None
    if kind == "DOCUMENT_HIGHLIGHT" and page and page.is_file():
        src = page
    elif not (kind in ("IMAGE_PAN", "DOCUMENT_HIGHLIGHT", "BROLL_CLIP") and src and src.is_file() and src.suffix.lower() != ".pdf"):
        return None
    if src not in cache:
        cache[src] = work / f"still_{len(cache)}.bmp"     # BMP: re-read every frame by -loop, so no PNG decode cost
        try:
            prepare_still(src, cache[src])
        except OSError:
            cache[src] = None
    return cache[src]


def card_photos(dossier, board):
    """story_id -> img_id of the story's own harvested photo, for its cards; never for a story with victims."""
    manifest = dossier / "images/manifest.json"
    rows = json.loads(manifest.read_text(encoding="utf-8")).get("images", []) if manifest.is_file() else []
    grave = {b.get("story_id") for b in board if VICTIMS.search(f"{b.get('lower_third_title_ne') or ''} {b['narration_text_ne']}")}
    return {r["story_id"]: r["img_id"] for r in reversed(rows) if r.get("story_id") and r["story_id"] not in grave}


def render(dossier):
    board = json.loads((dossier / "production/storyboard.json").read_text(encoding="utf-8"))
    audio_dir = dossier / "production/audio"
    missing = [b["beat_id"] for b in board if not (audio_dir / f"{b['beat_id']}.wav").is_file()]
    if missing:
        raise SystemExit(f"narration audio missing for {len(missing)} beat(s): {', '.join(missing[:8])}; run voice_open.py first")
    labels = {k: v["label_en"] for k, v in json.loads(SCHEMA.read_text(encoding="utf-8"))["segments"].items()}
    match = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)
    day = match.group(0) if match else date.today().isoformat()
    today_ne = f"{date.fromisoformat(day):%d %b %Y}"
    files = assets(dossier)
    out = dossier / f"production/khullamunch_daily_{dossier.name.removeprefix('daily-') if match else day}.mp4"   # -am/-pm editions stay apart
    voices = [wav_float(audio_dir / f"{b['beat_id']}.wav") for b in board]
    plans = plan(board, [len(v) / SR for v in voices])
    total = sum(p["frames"] for p in plans) / FPS
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        bg, panel = work / "brand.bmp", work / "wipe.png"
        brand_background(bg)
        wipe_panel(panel)
        titles = list(dict.fromkeys(b["lower_third_title_ne"] for b in board
                                    if b["visual_type"] != "SEGMENT_BUMPER" and b.get("lower_third_title_ne")))
        tickers = {}
        def ticker_for(title):                                # one strip per story; the wipe between stories hides the change
            if title not in tickers:
                strip = work / f"ticker_{len(tickers)}.png"
                tickers[title] = (strip, ticker_strip(upcoming(titles, title) or titles, strip))
            return tickers[title]
        stills, segments, jobs = {}, [], []
        pool = ThreadPoolExecutor(max(1, (os.cpu_count() or 2) // 2))   # one filter graph is mostly single-threaded
        story_beats = [(b, picture(b, files, dossier, work, stills)) for b in board]
        photos = card_photos(dossier, board)
        photo = lambda b: picture({"visual_type": "IMAGE_PAN", "asset_ref": photos.get(b.get("story_id"))}, files, dossier, work, stills)
        cards = [pic or photo(b) for b, pic in story_beats]                  # what can run behind each beat: its picture, else its story's photo
        tint = work / "tint.png"
        tint_layer(tint)
        lead_photo = next((photo(b) for b in board if b.get("role") == "lead"), None)
        lead_pic = next((c for b, c in zip(board, cards) if c and b.get("role") == "lead"), None)
        for n, (beat, p) in enumerate(zip(board, plans)):
            sidecar = audio_dir / f"{beat['beat_id']}.json"
            parts = sentences(beat["narration_text_ne"])
            cuts = [p["lead"] + c for c in sentence_bounds(voices[n], parts, json.loads(sidecar.read_text()) if sidecar.is_file() else None)]
            secs = p["frames"] / FPS
            label = labels.get(beat["segment"], "")
            png = lambda tag: work / f"{beat['beat_id']}_{tag}.png"
            kind, still = beat["visual_type"], story_beats[n][1]
            back = cards[n]
            if kind == "SEGMENT_BUMPER":                      # open and close: the first picture of the day; a segment: its own first one
                fits = [c for b, c in zip(board, cards) if c and beat["segment"] in ("open", "close", b["segment"])]
                back = next((c for c in fits if not isinstance(c, tuple)), fits[0] if fits else None)   # photo first: clips carry burned-in captions
                if beat["segment"] in ("open", "close"):
                    back = lead_photo or back
            shots, items, chrome_png, show_ticker = [(0.0, back or bg)], [], None, True
            tinted = secs if back and still is None else 0.0
            if beat["segment"] == "open" or beat.get("role") == "recap":
                show_ticker = False
                first_end = cuts[1] - 0.1 if len(parts) > 1 else secs
                tinted = min(tinted, first_end)               # the headlines' own pictures play untinted
                if beat["segment"] == "open":
                    items.append((png("mark"), title_card("", TAGLINE.format(window(dossier)), png("mark"), mark=True), 0.95, first_end, "up"))
                    items.append((png("ai"), corner_tag(AI_NOTICE, 40, png("ai")), 0.5, min(secs, AI_NOTICE_SECS), None))
                else:
                    items.append((png("mark"), title_card(beat.get("lower_third_title_ne") or "Main stories", today_ne, png("mark")), 0.15, first_end, "up"))
                for k, text in enumerate(parts[1:], 1):       # each headline over its own story's picture
                    words = tokens(text)
                    best = max(((len(words & tokens(b["narration_text_ne"])), pic) for b, pic in zip(board, cards) if pic and b is not beat),
                               key=lambda s: s[0], default=(0, None))
                    if best[0] < max(3, 0.35 * len(words)):   # shared filler words are not a match
                        best = (0, lead_pic if k == 1 else None)   # the lead is always the first headline
                    headline = text
                    if best[1]:
                        if shots[-1][1] != best[1]:           # already running: let it play on
                            shots.append((cuts[k], best[1]))
                        items.append((png(f"h{k}"), headline_banner(headline, png(f"h{k}")), cuts[k] + 0.25, cuts[k + 1] - 0.1 if k + 1 < len(parts) else secs, "left"))
                    else:
                        if shots[-1][1] != bg:
                            shots.append((cuts[k], bg))
                        items.append((png(f"h{k}"), sentence_card(headline, png(f"h{k}")), cuts[k], cuts[k + 1] if k + 1 < len(parts) else secs, "up"))
            elif beat["segment"] == "close":
                show_ticker = False
                items.append((png("mark"), title_card("", TAGLINE.format(window(dossier)), png("mark"), mark=True), 0.3, secs, "up"))
            elif kind == "SEGMENT_BUMPER":
                show_ticker = False
                items.append((png("t"), title_card(label or beat.get("lower_third_title_ne", ""), today_ne, png("t")), 0.15, secs, "up"))
                for k, text in enumerate(parts[1:], 1):       # "first, national politics" appears as it is said
                    items.append((png(f"s{k}"), subtitle_card(text, png(f"s{k}")), cuts[k], secs, "up"))
            elif still is None:                               # DATA_CARD, or a story whose picture is missing
                chrome_png = png("chrome")
                chrome(label, today_ne, chrome_png)
                outlet = beat.get("lower_third_source_ne", "").removeprefix("Source:").strip()
                if back and outlet:
                    items.append((png("cr"), corner_tag(f"Photo: {outlet}", 110, png("cr")), 0.0, secs, None))
                items.append((png("head"), heading_card(beat.get("lower_third_title_ne", ""), beat.get("lower_third_source_ne", ""), png("head")),
                              max(0.0, p["lead"] - 0.2), secs, "left" if p["wipe_in"] else None))
                for k, text in enumerate(parts):
                    items.append((png(f"s{k}"), sentence_card(text, png(f"s{k}")), cuts[k] if k else max(0.0, p["lead"] - 0.1),
                                  cuts[k + 1] if k + 1 < len(parts) else secs, "up"))
            else:
                shots = [(0.0, still)]
                chrome_png = png("chrome")
                chrome(label, today_ne, chrome_png)
                prev_title = board[n - 1].get("lower_third_title_ne") if n else None
                fresh = p["wipe_in"] or prev_title != beat.get("lower_third_title_ne")
                outlet = beat.get("asset_credit") or beat.get("lower_third_source_ne", "").removeprefix("Source:").strip()
                if outlet and kind in ("IMAGE_PAN", "BROLL_CLIP"):   # third-party media is always credited on screen
                    credit = f"{'Video' if isinstance(still, tuple) else 'Photo'}: {outlet}"
                    items.append((png("cr"), corner_tag(credit, 110, png("cr")), 0.0, secs, None))
                if beat.get("lower_third_title_ne"):
                    items.append((png("l3"), lower_third(beat["lower_third_title_ne"], beat.get("lower_third_source_ne", ""), png("l3")),
                                  max(0.0, p["lead"] - 0.1) if fresh else 0.0, secs, "left" if fresh else None))
            seg = work / f"{beat['beat_id']}.mp4"
            ticker = ticker_for(beat.get("lower_third_title_ne")) if show_ticker else None
            jobs.append(pool.submit(render_segment, shots, items, p, chrome_png, ticker, panel, p["run_index"], seg, (tint, tinted) if tinted else None))
            segments.append(seg)
            print(f"  {beat['beat_id']} {kind:<18} {secs:5.1f}s  shots={len(shots)} items={len(items)}", flush=True)
        for job in jobs:
            job.result()                                      # re-raises the first failed segment
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{s}'\n" for s in segments), encoding="utf-8")
        joined = work / "joined.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
        voice, mfx = soundtrack(board, plans, voices, total)
        write_wav(work / "voice.wav", voice)
        write_wav(work / "mfx.wav", mfx)
        run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-i", str(work / "voice.wav"), "-i", str(work / "mfx.wav"),
             "-filter_complex", mix_filter(1, 2, bgm() is not None), "-map", "0:v", "-map", "[a]", "-t", f"{total:.3f}", "-c:v", "copy",
             "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart", str(out)])
    print(f"Bulletin: {out} ({total / 60:.1f} min, {len(board)} beats)")
    return out, total


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    parser.add_argument("--font-dir", type=Path, help="folder holding NotoSansDevanagari-{Regular,Bold}.ttf and NotoSans-Bold.ttf")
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
