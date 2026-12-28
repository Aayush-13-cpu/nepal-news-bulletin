#!/usr/bin/env python3
"""Narration: storyboard beats -> production/audio/BEAT_xx.wav.

voice_open.py <dossier> [--shard i/N] [--engine edge|parler]

Default engine: Microsoft's Ava Multilingual neural voice via edge-tts (free, no key, needs internet, not open source).
A Nepali storyboard is still read well with NEWS_EDGE_VOICE=ne-NP-HemkalaNeural. --engine parler (or NEWS_TTS_ENGINE=parler) keeps:

Model: AI4Bharat Indic Parler-TTS (Apache-2.0; Nepali is an officially supported language). One fixed speaker
description keeps the anchor voice consistent. Text is spoken sentence by sentence (Parler drifts on long inputs),
each sentence is checked against its expected length and regenerated with a new seed when it rambles or clips,
then silence-trimmed and joined with natural pauses. With N GPUs, run N shards in parallel (the kernel does).
"""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

MODEL = os.environ.get("NEWS_TTS_MODEL", "ai4bharat/indic-parler-tts")   # a local mirror path on Kaggle (no HF token needed)
# "neutral tone" read flat and monotone (2026-12-09); expressive + natural intonation keeps the anchor fluent
VOICE = ("Amrita speaks fluently and expressively like a television news anchor, at a moderate, steady pace with natural "
         "intonation and precise pronunciation. The recording is very clear and close-up, with no background noise.")
MAX_WORDS = 30                  # whole sentences flow better; past ~30 Parler rushes or loops (plausible() retries those)
TARGET_RMS, EDGE_FADE = 0.08, 0.012   # every chunk at one speaking level, 12 ms fades: no volume jumps or clicks at joins
BEAT_RMS = 0.21                 # -13.5 dBFS: what the renderer's compressor is tuned for, with room for the peaks
SENTENCE_PAUSE, CLAUSE_PAUSE = 0.32, 0.14
WORDS_PER_SEC = 2.3
ATTEMPTS = 3
BATCH = 6
HERE = Path(__file__).resolve().parent.parent
LEXICON = json.loads((HERE / "sources/lexicon_ne.json").read_text(encoding="utf-8"))
sys.path.insert(0, str(HERE.parent / "scripts"))
from verify_dossier import SENTENCE_END, VICTIMS  # noqa: E402


# Nepali 0-99 are irregular words, so a table; TTS reads raw numerals (२०८३, ८.७, ५%) unreliably, the words it reads as spoken Nepali.
UNITS = ("शून्य एक दुई तीन चार पाँच छ सात आठ नौ दश एघार बाह्र तेह्र चौध पन्ध्र सोह्र सत्र अठार उन्नाइस बीस एक्काइस बाइस तेइस चौबीस "
         "पच्चीस छब्बीस सत्ताइस अट्ठाइस उनन्तीस तीस एकतीस बत्तीस तेत्तीस चौँतीस पैँतीस छत्तीस सैँतीस अठतीस उनन्चालीस चालीस एकचालीस "
         "बयालीस त्रिचालीस चवालीस पैँतालीस छयालीस सतचालीस अठचालीस उनन्चास पचास एकाउन्न बावन्न त्रिपन्न चौवन्न पचपन्न छपन्न सन्ताउन्न "
         "अन्ठाउन्न उनन्साठी साठी एकसट्ठी बयसट्ठी त्रिसट्ठी चौंसट्ठी पैंसट्ठी छयसट्ठी सतसट्ठी अठसट्ठी उनन्सत्तरी सत्तरी एकहत्तर बहत्तर "
         "त्रिहत्तर चौहत्तर पचहत्तर छयहत्तर सतहत्तर अठहत्तर उनासी असी एकासी बयासी त्रियासी चौरासी पचासी छयासी सतासी अठासी उनान्नब्बे "
         "नब्बे एकानब्बे बयानब्बे त्रियानब्बे चौरानब्बे पन्चानब्बे छयानब्बे सन्तानब्बे अन्ठानब्बे उनान्सय").split()
assert len(UNITS) == 100
SCALES = ((10 ** 11, "खर्ब"), (10 ** 9, "अर्ब"), (10 ** 7, "करोड"), (10 ** 5, "लाख"), (1000, "हजार"), (100, "सय"))
ASCII_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
NUMBER = re.compile(r"[0-9०-९]+(?:,[0-9०-९]+)*(?:\.[0-9०-९]+)?")


LETTER = r"[\w\u0900-\u097f]"   # \w misses Devanagari vowel signs, so a match could start inside a word (शुरु. -> रु.)


AMOUNT = rf"{NUMBER.pattern}(?:\s+(?:खर्ब|अर्ब|करोड|लाख|हजार|सय|बिलियन|मिलियन|{NUMBER.pattern})(?!{LETTER}))*"
CURRENCY = ((r"(?:रु|रू|Rs)\.?", "रुपैयाँ"), ("₹", "भारतीय रुपैयाँ"), (r"A\$", "अस्ट्रेलियाली डलर"), (r"(?:US)?\$", "डलर"))


def say_text(text):
    """Spoken form of written shorthand, for the TTS only (captions keep the written text); whole words only."""
    for sign, name in CURRENCY:      # the unit is said after the whole amount: रु १ लाख २०० -> १ लाख २०० रुपैयाँ
        text = re.sub(rf"(?<!{LETTER}){sign}\s*({AMOUNT})(?:\s*{name})?", rf"\1 {name}", text)
    text = re.sub(r"(?<=[0-9०-९])\s*[/–-]\s*(?=[0-9०-९])", " ", text)                    # २०८१/८२, ४–२: anchors read both numbers
    text = re.sub(rf"(?<={LETTER})/(?={LETTER})", " प्रति ", text)                           # किमी/घण्टा -> किमी प्रति घण्टा
    for written, spoken in LEXICON.items():
        after = "[A-Za-z0-9]" if written.isascii() else LETTER      # NEPSEमा -> नेप्सेमा: a Nepali suffix may follow a Latin acronym
        text = re.sub(rf"(?<!{LETTER}){re.escape(written)}(?!{after})", spoken, text)
    return re.sub(r"[ \t]+", " ", text).strip()


def nepali_number(n):
    """Integer -> Nepali words in the lakh/crore system: 2083 -> दुई हजार त्रियासी, 125000 -> एक लाख पच्चीस हजार."""
    if n < 100:
        return UNITS[n]
    parts = []
    for unit, name in SCALES:
        q, n = divmod(n, unit)
        if q:
            parts.append(f"{nepali_number(q)} {name}")
    return " ".join(parts + ([UNITS[n]] if n else []))


ORDINALS = {1: "पहिलो", 2: "दोस्रो", 3: "तेस्रो", 4: "चौथो", 6: "छैटौँ", 9: "नवौँ"}


def ordinal(match):
    n = int(match.group(1).translate(ASCII_DIGITS))
    word = nepali_number(n)
    return ORDINALS.get(n) or word + ("औँ" if "\u093e" <= word[-1] <= "\u094c" else "ौँ")   # एघारौँ, but बयासीऔँ after a vowel


def say_numbers(text):
    """Spoken form for the TTS only (captions keep the digits): numbers -> words, decimals digit by digit, % -> प्रतिशत."""
    text = re.sub(rf"(?<![0-9०-९.,])([0-9०-९]{{1,4}})\s*औ[ँं](?!{LETTER})", ordinal, text)
    # a case ending written apart ("०.५% ले", "२०२६ मा") is one spoken word with its number
    text = re.sub(rf"([0-9०-९%]|रुपैयाँ|डलर)\s+(ले|मा|को|का|की|लाई|बाट|देखि|सम्म)(?!{LETTER})", r"\1\2", text)
    def spoken(match):
        raw = match.group(0).translate(ASCII_DIGITS).replace(",", "")
        whole, _, frac = raw.partition(".")
        if len(whole) > 15:   # an id or phone number, not a quantity
            return " ".join(UNITS[int(d)] for d in whole)
        said = nepali_number(int(whole))
        return f"{said} दशमलव {' '.join(UNITS[int(d)] for d in frac)}" if frac else said
    return NUMBER.sub(spoken, re.sub(r"\s*%", " प्रतिशत", text))


CLAUSE_END = re.compile(r"(?:भन्दै|गर्दै|उँदै|इँदै|पछि|अनुसार|उद्देश्यले|आधारमा|क्रममा|कारण|भने|गरी|हुँदा|गर्दा|बढ्दा|घट्दा|लागि|बमोजिम|मार्फत)$")
AUXILIARY = re.compile(r"^(?:आ|ग|छ|र|थि|हुनु|हुने|ल्या|लगे|जा|पनि$|नै$|मात्र)")     # "गर्दै आएको", "पछि रहेको": the verb goes on, no breath there
BREATH_WORDS = 5


def breaths(text):
    """A comma after a clause that runs on without one: the voice then phrases and breathes (0.2 s) as an anchor does."""
    out = []
    for sentence in sentences(text):
        words, since = sentence.split(), 0
        for i, word in enumerate(words):
            since += 1
            ahead = next((n for n, w in enumerate(words[i + 1:], 1) if w[-1] in ",;:।?!"), len(words) - i - 1)
            if word[-1] in ",;:":
                since = 0
            elif since >= BREATH_WORDS and ahead >= BREATH_WORDS and CLAUSE_END.search(word) and not AUXILIARY.match(words[i + 1]):
                words[i], since = word + ",", 0
        out.append(" ".join(words))
    return " ".join(out)


def chunks(text):
    """Sentences on । ? !; overlong ones split at commas, then hard-split by words. -> [(chunk, pause_after)]."""
    out = []
    for sentence in [s.strip() for s in SENTENCE_END.split(text) if s.strip()]:
        parts, buf = [], []
        for clause in re.split(r"(?<=,)\s+", sentence):
            words = clause.split()
            if buf and len(buf) + len(words) > MAX_WORDS:
                parts.append(" ".join(buf))
                buf = []
            buf += words
            while len(buf) > MAX_WORDS:
                parts.append(" ".join(buf[:MAX_WORDS]))
                buf = buf[MAX_WORDS:]
        if buf:
            parts.append(" ".join(buf))
        out += [(p, CLAUSE_PAUSE) for p in parts[:-1]] + [(parts[-1], SENTENCE_PAUSE)]
    return out


def trim(audio, sr, threshold=0.012, pad=0.04):
    """Cut leading/trailing near-silence (Parler often adds breath noise at both ends)."""
    loud = np.flatnonzero(np.abs(audio) > threshold * max(1e-6, np.abs(audio).max()))
    if not len(loud):
        return audio[:0]
    p = int(pad * sr)
    return audio[max(0, loud[0] - p): loud[-1] + p]


def level(audio, sr):
    """One speaking level for every chunk (Parler's loudness drifts between generations) and soft edges for clean joins."""
    if not len(audio):
        return audio
    voiced = audio[np.abs(audio) > 0.1 * np.abs(audio).max()]
    rms = float(np.sqrt(np.mean(voiced ** 2))) if len(voiced) else 0.0
    out = audio * (TARGET_RMS / rms) if rms > 1e-6 else audio.copy()
    n = min(int(EDGE_FADE * sr), len(out) // 2)
    if n:
        ramp = np.linspace(0, 1, n, dtype=np.float32)
        out[:n] *= ramp
        out[-n:] *= ramp[::-1]
    return out.astype(np.float32)


def one_loudness(audio):
    """The same speaking level for every beat; scaling each to its peak made short titles up to 3 dB louder than stories."""
    return (audio * min(BEAT_RMS / TARGET_RMS, 0.89 / (np.abs(audio).max(initial=0) or 1.0))).astype(np.float32)


def plausible(audio, sr, text):
    """Reject rambling (way too long) or truncated (way too short) generations."""
    seconds, expected = len(audio) / sr, max(0.8, len(text.split()) / WORDS_PER_SEC)
    return 0.45 * expected <= seconds <= 2.2 * expected + 0.8


class Voice:
    def __init__(self, device):
        import torch
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer
        self.torch, self.device = torch, device
        dtype = torch.float16 if device.startswith("cuda") else torch.float32
        self.model = ParlerTTSForConditionalGeneration.from_pretrained(MODEL, torch_dtype=dtype).to(device).eval()
        self.tok = AutoTokenizer.from_pretrained(MODEL)
        self.desc_tok = AutoTokenizer.from_pretrained(self.model.config.text_encoder._name_or_path)
        self.sr = self.model.config.sampling_rate

    def speak(self, texts, seed):
        torch = self.torch
        torch.manual_seed(seed)
        desc = self.desc_tok([VOICE] * len(texts), return_tensors="pt", padding=True).to(self.device)
        prompt = self.tok(texts, return_tensors="pt", padding=True).to(self.device)
        with torch.inference_mode():
            gen = self.model.generate(input_ids=desc.input_ids, attention_mask=desc.attention_mask,
                                      prompt_input_ids=prompt.input_ids, prompt_attention_mask=prompt.attention_mask,
                                      return_dict_in_generate=True)
        audios = gen.sequences.float().cpu().numpy()
        lengths = getattr(gen, "audios_length", None)
        return [a[: int(lengths[i])] if lengths is not None else a for i, a in enumerate(audios)]


class EdgeVoice:
    """Reads a whole beat in one request: the neural voice keeps its own intonation across sentences (fluent, not
    stitched), and its SentenceBoundary events give the sentence timings the renderer cuts pictures on."""
    sr = 24000
    # delivery per kind of beat, as an anchor shifts tone: (rate, pitch)
    TONES = {"headlines": ("+8%", "+5Hz"), "grave": ("-4%", "-5Hz"), "sports": ("+9%", "+6Hz"), "close": ("+0%", "+2Hz"), "news": ("+6%", "+2Hz")}

    def __init__(self, name=os.environ.get("NEWS_EDGE_VOICE", "en-US-AvaMultilingualNeural")):
        import edge_tts
        self.edge_tts, self.name = edge_tts, name

    async def _stream(self, text, tone):
        data, bounds = b"", []
        rate, pitch = self.TONES[tone]
        async for chunk in self.edge_tts.Communicate(text, self.name, rate=rate, pitch=pitch).stream():
            if chunk["type"] == "audio":
                data += chunk["data"]
            elif chunk["type"] == "SentenceBoundary":
                bounds.append((chunk["offset"] / 1e7, (chunk["offset"] + chunk["duration"]) / 1e7, chunk["text"]))
        return data, bounds

    def beat(self, text, tone="news"):
        """-> (audio, [[start, end] per sentence] or [] when they cannot be matched; the renderer then finds the pauses)."""
        for attempt in range(5):                       # the service drops a request now and then
            try:
                mp3, bounds = asyncio.run(self._stream(text, tone))
                if mp3:
                    break
            except Exception as error:
                print(f"  edge-tts retry {attempt + 1}: {error}", flush=True)
            time.sleep(2 ** attempt)
        else:
            raise SystemExit(f"edge-tts failed 5 times for: {text[:60]}")
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(self.sr), "-f", "f32le", "pipe:1"],
                             input=mp3, capture_output=True, check=True).stdout
        ours = sentences(text)
        audio, spans = pace(np.frombuffer(pcm, np.float32), self.sr, ours, match_sentences(ours, bounds), 0.6 if tone == "headlines" else 0.4)
        return one_loudness(level(audio, self.sr)), spans


def tone(beat, grave):
    """grave: story ids that report deaths or injuries; every beat of such a story keeps the sombre tone."""
    if beat.get("segment") == "open" or beat.get("role") == "recap":
        return "headlines"
    if beat.get("story_id") in grave:
        return "grave"
    return {"close": "close", "sports": "sports"}.get(beat.get("segment"), "news")


def pace(audio, sr, ours, spans, gap):
    """The voice leaves the same ~0.85 s after every sentence and ~0.8 s of dead air at the end. Re-time: after a sentence
    gap + up to 0.2 s more the longer it was, a short stop anywhere else, little silence at the ends."""
    hop = sr // 100
    quiet = np.sqrt(np.mean(audio[:len(audio) // hop * hop].reshape(-1, hop) ** 2, axis=1)) < 0.02 * 0.5 * (np.abs(audio).max() or 1)
    edges = np.flatnonzero(np.diff(np.r_[0, quiet.astype(int), 0])) * hop
    runs = list(zip(edges[::2], edges[1::2]))
    ends = [round(x[1] * sr) for x in spans[:-1]]
    out, marks, at = [], {}, 0
    for a, b in runs:
        near = next((i for i, e in enumerate(ends) if a - 0.3 * sr <= e <= b + 0.3 * sr), None)
        if a == 0:
            keep = 0.06
        elif b >= len(quiet) * hop:
            keep, b = 0.12, len(audio)
        elif b - a < 0.5 * sr:
            if near is not None and near not in marks and b - a >= 0.25 * sr:
                keep = (b - a) / sr                     # a natural sentence pause (Ava): only note where it is
            else:
                continue                                # a breath inside the sentence: the voice's own timing
        else:
            keep = 0.15 if near is None and spans else gap + min(0.2, 0.01 * len(ours[near or 0].split()))
        cut = max(0, (b - a) - round(keep * sr))        # take it from the middle of the silence: no clipped word, no click
        mid = a + (b - a - cut) // 2 if 0 < a and b < len(audio) else (0 if a == 0 else b - cut)
        out.append(audio[at:mid])
        start = sum(map(len, out)) - (mid - a)
        if near is not None:
            marks[near] = (start / sr, (start + b - a - cut) / sr)
        at = mid + cut
    out = np.concatenate([*out, audio[at:]])
    if not ours or len(marks) != len(ours) - 1:
        return out, []                                  # the renderer then finds the pauses itself
    times = [0.0, *(t for i in range(len(ours) - 1) for t in marks[i]), len(out) / sr]
    return out, [[round(float(x), 3), round(float(y), 3)] for x, y in zip(times[::2], times[1::2])]


def sentences(text):
    return [x for x in SENTENCE_END.split(text.strip()) if x.strip()]    # the renderer's split


def match_sentences(ours, bounds):
    """Voice sentence events -> one [start, end] per sentence of ours, by text position (the voice also breaks after
    abbreviations such as वि.सं., so the counts can differ)."""
    ends = np.cumsum([len(x.replace(" ", "")) for x in ours])
    spans, pos = [[None, None] for _ in ours], 0
    for start, end, text in bounds:
        i = min(int(np.searchsorted(ends, pos, side="right")), len(ours) - 1)
        spans[i] = [round(start if spans[i][0] is None else spans[i][0], 3), round(end, 3)]
        pos += len(text.replace(" ", ""))
    return spans if ours and all(x[0] is not None for x in spans) else []


def character_error_rate(expected, actual):
    """Character error rate, kept dependency-free for the Kaggle round-trip check."""
    expected, actual = " ".join(expected.split()), " ".join(actual.split())
    if not expected:
        return 0.0 if not actual else 1.0
    row = list(range(len(actual) + 1))
    for i, left in enumerate(expected, 1):
        next_row = [i]
        for j, right in enumerate(actual, 1):
            next_row.append(min(next_row[-1] + 1, row[j] + 1, row[j - 1] + (left != right)))
        row = next_row
    return row[-1] / len(expected)


def _generate(voice, pieces, indexes, seed):
    """Generate selected chunks, retrying only for the existing duration plausibility guard."""
    results = {}
    todo = list(indexes)
    for attempt in range(ATTEMPTS):
        if not todo:
            break
        for start in range(0, len(todo), BATCH):
            idx = todo[start:start + BATCH]
            for i, audio in zip(idx, voice.speak([pieces[i][0] for i in idx], seed=seed + attempt * 97 + start)):
                audio = trim(audio, voice.sr)
                if plausible(audio, voice.sr, pieces[i][0]) or attempt == ATTEMPTS - 1:
                    results[i] = audio
        todo = [i for i in todo if i not in results]
    return results


def synth_beat(voice, text, transcriber=None, return_qc=False, tone="news"):
    """-> (audio, [[start, end] seconds per sentence]); the renderer cuts pictures on those sentence times."""
    if hasattr(voice, "beat"):                     # edge: the whole beat at once
        # the voice runs straight over about half of all commas but always takes 0.14-0.22 s at a semicolon (measured 2026-12-28)
        if re.search("[\u0900-\u097f]", text):          # Nepali only; the English voice reads digits and commas well itself
            text = breaths(say_numbers(say_text(text))).replace(",", ";")
        audio, spans = voice.beat(text, tone)
        return (audio, spans, []) if return_qc else (audio, spans)
    pieces = chunks(say_numbers(say_text(text)))   # same । ? ! sentence breaks as captions, so renderer cuts still line up
    results = _generate(voice, pieces, range(len(pieces)), 1000)
    results = [level(results[i], voice.sr) for i in range(len(pieces))]
    silence = lambda s: np.zeros(int(s * voice.sr), dtype=np.float32)
    qc = []
    if transcriber:
        groups, group = [], []
        for i, (_, pause) in enumerate(pieces):
            group.append(i)
            if pause == SENTENCE_PAUSE:
                groups.append(group)
                group = []
        for sentence, indexes in enumerate(groups):
            expected = " ".join(pieces[i][0] for i in indexes)
            attempts = 0
            audio = np.concatenate([np.concatenate([results[i], silence(pieces[i][1])]) for i in indexes])
            heard = transcriber(audio, voice.sr)
            cer = character_error_rate(expected, heard)
            while cer > 0.25 and attempts < 2:
                attempts += 1
                regenerated = _generate(voice, pieces, indexes, 5000 + sentence * 101 + attempts * 997)
                for i in indexes:
                    results[i] = regenerated[i]
                audio = np.concatenate([np.concatenate([results[i], silence(pieces[i][1])]) for i in indexes])
                heard = transcriber(audio, voice.sr)
                cer = character_error_rate(expected, heard)
            qc.append({"sentence": sentence + 1, "cer": round(cer, 4), "attempts": attempts})
    joined = np.concatenate([np.concatenate([a, silence(p)]) for a, (_, p) in zip(results, pieces)])
    spans, t, first = [], 0.0, 0.0
    for a, (_, p) in zip(results, pieces):
        t += len(a) / voice.sr
        if p == SENTENCE_PAUSE:
            spans.append([round(first, 3), round(t, 3)])
            first = t + p
        t += p
    peak = np.abs(joined).max() or 1.0
    output = (joined / peak * 0.89).astype(np.float32), spans    # -1 dBFS peak; loudness is normalised again at render
    return (*output, qc) if return_qc else output


def faster_whisper_transcriber():
    """Return the GPU-only Nepali large-v3 transcriber; imported only when NEWS_VOICE_QC=1."""
    from faster_whisper import WhisperModel
    model = WhisperModel("large-v3", device="cuda", compute_type="float16")
    def transcribe(audio, sr):
        if sr != 16000:
            positions = np.linspace(0, len(audio) - 1, max(1, round(len(audio) * 16000 / sr)))
            audio = np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)
        segments, _ = model.transcribe(audio, language="ne", beam_size=5)
        return " ".join(segment.text.strip() for segment in segments)
    return transcribe


def qc_passes(rows):
    sentences = [s for row in rows for s in row["sentences"]]
    return not sentences or sum(s["cer"] > 0.35 for s in sentences) / len(sentences) <= 0.05


def write_wav(path, audio, sr):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier_dir", type=Path)
    parser.add_argument("--shard", default="0/1", help="i/N: this process voices beats i, i+N, ... (one per GPU)")
    parser.add_argument("--device", default=None)
    parser.add_argument("--qc-output", type=Path)
    parser.add_argument("--engine", choices=("edge", "parler"), default=os.environ.get("NEWS_TTS_ENGINE", "edge"))
    args = parser.parse_args()
    index, total = map(int, args.shard.split("/"))
    board = json.loads((args.dossier_dir / "production/storyboard.json").read_text(encoding="utf-8"))
    out = args.dossier_dir / "production/audio"
    out.mkdir(parents=True, exist_ok=True)
    if args.engine == "edge":
        device = "cpu"
    else:
        import torch
        device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    if os.environ.get("NEWS_VOICE_QC") == "1" and not device.startswith("cuda"):
        raise SystemExit("NEWS_VOICE_QC=1 requires a GPU")
    transcriber = faster_whisper_transcriber() if os.environ.get("NEWS_VOICE_QC") == "1" else None
    voice, qc_rows = (EdgeVoice() if args.engine == "edge" else Voice(device)), []
    grave = {b["story_id"] for b in board if b.get("story_id") and VICTIMS.search(b["narration_text_ne"])}
    for beat in board[index::total]:
        path = out / f"{beat['beat_id']}.wav"
        if path.is_file() and not transcriber:
            continue                                   # resumable: a retried kernel keeps finished beats
        audio, spans, sentences = synth_beat(voice, beat["narration_text_ne"], transcriber, return_qc=True, tone=tone(beat, grave))
        path.with_suffix(".json").write_text(json.dumps(spans))   # before the wav: a wav on disk means the beat is done
        write_wav(path, audio, voice.sr)
        if transcriber:
            qc_rows.append({"beat_id": beat["beat_id"], "cer": round(max((s["cer"] for s in sentences), default=0), 4), "sentences": sentences})
        print(f"  {beat['beat_id']} {len(audio) / voice.sr:5.1f}s", flush=True)
    if transcriber:
        target = args.qc_output or out.parent / "voice_qc.json"
        target.write_text(json.dumps({"beats": qc_rows, "passed": qc_passes(qc_rows)}, ensure_ascii=False, indent=1), encoding="utf-8")
        if total == 1 and not qc_passes(qc_rows):
            raise SystemExit("voice QC failed: more than 5% of sentences have CER above 0.35")
    return 0


if __name__ == "__main__":
    sys.exit(main())
