"""
Paths, limits and small file helpers shared by the server and the `lemon` CLI.

Standard library only: the CLI imports this from a plain shell.
"""
import base64
import contextlib
import fcntl
import hmac
import json
import os
import pwd
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time

# The defaults install.sh offers; it reads them from here (`common.py default NAME`)
DEFAULT_PORT = 6080
DEFAULT_NETWORK_PORT = 6443
LISTEN_HOST = '127.0.0.1'
# Names a program on this Mac uses for the localhost listener
LOCALHOST_NAMES = ('127.0.0.1', 'localhost', '::1')
# Lemon's own HTTPS listener, for networks other than Tailscale (see tls.py);
# its port is chosen by install.sh and written to NETWORK_LISTEN_FILE
DEFAULT_NETWORK_HOST = '0.0.0.0'
# Plain HTTP, open only while `lemon pair` runs: hands the phone the certificate
DEFAULT_SETUP_PORT = 6444

# Overridable so a second, throwaway instance can run beside the real one
CONFIG_DIR = os.path.expanduser(os.environ.get('LEMON_CONFIG_DIR') or '~/.config/lemon')
ALLOWED_LOGIN_FILE = os.path.join(CONFIG_DIR, 'allowed-login')
PASSWORD_FILE = os.path.join(CONFIG_DIR, 'password')
PORT_FILE = os.path.join(CONFIG_DIR, 'port')
URL_FILE = os.path.join(CONFIG_DIR, 'url')
# How phones reach this Mac: 'tailscale', 'local' or 'both' (written by install.sh)
NETWORK_FILE = os.path.join(CONFIG_DIR, 'network')
# host:port of the HTTPS listener; no file means no listener (Tailscale only)
NETWORK_LISTEN_FILE = os.path.join(CONFIG_DIR, 'network-listen')
# Extra names the phone may use for this Mac (a mesh VPN's DNS name), one per line
HOSTS_FILE = os.path.join(CONFIG_DIR, 'hosts')
CLI_TOKEN_FILE = os.path.join(CONFIG_DIR, 'cli-token')
# The secret path prefix `tailscale serve` proxies to: only requests that
# arrive under it came through Tailscale (see auth.py)
SERVE_DOOR_FILE = os.path.join(CONFIG_DIR, 'serve-door')
SERVE_DOOR_BYTES = 24
# Where Lemon was installed from (a git checkout, for `lemon update`)
SOURCE_FILE = os.path.join(CONFIG_DIR, 'source')
SECRETS_DIR = os.path.join(CONFIG_DIR, 'secrets')
VAPID_PRIVATE_FILE = os.path.join(CONFIG_DIR, 'vapid-private.pem')
VAPID_PUBLIC_FILE = os.path.join(CONFIG_DIR, 'vapid-public')
PUSH_CONTACT_FILE = os.path.join(CONFIG_DIR, 'push-contact')
STATE_DIR = os.path.join(CONFIG_DIR, 'state')
SESSIONS_FILE = os.path.join(CONFIG_DIR, 'sessions.json')
# What install.sh found, so a LaunchAgent written later (sessions.py, `lemon doctor --fix`)
# gets the same python and PATH as the server
PYTHON_FILE = os.path.join(CONFIG_DIR, 'python')
JOB_PATH_FILE = os.path.join(CONFIG_DIR, 'job-path')
APP_DIR = os.path.expanduser('~/Library/Application Support/Lemon')
LAUNCH_AGENTS_DIR = os.path.expanduser('~/Library/LaunchAgents')
# Both overridable (with HOME) so a sandboxed second install can run beside
# the real one without touching its services or sessions: see CONTRIBUTING.md
LABEL_PREFIX = os.environ.get('LEMON_LABEL_PREFIX') or 'com.lemon.'
TMUX_SOCKET = os.environ.get('LEMON_TMUX_SOCKET') or 'lemon'
SERVER_LABEL = LABEL_PREFIX + 'server'
INBOX_DIR = os.path.expanduser('~/Lemon/Inbox')
LOG_DIR = os.path.expanduser(os.environ.get('LEMON_LOG_DIR') or '~/Library/Logs/Lemon')
SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
# The terminal's files, fetched by install.sh into the copy of the app this server serves
XTERM_FILE = os.path.join(os.path.dirname(SERVER_DIR), 'web', 'xterm', 'xterm.js')
# Screen Sharing on this Mac (the override is for tests, which bring their own)
VNC_PORT = int(os.environ.get('LEMON_VNC_PORT', '5900'))
DAY_S = 24 * 60 * 60
PUSH_SCRIPT = os.path.join(SERVER_DIR, 'push.py')
# Web Push needs the `cryptography` package, which lives in its own venv so
# the server itself keeps running on a bare python3
PUSH_PYTHON = os.path.join(os.path.dirname(SERVER_DIR), 'venv', 'bin', 'python')
PUSH_LOG = os.path.join(LOG_DIR, 'push.log')
# The app's version lives in one place, the web app; `lemon version` reads it from there
VERSION_FILE = os.path.join(os.path.dirname(SERVER_DIR), 'web', 'app', 'app.js')
VERSION_PATTERN = re.compile(r"""^(?:export )?const BUILD = ['"]([^'"]+)['"]""", re.MULTILINE)
# The oldest Python the server runs on: what Apple ships with the developer tools
MIN_PYTHON = (3, 9)
SYSTEM_PYTHON = '/usr/bin/python3'

# The CLI proves it is local with this header; the phone never has the token
CLI_TOKEN_HEADER = 'X-Lemon-Token'
CLI_TOKEN_BYTES = 32
# tailscale serve adds these to everything it proxies, so their presence
# means the request came from the tailnet, not from a shell on this Mac
PROXY_HEADER_PREFIXES = ('tailscale-', 'x-forwarded-')

PRIVATE_FILE_MODE = 0o600
PRIVATE_DIR_MODE = 0o700

MB = 1024 * 1024
GB = 1024 * MB

# Secret names double as file names and .env keys, so keep them that strict
NAME_PATTERN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,63}\Z')
ID_PATTERN = re.compile(r'^[A-Za-z0-9_-]{8,32}\Z')
ID_BYTES = 12

MAX_SECRET_BYTES = 64 * 1024
MAX_FILE_BYTES = GB
MAX_JSON_BYTES = 16 * 1024
MAX_NOTE_CHARS = 200
MAX_DEST_CHARS = 300
MAX_FILENAME_CHARS = 120
COPY_CHUNK_BYTES = MB

# Is there internet (sessions wait for it after a restart)? A TCP handshake with well-known anycast resolvers on 443:
# no DNS needed, nothing sent, works on any network (Tailscale or not)
INTERNET_PROBES = (('1.1.1.1', 443), ('8.8.8.8', 443))
INTERNET_PROBE_TIMEOUT_S = 2
COMMAND_TIMEOUT_S = 5
SCUTIL = '/usr/sbin/scutil'
DEFAULT_SHELL = '/bin/zsh'
# launchd starts Lemon with no locale; without a UTF-8 one shells and tmux mangle anything not ASCII
DEFAULT_LOCALE = 'en_US.UTF-8'
TAILSCALE_APP_BINARY = '/Applications/Tailscale.app/Contents/MacOS/Tailscale'

DEFAULT_TIMEOUT_S = 600
MAX_TIMEOUT_S = 24 * 60 * 60
# How long one long-poll is held open before the caller asks again
LONG_POLL_S = 25
LONG_POLL_STEP_S = 0.25

# WebSocket close codes the server sends and the app's terminal tells apart
WS_CLOSE_NORMAL = 1000
WS_CLOSE_REFUSED = 1008
WS_CLOSE_SERVER_ERROR = 1011


class HttpError(Exception):
    """Ends a request with an HTTP status and a short reason fit to show the caller."""

    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def log(tag, text):
    """One timestamped line on stdout, for the logs of jobs launchd runs."""
    print(f'{time.strftime("%F %T")} [{tag}] {text}', flush=True)


def ensure_private_dir(path):
    """Create a directory only the user can enter (and tighten an existing one)."""
    os.makedirs(path, mode=PRIVATE_DIR_MODE, exist_ok=True)
    os.chmod(path, PRIVATE_DIR_MODE)


def read_first_line(path):
    """First line of a small config file, or '' when it is missing."""
    try:
        with open(path) as f:
            return f.readline().strip()
    except OSError:
        return ''


def read_lines(path):
    """Non-empty, stripped lines of a small config file ([] when it is missing)."""
    try:
        with open(path) as f:
            return [line.strip() for line in f if line.strip()]
    except OSError:
        return []


def remove_if_exists(path):
    """Delete a file; one that is already gone is fine."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def listen_port():
    """The localhost port the server listens on (install.sh --port)."""
    return int(os.environ.get('LEMON_PORT') or read_first_line(PORT_FILE) or DEFAULT_PORT)


def job_python():
    """The python3 install.sh chose for Lemon (falls back to the one running this)."""
    return read_first_line(PYTHON_FILE) or sys.executable


def login_shell():
    """The shell from the user's account record, e.g. /bin/zsh."""
    return pwd.getpwuid(os.getuid()).pw_shell or DEFAULT_SHELL


def b64url_decode(text):
    """Decode unpadded base64url, as Web Push keys carry it."""
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def network_listen():
    """
    (host, port) of the HTTPS listener for phones on a non-Tailscale network,
    or None when Lemon is reachable through `tailscale serve` only.
    """
    raw = os.environ.get('LEMON_LISTEN') or read_first_line(NETWORK_LISTEN_FILE)
    if not raw:
        return None
    host, _, port = raw.rpartition(':')
    return (host or DEFAULT_NETWORK_HOST, int(port))


def write_private(path, data):
    """
    Atomically write bytes to a file only the user can read. Refuses to write
    through a symlink: the temp file replaces the name, never follows it.
    """
    if os.path.islink(path):
        raise PermissionError(f'{path} is a symlink')
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix='.lemon-', dir=directory)
    try:
        os.fchmod(fd, PRIVATE_FILE_MODE)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_cli_token(should_create=False):
    """
    The shared token between the CLI and the server. Created on first use by
    whichever runs first; both run as the same user.
    """
    token = read_first_line(CLI_TOKEN_FILE)
    if token or not should_create:
        return token
    ensure_private_dir(CONFIG_DIR)
    token = secrets.token_urlsafe(CLI_TOKEN_BYTES)
    write_private(CLI_TOKEN_FILE, (token + '\n').encode())
    return token


def is_token_valid(given):
    """Constant-time check of a token from a request header."""
    expected = load_cli_token()
    if not expected or not given:
        return False
    return hmac.compare_digest(expected.encode(), given.encode())


def secret_file_bytes(value):
    """A secret as the whole content of a file: the value and a final newline."""
    return value if value.endswith(b'\n') else value + b'\n'


def new_id():
    """Random id for a request or a sent file; safe as a file name."""
    # Never a leading '-': an id is typed after `lemon devices rename` and the like, where it would read as an option
    while True:
        candidate = secrets.token_urlsafe(ID_BYTES)
        if not candidate.startswith('-'):
            return candidate


def clean_text(text, max_chars):
    """One printable line, cut to length, for notes shown on the phone."""
    printable = ''.join(ch for ch in str(text or '') if ch.isprintable())
    return ' '.join(printable.split())[:max_chars]


def clean_filename(name):
    """
    A bare, harmless file name from whatever the phone or CLI called the file:
    no directories, no leading dots, no control characters.
    """
    base = str(name or '').replace('\\', '/').split('/')[-1]
    base = ''.join(ch for ch in base if ch.isprintable() and ch not in ':\0')
    base = base.strip().lstrip('.')
    if len(base) > MAX_FILENAME_CHARS:
        stem, ext = os.path.splitext(base)
        base = stem[:MAX_FILENAME_CHARS - len(ext)] + ext
    return base or 'file'


def unique_path(directory, filename):
    """A path in directory that does not exist yet: 'a.png', 'a (2).png', ..."""
    stem, ext = os.path.splitext(filename)
    candidate = os.path.join(directory, filename)
    counter = 2
    while os.path.lexists(candidate):
        candidate = os.path.join(directory, f'{stem} ({counter}){ext}')
        counter += 1
    return candidate


def is_push_ready():
    """True once install.sh has built the push venv and its keys."""
    return os.path.exists(PUSH_PYTHON) and os.path.exists(VAPID_PRIVATE_FILE) and bool(read_first_line(VAPID_PUBLIC_FILE))


def read_json(path, default=None):
    """A small JSON file, or `default` when it is missing or unreadable."""
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as err:
        # stderr: the CLI's stdout may be JSON for a script
        print(f'[config] unreadable {os.path.basename(path)}: {type(err).__name__}', file=sys.stderr, flush=True)
        return default


def write_json(path, data):
    """Atomically write a small private JSON file, making its folder if needed."""
    ensure_private_dir(os.path.dirname(path))
    write_private(path, (json.dumps(data, indent=2) + '\n').encode())


@contextlib.contextmanager
def file_lock(path):
    """
    Exclusive lock for a read-modify-write of a state file. The server runs
    every connection in its own process and the CLI and LaunchAgents run beside
    it, so in-memory locks would not do.
    """
    ensure_private_dir(os.path.dirname(path))
    fd = os.open(path + '.lock', os.O_RDWR | os.O_CREAT, PRIVATE_FILE_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def utf8_environment():
    """This process's environment, with a UTF-8 locale when it has none."""
    env = dict(os.environ)
    if not env.get('LANG') and not env.get('LC_ALL'):
        env['LANG'] = DEFAULT_LOCALE
    return env


def run(argv, timeout_s=COMMAND_TIMEOUT_S, should_merge_stderr=False, env=None):
    """
    Run a command, return (exit code, stdout). Never raises for a missing or
    slow program. should_merge_stderr: for tools that report on stderr (codesign).
    """
    try:
        done = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if should_merge_stderr else subprocess.PIPE,
            universal_newlines=True, errors='replace', timeout=timeout_s, stdin=subprocess.DEVNULL, env=env,
        )
    except (OSError, subprocess.SubprocessError) as err:
        print(f'[run] {os.path.basename(argv[0])}: {type(err).__name__}', file=sys.stderr, flush=True)
        return -1, ''
    return done.returncode, done.stdout


def version():
    """The installed app's version (BUILD in web/app/app.js), or '' when it cannot be read."""
    try:
        with open(VERSION_FILE, encoding='utf-8') as f:
            found = VERSION_PATTERN.search(f.read())
    except OSError:
        return ''
    return found.group(1) if found else ''


def serve_door(should_create=False):
    """The secret path prefix `tailscale serve` proxies to ('' when there is none)."""
    door = read_first_line(SERVE_DOOR_FILE)
    if door or not should_create:
        return door
    ensure_private_dir(CONFIG_DIR)
    door = secrets.token_urlsafe(SERVE_DOOR_BYTES)
    write_private(SERVE_DOOR_FILE, (door + '\n').encode())
    return door


def scutil_get(key):
    """A system name (ComputerName, LocalHostName), or '' when it cannot be read."""
    return run([SCUTIL, '--get', key])[1].strip()


def start_push(*args):
    """
    Run push.py (in its venv) with these arguments without waiting for it; it
    logs to PUSH_LOG. Does nothing until install.sh has set push up.
    """
    if not is_push_ready():
        return
    try:
        with open(PUSH_LOG, 'a') as out:
            subprocess.Popen([PUSH_PYTHON, PUSH_SCRIPT, *args], stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
    except OSError as err:
        print(f'[push] could not start: {err}', flush=True)


def boot_time():
    """When the Mac last started (epoch seconds)."""
    match = re.search(r'sec = (\d+)', run(['/usr/sbin/sysctl', '-n', 'kern.boottime'])[1])
    return int(match.group(1)) if match else 0


def has_internet():
    """True when any probe answers. Takes at most a few seconds."""
    for host, port in INTERNET_PROBES:
        try:
            with socket.create_connection((host, port), INTERNET_PROBE_TIMEOUT_S):
                return True
        except OSError:
            continue
    return False


def find_tailscale():
    """The tailscale CLI (Homebrew or the app's own binary), or ''."""
    for candidate in ('/opt/homebrew/bin/tailscale', '/usr/local/bin/tailscale', TAILSCALE_APP_BINARY):
        if os.access(candidate, os.X_OK):
            return candidate
    return ''


def tailscale_json(*args):
    """`tailscale ARGS --json` decoded, or {} when Tailscale is missing, stopped or says something else."""
    binary = find_tailscale()
    if not binary:
        return {}
    _, out = run([binary, *args, '--json'])
    try:
        data = json.loads(out)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def tailscale_state():
    """'Running', 'Stopped', 'NeedsLogin'... or '' when Tailscale is not installed."""
    if not find_tailscale():
        return ''
    return tailscale_json('status').get('BackendState') or 'Stopped'


def network_mode():
    """How phones reach this Mac: 'tailscale', 'local' or 'both' (see install.sh)."""
    return read_first_line(NETWORK_FILE) or 'tailscale'


def uses_tailscale():
    """Is Lemon published with `tailscale serve` (so Tailscale being down matters)?"""
    return network_mode() in ('tailscale', 'both')


if __name__ == '__main__':
    # install.sh and uninstall.sh read the defaults from here, so they are written once
    DEFAULTS = {'port': DEFAULT_PORT, 'network-port': DEFAULT_NETWORK_PORT, 'label-prefix': LABEL_PREFIX, 'tmux-socket': TMUX_SOCKET}
    if len(sys.argv) == 3 and sys.argv[1] == 'default' and sys.argv[2] in DEFAULTS:
        print(DEFAULTS[sys.argv[2]])
    else:
        sys.exit('usage: common.py default ' + '|'.join(DEFAULTS))
