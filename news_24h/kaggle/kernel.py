"""Nepal daily bulletin - GPU stage (runs on a free Kaggle 2x T4 kernel; also runs unchanged in Google Colab).

Input : job.tar (from news_24h/scripts/kaggle_job.py stage) in /kaggle/input/** or the working dir.
Steps : Gemma 3 27B (llama.cpp, CUDA) writes the Nepali bulletin -> Indic Parler-TTS voices every beat on all GPUs
        -> contract check -> 1080p render.
Output: <work>/out/ khullamunch_daily_<date>.mp4, audio/, storyboard.json, narration_script_ne.txt, DAILY_BRIEF_NE.md, desk_gaps.txt, run.json
"""
import glob
import json
import os
import shutil
import site
import socket
import subprocess
import sys
import tarfile
from pathlib import Path

WORK = Path("/kaggle/working") if Path("/kaggle/working").is_dir() else Path.cwd()
JOB, OUT, CACHE = WORK / "job", WORK / "out", Path("/tmp/models")
LLM_REPO, LLM_FILE = "unsloth/gemma-3-27b-it-GGUF", "gemma-3-27b-it-Q4_K_M.gguf"
LLAMA_WHEEL = ("llama-cpp-python==0.3.37", "https://abetlen.github.io/llama-cpp-python/whl/cu124")
PARLER = "git+https://github.com/huggingface/parler-tts.git"


def sh(*cmd, env=None):
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(list(map(str, cmd)), check=True, env=env)


def unpack():
    found = glob.glob("/kaggle/input/**/job.tar", recursive=True) + glob.glob(str(WORK / "job.tar")) + glob.glob("/content/job.tar")
    if found:
        with tarfile.open(found[0]) as tar:
            tar.extractall(WORK, filter="data")
    elif not list(JOB.glob("daily-*/production")):   # voice,render jobs carry a storyboard but no plan.json
        extracted = glob.glob("/kaggle/input/**/job/daily-*/production/", recursive=True)
        if not extracted:
            raise SystemExit("job.tar not found in /kaggle/input or the working dir")
        shutil.copytree(Path(extracted[0]).parents[1], JOB, dirs_exist_ok=True)
    return next(JOB.glob("daily-*"))                   # dossier keeps its daily-YYYY-MM-DD name: the renderer dates from it


def voice_model():
    """Private Kaggle mirror of ai4bharat/indic-parler-tts if attached (no token needed), else the Hub (HF_TOKEN)."""
    mirror = glob.glob("/kaggle/input/**/indic-parler-tts*/config.json", recursive=True)
    if mirror:
        return str(Path(mirror[0]).parent)
    try:
        from kaggle_secrets import UserSecretsClient
        os.environ.setdefault("HF_TOKEN", UserSecretsClient().get_secret("HF_TOKEN"))
    except Exception:  # not on Kaggle, or no secret attached: rely on an HF_TOKEN already in the environment
        pass
    return "ai4bharat/indic-parler-tts"


def gpus():
    try:
        return max(1, len(subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True).stdout.strip().splitlines()))
    except FileNotFoundError:
        return 0


def write(dossier):
    sh(sys.executable, "-m", "pip", "install", "-q", "nepali-datetime==1.0.8.5", "huggingface_hub", "pymupdf")
    try:
        sh(sys.executable, "-m", "pip", "install", "-q", LLAMA_WHEEL[0], "--only-binary=:all:", "--extra-index-url", LLAMA_WHEEL[1])
    except subprocess.CalledProcessError:  # no prebuilt wheel for this Python/CUDA: build it (~15 min)
        sh(sys.executable, "-m", "pip", "install", "-q", LLAMA_WHEEL[0], env={**os.environ, "CMAKE_ARGS": "-DGGML_CUDA=on"})
    # the cu124 wheel links libcudart/libcublas .so.12, which newer Kaggle images no longer ship system-wide
    sh(sys.executable, "-m", "pip", "install", "-q", "nvidia-cuda-runtime-cu12", "nvidia-cublas-cu12")
    libs = [d for sp in site.getsitepackages() for d in glob.glob(f"{sp}/nvidia/*/lib")]
    env = {**os.environ, "LD_LIBRARY_PATH": ":".join(libs + [os.environ.get("LD_LIBRARY_PATH", "")])}
    sh(sys.executable, "-c", "import llama_cpp; print('llama_cpp GPU offload:', llama_cpp.llama_supports_gpu_offload())", env=env)
    from huggingface_hub import hf_hub_download
    model = hf_hub_download(LLM_REPO, LLM_FILE, local_dir=CACHE)
    sh(sys.executable, JOB / "repo/news_24h/scripts/desk_open.py", "write", dossier, "--model", model, env=env)
    Path(model).unlink(missing_ok=True)              # 16 GB; free the disk before the voice model loads


def voice_deps():
    sh(sys.executable, "-m", "pip", "install", "-q", PARLER, "soundfile")
    # parler's audiotools dependency pins protobuf<3.20; the image's transformers needs >=5.26 (runtime_version)
    sh(sys.executable, "-m", "pip", "install", "-q", "-U", "protobuf>=5.26")
    sh(sys.executable, "-c", "from parler_tts import ParlerTTSForConditionalGeneration; print('parler_tts import OK')")


def voice_qc_deps():
    """Optional GPU ASR dependency; leave the ordinary Kaggle voice path untouched."""
    sh(sys.executable, "-m", "pip", "install", "-q", "faster-whisper")
    sh(sys.executable, "-c", "from faster_whisper import WhisperModel; print('faster_whisper import OK')")


def voice(dossier):
    env = {**os.environ, "NEWS_TTS_MODEL": voice_model(), "NEWS_TTS_ENGINE": "parler"}
    n = gpus()
    qc = env.get("NEWS_VOICE_QC") == "1"
    if qc and not n:
        raise SystemExit("NEWS_VOICE_QC=1 requires a Kaggle GPU")
    script = JOB / "repo/news_24h/scripts/voice_open.py"
    if n <= 1:
        sh(sys.executable, script, dossier, env=env)
        return
    production = dossier / "production"
    procs = [subprocess.Popen([sys.executable, str(script), str(dossier), "--shard", f"{i}/{n}", "--device", "cuda",
                              *(["--qc-output", str(production / f"voice_qc_{i}.json")] if qc else [])],
                              env={**env, "CUDA_VISIBLE_DEVICES": str(i)}) for i in range(n)]
    if any(p.wait() for p in procs):
        raise SystemExit("voice shard failed")
    if qc:
        rows = []
        for i in range(n):
            part = production / f"voice_qc_{i}.json"
            rows.extend(json.loads(part.read_text(encoding="utf-8"))["beats"])
            part.unlink()
        sentences = [s for row in rows for s in row["sentences"]]
        passed = not sentences or sum(s["cer"] > 0.35 for s in sentences) / len(sentences) <= 0.05
        (production / "voice_qc.json").write_text(json.dumps({"beats": rows, "passed": passed}, ensure_ascii=False, indent=1), encoding="utf-8")
        if not passed:
            raise SystemExit("voice QC failed: more than 5% of sentences have CER above 0.35")


def render(dossier):
    if not shutil.which("ffmpeg"):
        sh("apt-get", "install", "-y", "-q", "ffmpeg")
    sh(sys.executable, "-m", "pip", "install", "-q", "-U", "pillow")   # current wheels bundle raqm for Devanagari shaping
    sh(sys.executable, JOB / "repo/scripts/verify_dossier.py", "--mode", "daily_news", dossier)
    sh(sys.executable, JOB / "repo/news_24h/scripts/render_bulletin.py", dossier, "--font-dir", JOB / "fonts")


def main():
    dossier = unpack()
    steps_file = JOB / "steps.txt"                    # kaggle_job.py push --steps voice,render reuses an already written script
    steps = steps_file.read_text().split() if steps_file.is_file() else sys.argv[1:] or ["write", "voice", "render"]
    if "qc" in steps:                                  # kaggle_job.py push --steps voice,qc,render: ASR-check the narration
        steps = [step for step in steps if step != "qc"]
        os.environ["NEWS_VOICE_QC"] = "1"
    print("steps:", steps, flush=True)
    if "voice" in steps and (model := voice_model()).startswith("ai4bharat/"):   # fail in seconds, not after the hour-long write
        from huggingface_hub import HfApi
        print("HF_TOKEN secret attached:", bool(os.environ.get("HF_TOKEN")), flush=True)
        try:
            socket.create_connection(("huggingface.co", 443), timeout=10).close()
        except OSError as e:
            raise SystemExit(f"NO INTERNET in this session ({e}): phone-verify the Kaggle account and turn Internet on") from e
        HfApi().auth_check(model)
        print("HF access OK:", model, flush=True)
    if "voice" in steps:
        voice_deps()                                  # also before the write: a broken install must not cost the GPU hour
        if os.environ.get("NEWS_VOICE_QC") == "1":
            voice_qc_deps()
    try:
        for step in steps:
            {"write": write, "voice": voice, "render": render}[step](dossier)
    finally:
        collect(dossier)


def collect(dossier):
    """Keep whatever was produced (even after a failed step) and drop the rest of the job dir."""
    OUT.mkdir(exist_ok=True)
    production = dossier / "production"
    for path in [*production.glob("khullamunch_daily_*.mp4"), production / "storyboard.json", production / "narration_script_ne.txt",
                 production / "desk_gaps.txt", production / "voice_qc.json", dossier / "DAILY_BRIEF_NE.md"]:
        if path.is_file():
            shutil.copy2(path, OUT / path.name)
    if (production / "audio").is_dir():                # narration + sentence timings: a local re-render needs no GPU
        shutil.copytree(production / "audio", OUT / "audio", dirs_exist_ok=True)
    board = json.loads((production / "storyboard.json").read_text(encoding="utf-8")) if (production / "storyboard.json").is_file() else []
    video = next(OUT.glob("khullamunch_daily_*.mp4"), None)
    (OUT / "run.json").write_text(json.dumps({"date": dossier.name.removeprefix("daily-"), "video": video.name if video else None,
                                              "beats": len(board), "minutes": round(sum(b["estimated_duration_sec"] for b in board) / 60, 1)}))
    shutil.rmtree(JOB, ignore_errors=True)            # only out/ becomes the kernel output
    print("Done:", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
