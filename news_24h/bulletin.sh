#!/usr/bin/env bash
# One terminal command for a finished bulletin: builds it on free GitHub runners (scrape -> open-source desk ->
# Nepali neural voice -> 1080p render -> public release), waits, then pulls the dossier and downloads the MP4 here.
#   news_24h/bulletin.sh          12-hour edition (default; 02:30 run -> -am for 05:00, 14:30 run -> -pm for 17:00)
#   news_24h/bulletin.sh 24       24-hour bulletin
#   REDO=<id> news_24h/bulletin.sh   voice + render an already pushed dossier again (id like 2026-12-11-pm)
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
HOURS=${1:-12}
[[ $HOURS == 12 || $HOURS == 24 ]] || { echo "usage: $0 [12|24]" >&2; exit 2; }
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
gh workflow run daily-bulletin.yml --ref main -f hours="$HOURS" ${REDO:+-f date="$REDO"}
for _ in $(seq 30); do              # the dispatched run takes a few seconds to appear
  sleep 5
  RUN=$(gh run list --workflow daily-bulletin.yml --event workflow_dispatch --limit 5 --json databaseId,createdAt \
        --jq "[.[] | select(.createdAt >= \"$since\")] | last | .databaseId // empty")
  [[ -n $RUN ]] && break
done
[[ -n ${RUN:-} ]] || { echo "workflow run did not start" >&2; exit 1; }
echo "Building on GitHub: $(gh run view "$RUN" --json url --jq .url)  (about 1.5-2.5 h)"
gh run watch "$RUN" --exit-status --interval 120 >/dev/null || { gh run view "$RUN" --log-failed | tail -40; exit 1; }
git pull -q --rebase --autostash
TAG=${REDO:+bulletin-$REDO}         # a redo replaces the MP4 on its own, maybe older, release
TAG=${TAG:-$(gh release list --limit 1 --json tagName --jq '.[0].tagName')}
DIR="news_24h/dossiers/daily-${TAG#bulletin-}/production"
mkdir -p "$DIR"
gh release download "$TAG" --pattern '*.mp4' --dir "$DIR" --clobber
echo "Ready: $(ls "$DIR"/khullamunch_daily_*.mp4)"
echo "Title, description, thumbnail, checklist: $DIR/youtube_title.txt youtube_description.md thumbnail.png REVIEW.md"
