# vps-stock-watcher - Zero-token stock poller for BandwagonHost, DMIT, and NovixLink limited plans

Python 3 stdlib + macOS launchd + GitHub Actions

<directory>
./ - Standalone watcher script, local macOS launch/stop helpers, and local runtime state (1 subdirectory: .github/)
.github/workflows/ - Cloud cron workflow running every 5 minutes on GitHub Actions
</directory>

<config>
watch_vps.py - Polls BandwagonHost cart pages (PID 156/157), NovixLink LA Cogent store page (LAX-BGP Lite), and public Telegram restock channels (dmitnews, bwh88, hostmonit, xbuding_vps); fires macOS notifications, SMTP emails (via env secrets or local email_config.json), optional Bark alerts, and trims watcher.log
.github/workflows/watch.yml - Runs watch_vps.py every 5 minutes on ubuntu-latest with actions/cache state persistence and encrypted SMTP Secrets
setup_email.sh - Interactive CLI to save local chmod-600 email_config.json and verify delivery
start_watcher.sh - One-line shell launcher for interactive foreground polling on macOS
stop_watcher.sh - Stops and unloads the macOS LaunchAgent background service
.gitignore - Excludes local email_config.json, state.json, and watcher.log from git
</config>

[PROTOCOL]: Update this header on change, then check GEMINI.md
