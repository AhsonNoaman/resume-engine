#!/usr/bin/env bash
# macOS: run apply/local.sh four times a day while the Mac is awake (launchd).
#   bash apply/install-local.sh           # install or update: CAPTCHA leftovers (needs_local) only
#   bash apply/install-local.sh all       # the Mac also takes the ready and check rows (the cloud's work)
#   bash apply/install-local.sh tap       # the Mac also fills Workday and other handed-over rows for your tap in Telegram
#   bash apply/install-local.sh all tap   # both
#   bash apply/install-local.sh remove    # stop and remove
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.jobsearch.apply"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$REPO/apply/logs"

EXTRA=""
for a in "$@"; do   # "all": the cloud's ready rows too; "tap": Workday and other handed-over rows, sent to Telegram for your tap
  if [ "$a" = "all" ]; then EXTRA="$EXTRA<string>--all</string>"; fi
  if [ "$a" = "tap" ]; then EXTRA="$EXTRA<string>--tap</string>"; fi
done
if [ "${1:-}" = "remove" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"; echo "removed $LABEL"; exit 0
fi

cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$REPO/apply/local.sh</string>$EXTRA</array>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>10</integer></dict>
    <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>40</integer></dict>
    <dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>10</integer></dict>
    <dict><key>Hour</key><integer>22</integer><key>Minute</key><integer>10</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$REPO/apply/logs/local.log</string>
  <key>StandardErrorPath</key><string>$REPO/apply/logs/local.log</string>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
</dict>
</plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL: runs $REPO/apply/local.sh at 08:10, 12:40, 18:10 and 22:10 (log: apply/logs/local.log)"
echo "run it now with: launchctl kickstart -k gui/$(id -u)/$LABEL"
