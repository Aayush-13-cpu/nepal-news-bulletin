#!/usr/bin/env bash
# Kept for old habits and timers: the long bulletin alone. generate.py in the repository root does the work.
#   news_24h/bulletin.sh [12|24]     REDO=<id> news_24h/bulletin.sh
exec python3 "$(dirname -- "${BASH_SOURCE[0]}")/../generate.py" long --hours "${1:-12}" ${REDO:+--redo "$REDO"}
