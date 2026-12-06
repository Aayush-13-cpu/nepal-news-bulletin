#!/usr/bin/env python3
"""Ship a planned dossier to the free Kaggle GPU kernel (news_24h/kaggle/kernel.py) and bring the bulletin back.

kaggle_job.py stage <dossier> [--out DIR]   job.tar (dossier + repo scripts + fonts) for Kaggle or Colab
kaggle_job.py push  <dossier> [--no-run]    stage -> private dataset -> run kernel on GPU T4 x2 (--no-run: only save it)
kaggle_job.py mirror-voice                  once: gated voice model -> private Kaggle dataset, so the kernel needs no
                                            HF token (needs `.venv/bin/hf auth login` with access granted on the model page)
kaggle_job.py pull  <dossier>               wait for the kernel, copy out/* into the dossier

Needs `desk_open.py plan` to have run, and a Kaggle API token (~/.kaggle/access_token, chmod 600, or KAGGLE_API_TOKEN).
Run with the repo venv (.venv/bin/python): it imports the kaggle package.
"""
import argparse
import io
import json
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KERNEL = REPO / "news_24h/kaggle/kernel.py"
FONT_DIR = Path("/usr/share/fonts/truetype/noto")
FONTS = ("NotoSansDevanagari-Regular.ttf", "NotoSansDevanagari-Bold.ttf", "NotoSans-Bold.ttf")   # Latin: the wordmark
REPO_FILES = ("news_24h/scripts", "news_24h/sources", "scripts/verify_dossier.py")
SLUG = "nepal-news-bulletin"
VOICE_REPO, VOICE_SLUG = "ai4bharat/indic-parler-tts", "indic-parler-tts"   # kernel.py globs */indic-parler-tts*/config.json
KAGGLE = shutil.which("kaggle") or str(Path(sys.executable).with_name("kaggle"))


def skip(info):
    """GPU outputs, the kaggle work dir and pycache never travel up."""
    parts = Path(info.name).parts
    if {"__pycache__", "audio", "kaggle"} & set(parts) or info.name.endswith(".mp4") and "production" in parts:
        return None
    return info


def stage(dossier, out, steps=None):
    production = dossier / "production"
    if steps is None and not (production / "plan.json").is_file() and (production / "storyboard.json").is_file():
        steps = "voice,render"                       # the news-desk agent already wrote the script: only voice and render it
    need = "plan.json" if "write" in (steps or "write") else "storyboard.json"
    if not (production / need).is_file():
        raise SystemExit(f"{production}/{need} missing; run desk_open.py plan (or the news-desk agent) first")
    out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out / "job.tar", "w") as tar:
        tar.add(dossier, f"job/{dossier.name}", filter=skip)
        for rel in REPO_FILES:
            tar.add(REPO / rel, f"job/repo/{rel}", filter=skip)
        for name in FONTS:
            tar.add(FONT_DIR / name, f"job/fonts/{name}")
        if steps:                                    # read by kernel.py instead of its default write,voice,render
            data = " ".join(steps.split(",")).encode()
            info = tarfile.TarInfo("job/steps.txt")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out / "job.tar"


def username():
    """Same lookup the CLI does: ~/.kaggle/access_token, KAGGLE_API_TOKEN, or legacy kaggle.json."""
    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    api.authenticate()
    return api.config_values["username"]


def kaggle(*args, check=True):
    print("+ kaggle", " ".join(map(str, args)), flush=True)
    return subprocess.run([KAGGLE, *map(str, args)], check=check, capture_output=not check, text=True)


def push(dossier, work, no_run=False, steps=None):
    user = username()
    data, code = work / "data", work / "code"
    stage(dossier, data, steps)
    (data / "dataset-metadata.json").write_text(json.dumps(
        {"title": f"{SLUG} job", "id": f"{user}/{SLUG}-job", "licenses": [{"name": "other"}]}))
    if kaggle("datasets", "status", f"{user}/{SLUG}-job", check=False).returncode == 0:
        kaggle("datasets", "version", "-p", data, "-m", dossier.name)
    else:
        kaggle("datasets", "create", "-p", data)             # private by default
    time.sleep(60)                                           # the new dataset version must finish processing before the kernel mounts it
    has_voice_mirror = kaggle("datasets", "status", f"{user}/{VOICE_SLUG}", check=False).returncode == 0
    code.mkdir(parents=True, exist_ok=True)
    shutil.copy2(KERNEL, code / "kernel.py")
    (code / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{user}/{SLUG}", "title": SLUG, "code_file": "kernel.py", "language": "python", "kernel_type": "script",
        "is_private": True, "enable_gpu": True, "enable_internet": True,
        "dataset_sources": [f"{user}/{SLUG}-job"] + [f"{user}/{VOICE_SLUG}"] * has_voice_mirror, "kernel_sources": [], "competition_sources": []}))
    kaggle("kernels", "push", "-p", code, "--accelerator", "NvidiaTeslaT4", *(["--no-run"] if no_run else []))
    print(f"{'Saved (not run)' if no_run else 'Running'}: https://www.kaggle.com/code/{user}/{SLUG}  (then: kaggle_job.py pull {dossier})")


def mirror_voice(work):
    from huggingface_hub import snapshot_download
    user, folder = username(), work / VOICE_SLUG
    snapshot_download(VOICE_REPO, local_dir=folder, allow_patterns=["*.json", "*.safetensors", "*.model", "README.md"])
    (folder / "dataset-metadata.json").write_text(json.dumps(
        {"title": VOICE_SLUG, "id": f"{user}/{VOICE_SLUG}", "licenses": [{"name": "apache-2.0"}]}))
    kaggle("datasets", "create", "-p", folder)               # private by default
    print(f"Mirrored {VOICE_REPO} -> {user}/{VOICE_SLUG}; push now attaches it")


def pull(dossier, work):
    kernel, out = f"{username()}/{SLUG}", work / "out"
    while True:
        status = kaggle("kernels", "status", kernel, check=False).stdout.lower()
        print(status.strip(), flush=True)
        if "complete" in status:
            break
        if "error" in status or "cancel" in status:
            kaggle("kernels", "output", kernel, "-p", out, check=False)   # keeps the log for diagnosis
            raise SystemExit(f"kernel failed; log in {out}")
        time.sleep(120)
    shutil.rmtree(out, ignore_errors=True)                   # a stale MP4 from an earlier run must never pass as this one's
    kaggle("kernels", "output", kernel, "-p", out, "--force")
    out = out / "out" if (out / "out").is_dir() else out     # newer CLIs keep the kernel's out/ prefix
    for path in out.iterdir():
        if path.name == "DAILY_BRIEF_NE.md":
            shutil.copy2(path, dossier / path.name)
        elif path.suffix in (".mp4", ".json", ".txt") and path.name != "run.json":
            shutil.copy2(path, dossier / "production" / path.name)
        elif path.name == "audio":                           # narration, so the bulletin can be re-cut locally without the GPU
            shutil.copytree(path, dossier / "production/audio", dirs_exist_ok=True)
    print((out / "run.json").read_text() if (out / "run.json").is_file() else "no run.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cmd", choices=("stage", "push", "pull", "mirror-voice"))
    parser.add_argument("dossier_dir", type=Path, nargs="?")
    parser.add_argument("--steps", help="stage/push: e.g. voice,render to reuse the script already in production/")
    parser.add_argument("--no-run", action="store_true", help="push: save the kernel without running it")
    parser.add_argument("--out", type=Path, help="work dir (default <dossier>/production/kaggle)")
    args = parser.parse_args()
    if args.cmd == "mirror-voice":
        return mirror_voice(args.out or Path.home() / ".cache/nepal-news")
    if not args.dossier_dir:
        parser.error("dossier_dir is required")
    dossier = args.dossier_dir.resolve()
    work = args.out or dossier / "production/kaggle"
    if args.cmd == "stage":
        print(stage(dossier, work, args.steps))
    elif args.cmd == "push":
        push(dossier, work, args.no_run, args.steps)
    else:
        pull(dossier, work)


if __name__ == "__main__":
    main()
