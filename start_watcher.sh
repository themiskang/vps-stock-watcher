#!/usr/bin/env bash
# [INPUT]: invokes watch_vps.py in the same directory using system python3
# [OUTPUT]: runs continuous 120-second stock polling with macOS notification and auto-open enabled
# [POS]: convenience launcher for vps-stock-watcher
# [PROTOCOL]: Update this header on change, then check GEMINI.md

set -euo pipefail
cd "$(dirname "$0")"
exec /opt/homebrew/bin/python3 watch_vps.py --interval 120 --auto-open
