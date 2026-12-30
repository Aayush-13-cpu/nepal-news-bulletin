#!/usr/bin/env python3
"""One command for both News Savy videos. They are built on free GitHub runners, then downloaded here.

python3 generate.py                      the long bulletin and the reel with its posts, side by side
python3 generate.py long [--hours 24]    only the bulletin (12 hours by default)
python3 generate.py long --redo ID       voice and render an existing dossier again, such as 2026-12-29
python3 generate.py short [--story F]    only the reel and posts; F is a hand-written file in shorts/stories/
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
JOBS = {"long": ("daily-bulletin.yml", "bulletin-"), "short": ("news-short.yml", "news-")}
MAX_HOURS = 8


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True).stdout


def start(kind: str, inputs: dict) -> dict:
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    flow = JOBS[kind][0]
    gh("workflow", "run", flow, "--ref", "main", *(x for k, v in inputs.items() if v for x in ("-f", f"{k}={v}")))
    for _ in range(30):  # the run takes a few seconds to appear
        time.sleep(5)
        runs = json.loads(gh("run", "list", "--workflow", flow, "--event", "workflow_dispatch", "--limit", "5", "--json", "databaseId,createdAt,url"))
        if new := [r for r in runs if r["createdAt"] >= since]:
            run = min(new, key=lambda r: r["createdAt"])
            print(f"{kind}: building at {run['url']}", flush=True)
            return run | {"since": since}
    raise RuntimeError("the workflow run did not start")


def wait(run: dict) -> None:
    number, end = str(run["databaseId"]), time.time() + MAX_HOURS * 3600
    while time.time() < end:
        try:
            now = json.loads(gh("run", "view", number, "--json", "status,conclusion"))
        except subprocess.CalledProcessError:  # a dropped connection is not a failed build
            now = {"status": "unknown"}
        if now["status"] == "completed":
            if now["conclusion"] != "success":
                raise RuntimeError(f"the build ended with {now['conclusion']}: {run['url']}")
            return
        time.sleep(60)
    raise RuntimeError(f"the build takes longer than {MAX_HOURS} hours: {run['url']}")


def newest(releases: list[dict], kind: str, since: str) -> str:
    """The release of this kind made since the start. Both kinds share one release list."""
    found = [r for r in releases if r["tagName"].startswith(JOBS[kind][1]) and r["publishedAt"] >= since]
    if not found:
        raise RuntimeError(f"the build made no {JOBS[kind][1]}* release")
    return max(found, key=lambda r: r["publishedAt"])["tagName"]


def finish(kind: str, run: dict, redo: str) -> Path:
    wait(run)
    # a redo replaces the video on its own, older release
    tag = f"bulletin-{redo}" if redo else newest(json.loads(gh("release", "list", "--limit", "20", "--json", "tagName,publishedAt")), kind, run["since"])
    if kind == "long":
        subprocess.run(["git", "pull", "-q", "--rebase", "--autostash"], cwd=ROOT, check=True)  # brings the dossier with title and description
        folder = ROOT / f"news_24h/dossiers/daily-{tag.removeprefix('bulletin-')}/production"
        pattern = ["--pattern", "*.mp4"]
    else:
        folder, pattern = ROOT / "shorts/output" / tag, []
    folder.mkdir(parents=True, exist_ok=True)
    gh("release", "download", tag, "--dir", str(folder), "--clobber", *pattern)
    return folder


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("what", nargs="?", choices=["all", "long", "short"], default="all")
    args.add_argument("--hours", choices=["12", "24"], default="12", help="news window of the long bulletin")
    args.add_argument("--redo", default="", help="id of a dossier to voice and render again")
    args.add_argument("--story", default="", help="a file in shorts/stories/")
    a = args.parse_args()
    if a.redo and a.what != "long" or a.story and a.what != "short":
        args.error("--redo goes with long, --story goes with short")
    inputs = {"long": {"hours": a.hours, "date": a.redo}, "short": {"story": a.story}}
    kinds, runs, bad = ["long", "short"] if a.what == "all" else [a.what], {}, 0
    for step in ("start", "finish"):  # both build at the same time, and one that fails does not stop the other
        for kind in kinds if step == "start" else list(runs):
            try:
                if step == "start":
                    runs[kind] = start(kind, inputs[kind])
                else:
                    print(f"{kind}: ready in {finish(kind, runs[kind], a.redo)}", flush=True)
            except (RuntimeError, subprocess.CalledProcessError) as e:
                bad += 1
                print(f"{kind}: {e}", file=sys.stderr, flush=True)
    return min(bad, 1)


if __name__ == "__main__":
    sys.exit(main())
