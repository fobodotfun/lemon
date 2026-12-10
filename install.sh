#!/bin/bash
# Lemon installer (macOS). Run from your copy of Lemon:  ./install.sh
#
# With no options it asks a few questions and does the rest. Run it again any
# time (or `lemon update`): it keeps every choice made before, so options are
# only for changing something.
#
#   --network tailscale|local|both
#                     how the phone reaches this Mac. tailscale (the default
#                     when Tailscale is connected): works from anywhere, no
#                     certificate and no pairing for your own Tailscale login.
#                     local (the default otherwise): Lemon's own HTTPS, for a
#                     home network, NordVPN Meshnet, ZeroTier, WireGuard and
#                     the like; each phone is paired once with `lemon pair`.
#                     both: the two side by side.
#   --install-tailscale  with tailscale or both: install it with Homebrew if missing
#   --host NAME       another name or address phones may use for this Mac
#                     (e.g. its Meshnet or ZeroTier name); repeat for more.
#                     local and both only
#   --port N          local port for the server (default 6080)
#   --network-port N  HTTPS port for local and both (default 6443)
#   --auto-sign-in    store your Mac password (asked for here, never echoed) so
#                     your own devices connect to the screen without typing it
#   --python PATH     the Python that runs the server. A reinstall keeps the
#                     one it has. A first install takes Apple's /usr/bin/python3
#                     (its path never changes, and the firewall and macOS
#                     permissions keep recognising it), except with local or
#                     both when a newer Python is installed whose TLS library
#                     does post-quantum hybrid key exchange (Homebrew's, on
#                     OpenSSL 3.5 or newer): Lemon's own HTTPS then uses that.
#                     `system` forces Apple's; `auto` chooses again, as a first
#                     install would
#   --no-pair         do not show the pairing codes at the end (`lemon pair` later)
#
#   --keep-awake      also set this Mac to never sleep and to restart after a
#                     power cut (sudo pmset -a autorestart 1 womp 1 sleep 0), for
#                     a Mac mini that is left running. Without it nothing about
#                     power is changed; a person at a desktop Mac is asked once.
#                     docs/always-on.md has the details and how to undo it
#   --yes             ask nothing (for agents and scripts): missing tools are
#                     installed with Homebrew, and anything only a person can
#                     do is printed as the one command or the steps to take
#
# What it needs, and gets for you where it can: Apple's developer tools (git
# and python3), and ffmpeg and tmux from Homebrew. Lemon is copied to
# ~/Library/Application Support/Lemon and runs from there, so this folder can
# live anywhere. Everything runs as you. Your Mac password is asked for at most
# once, at the end, and only if something needs it (an exception in the macOS
# firewall when that is on, or --keep-awake): `lemon doctor --fix`.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$HOME/Library/Application Support/Lemon"
CONFIG_DIR="$HOME/.config/lemon"
LOG_DIR="$HOME/Library/Logs/Lemon"
SYSTEM_PYTHON=/usr/bin/python3
HOMEBREW_INSTALL='/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
# How long to wait for Apple's developer tools to finish installing
TOOLS_WAIT_S=1800
# Pinned versions of what is downloaded below
# shellcheck source=vendor.lock
. "$REPO/vendor.lock"

PORT=""
NETWORK_PORT=""
NETWORK=""
PYTHON=""
EXTRA_HOSTS=()
SHOULD_SAVE_PASSWORD=0
SHOULD_PAIR=1
SHOULD_INSTALL_TAILSCALE=0
IS_INTERACTIVE=1
SHOULD_KEEP_AWAKE=0

die() { echo "lemon: $*" >&2; exit 1; }
warn() { echo "lemon: $*" >&2; }
say() { printf '\n==> %s\n' "$*"; }
# wait_until TRIES COMMAND...: retry COMMAND once a second; fails if it never succeeds
wait_until() {
    local tries="$1"; shift
    for _ in $(seq "$tries"); do
        if "$@" >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    return 1
}
saved() { head -n 1 "$CONFIG_DIR/$1" 2>/dev/null || true; }
# needs_value OPTION [VALUE...]: an option given without its value ends with what is missing, not a bare exit
needs_value() { [ $# -ge 2 ] || die "$1 needs a value (./install.sh --help)"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --auto-sign-in) SHOULD_SAVE_PASSWORD=1; shift ;;
        --port) needs_value "$@"; PORT="${2:-}"; shift 2 ;;
        --network) needs_value "$@"; NETWORK="${2:-}"; shift 2 ;;
        --network-port) needs_value "$@"; NETWORK_PORT="${2:-}"; shift 2 ;;
        --host) needs_value "$@"; EXTRA_HOSTS+=("${2:-}"); shift 2 ;;
        --python) needs_value "$@"; PYTHON="${2:-}"; shift 2 ;;
        --no-pair) SHOULD_PAIR=0; shift ;;
        --keep-awake) SHOULD_KEEP_AWAKE=1; shift ;;
        --install-tailscale) SHOULD_INSTALL_TAILSCALE=1; shift ;;
        --yes) IS_INTERACTIVE=0; shift ;;
        -h|--help) sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option $1 (try --help)" ;;
    esac
done

[ "$(uname)" = "Darwin" ] || die "Lemon's server runs on macOS only"
# Questions only for a person at a terminal; agents pass flags (and --yes)
IS_AT_TERMINAL=0
if [ -t 0 ] && [ -t 1 ]; then IS_AT_TERMINAL=1; else IS_INTERACTIVE=0; fi

# ask QUESTION DEFAULT(y|n): 0 for yes
ask() {
    local answer hint="[y/N]"
    [ "$2" = y ] && hint="[Y/n]"
    printf '%s %s ' "$1" "$hint"
    read -r answer
    case "${answer:-$2}" in [yY]*) return 0 ;; *) return 1 ;; esac
}
# agree QUESTION: a person is asked (default yes); with --yes the answer is yes
agree() { [ "$IS_INTERACTIVE" = 0 ] || ask "$1" y; }

find_tailscale() {
    if command -v tailscale >/dev/null 2>&1; then
        command -v tailscale
    elif [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
        echo /Applications/Tailscale.app/Contents/MacOS/Tailscale
    fi
}
# Homebrew is often not on the PATH of the shell an agent runs
find_brew() {
    local candidate
    for candidate in "$(command -v brew 2>/dev/null || true)" /opt/homebrew/bin/brew /usr/local/bin/brew; do
        if [ -n "$candidate" ] && [ -x "$candidate" ]; then echo "$candidate"; return; fi
    done
}
is_usable_python() {
    "$1" -c 'import sys, ssl; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}

say "Checking what Lemon needs"

# 1. Apple's developer tools: git, and the python3 Lemon runs on. Without them
#    /usr/bin/git and /usr/bin/python3 are stubs that only pop up an installer.
if ! xcode-select -p >/dev/null 2>&1; then
    echo "Apple's developer tools (git, python3) are not installed yet."
    # Opens Apple's own installer window; it needs a click on the Mac, no password
    xcode-select --install >/dev/null 2>&1 || true
    echo "A window on the Mac offers to install them: click Install and let it finish (a few minutes)."
    if [ "$IS_INTERACTIVE" = 1 ]; then
        echo "Waiting for it..."
        wait_until "$TOOLS_WAIT_S" xcode-select -p || die "the developer tools did not finish installing; run this again once they have"
    else
        die "run this again once that has finished (or first run: xcode-select --install)"
    fi
fi
command -v git >/dev/null 2>&1 || die "git not found (xcode-select --install)"

# 2. The Python for the server. A reinstall keeps the one chosen before; a
#    first install takes Apple's, whose path never changes (firewall.py says
#    why). Step 5 may still swap it, once it is known how phones get in
[ "$PYTHON" = system ] && PYTHON="$SYSTEM_PYTHON"
PYTHON_REASON="asked for with --python"
if [ "$PYTHON" = auto ]; then
    PYTHON=""
elif [ -z "$PYTHON" ]; then
    PYTHON="$(saved python)"
    PYTHON_REASON="kept from the last install; --python changes it"
    if [ -n "$PYTHON" ] && ! is_usable_python "$PYTHON"; then
        warn "the Python used before ($PYTHON) is gone or too old; choosing again"
        PYTHON=""
    fi
fi
SHOULD_CHOOSE_PYTHON=0
if [ -z "$PYTHON" ]; then
    SHOULD_CHOOSE_PYTHON=1
    PYTHON_REASON="Apple's: its path never changes, so macOS keeps recognising it"
    for candidate in "$SYSTEM_PYTHON" "$(command -v python3 || true)"; do
        if [ -n "$candidate" ] && is_usable_python "$candidate"; then PYTHON="$candidate"; break; fi
    done
    [ "$PYTHON" = "$SYSTEM_PYTHON" ] || PYTHON_REASON="the python3 on your PATH: Apple's is missing or too old"
fi
[ -n "$PYTHON" ] || die "no python3 (3.9 or newer) found. Apple's comes with the developer tools: xcode-select --install"
is_usable_python "$PYTHON" || die "$PYTHON is not a working Python 3.9 or newer"
# Lemon's own Python modules, from this copy (before the install) or the installed one
repo_py() { ( cd "$REPO/server" && "$PYTHON" "$@" ); }
server_py() { ( cd "$APP_DIR/server" && "$PYTHON" "$@" ); }
LABEL_PREFIX="$(repo_py common.py default label-prefix)"
SERVER_LABEL="${LABEL_PREFIX}server"
# A sandboxed second install for testing (CONTRIBUTING.md) must not put its command on your PATH
IS_SANDBOX=0
[ -z "${LEMON_LABEL_PREFIX:-}" ] || IS_SANDBOX=1

# 3. What a reinstall keeps: ports and network (options change them)
# first_free_port N: N, or the next port up that nothing listens on yet
first_free_port() {
    local port="$1"
    while nc -z -w1 127.0.0.1 "$port" >/dev/null 2>&1; do port=$((port + 1)); done
    echo "$port"
}
[ -n "$PORT" ] || PORT="$(saved port)"
# A first install steps past a default port something else already uses
[ -n "$PORT" ] || PORT="$(first_free_port "$(repo_py common.py default port)")"
SAVED_LISTEN="$(saved network-listen)"
[ -n "$NETWORK_PORT" ] || NETWORK_PORT="${SAVED_LISTEN##*:}"
[ -n "$NETWORK_PORT" ] || NETWORK_PORT="$(first_free_port "$(repo_py common.py default network-port)")"
case "$PORT$NETWORK_PORT" in *[!0-9]*) die "--port and --network-port want a number" ;; esac

# 4. ffmpeg (smooth video) and tmux (sessions, and a Terminal that survives a
#    dropped connection), from Homebrew. Lemon runs without either, with less.
BREW="$(find_brew)"
# On the PATH, or in Homebrew's folder (which an agent's shell may not have on its PATH)
is_installed() { command -v "$1" >/dev/null 2>&1 || { [ -n "$BREW" ] && [ -x "$(dirname "$BREW")/$1" ]; }; }
MISSING=""
for tool in ffmpeg tmux; do
    is_installed "$tool" || MISSING="$MISSING $tool"
done
if [ -n "$MISSING" ]; then
    echo "Not installed yet:$MISSING (ffmpeg: smooth video; tmux: sessions and a Terminal that survives a dropped connection)"
    if [ -z "$BREW" ] && [ "$IS_INTERACTIVE" = 1 ] && ask "Homebrew installs them, and is missing too. Install Homebrew now? (its own installer asks for your Mac password)" y; then
        eval "$HOMEBREW_INSTALL"
        BREW="$(find_brew)"
    fi
    if [ -z "$BREW" ]; then
        warn "Homebrew is not installed, so Lemon cannot get$MISSING for you. Lemon will run without (slower picture, no sessions)."
        warn "To add them: install Homebrew (it asks for your Mac password), then run this again:"
        warn "  $HOMEBREW_INSTALL"
    elif agree "Install$MISSING with Homebrew now?"; then
        # shellcheck disable=SC2086
        "$BREW" install $MISSING || warn "Homebrew could not install$MISSING; Lemon will run without. Try: brew install$MISSING"
    fi
fi
# launchd starts jobs with a bare PATH; give them Homebrew's and the system's
BREW_BIN="$( [ -z "$BREW" ] || dirname "$BREW" )"
# Pythons newer than Apple's, when there are any: Homebrew's, and the first on the PATH
NEWER_PYTHONS=("${BREW_BIN:-/nonexistent}/python3" "$(command -v python3 || true)")
JOB_PATH="${BREW_BIN:+$BREW_BIN:}/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
for tool in ffmpeg tmux; do
    # Found somewhere else (MacPorts, a hand build): the services must find it too
    found="$(command -v "$tool" 2>/dev/null || true)"
    case ":$JOB_PATH:" in *":$(dirname "${found:-/usr/bin/x}"):"*) ;; *) JOB_PATH="$(dirname "$found"):$JOB_PATH" ;; esac
done
export LEMON_JOB_PATH="$JOB_PATH"

# 5. How the phone reaches this Mac
TAILSCALE="$(find_tailscale)"
is_tailscale_up() { [ -n "$TAILSCALE" ] && "$TAILSCALE" status >/dev/null 2>&1; }
if [ -z "$NETWORK" ]; then
    NETWORK="$(saved network)"
    [ -z "$NETWORK" ] || echo "Keeping the network chosen last time ($NETWORK); change it with --network"
fi
if [ -z "$NETWORK" ] && [ "$IS_INTERACTIVE" = 1 ]; then
    echo
    echo "How will your phone reach this Mac?"
    if is_tailscale_up; then
        echo "  1) Tailscale (recommended, it is already running here): works from anywhere, nothing to set up on the phone"
    else
        echo "  1) Tailscale: works from anywhere; needs the free Tailscale app on the Mac and the phone, same account"
    fi
    echo "  2) No Tailscale: your home Wi-Fi, or another VPN (NordVPN Meshnet, ZeroTier, WireGuard...)."
    echo "     The phone installs a certificate once."
    echo "  3) Both"
    printf 'Choose 1, 2 or 3 [%s]: ' "$(is_tailscale_up && echo 1 || echo 2)"
    read -r choice
    case "$choice" in 1|[tT]*) NETWORK=tailscale ;; 2|[lL]*) NETWORK=local ;; 3|[bB]*) NETWORK=both ;; esac
fi
if [ -z "$NETWORK" ]; then
    if is_tailscale_up; then NETWORK=tailscale; else NETWORK=local; fi
fi
case "$NETWORK" in tailscale|local|both) ;; *) die "--network is tailscale, local or both" ;; esac
uses_tailscale() { [ "$NETWORK" = tailscale ] || [ "$NETWORK" = both ]; }
uses_local() { [ "$NETWORK" = local ] || [ "$NETWORK" = both ]; }
if uses_tailscale && [ -z "$TAILSCALE" ]; then
    if [ "$SHOULD_INSTALL_TAILSCALE" = 0 ] && [ "$IS_INTERACTIVE" = 1 ] && [ -n "$BREW" ] && ask "Tailscale is not installed. Install it now with Homebrew?" y; then
        SHOULD_INSTALL_TAILSCALE=1
    fi
    if [ "$SHOULD_INSTALL_TAILSCALE" = 1 ]; then
        [ -n "$BREW" ] || die "Homebrew is needed to install Tailscale (https://brew.sh), or get it from https://tailscale.com/download"
        "$BREW" install --cask tailscale-app
        open -a Tailscale || true
        TAILSCALE="$(find_tailscale)"
    fi
    [ -n "$TAILSCALE" ] || die "Tailscale not found: run again with --install-tailscale, get it from https://tailscale.com/download, or use --network local"
fi
if uses_tailscale && ! is_tailscale_up; then
    echo "Tailscale is installed but not signed in. Sign in with the Tailscale icon in the menu bar"
    echo "(and install Tailscale on your phone with the same account)."
    if [ "$IS_INTERACTIVE" = 1 ]; then
        open -a Tailscale 2>/dev/null || true
        echo "Waiting until it is connected... (Ctrl-C to stop; --network local works without Tailscale)"
        wait_until 600 is_tailscale_up || die "Tailscale is still not connected; sign in, then run this again"
    else
        die "sign in to Tailscale on the Mac, then run this again (or use --network local)"
    fi
fi
if uses_local; then
    [ -x /usr/bin/openssl ] || die "/usr/bin/openssl is missing (it ships with macOS)"
elif [ ${#EXTRA_HOSTS[@]} -gt 0 ]; then
    die "--host is for --network local or both"
fi
echo "Network: $NETWORK"
# Lemon's own HTTPS runs on the server's Python, so its TLS library decides the
# key exchange (with Tailscale alone, Tailscale's does). Measured with a handshake
has_hybrid() { ( cd "$REPO/server" && "$1" tls.py has-hybrid ); }
PYTHON_NOTE=""
if uses_local; then
    if [ "$SHOULD_CHOOSE_PYTHON" = 1 ]; then
        for candidate in "${NEWER_PYTHONS[@]}"; do
            if [ -x "$candidate" ] && is_usable_python "$candidate" && has_hybrid "$candidate"; then
                PYTHON="$candidate"
                PYTHON_REASON="its TLS library gives Lemon's own HTTPS post-quantum hybrid key exchange"
                [ "$PYTHON" = "$SYSTEM_PYTHON" ] || PYTHON_NOTE="If the macOS firewall is on, it needs an exception for this Python: your Mac password, once, at the end. --python system avoids that."
                break
            fi
        done
    fi
    [ -n "$PYTHON_NOTE" ] || has_hybrid "$PYTHON" || PYTHON_NOTE="Its TLS library has no post-quantum hybrid key exchange for Lemon's own HTTPS. To get it: brew install python, then run this again with --python auto"
fi
echo "Python: $PYTHON ($PYTHON_REASON)"
[ -z "$PYTHON_NOTE" ] || echo "  $PYTHON_NOTE"

# 6. A desktop Mac that would sleep, or stay off after a power cut, stops
#    answering the phone. Asked here, applied at the end with the one password prompt
if [ "$SHOULD_KEEP_AWAKE" = 0 ] && [ "$IS_INTERACTIVE" = 1 ] \
    && repo_py -c 'import doctor, sys; sys.exit(0 if doctor.should_offer_keep_awake() else 1)' \
    && ask "Keep this Mac awake and restart it after a power cut? (recommended for a Mac mini; needs your Mac password once, at the end)" y; then
    SHOULD_KEEP_AWAKE=1
fi

# One exact commit of a repository, without its history (seconds instead of minutes)
fetch_pinned() {
    local url="$1" commit="$2" dest="$3"
    if [ ! -d "$dest/.git" ]; then
        git init -q "$dest"
        git -C "$dest" remote add origin "$url"
    fi
    # Already there (every reinstall): no need for the network
    if ! git -C "$dest" cat-file -e "$commit^{commit}" 2>/dev/null; then
        git -C "$dest" fetch -q --depth 1 origin "$commit"
    fi
    git -C "$dest" -c advice.detachedHead=false checkout -q "$commit"
}

say "Installing into $APP_DIR"
mkdir -p "$APP_DIR/vendor"
for part in web server bin; do
    rsync -a --delete --exclude core --exclude vendor --exclude xterm --exclude __pycache__ "$REPO/$part/" "$APP_DIR/$part/"
done
# So `lemon uninstall` works even after this folder is gone
cp "$REPO/uninstall.sh" "$APP_DIR/uninstall.sh"
# The command runs on the server's python, whatever python3 comes first on a PATH
case "$PYTHON" in
    *[[:space:]\|]*) die "the Python at '$PYTHON' has a space or a | in its path, which a script's first line cannot hold; pick another with --python" ;;
esac
sed -i '' "1s|.*|#!$PYTHON|" "$APP_DIR/bin/lemon"
LEMON="$APP_DIR/bin/lemon"

say "Fetching noVNC and websockify (pinned versions)"
fetch_pinned "$NOVNC_REPO" "$NOVNC_COMMIT" "$APP_DIR/vendor/noVNC" || die "could not download noVNC (is the Mac online?)"
fetch_pinned "$WEBSOCKIFY_REPO" "$WEBSOCKIFY_COMMIT" "$APP_DIR/vendor/websockify" || die "could not download websockify (is the Mac online?)"

# The web app imports noVNC's core from ./core, which in turn imports ./vendor (pako)
ln -sfn ../vendor/noVNC/core "$APP_DIR/web/core"
ln -sfn ../vendor/noVNC/vendor "$APP_DIR/web/vendor"

# Download one npm tarball, refuse it unless the checksum matches, and copy the
# listed files (package/path:name ...) out of it into vendor/xterm
fetch_npm_files() {
    local tarball="$1" sha256="$2"; shift 2
    local tmp entry
    tmp="$(mktemp -d)"
    curl -fsSL -o "$tmp/pkg.tgz" "$NPM_REGISTRY/$tarball" || { rm -rf "$tmp"; return 1; }
    if [ "$(shasum -a 256 "$tmp/pkg.tgz" | cut -d' ' -f1)" != "$sha256" ]; then
        warn "checksum mismatch for $tarball, not installing it"
        rm -rf "$tmp"
        return 1
    fi
    for entry in "$@"; do
        tar -xzf "$tmp/pkg.tgz" -O "package/${entry%%:*}" > "$tmp/${entry##*:}" || { rm -rf "$tmp"; return 1; }
        mv "$tmp/${entry##*:}" "$APP_DIR/vendor/xterm/${entry##*:}"
    done
    rm -rf "$tmp"
}

mkdir -p "$APP_DIR/vendor/xterm"
# The versions are pinned, so files fetched for the same pins are still right
XTERM_PINS="$XTERM_SHA256 $XTERM_FIT_SHA256"
if [ "$(cat "$APP_DIR/vendor/xterm/.pins" 2>/dev/null || true)" != "$XTERM_PINS" ]; then
    say "Fetching xterm.js for the Terminal tab (pinned, checksummed)"
    if fetch_npm_files "$XTERM_TARBALL" "$XTERM_SHA256" lib/xterm.js:xterm.js css/xterm.css:xterm.css LICENSE:LICENSE \
        && fetch_npm_files "$XTERM_FIT_TARBALL" "$XTERM_FIT_SHA256" lib/addon-fit.js:addon-fit.js; then
        printf '%s\n' "$XTERM_PINS" > "$APP_DIR/vendor/xterm/.pins"
    else
        warn "could not fetch xterm.js; everything except the Terminal tab will work. Run this again later."
    fi
fi
[ ! -f "$APP_DIR/vendor/xterm/.pins" ] || ln -sfn ../vendor/xterm "$APP_DIR/web/xterm"

say "Setting up $CONFIG_DIR"
mkdir -p "$CONFIG_DIR" "$LOG_DIR"
chmod 700 "$CONFIG_DIR"
# Every config file below is private to you
umask 077
printf '%s\n' "$PORT" > "$CONFIG_DIR/port"
printf '%s\n' "$NETWORK" > "$CONFIG_DIR/network"
# For `lemon update`: where this copy lives
printf '%s\n' "$REPO" > "$CONFIG_DIR/source"
# For a LaunchAgent written later (`lemon doctor --fix`): the same python and PATH
printf '%s\n' "$PYTHON" > "$CONFIG_DIR/python"
printf '%s\n' "$JOB_PATH" > "$CONFIG_DIR/job-path"
if uses_tailscale; then
    OWNER_LOGIN="$(server_py tailnet.py login)" || die "could not read your Tailscale login"
    printf '%s\n' "$OWNER_LOGIN" > "$CONFIG_DIR/allowed-login"
    echo "Your Tailscale account gets in without pairing: $OWNER_LOGIN"
else
    rm -f "$CONFIG_DIR/allowed-login"
fi
if ! uses_local; then
    # Tailscale only: no listener on the network
    rm -f "$CONFIG_DIR/network-listen"
else
    printf '0.0.0.0:%s\n' "$NETWORK_PORT" > "$CONFIG_DIR/network-listen"
    for host in ${EXTRA_HOSTS[@]+"${EXTRA_HOSTS[@]}"}; do
        grep -qxF "$host" "$CONFIG_DIR/hosts" 2>/dev/null || printf '%s\n' "$host" >> "$CONFIG_DIR/hosts"
    done
    say "Making Lemon's HTTPS certificate (its own small authority, kept in $CONFIG_DIR/tls)"
    # A name added with --host only fits a certificate authority made with it. While no
    # phone is paired, nobody trusts the old one yet, so it is simply made again
    server_py -c 'import auth, tls
if tls.ca_exists() and tls.uncovered_dns() and not auth.list_devices():
    tls.make_ca()
tls.ensure_certs()' || die "could not make the certificate"
fi
# The token the `lemon` command shows the server to prove it runs on this Mac
server_py -c 'import common; common.load_cli_token(should_create=True)'

say "Setting up notifications (Web Push)"
# Its own venv, so the one extra package never touches your Python, built on the
# newest Python around (the package needs a recent one). Optional: without it
# Lemon works the same, minus the "a request is waiting" push.
VENV_PYTHON="$PYTHON"
for candidate in "${NEWER_PYTHONS[@]}"; do
    if [ -x "$candidate" ] && is_usable_python "$candidate"; then VENV_PYTHON="$candidate"; break; fi
done
if "$VENV_PYTHON" -m venv "$APP_DIR/venv" >/dev/null 2>&1 \
    && "$APP_DIR/venv/bin/python" -m pip install --quiet --disable-pip-version-check --no-cache-dir --only-binary :all: -r "$APP_DIR/server/requirements-push.txt" \
    && "$APP_DIR/venv/bin/python" "$APP_DIR/server/push.py" init; then
    echo "Notifications are ready; switch them on in the app's Settings."
else
    rm -rf "$APP_DIR/venv"
    warn "could not set up notifications (needs the internet once). Lemon works without them; run this again to retry."
fi

if [ "$SHOULD_SAVE_PASSWORD" = 1 ]; then
    [ "$IS_AT_TERMINAL" = 1 ] || die "--auto-sign-in asks for your Mac password, so it needs a terminal"
    printf 'Mac password for %s (stored in %s/password, readable only by you): ' "$USER" "$CONFIG_DIR"
    read -r -s MAC_PASSWORD
    echo
    [ -n "$MAC_PASSWORD" ] || die "empty password, nothing saved"
    ( umask 077; printf '%s\n' "$MAC_PASSWORD" > "$CONFIG_DIR/password" )
    unset MAC_PASSWORD
fi

# LaunchAgents are written by one module (server/launchd.py)
write_agent() { local label="$1"; shift; "$PYTHON" "$APP_DIR/server/launchd.py" write "$label" -- "$@"; }
# Put `lemon` on the PATH: a folder that is already on it and writable, without
# replacing anything that is not ours. Failing that, ~/.local/bin, plus one
# marked line in ~/.zprofile that puts it on the PATH (uninstall removes it).
PATH_MARK="# added by Lemon (lemon uninstall removes this line)"
link_cli() {
    local dir existing
    if [ "$IS_SANDBOX" = 1 ]; then
        CLI_NOTE="Sandboxed install: its command is  \"$LEMON\""
        return
    fi
    for dir in "$HOME/.local/bin" "$BREW_BIN" "$HOME/bin" /usr/local/bin; do
        [ -n "$dir" ] || continue
        case ":$PATH:" in *":$dir:"*) ;; *) continue ;; esac
        [ -d "$dir" ] && [ -w "$dir" ] || continue
        existing="$(readlink "$dir/lemon" 2>/dev/null || true)"
        if [ -e "$dir/lemon" ] && [ "$existing" != "$LEMON" ]; then continue; fi
        [ "$existing" = "$LEMON" ] || ln -sfn "$LEMON" "$dir/lemon"
        CLI_NOTE="The lemon command is installed: $dir/lemon"
        return
    done
    mkdir -p "$HOME/.local/bin"
    ln -sfn "$LEMON" "$HOME/.local/bin/lemon"
    grep -qF "$PATH_MARK" "$HOME/.zprofile" 2>/dev/null || printf '\nexport PATH="$HOME/.local/bin:$PATH"  %s\n' "$PATH_MARK" >> "$HOME/.zprofile"
    CLI_NOTE="The lemon command is installed: $HOME/.local/bin/lemon (open a new Terminal window to use it)"
}
link_cli

say "Starting the Lemon server"
write_agent "$SERVER_LABEL" "$PYTHON" "$APP_DIR/server/serve.py"
wait_until 15 curl -fs -o /dev/null "http://127.0.0.1:$PORT/" || die "the server did not start; see $LOG_DIR/$SERVER_LABEL.log"

APP_URL=""
LOCAL_URL=""
if uses_local; then
    wait_until 10 nc -z -w2 127.0.0.1 "$NETWORK_PORT" || die "the HTTPS listener did not start; see $LOG_DIR/$SERVER_LABEL.log"
    LOCAL_URL="https://$(server_py -c 'import tls; print(tls.default_pairing_name())'):$NETWORK_PORT/"
    APP_URL="$LOCAL_URL"
fi
if uses_tailscale; then
    say "Publishing to your tailnet (not the internet)"
    # With both, the Tailscale address is the main one: no pairing for your own login
    if TAILNET_URL="$(server_py tailnet.py publish)"; then
        APP_URL="$TAILNET_URL"
    elif [ -z "$APP_URL" ]; then
        APP_URL="not published yet (see above; then: lemon doctor --fix)"
    fi
fi
# So `lemon url` can print it later
printf '%s\n' "$APP_URL" > "$CONFIG_DIR/url"

# Sessions come back after a restart: a job at login reopens them (needs tmux)
server_py sessions.py ensure-agent || warn "sessions will not reopen after a restart yet; later: lemon doctor --fix"

say "Checking everything (lemon doctor)"
# Fixes what it can: one password prompt for all that needs it, and the right
# System Settings pane for what only a person can switch on. In a terminal it
# waits for that; for an agent it prints the steps and carries on.
DOCTOR_OPTIONS=(--fix)
[ "$IS_AT_TERMINAL" = 0 ] || DOCTOR_OPTIONS+=(--wait)
[ "$SHOULD_KEEP_AWAKE" = 0 ] || DOCTOR_OPTIONS+=(--keep-awake)
"$LEMON" doctor "${DOCTOR_OPTIONS[@]}" || true

echo
echo "Lemon is running:  $APP_URL"
echo
if uses_tailscale; then
    echo "On your phone (Tailscale app on, same account): open that address in Safari,"
    echo "add Lemon to the Home Screen as the page shows, and open it from the icon."
    echo "No certificate, no pairing."
fi
if uses_local; then
    if uses_tailscale; then
        echo
        echo "Without Tailscale: $LOCAL_URL"
    fi
    echo "On a phone on the same Wi-Fi, or on a VPN that reaches this Mac:  lemon pair"
    echo "It shows one QR code (add --window to see it as a picture on this Mac's screen)."
    echo "Its page installs this Mac's certificate on the phone (once per phone), then"
    echo "opens Lemon, which shows how to add it to the Home Screen. Opened from the icon,"
    echo "it is paired."
fi
cat <<DONE

$CLI_NOTE
  lemon doctor                         check everything; --fix repairs what it can
  lemon pair                           pair a phone
  lemon session new NAME --claude      an agent session that survives restarts
  lemon secret ask NAME --into .env    ask the phone for a secret
  lemon update                         get the newest Lemon
  lemon --help                         everything else
DONE

if [ "$SHOULD_PAIR" = 1 ]; then
    if uses_tailscale; then
        # Your Tailscale login needs no pairing: the address is all the phone needs
        "$LEMON" url --qr || true
    elif [ "$IS_AT_TERMINAL" = 1 ]; then
        say "Pairing your phone (Ctrl-C to do it later with: lemon pair)"
        "$LEMON" pair || true
    else
        echo
        echo "Next: run  lemon pair  and show its QR codes to the person with the phone."
    fi
fi
