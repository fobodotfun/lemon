#!/bin/bash
# Removes Lemon from this Mac: its background services (server, sessions
# restore), its own tmux sessions (the Terminal's shell included), its tailnet
# address, the `lemon` command and the installed copy. "Match my phone's shape"
# is switched off and its helper removed. Also run by `lemon uninstall`.
#   --purge   also delete ~/.config/lemon (saved password, paired devices,
#             certificates, notification keys and every secret saved under
#             ~/.config/lemon/secrets) and the logs
#
# Left alone, because they are yours: files you received in ~/Lemon/Inbox,
# sessions you adopted from your own tmux, and the folder you installed from.
# An exception in the macOS firewall needs your Mac password to undo, so the
# command is printed, not run. Power settings set with install.sh --keep-awake
# are yours to keep or change: docs/always-on.md.
set -euo pipefail

AGENTS_DIR="$HOME/Library/LaunchAgents"
APP_DIR="$HOME/Library/Application Support/Lemon"
CONFIG_DIR="$HOME/.config/lemon"
LOG_DIR="$HOME/Library/Logs/Lemon"
PATH_MARK="# added by Lemon (lemon uninstall removes this line)"
FIREWALL=/usr/libexec/ApplicationFirewall/socketfilterfw

# The installed copy answers the questions below while it is still there
PYTHON="$(head -n 1 "$CONFIG_DIR/python" 2>/dev/null || true)"
[ -x "${PYTHON:-}" ] || PYTHON=/usr/bin/python3
server_py() { ( cd "$APP_DIR/server" 2>/dev/null && "$PYTHON" "$@" 2>/dev/null ) || true; }
LABEL_PREFIX="$(server_py common.py default label-prefix)"
LABEL_PREFIX="${LABEL_PREFIX:-com.lemon.}"
TMUX_SOCKET="$(server_py common.py default tmux-socket)"
TMUX_SOCKET="${TMUX_SOCKET:-lemon}"

# Before anything is removed: what only sudo can put back
FIREWALL_APP="$(server_py -c 'import firewall
app = firewall.server_app()
# Only an exception Lemon needed: never Apple-signed software, which has none
if app in firewall.listed_apps() and not firewall.is_signed(app, firewall.APPLE_REQUIREMENT):
    print(app)')"

if [ "$(server_py tailnet.py unpublish)" = true ]; then
    echo "removed the tailnet address"
fi

# Only the two agents Lemon writes (the server, and the one that reopens sessions at login):
# the label prefix is not ours alone, another program's agent may share it
for name in server sessions; do
    plist="$AGENTS_DIR/$LABEL_PREFIX$name.plist"
    [ -f "$plist" ] || continue
    launchctl bootout "gui/$(id -u)" "$plist" 2>/dev/null || true
    rm -f "$plist"
    echo "stopped $(basename "$plist" .plist)"
done

# "Match my phone's shape" (server/display.py): its helper ended with the server
# above, and the Mac's screen is its own again. Made sure of here, because a helper
# left alive would be the Mac left in a phone's shape
pkill -f "$APP_DIR/display/lemon-display" 2>/dev/null || true

TMUX="$(command -v tmux || true)"
for candidate in /opt/homebrew/bin/tmux /usr/local/bin/tmux; do
    if [ -z "$TMUX" ] && [ -x "$candidate" ]; then TMUX="$candidate"; fi
done
if [ -n "$TMUX" ] && "$TMUX" -L "$TMUX_SOCKET" list-sessions >/dev/null 2>&1; then
    "$TMUX" -L "$TMUX_SOCKET" kill-server
    echo "ended Lemon's sessions"
fi

# The `lemon` command: only links that point at our copy, and our own line in ~/.zprofile
for dir in "$HOME/.local/bin" /opt/homebrew/bin /usr/local/bin "$HOME/bin"; do
    if [ "$(readlink "$dir/lemon" 2>/dev/null || true)" = "$APP_DIR/bin/lemon" ]; then
        rm -f "$dir/lemon"
        echo "removed $dir/lemon"
    fi
done
if grep -qF "$PATH_MARK" "$HOME/.zprofile" 2>/dev/null; then
    grep -vF "$PATH_MARK" "$HOME/.zprofile" > "$HOME/.zprofile.lemon" || true
    mv "$HOME/.zprofile.lemon" "$HOME/.zprofile"
    echo "removed Lemon's line from ~/.zprofile"
fi

# Includes the terminal files (vendor/xterm) and the notifications venv. Apple's
# Python keeps its compiled copies of Lemon's modules in a cache folder of its own
rm -rf "$APP_DIR" "$HOME/Library/Caches/com.apple.python$APP_DIR"
echo "removed the installed copy"

# "Match my phone's shape" is switched off with Lemon gone, kept settings or not:
# a later install starts as every install does, never touching the display
rm -rf "$CONFIG_DIR/display.json" "$CONFIG_DIR/state/display"

if [ "${1:-}" = "--purge" ]; then
    rm -rf "$CONFIG_DIR" "$LOG_DIR"
    echo "deleted saved settings, pairings, certificates, saved secrets and logs"
else
    echo "kept $CONFIG_DIR (settings, pairings, saved secrets) and the logs; --purge deletes them"
fi

echo
echo "Lemon is uninstalled. Left for you to do, if they apply:"
if [ -n "$FIREWALL_APP" ]; then
    echo "  - Remove Lemon's firewall exception:  sudo $FIREWALL --remove \"$FIREWALL_APP\""
fi
if [ -d "$CONFIG_DIR/tls" ] || [ "${1:-}" = "--purge" ]; then
    echo "  - On each phone that installed Lemon's certificate: Settings > General > VPN & Device Management > remove \"Lemon\""
fi
echo "  - On each phone: delete the Lemon icon from the home screen"
echo "  - System Settings > Privacy & Security > Screen & System Audio Recording: switch off Python, if you switched it on for Lemon"
echo "Files you received are still in ~/Lemon/Inbox."
