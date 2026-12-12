#!/usr/bin/env bash
# Nepali news bulletin: scrape (HOURS=12 default, or 24) -> asset check -> news-desk agent -> full verify -> Kaggle render -> GitHub backup; gap audit always runs on exit.
# RENDER=github (.github/workflows/daily-bulletin.yml): stop after the dossier push; the workflow voices and renders it on CPU runners.
set -euo pipefail
ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PROJECT_DIR=$(dirname -- "$ROOT_DIR")
HOURS=${HOURS:-12}
# dossier id: 12 h editions are named for their broadcast (02:30 run -> YYYY-MM-DD-am for 05:00, 14:30 -> -pm for 17:00);
# 24 h bulletins for the broadcast morning (a 21:00 run makes tomorrow's)
if [[ $HOURS == 12 ]]; then EDITION=$(TZ=Asia/Kathmandu date -d '+3 hours' +%Y-%m-%d-%P); else EDITION=$(TZ=Asia/Kathmandu date -d '+8 hours' +%Y-%m-%d); fi
DATE=${DATE:-$EDITION}
DOSSIER_DIR="$ROOT_DIR/dossiers/daily-$DATE"
mkdir -p "$DOSSIER_DIR"/{documents,images,clips,facts,production} "$PROJECT_DIR/logs"
LOG_FILE="$PROJECT_DIR/logs/daily-${DATE}_$(date -u +%Y%m%dT%H%M%SZ)_$$.log"
exec > >(tee -a "$LOG_FILE") 2>&1

CURRENT_STAGE=setup
finish() {
  local status=$?
  trap - EXIT
  if (( status != 0 )); then
    python3 "$PROJECT_DIR/scripts/audit_logger.py" log "$DOSSIER_DIR" --stage "$CURRENT_STAGE" --type ERROR \
      --intended "Complete daily news stage" --actual "Stage exited with status $status; see $LOG_FILE" --fix "Inspect the log and rerun" || status=1
  fi
  python3 "$PROJECT_DIR/scripts/audit_logger.py" audit_run --mode daily_news "$DOSSIER_DIR" || status=1
  [[ -s "$DOSSIER_DIR/facts/error_and_gap_log.md" ]] && echo "Error and gap log: $DOSSIER_DIR/facts/error_and_gap_log.md"
  exit "$status"
}
trap finish EXIT
push_dossier() {   # main may have moved while the bulletin was building (2026-12-11-pm was lost to a rejected push)
  local branch; branch=$(git -C "$PROJECT_DIR" rev-parse --abbrev-ref HEAD)
  for _ in 1 2 3; do
    git -C "$PROJECT_DIR" pull -q --rebase --autostash origin "$branch" && git -C "$PROJECT_DIR" push -q origin HEAD && return 0
    git -C "$PROJECT_DIR" rebase --abort 2>/dev/null || true
    sleep 5
  done
  return 1
}

CURRENT_STAGE=news_24h
python3 "$ROOT_DIR/scripts/news_24h.py" "$DOSSIER_DIR" --hours "$HOURS"   # re-execs into the project .venv

CURRENT_STAGE=asset_verify   # fail before spending agent time on a broken harvest
python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_assets "$DOSSIER_DIR"

CURRENT_STAGE=news_desk
DESK=claude
if [[ -z ${USE_CLAUDE:-} ]] || ! (cd "$ROOT_DIR" && claude -p "Dossier: dossiers/daily-$DATE. Write DAILY_BRIEF_NE.md, production/narration_script_ne.txt and production/storyboard.json from facts/breaking_24h_segmented.json, then run the daily verifier until it passes." \
        --agent news-desk --permission-mode acceptEdits \
        --allowedTools "Read,Write,Edit,Glob,Grep,Bash(python3 ../scripts/verify_dossier.py:*),Bash(python3 ../scripts/audit_logger.py:*)") \
   || ! python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_news "$DOSSIER_DIR"; then
  # the Claude desk failed (usage limit, 2026-12-08) or left a failing script: the open-model desk writes it on Kaggle instead
  python3 "$PROJECT_DIR/scripts/audit_logger.py" log "$DOSSIER_DIR" --stage news_desk --type WARNING --intended "Write the bulletin with the Claude news desk" \
    --actual "Claude desk failed or its script failed verification; see $LOG_FILE" --fix "Fell back to desk_open.py (Gemma on Kaggle); rerun the Claude desk if its limit has reset"
  rm -f "$DOSSIER_DIR/production/storyboard.json" "$DOSSIER_DIR/production/narration_script_ne.txt" "$DOSSIER_DIR/DAILY_BRIEF_NE.md"
  CURRENT_STAGE=desk_open
  "$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/desk_open.py" plan "$DOSSIER_DIR"   # Kaggle then runs write,voice,render
  DESK=open
  if [[ ${RENDER:-kaggle} == github ]]; then   # no Kaggle: Gemma 4 26B-A4B (MoE, ~4B active) writes it on the runner's CPU
    CURRENT_STAGE=desk_open_write
    MODEL=$("$PROJECT_DIR/.venv/bin/python" -c 'import sys; from huggingface_hub import hf_hub_download; print(hf_hub_download(*sys.argv[1:]))' \
      "${OPEN_DESK_REPO:-unsloth/gemma-4-26b-a4b-it-GGUF}" "${OPEN_DESK_FILE:-gemma-4-26B-A4B-it-UD-IQ4_XS.gguf}")
    "$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/desk_open.py" write "$DOSSIER_DIR" --model "$MODEL"
    python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_news "$DOSSIER_DIR"
  fi
fi

CURRENT_STAGE=commit
git -C "$PROJECT_DIR" add -- "news_24h/dossiers/daily-$DATE"
git -C "$PROJECT_DIR" commit -q -m "Bulletin dossier $DATE" -- "news_24h/dossiers/daily-$DATE"
if [[ ${RENDER:-kaggle} == github ]]; then
  CURRENT_STAGE=backup
  push_dossier
  echo "Dossier pushed: daily-$DATE (voice and render run in the next workflow jobs)"
  exit 0
fi

CURRENT_STAGE=render   # Kaggle GPU: Parler-TTS voice + 1080p render; pull waits for the kernel and copies the MP4 into production/
"$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/kaggle_job.py" push "$DOSSIER_DIR"
"$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/kaggle_job.py" pull "$DOSSIER_DIR"
ls "$DOSSIER_DIR"/production/khullamunch_daily_*.mp4   # fails the stage if the kernel finished without a video
if [[ $DESK == open ]]; then
  CURRENT_STAGE=verifier   # the open desk's script came back from Kaggle with the video
  python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_news "$DOSSIER_DIR"
fi

CURRENT_STAGE=package   # title, description with chapters and sources, thumbnail, REVIEW.md; upload stays manual
"$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/package_youtube.py" "$DOSSIER_DIR"
git -C "$PROJECT_DIR" add -- "news_24h/dossiers/daily-$DATE"
git -C "$PROJECT_DIR" commit -q -m "YouTube package $DATE" -- "news_24h/dossiers/daily-$DATE" || true   # nothing new: not an error

CURRENT_STAGE=backup   # private GitHub repo, history only (MP4s and Kaggle work dirs are gitignored)
push_dossier
echo "Daily bulletin rendered: $(ls "$DOSSIER_DIR"/production/khullamunch_daily_*.mp4)"
