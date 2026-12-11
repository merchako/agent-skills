#!/bin/bash
# Install the login-time session restore agent and the `reboot-restore` command.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
plist=~/Library/LaunchAgents/com.merc.session-restore.plist
mkdir -p ~/.local/bin ~/Library/LaunchAgents
ln -sf "$here/../scripts/reboot_restore.py" ~/.local/bin/reboot-restore
chmod +x "$here/../scripts/reboot_restore.py"
launchctl bootout "gui/$(id -u)" "$plist" 2>/dev/null || true
cp "$here/com.merc.session-restore.plist" "$plist"
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "Installed: ~/.local/bin/reboot-restore and $plist"
