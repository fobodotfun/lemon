#!/bin/bash
# Lemon's tests: ./tests/run.sh [unittest options, e.g. -k pairing]
#
# Standard library only, and nothing here touches a real install: every test
# runs against a throwaway HOME under /tmp (its own config, its own server on
# free ports, its own tmux server), removed afterwards.
#
# The server needs websockify, which install.sh downloads. The tests use the
# installed copy when there is one, else fetch the pinned commit into
# tests/.cache (once; needs the internet). LEMON_TEST_PYTHON picks the Python
# (default: Apple's /usr/bin/python3, the oldest one Lemon supports).
#
# One test reads what push.py puts in a notification, and push.py needs the
# `cryptography` package: it runs on the installed Lemon's venv when there is
# one (or LEMON_TEST_PUSH_PYTHON), and is skipped otherwise.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=../vendor.lock
. "$REPO/vendor.lock"

PYTHON="${LEMON_TEST_PYTHON:-/usr/bin/python3}"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null || PYTHON="$(command -v python3)"

WEBSOCKIFY="${LEMON_WEBSOCKIFY:-$HOME/Library/Application Support/Lemon/vendor/websockify}"
if [ ! -d "$WEBSOCKIFY/websockify" ]; then
    WEBSOCKIFY="$REPO/tests/.cache/websockify"
    if [ ! -d "$WEBSOCKIFY/.git" ]; then
        echo "Fetching websockify (pinned) into tests/.cache..."
        git init -q "$WEBSOCKIFY"
        git -C "$WEBSOCKIFY" remote add origin "$WEBSOCKIFY_REPO"
        git -C "$WEBSOCKIFY" fetch -q --depth 1 origin "$WEBSOCKIFY_COMMIT"
    fi
    git -C "$WEBSOCKIFY" -c advice.detachedHead=false checkout -q "$WEBSOCKIFY_COMMIT"
fi

export LEMON_TEST_PUSH_PYTHON="${LEMON_TEST_PUSH_PYTHON:-$HOME/Library/Application Support/Lemon/venv/bin/python}"

cd "$REPO/tests"
# -B: no __pycache__ left in the working copy. -b: a test's own output only shows when it fails
LEMON_WEBSOCKIFY="$WEBSOCKIFY" exec "$PYTHON" -B -m unittest discover -b -s . -p 'test_*.py' "$@"
