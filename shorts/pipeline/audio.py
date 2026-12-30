"""Open-source voice (Kokoro, Apache-2.0) and sounds made from scratch, so nothing needs a music license."""
import hashlib
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from .common import CACHE, CHANNEL, fetch, plain

RATE = 24000
LATE = 0.1  # Kokoro's word marks trail the voice by about this much, measured against Whisper
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
MODEL = ("kokoro-v1.0.onnx", "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a")
VOICES = ("voices-v1.0.bin", "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d")
_engine = None


def spoken(text: str) -> str:
    text = re.sub(r"\$([\d.,]+\d)( (?:million|billion|trillion))?", r"\1\2 dollars", text).replace("%", " percent")
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    return " ".join(re.sub(re.escape(core), CHANNEL["say"][core], w) if (core := next((k for k in CHANNEL["say"] if plain(k) == plain(re.sub(r"'s\b", "", w))), None)) and core in w
                    else next((v for k, v in CHANNEL["say"].items() if plain(k) == plain(w)), w) for w in text.split())


def tidy(samples: np.ndarray, starts: list[float]) -> tuple[np.ndarray, list[float]]:
    """Cuts the silence around the voice, so what the film calls the end is the end. Words that share a start get their own."""
    loud = np.flatnonzero(np.convolve(np.abs(samples), np.ones(240) / 240, "same") > 0.01)
    a, b = max(0, loud[0] - int(0.03 * RATE)), min(len(samples), loud[-1] + int(0.08 * RATE))
    samples = samples[a:b].copy()
    samples[-240:] *= np.linspace(1, 0, len(samples[-240:]))
    times, i = [max(0.0, t - a / RATE - LATE) for t in starts], 0
    while i < len(times):
        j = next((k for k in range(i, len(times)) if times[k] > times[i]), len(times))
        until = times[j] if j < len(times) else len(samples) / RATE
        for k in range(i + 1, j):
            times[k] = times[i] + (until - times[i]) * (k - i) / (j - i)
        i = j
    return samples, times


def speak(text: str) -> tuple[np.ndarray, list[float]]:
    """The samples, and when each word of `text` starts."""
    global _engine
    # Kept, so a changed layout does not have to wait for the voice again.
    saved = CACHE / "speech" / (hashlib.sha256(f"{CHANNEL['voice']}|{CHANNEL['speed']}|{spoken(text)}".encode()).hexdigest()[:20] + ".npz")
    if saved.exists():
        d = np.load(saved)
        return tidy(d["samples"], d["starts"].tolist())
    if _engine is None:
        from kokoro_onnx import Kokoro
        _engine = Kokoro(*(str(fetch(KOKORO + f, CACHE / "voice" / f, sha)) for f, sha in (MODEL, VOICES)))
    words = text.split()
    samples, rate, marks = _engine.create_timed(spoken(text), voice=CHANNEL["voice"], speed=CHANNEL["speed"], lang="en-us")
    assert rate == RATE
    starts = [0.0] + [m.end for m in marks if m.phoneme == " "]

    def count(part: list[str]) -> int:
        return len(_engine.tokenizer.phonemize(" ".join(map(spoken, part)), "en-us").split())

    # One word can be spoken as several ("83.7%") and two as one ("of the"): count up to and including it, then step back.
    at = [count(words[: n + 1]) - max(1, count([w])) for n, w in enumerate(words)]
    order = np.maximum.accumulate(np.clip(at, 0, len(starts) - 1))
    samples, times = samples.astype(np.float32), [float(starts[i]) for i in order]
    saved.parent.mkdir(parents=True, exist_ok=True)
    np.savez(saved, samples=samples, starts=times)
    return tidy(samples, times)


def _noise(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n).astype(np.float32)


def _band(x: np.ndarray, low: float, high: float) -> np.ndarray:
    f = np.fft.rfft(x)
    hz = np.fft.rfftfreq(len(x), 1 / RATE)
    return np.fft.irfft(f * np.exp(-((np.log2((hz + 1) / np.sqrt(low * high)) / (0.5 * np.log2(high / low))) ** 2)), len(x))


def sound(kind: str, seed: int = 1) -> np.ndarray:
    def t(sec): return np.arange(int(sec * RATE)) / RATE
    if kind == "whoosh":
        x = t(1.15); k = x / x[-1]
        y = _band(_noise(len(x), seed), 200, 900) * np.sin(np.pi * k) ** 2 + 0.8 * _band(_noise(len(x), seed + 1), 1200, 5000) * np.sin(np.pi * k**1.6) ** 4
        g = 0.42
    elif kind == "boom":
        x = t(1.6); y = np.sin(2 * np.pi * (38 * x + 9 * (1 - np.exp(-x * 9)))) * np.exp(-x * 3.2) + 0.7 * _band(_noise(len(x), seed), 60, 500) * np.exp(-x * 4.5); g = 0.55
    elif kind == "thump":
        x = t(0.5); y = np.sin(2 * np.pi * (48 * x + 4 * (1 - np.exp(-x * 25)))) * np.exp(-x * 9); g = 0.4
    elif kind == "pop":
        x = t(0.12); y = np.sin(2 * np.pi * (520 * x + 900 * x * x)) * np.exp(-x * 38); g = 0.17
    elif kind == "tick":
        x = t(0.03); y = np.sin(2 * np.pi * 2300 * x) * np.exp(-x * 190); g = 0.10
    elif kind == "count":
        y = np.zeros(int(0.85 * RATE)); one = sound("tick")
        for i in range(14):
            a = int(0.8 * (1 - (1 - i / 14) ** 0.6) * RATE); y[a:a + len(one)] += one[: len(y) - a]
        return y.astype(np.float32)
    elif kind == "launch":
        x = t(1.0); y = _band(_noise(len(x), seed), 300, 2500) * np.minimum(1, x / 0.06) * np.exp(-x * 3.4); g = 0.3
    elif kind == "ping":
        x = t(0.9); y = np.sin(2 * np.pi * 1150 * x) * np.exp(-x * 6); g = 0.09
    else:
        raise ValueError(kind)
    y = y * np.minimum(1, np.arange(len(y)) / 60) * np.minimum(1, np.arange(len(y))[::-1] / 200)
    return (y / np.abs(y).max() * g).astype(np.float32)


def bed(seconds: float) -> np.ndarray:
    """A quiet, tense news pulse: low drone, soft eighth notes, a hit on every fourth bar."""
    x = np.arange(int(seconds * RATE)) / RATE
    beat = 60 / 104
    roots = np.array([55.0, 55.0, 43.65, 49.0])[(x // (beat * 8)).astype(int) % 4]
    phase = 2 * np.pi * np.cumsum(roots) / RATE
    drone = sum(np.sin(phase * m) / m for m in (1, 2, 3)) * 0.05 + 0.02 * np.sin(phase * 3.01)
    y = drone.astype(np.float32)
    half = beat / 2
    for i in range(int(seconds / half)):
        root = [55.0, 55.0, 43.65, 49.0][int(i * half // (beat * 8)) % 4]
        note = root * [4, 6, 4, 4.8, 4, 6, 4, 7.2][i % 8] if root != 43.65 else root * [4, 6, 4, 5, 4, 6, 4, 7.5][i % 8]
        a = int(i * half * RATE); n = min(int(0.32 * RATE), len(y) - a); u = np.arange(n) / RATE
        y[a:a + n] += 0.045 * np.sin(2 * np.pi * note * u) * np.exp(-u * 13) * np.minimum(1, u * 300)
        if i % 4 == 0:
            y[a:a + n] += 0.12 * np.sin(2 * np.pi * (46 * u + 3 * (1 - np.exp(-u * 30)))) * np.exp(-u * 12)
    return y * np.minimum(1, x / 0.8) * np.minimum(1, (seconds - x) / 1.2)


def mix(voice: list[tuple[float, np.ndarray]], sounds: list[tuple[float, str]], seconds: float, dest: Path) -> None:
    n = int(seconds * RATE)
    speech, fx = np.zeros(n, np.float32), np.zeros(n, np.float32)
    for track, clips in ((speech, voice), (fx, [(at, sound(k, i + 1)) for i, (at, k) in enumerate(sounds)])):
        for at, s in clips:
            a = max(0, int(at * RATE)); s = s[: n - a]; track[a:a + len(s)] += s
    level = np.convolve(np.abs(speech), np.ones(4800) / 4800, "same")
    out = speech / max(1e-6, np.abs(speech).max()) * 0.85 + fx * 0.75 + bed(seconds) * (1 - 0.55 * np.clip(level / 0.03, 0, 1))
    raw = dest.with_suffix(".raw.wav")
    with wave.open(str(raw), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes((np.tanh(out) * 32767).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", "loudnorm=I=-14:TP=-1.5:LRA=9", "-ar", "48000", "-ac", "2", str(dest)], check=True)
    raw.unlink()
