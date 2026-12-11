#!/usr/bin/env bash
# [INPUT]: invokes launchctl to unload ~/Library/LaunchAgents/com.local.vps-stock-watcher.plist
# [OUTPUT]: stops and removes the background 2-minute VPS stock polling service
# [POS]: shutdown helper for vps-stock-watcher
# [PROTOCOL]: Update this header on change, then check GEMINI.md

set -euo pipefail
PLIST="$HOME/Library/LaunchAgents/com.local.vps-stock-watcher.plist"
launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
echo "✅ VPS 补货后台监控已停止。"
