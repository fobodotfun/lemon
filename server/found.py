"""
Agents already running on the Mac that Lemon did not start, so the phone
lists every agent and not only Lemon's own sessions (sessions.py).

  claude   every live chat in Claude Code's own registry (~/.claude/sessions):
           its name, whether it is working, and its Remote Control link
  codex    every codex process that has a terminal

They are only looked at, never started, stopped or restarted. One that runs
in a tmux pane (the user's own tmux, or Lemon's Terminal) can be opened in
the phone's Terminal: this is the one place Lemon reads the user's own tmux
server, and all it does there is list panes and attach. Any other is shown
with what is known about it.
"""
import glob
import os

import sessions
from common import clean_text, read_json, run

# Ids of found agents: the dots keep them out of sessions.NAME_PATTERN, so none can shadow a Lemon session
ID_PREFIX = 'found.'
CLAUDE_INTERACTIVE = 'interactive'
# A chat with a terminal of its own. Any other (one a Remote Control server
# runs for the Claude app) only shares its server's terminal
CLAUDE_OWN_TERMINAL = 'cli'
CLAUDE_BUSY = 'busy'
CLAUDE_DERIVED_NAME = 'derived'
LINE_WORKING = 'Working'
LINE_IDLE = 'Idle'
NO_TTY = '??'
TTY_DIR = '/dev/'
MAX_NAME_CHARS = 60
# What list_found() works with and the phone has no use for
PRIVATE_KEYS = ('pane', 'isNamed')
PANE_FORMAT = '#{session_name}\t#{pane_id}\t#{pane_tty}'
NO_TERMINAL = 'that one has no terminal Lemon can open; use the Screen instead'


def panes(socket):
    """{tty: {'socket', 'session', 'id'}} for every pane on a tmux server; empty when tmux or the server is not there."""
    try:
        code, out = sessions.tmux_run(socket, 'list-panes', '-a', '-F', PANE_FORMAT)
    except sessions.SessionError:
        return {}
    if code != 0:
        return {}
    found = {}
    for line in out.splitlines():
        session, pane_id, tty = (line.split('\t') + ['', ''])[:3]
        if tty:
            found[tty] = {'socket': socket, 'session': session, 'id': pane_id}
    return found


def processes():
    """[{'pid', 'tty', 'program'}] for every process on the Mac that has a terminal."""
    code, out = run(['/bin/ps', '-axo', 'pid=,tty=,comm='])
    listed = []
    for line in out.splitlines() if code == 0 else []:
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[0].isdigit() and fields[1] != NO_TTY:
            listed.append({'pid': int(fields[0]), 'tty': TTY_DIR + fields[1], 'program': os.path.basename(fields[2].strip())})
    return listed


def is_alive(pid):
    # 0 and negative numbers mean process groups to kill(): never a chat's own process
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except (OSError, OverflowError):
        return False
    return True


def is_background(cwd):
    """A chat a tool runs for itself (in a hidden folder of the home folder), not one the user talks to."""
    relative = os.path.relpath(cwd or '/', os.path.expanduser('~'))
    return relative.startswith('.') and not relative.startswith('..') and relative != '.'


def view(agent, key, name, cwd, started, is_busy, link, pane):
    """
    A found agent in the shape of a session view (sessions.view), marked
    isFound. pane: the tmux pane it runs in (panes()), or None. isNamed: the
    user or the agent named it.
    """
    folder = os.path.basename(cwd) or cwd
    return {
        'id': f'{ID_PREFIX}{agent}.{key}',
        'name': clean_text(name or folder, MAX_NAME_CHARS),
        'agent': agent,
        'folder': folder,
        'state': sessions.STATE_RUNNING,
        'reason': '',
        'exitStatus': None,
        # Its screen is mostly the agent's own chrome: say only what the agent itself reports
        'line': LINE_WORKING if is_busy else LINE_IDLE,
        'started': started,
        'stoppedAt': 0,
        'link': link,
        'isAdopted': False,
        'isFound': True,
        'isBusy': is_busy,
        'hasTerminal': bool(pane),
        'isNamed': bool(name),
        'pane': pane,
    }


def claude_chat(live, known_ids, tty_of_pid, own_ttys, open_panes):
    """One entry of Claude Code's registry as a view, or None when it is not a chat to list."""
    chat_id, cwd, pid = live.get('sessionId'), live.get('cwd') or '', live.get('pid')
    if not isinstance(chat_id, str) or not chat_id or chat_id in known_ids or live.get('kind') != CLAUDE_INTERACTIVE:
        return None
    if not isinstance(cwd, str) or is_background(cwd) or not is_alive(pid):
        return None
    tty = tty_of_pid.get(pid)
    # In the terminal of one of Lemon's own sessions: that session is its row
    if tty in own_ttys:
        return None
    bridge = live.get('bridgeSessionId')
    # A name Claude Code only derived from the folder says nothing the folder does not
    name = live.get('name') if live.get('nameSource') != CLAUDE_DERIVED_NAME else ''
    pane = open_panes.get(tty) if live.get('entrypoint') == CLAUDE_OWN_TERMINAL else None
    return view(
        sessions.KIND_CLAUDE, chat_id, name if isinstance(name, str) else '', cwd, int(live.get('startedAt') or 0) // 1000,
        live.get('status') == CLAUDE_BUSY, sessions.CLAUDE_CODE_URL + bridge if isinstance(bridge, str) and bridge else '', pane,
    )


def claude_chats(known_ids, tty_of_pid, own_ttys, open_panes):
    """
    Every live Claude Code chat that is not one of Lemon's own sessions
    (known_ids: their conversation ids, own_ttys: their terminals). The registry is Claude Code's, not
    ours: an entry that is not in the shape we know is left out, never an error.
    """
    chats = []
    for path in glob.glob(os.path.join(sessions.CLAUDE_LIVE_DIR, '*.json')):
        try:
            chat = claude_chat(read_json(path, {}) or {}, known_ids, tty_of_pid, own_ttys, open_panes)
        except (AttributeError, TypeError, ValueError):
            print(f'[found] skipped {os.path.basename(path)}: not a chat entry as we know them', flush=True)
            continue
        if chat:
            chats.append(chat)
    return chats


def working_folder(pid):
    code, out = run(['/usr/sbin/lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'])
    return next((line[1:] for line in out.splitlines() if line.startswith('n')), '') if code == 0 else ''


def codex_runs(listed, own_ttys, open_panes):
    """Every codex with a terminal that is not one of Lemon's own sessions (own_ttys: their terminals)."""
    runs = {}
    for process in listed:
        tty = process['tty']
        # One row per terminal: codex's own helpers share it
        if process['program'] != sessions.KIND_CODEX or tty in own_ttys or tty in runs:
            continue
        cwd = working_folder(process['pid'])
        runs[tty] = view(sessions.KIND_CODEX, os.path.basename(tty), '', cwd or '~', 0, False, '', open_panes.get(tty))
    return list(runs.values())


def list_found():
    """Every agent running on the Mac outside Lemon's sessions: the working ones first, then the named ones, then by name."""
    records = list(sessions.load().values())
    # A session of Lemon's own (started or adopted) is already listed under its name
    own = {(record['socket'], record['tmux']) for record in records}
    open_panes, own_ttys = {}, set()
    for socket in (sessions.DEFAULT_SOCKET, sessions.LEMON_SOCKET):
        for tty, pane in panes(socket).items():
            if (pane['socket'], pane['session']) in own:
                own_ttys.add(tty)
            else:
                open_panes[tty] = pane
    listed = processes()
    tty_of_pid = {process['pid']: process['tty'] for process in listed}
    views = claude_chats({record.get('agentId') for record in records}, tty_of_pid, own_ttys, open_panes) + codex_runs(listed, own_ttys, open_panes)
    return sorted(views, key=lambda found: (not found['isBusy'], not found['isNamed'], found['name'].lower()))


def public(found):
    """A found agent as the phone gets it: without what only the Mac needs to open it."""
    return {key: value for key, value in found.items() if key not in PRIVATE_KEYS}


def everything():
    """What the phone lists: Lemon's sessions, then every other agent on the Mac."""
    return sessions.list_sessions() + [public(found) for found in list_found()]


def attach_argv(session_id):
    """
    What the phone's terminal runs to show a session, Lemon's own or a found
    one that has a terminal. The pane is only ever one list_found() itself
    found for that id: nothing the phone sends names a tmux target.
    """
    if not session_id.startswith(ID_PREFIX):
        return sessions.attach_argv(session_id)
    found = next((one for one in list_found() if one['id'] == session_id), None)
    if not found:
        raise sessions.SessionError(sessions.NO_SUCH_SESSION)
    pane = found['pane']
    if not pane:
        raise sessions.SessionError(NO_TERMINAL)
    # The agent may sit in another window or pane than the one last looked at: bring it forward
    sessions.tmux_run(pane['socket'], 'select-window', '-t', pane['id'])
    sessions.tmux_run(pane['socket'], 'select-pane', '-t', pane['id'])
    return sessions.tmux(pane['socket'], 'attach-session', '-t', '=' + pane['session'])
