#!/usr/bin/env bash
# Daily Nepali news bulletin: scrape (24h) -> asset check -> news-desk agent -> full verify -> Kaggle render -> GitHub backup; gap audit always runs on exit.
set -euo pipefail
ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PROJECT_DIR=$(dirname -- "$ROOT_DIR")
HOURS=${HOURS:-24}
DATE=$(TZ=Asia/Kathmandu date +%Y-%m-%d)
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

CURRENT_STAGE=news_24h
python3 "$ROOT_DIR/scripts/news_24h.py" "$DOSSIER_DIR" --hours "$HOURS"   # re-execs into the project .venv

CURRENT_STAGE=asset_verify   # fail before spending agent time on a broken harvest
python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_assets "$DOSSIER_DIR"

CURRENT_STAGE=news_desk
(cd "$ROOT_DIR" && claude -p "Dossier: dossiers/daily-$DATE. Write DAILY_BRIEF_NE.md, production/narration_script_ne.txt and production/storyboard.json from facts/breaking_24h_segmented.json, then run the daily verifier until it passes." \
  --agent news-desk --permission-mode acceptEdits \
  --allowedTools "Read,Write,Edit,Glob,Grep,Bash(python3 ../scripts/verify_dossier.py:*),Bash(python3 ../scripts/audit_logger.py:*)")

CURRENT_STAGE=verifier
python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_news "$DOSSIER_DIR"

CURRENT_STAGE=commit
git -C "$PROJECT_DIR" add -- "news_24h/dossiers/daily-$DATE"
git -C "$PROJECT_DIR" commit -q -m "Bulletin dossier $DATE" -- "news_24h/dossiers/daily-$DATE"

CURRENT_STAGE=render   # Kaggle GPU: Parler-TTS voice + 1080p render; pull waits for the kernel and copies the MP4 into production/
"$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/kaggle_job.py" push "$DOSSIER_DIR"
"$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/kaggle_job.py" pull "$DOSSIER_DIR"
ls "$DOSSIER_DIR"/production/khullamunch_daily_*.mp4   # fails the stage if the kernel finished without a video

CURRENT_STAGE=package   # title, description with chapters and sources, thumbnail, REVIEW.md; upload stays manual
"$PROJECT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/package_youtube.py" "$DOSSIER_DIR"
git -C "$PROJECT_DIR" add -- "news_24h/dossiers/daily-$DATE"
git -C "$PROJECT_DIR" commit -q -m "YouTube package $DATE" -- "news_24h/dossiers/daily-$DATE" || true   # nothing new: not an error

CURRENT_STAGE=backup   # private GitHub repo, history only (MP4s and Kaggle work dirs are gitignored)
git -C "$PROJECT_DIR" push -q origin HEAD
echo "Daily bulletin rendered: $(ls "$DOSSIER_DIR"/production/khullamunch_daily_*.mp4)"
