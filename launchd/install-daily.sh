#!/bin/sh
# Install the daily job: share identical files, notify when space is low. It never deletes user files.
# The scripts are copied to ~/.devsweep/bin so that switching branches here cannot break the job.
# Usage: launchd/install-daily.sh          (install, or update after changing the scripts)
#        launchd/install-daily.sh remove   (uninstall)
set -eu

HERE=$(cd "$(dirname "$0")/.." && pwd)
LABEL=com.devsweep.daily
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
BIN="$HOME/.devsweep/bin"
UID_=$(id -u)

if [ "${1:-}" = "remove" ]; then
  launchctl bootout "gui/$UID_/$LABEL" 2>/dev/null || true
  rm -f "$DEST"
  echo "removed $LABEL (scripts and logs stay in ~/.devsweep)"
  exit 0
fi

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.devsweep/logs" "$BIN"
cp "$HERE/devsweep.py" "$HERE/dedupe.py" "$HERE/daily.py" "$BIN/"
sed -e "s|__HOME__|$HOME|g" "$HERE/launchd/$LABEL.plist" > "$DEST"
plutil -lint "$DEST"
launchctl bootout "gui/$UID_/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID_" "$DEST"
echo "installed $LABEL: every day 12:30, log in ~/.devsweep/logs/daily.log"
echo "run now:  launchctl kickstart gui/$UID_/$LABEL"
