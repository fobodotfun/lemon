"""
Sessions: named, long-running commands on the Mac, kept in tmux so they
outlive the phone, the terminal and the Lemon server, and reopened after a
restart.

A session is one tmux session on Lemon's own tmux server (`tmux -L lemon`, so
nothing here starts, stops or changes the user's other tmux sessions; found.py
lists the agents running in them, and nothing more), with:

  kind     claude | codex | command
  cwd      the folder it runs in
  command  (command only) what to run
  agentId  (claude, codex) the conversation, so a reopen resumes it

Presets, so a reopen brings back the same conversation:
  claude   new: claude --session-id UUID --remote-control NAME (Lemon picks the
           UUID); reopen: claude --resume UUID --remote-control NAME. Remote
           Control is on, so the chat also shows up in the Claude app.
  codex    new: codex; reopen: codex resume ID (the rollout Codex wrote in
           ~/.codex/sessions for this folder), else codex resume --last
  command  run the command again

`lemon session adopt` takes over a session already running on the user's
default tmux server: it is only recorded (never moved or restarted), and
rebuilt there after a restart.

The phone's plain Terminal is kept on the same tmux server, as a session
called _shell (shell_argv): not a Lemon session, never listed, but it survives
a dropped connection the same way.

State is ~/.config/lemon/sessions.json. A session whose record says
"running" but has no tmux session either exited (its pane stays, dead, with
the exit status: remain-on-exit) or was there before the Mac last booted:
"stopped by a restart", which `restore()` reopens: a LaunchAgent runs it at
login (ensure_restore_agent; install.sh and `lemon doctor --fix` keep it there
whenever tmux is installed).
"""
import glob
import json
import os
import re
import shlex
import shutil
import sys
import time
import uuid

import launchd
import store
from common import (
    APP_DIR, LABEL_PREFIX, SESSIONS_FILE, TMUX_SOCKET, boot_time, clean_text, file_lock, has_internet, job_python, log,
    login_shell, read_json, run, utf8_environment, write_json,
)

KIND_CLAUDE = 'claude'
KIND_CODEX = 'codex'
KIND_COMMAND = 'command'
KINDS = (KIND_CLAUDE, KIND_CODEX, KIND_COMMAND)

STATE_RUNNING = 'running'
STATE_STOPPED = 'stopped'
# Why a session is not running
REASON_STOPPED = 'stopped'      # someone stopped it (phone or CLI)
REASON_EXITED = 'exited'        # its command ended
REASON_RESTART = 'restart'      # the Mac restarted while it ran

LEMON_SOCKET = TMUX_SOCKET
DEFAULT_SOCKET = 'default'
# tmux refuses '.' and ':' in names; keep it short enough for a phone card
NAME_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,39}\Z')
# The plain Terminal's tmux session. The underscore keeps it out of NAME_PATTERN,
# so no Lemon session can ever take or shadow the name
SHELL_SESSION = '_shell'
# tmux normally draws on the terminal's alternate screen, which has no
# scrollback: nothing could be scrolled back on the phone. Without these two
# capabilities it draws on the normal screen, and lines that scroll off the
# top land in the phone terminal's own scrollback.
NO_ALTERNATE_SCREEN = ',xterm*:smcup@:rmcup@'
# The Terminal's shell: no status line (the phone's screen is small), and the
# mouse on, so a finger drag on the phone scrolls tmux's own history (the
# phone sends wheel events; fast output never reaches the phone's scrollback)
SHELL_OPTIONS = (('status', 'off'), ('mouse', 'on'))
MAX_COMMAND_CHARS = 2000
MAX_LINE_CHARS = 160
# How far back the phone's one-line summary, and a Claude chat's link, are looked for
CAPTURE_LINES = 60
LINK_CAPTURE_LINES = 2000
# A login shell sources the user's whole profile; give it more than a plain command
LOGIN_SHELL_TIMEOUT_S = 15
# A pane this size until someone attaches: wide enough for agents' TUIs
DEFAULT_COLS = 200
DEFAULT_ROWS = 50
TMUX_CANDIDATES = ('/opt/homebrew/bin/tmux', '/usr/local/bin/tmux', '/usr/bin/tmux')
ANSI_PATTERN = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)|\x1b[@-Z\\-_]')
# Lines that are an agent's own chrome (input box, status bar, hints), never what it is doing
CHROME_PATTERNS = re.compile(
    r'(^\s*[❯›>▌]\s?)|shift\+tab|for shortcuts|auto mode|bypass permissions|accept edits|'
    r'esc to interrupt|ctrl\+[a-z] to|% context left|⏎ send|^\s*/\w+\s*$|^\s*\? for|^Pane is dead',
    re.IGNORECASE,
)
HAS_WORD = re.compile(r'\w')
# Claude Code registers each running chat here, Remote Control session included
CLAUDE_LIVE_DIR = os.path.expanduser('~/.claude/sessions')
CLAUDE_PROJECTS_DIR = os.path.expanduser('~/.claude/projects')
CLAUDE_CODE_URL = 'https://claude.ai/code/'
CLAUDE_LINK_PATTERN = re.compile(r'https://claude\.ai/code/session_[A-Za-z0-9]+')
CODEX_SESSIONS_DIR = os.path.expanduser('~/.codex/sessions')
CODEX_ID_PATTERN = re.compile(r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$')
# Rollouts written within this long before a session started may still be its own
CODEX_CLOCK_SLACK_S = 5
# restore() waits this long for a network before reopening (agents need it)
# The LaunchAgent that runs `sessions.py restore` once at every login
RESTORE_LABEL = LABEL_PREFIX + 'sessions'
RESTORE_NETWORK_WAIT_S = 120
RESTORE_NETWORK_STEP_S = 5


NO_SUCH_SESSION = 'no such session'
BAD_KIND = 'kind is claude, codex or command'


class SessionError(Exception):
    """A session action that cannot happen, with a reason fit for the phone."""


# ---------- tmux ----------

def tmux_binary():
    found = shutil.which('tmux') or next((path for path in TMUX_CANDIDATES if os.access(path, os.X_OK)), '')
    if not found:
        raise SessionError('tmux is not installed on the Mac (brew install tmux)')
    return found


def tmux(socket, *args):
    """argv for a tmux command on Lemon's own server or the user's default one."""
    prefix = [tmux_binary()] + (['-L', LEMON_SOCKET] if socket == LEMON_SOCKET else [])
    return prefix + list(args)


def tmux_run(socket, *args):
    # Whichever command starts the tmux server hands it its environment, and
    # with it every pane: make sure that includes a UTF-8 locale
    return run(tmux(socket, *args), env=utf8_environment())


def session_target(record):
    # '=' makes tmux match the name exactly instead of as a prefix
    return '=' + record['tmux']


def pane_target(record):
    # Windows and panes need the session part spelled out ('=name:' = its current window)
    return session_target(record) + ':'


def pane_info(record):
    """{'dead': bool, 'status': int, 'pid': int} for a session's first pane, or None when it has no tmux session."""
    code, out = tmux_run(record['socket'], 'list-panes', '-t', pane_target(record), '-F', '#{pane_dead}\t#{pane_dead_status}\t#{pane_pid}')
    if code != 0 or not out.strip():
        return None
    dead, status, pid = (out.splitlines()[0].split('\t') + ['', '', ''])[:3]
    return {'dead': dead == '1', 'status': int(status) if status.isdigit() else None, 'pid': int(pid) if pid.isdigit() else 0}


def last_line(record):
    """The last thing the session printed that is not an agent's own chrome, ANSI stripped, cut to length."""
    code, out = tmux_run(record['socket'], 'capture-pane', '-p', '-J', '-t', pane_target(record), '-S', f'-{CAPTURE_LINES}')
    if code != 0:
        return ''
    for raw in reversed(out.splitlines()):
        line = ANSI_PATTERN.sub('', raw)
        if HAS_WORD.search(line) and not CHROME_PATTERNS.search(line):
            return clean_text(line.strip(' │|⎿⏺●✻*·'), MAX_LINE_CHARS)
    return ''


def attach_argv(name):
    """What the phone's terminal runs to show a session (terminal.py); detaching leaves it running."""
    record = get(name)
    if not record:
        raise SessionError(NO_SUCH_SESSION)
    if not pane_info(record):
        raise SessionError('that session is not running; reopen it first')
    return tmux(record['socket'], 'attach-session', '-t', session_target(record))


def shell_argv():
    """
    What the phone's plain Terminal runs: an attach to a login shell kept on
    Lemon's tmux server, started if it is not there (after a restart, or
    once `exit` was typed in it). So the shell, and whatever runs in it,
    survives the phone locking or the connection dropping. None without
    tmux: terminal.py then runs a shell that lives as long as the connection.
    """
    try:
        tmux_binary()
    except SessionError:
        return None
    target = '=' + SHELL_SESSION
    if tmux_run(LEMON_SOCKET, 'has-session', '-t', target)[0] != 0:
        code, _ = tmux_run(
            LEMON_SOCKET, 'new-session', '-d', '-s', SHELL_SESSION, '-c', os.path.expanduser('~'),
            '-x', str(DEFAULT_COLS), '-y', str(DEFAULT_ROWS),
        )
        if code != 0:
            # tmux is there but will not start: a plain shell still works
            print('[terminal] tmux could not start the shell session; using a plain shell', flush=True)
            return None
    # Every time, so a shell kept from an older Lemon gets them too. set-option wants the
    # session spelled as a window target ('=name:'); a bare '=name' is "no such session"
    for option, value in SHELL_OPTIONS:
        tmux_run(LEMON_SOCKET, 'set-option', '-t', target + ':', option, value)
    # show-options prints the entry without the comma it is appended with
    if NO_ALTERNATE_SCREEN.lstrip(',') not in tmux_run(LEMON_SOCKET, 'show-options', '-s', 'terminal-overrides')[1]:
        tmux_run(LEMON_SOCKET, 'set-option', '-as', 'terminal-overrides', NO_ALTERNATE_SCREEN)
    return tmux(LEMON_SOCKET, 'attach-session', '-t', target)


# ---------- what to run ----------

def claude_transcript_exists(agent_id):
    return bool(glob.glob(os.path.join(CLAUDE_PROJECTS_DIR, '*', agent_id + '.jsonl')))


def codex_rollout_id(record):
    """
    The Codex conversation this session started: the newest rollout for the
    same folder written after the session began. Codex stores the folder in
    the rollout's first line (session_meta).
    """
    since = record.get('started', 0) - CODEX_CLOCK_SLACK_S
    candidates = [p for p in glob.glob(os.path.join(CODEX_SESSIONS_DIR, '**', 'rollout-*.jsonl'), recursive=True) if os.path.getmtime(p) >= since]
    for path in sorted(candidates, key=os.path.getmtime, reverse=True):
        try:
            with open(path, errors='replace') as f:
                meta = json.loads(f.readline()).get('payload') or {}
        except (OSError, ValueError):
            continue
        if os.path.realpath(meta.get('cwd') or '') != os.path.realpath(record['cwd']):
            continue
        match = CODEX_ID_PATTERN.search(path)
        return meta.get('id') or (match.group(1) if match else '')
    return ''


def launch_command(record, is_reopen):
    """The shell command line for a session's pane."""
    kind = record['kind']
    if kind == KIND_CLAUDE:
        agent_id = record['agentId']
        # --resume needs a transcript; one that never got a message has none yet
        flag = '--resume' if is_reopen and claude_transcript_exists(agent_id) else '--session-id'
        return f"exec claude {flag} {agent_id} --remote-control {shlex.quote(record['name'])}"
    if kind == KIND_CODEX:
        if not is_reopen:
            return 'exec codex'
        return f"exec codex resume {shlex.quote(record['agentId'])}" if record.get('agentId') else 'exec codex resume --last'
    return record['command'] or f'exec {shlex.quote(login_shell())} -l'


def program_exists(program):
    """Is a command on the user's PATH, as their login shell sees it (launchd's PATH is bare)?"""
    code, _ = run([login_shell(), '-l', '-i', '-c', f'command -v {shlex.quote(program)} >/dev/null'], timeout_s=LOGIN_SHELL_TIMEOUT_S)
    return code == 0


def start(record, is_reopen):
    """
    Start a session's tmux session. It is made with a plain shell first and
    the command respawned into it after remain-on-exit is set, so even a
    command that ends at once leaves its pane (and exit status) behind.
    """
    socket, target = record['socket'], record['tmux']
    if not os.path.isdir(record['cwd']):
        raise SessionError(f"the folder {record['cwd']} does not exist")
    code, _ = tmux_run(socket, 'new-session', '-d', '-s', target, '-c', record['cwd'], '-x', str(DEFAULT_COLS), '-y', str(DEFAULT_ROWS))
    if code != 0:
        raise SessionError('tmux could not start the session')
    tmux_run(socket, 'set-option', '-w', '-t', pane_target(record), 'remain-on-exit', 'on')
    # For this session only: a finger drag in the phone's Terminal scrolls its history
    tmux_run(socket, 'set-option', '-t', pane_target(record), 'mouse', 'on')
    # A login, interactive shell: the user's PATH (Homebrew, ~/.local/bin) comes from their profile
    shell_line = shlex.join([login_shell(), '-l', '-i', '-c', launch_command(record, is_reopen)])
    code, _ = tmux_run(socket, 'respawn-pane', '-k', '-t', pane_target(record), '-c', record['cwd'], shell_line)
    if code != 0:
        kill(record)
        raise SessionError('tmux could not run the command')


def kill(record):
    tmux_run(record['socket'], 'kill-session', '-t', session_target(record))


# ---------- state ----------

def load():
    return read_json(SESSIONS_FILE, {}) or {}


def save(records):
    write_json(SESSIONS_FILE, records)
    # The phone's inbox long-poll wakes on this
    store.touch()


def get(name):
    return load().get(name)


def find(records, name):
    """The record called name, or a SessionError the phone can show."""
    record = records.get(name)
    if not record:
        raise SessionError(NO_SUCH_SESSION)
    return record


def check_kind(kind):
    if kind not in KINDS:
        raise SessionError(BAD_KIND)


def new_record(name, kind, cwd, command, agent_id, socket, tmux_name):
    """A fresh sessions.json entry, asked to run from now on."""
    now = int(time.time())
    return {
        'name': name, 'kind': kind, 'cwd': cwd, 'command': command, 'agentId': agent_id,
        'socket': socket, 'tmux': tmux_name, 'created': now, 'started': now,
        'desired': STATE_RUNNING, 'stoppedAt': 0,
    }


def add(record):
    """Save a new record; refuses a name already taken. Runs under the caller's lock."""
    records = load()
    if record['name'] in records:
        raise SessionError(f"there already is a session called {record['name']}")
    records[record['name']] = record
    save(records)


def check_name(name):
    if not NAME_PATTERN.match(name or ''):
        raise SessionError('name must be letters, digits, - and _ (up to 40)')


def resolve_cwd(raw):
    path = os.path.realpath(os.path.expanduser(raw or '~'))
    if not os.path.isdir(path):
        raise SessionError(f'{raw} is not a folder on the Mac')
    return path


def create(name, kind, cwd='~', command=''):
    """A new session, started now. Returns its public view."""
    check_name(name)
    check_kind(kind)
    command = (command or '').strip()
    if kind == KIND_COMMAND and not command:
        raise SessionError('a command session needs a command')
    if len(command) > MAX_COMMAND_CHARS or '\0' in command:
        raise SessionError('that command is too long')
    if kind != KIND_COMMAND and not program_exists(kind):
        raise SessionError(f'{kind} is not installed on the Mac')
    record = new_record(
        name, kind, resolve_cwd(cwd), command if kind == KIND_COMMAND else '',
        str(uuid.uuid4()) if kind == KIND_CLAUDE else '', LEMON_SOCKET, name,
    )
    with file_lock(SESSIONS_FILE):
        if name in load():
            raise SessionError(f'there already is a session called {name}')
        start(record, is_reopen=False)
        add(record)
    return view(record)


def reopen(name):
    """Start a stopped session again (resuming its conversation). Does nothing to a running one."""
    with file_lock(SESSIONS_FILE):
        records = load()
        record = find(records, name)
        remember_agent_id(record)
        pane = pane_info(record)
        if pane and not pane['dead']:
            return view(record)
        if pane:
            kill(record)
        start(record, is_reopen=True)
        record.update({'started': int(time.time()), 'desired': STATE_RUNNING, 'stoppedAt': 0})
        save(records)
    return view(record)


def stop(name):
    """End a session; it stays listed, ready to reopen."""
    with file_lock(SESSIONS_FILE):
        records = load()
        record = find(records, name)
        remember_agent_id(record)
        kill(record)
        record.update({'desired': STATE_STOPPED, 'stoppedAt': int(time.time())})
        save(records)
    return view(record)


def remove(name):
    """
    Forget a session. One Lemon started is ended too; an adopted one is left
    running exactly as it was before Lemon knew it.
    """
    with file_lock(SESSIONS_FILE):
        records = load()
        record = find(records, name)
        del records[name]
        if record['socket'] == LEMON_SOCKET:
            kill(record)
        save(records)


def adopt(tmux_name, name='', kind=''):
    """
    Track a session already running on the user's default tmux server. It is
    left exactly as it is; Lemon only lists it and rebuilds it after a restart.
    """
    name = name or tmux_name
    check_name(name)
    code, out = run(tmux(DEFAULT_SOCKET, 'list-panes', '-t', f'={tmux_name}:', '-F', '#{pane_start_command}\t#{pane_current_path}'))
    if code != 0 or not out.strip():
        raise SessionError(f'no tmux session called {tmux_name}')
    start_command, _, cwd = out.splitlines()[0].partition('\t')
    start_command = start_command.strip().strip('"')
    agent_id = ''
    match = re.search(r'--(?:resume|session-id)[ =]+([0-9a-f-]{36})', start_command)
    if not kind:
        program = os.path.basename(shlex.split(start_command)[0]) if start_command else ''
        kind = program if program in (KIND_CLAUDE, KIND_CODEX) else KIND_COMMAND
    check_kind(kind)
    if kind == KIND_CLAUDE:
        # Without a known conversation, a reopen would start an empty chat: give it a fresh id then
        agent_id = match.group(1) if match else str(uuid.uuid4())
    record = new_record(
        name, kind, cwd or os.path.expanduser('~'), start_command if kind == KIND_COMMAND else '',
        agent_id, DEFAULT_SOCKET, tmux_name,
    )
    with file_lock(SESSIONS_FILE):
        add(record)
    return view(record)


def remember_agent_id(record):
    """Codex picks its own conversation id; learn it while the rollout is easy to find."""
    if record['kind'] == KIND_CODEX and not record.get('agentId'):
        record['agentId'] = codex_rollout_id(record)


# ---------- what the phone and the CLI see ----------

def claude_link(record):
    """The Remote Control link of a running Claude session, from Claude Code's own registry, else from its screen."""
    for path in glob.glob(os.path.join(CLAUDE_LIVE_DIR, '*.json')):
        live = read_json(path, {}) or {}
        # Claude Code's file, not ours: anything but the shape we know is passed over
        bridge = live.get('bridgeSessionId') if isinstance(live, dict) else None
        if bridge and isinstance(bridge, str) and live.get('sessionId') == record['agentId']:
            return CLAUDE_CODE_URL + bridge
    _, out = tmux_run(record['socket'], 'capture-pane', '-p', '-J', '-t', pane_target(record), '-S', f'-{LINK_CAPTURE_LINES}')
    found = CLAUDE_LINK_PATTERN.findall(out)
    return found[-1] if found else ''


def status_of(record, booted):
    """(state, reason, exit status) for a record."""
    pane = pane_info(record)
    if pane and not pane['dead']:
        return STATE_RUNNING, '', None
    if pane:
        return STATE_STOPPED, REASON_EXITED, pane['status']
    if record['desired'] == STATE_STOPPED:
        return STATE_STOPPED, REASON_STOPPED, None
    # Asked to run, but tmux has nothing: either the Mac restarted under it or tmux itself went away
    return STATE_STOPPED, REASON_RESTART if record['started'] < booted else REASON_EXITED, None


def view(record, booted=None):
    """A session as the phone shows it: no command lines or ids, just what it is and what it is doing."""
    state, reason, exit_status = status_of(record, booted or boot_time())
    is_running = state == STATE_RUNNING
    return {
        'id': record['name'],
        'name': record['name'],
        'agent': record['kind'],
        'folder': os.path.basename(record['cwd']) or record['cwd'],
        'state': state,
        'reason': reason,
        'exitStatus': exit_status,
        'line': last_line(record) if is_running or reason == REASON_EXITED else '',
        'started': record['started'] if is_running else 0,
        'stoppedAt': record.get('stoppedAt', 0),
        'link': claude_link(record) if is_running and record['kind'] == KIND_CLAUDE else '',
        'isAdopted': record['socket'] == DEFAULT_SOCKET,
        # found.py lists the agents Lemon did not start in this same shape
        'isFound': False,
        'isBusy': False,
        'hasTerminal': is_running,
    }


def list_sessions():
    """Every session, running ones first, newest first."""
    booted = boot_time()
    try:
        views = [view(record, booted) for record in load().values()]
    except SessionError as err:
        # No tmux: the sessions cannot be read, but the rest of the inbox still can
        print(f'[sessions] {err}', flush=True)
        return []
    return sorted(views, key=lambda v: (v['state'] != STATE_RUNNING, -(v['started'] or v['stoppedAt'])))


def summary(views):
    """How many of these session views are running and stopped."""
    running = sum(1 for v in views if v['state'] == STATE_RUNNING)
    return {'total': len(views), 'running': running, 'stopped': len(views) - running}


# ---------- after a restart ----------

def wait_for_network(max_wait_s=RESTORE_NETWORK_WAIT_S):
    """Agents need the internet to reopen their chats; commands do not, so give up after a while."""
    deadline = time.monotonic() + max_wait_s
    while not has_internet():
        if time.monotonic() > deadline:
            print('[sessions] no network yet; reopening anyway', flush=True)
            return
        time.sleep(RESTORE_NETWORK_STEP_S)


def restore(should_wait=True):
    """Reopen every session that was running when the Mac went down. Returns the names reopened."""
    booted = boot_time()
    stale = [r['name'] for r in load().values() if status_of(r, booted)[1] == REASON_RESTART]
    if not stale:
        return []
    if should_wait:
        wait_for_network()
    reopened = []
    for name in stale:
        try:
            reopen(name)
            reopened.append(name)
            log('sessions', f'reopened {name}')
        except SessionError as err:
            log('sessions', f'could not reopen {name}: {err}')
    return reopened


def ensure_restore_agent():
    """
    Sessions come back after a restart whenever tmux is installed: write the
    login job that runs restore(), or remove it when there is no tmux to run
    them in. A job that is already right is left alone, because loading it
    again would run restore() now.
    """
    try:
        tmux_binary()
    except SessionError:
        launchd.remove_agent(RESTORE_LABEL)
        return
    # The installed copy: launchd cannot read a checkout in ~/Documents
    args = [job_python(), os.path.join(APP_DIR, 'server', 'sessions.py'), 'restore']
    if not (launchd.is_current(RESTORE_LABEL, args, is_once=True) and launchd.is_loaded(RESTORE_LABEL)):
        launchd.write_agent(RESTORE_LABEL, args, is_once=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['restore']:
        store.init()
        restore()
    elif sys.argv[1:] == ['ensure-agent']:
        try:
            ensure_restore_agent()
        except RuntimeError as err:
            sys.exit(f'sessions.py: {err}')
    else:
        sys.exit('usage: sessions.py restore | ensure-agent')
