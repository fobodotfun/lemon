"""
Is everything Lemon needs in place? One list of checks, used everywhere:

  lemon doctor          every check, with the exact fix for each one that fails
  lemon doctor --fix    does every fix it can (one password prompt for all that
                        need it, the right System Settings pane for the rest)
  lemon health, the phone (GET /api/health)
                        the same checks: each failing one is a warning
  install.sh            finishes with `lemon doctor --fix`

A check is a dict:

  id       stable name (`lemon doctor --only ID`)
  title    what is checked, a few words
  ok       True, False, or None for "does not apply here" / "optional, not set up" /
           "a note, nothing to fix"
  detail   what was found
  problem  when failing: one plain line for the phone ('' = not worth a warning there)
  fix      when failing: the command to run or the steps to take, on the Mac
  sudo     when failing: root commands (argv lists) that fix it
  pane     when failing: the System Settings pane where a person fixes it
  auto     when failing: the name of a fix in AUTO_FIXES that needs nobody

Two checks only mean something inside the server (`is_server`): macOS grants
Screen Recording to the process that asks, and the server is the one that
captures. So `lemon doctor` asks the running server for its list, and only
falls back to checking from the outside when the server is down.
"""
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse

import auth
import display
import firewall
import launchd
import sessions
import tailnet
import tls
from common import (
    CONFIG_DIR, DAY_S, GB, JOB_PATH_FILE, LISTEN_HOST, LOG_DIR, MIN_PYTHON, PRIVATE_DIR_MODE, SERVER_LABEL, URL_FILE,
    VNC_PORT, XTERM_FILE, is_push_ready, job_python, listen_port, network_listen, read_first_line, run, tailscale_state, uses_tailscale,
)

CONNECT_TIMEOUT_S = 2
SCREEN_SHARING_PANE = 'x-apple.systempreferences:com.apple.Sharing-Settings.extension'
SCREEN_RECORDING_PANE = 'x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture'
FIREWALL_PANE = 'x-apple.systempreferences:com.apple.Network-Settings.extension?Firewall'
# Asks macOS about the calling process, so it only tells the truth from inside the server.
# argv[1] is CGPreflightScreenCaptureAccess (just look) or CGRequestScreenCaptureAccess
# (look, and if not granted show the system prompt and add this Python to the list)
SCREEN_CAPTURE_SNIPPET = (
    'import ctypes, sys\n'
    "ask = getattr(ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics'), sys.argv[1])\n"
    'ask.restype = ctypes.c_bool\n'
    'sys.exit(0 if ask() else 1)\n'
)
SCREEN_CAPTURE_TIMEOUT_S = 10
# Why the Mac password is asked for, by check id: said right before sudo asks
SUDO_REASONS = {
    'firewall': 'let phones through the macOS firewall to Lemon',
}
KEEP_AWAKE_REASON = 'keep this Mac awake and restart it after a power cut'
# Below this Lemon itself starts failing: uploads, logs and the video capture need room
DISK_LOW_BYTES = 2 * GB
PMSET = '/usr/bin/pmset'
# The power settings of a Mac that stays reachable with nobody at it: back on
# after a power cut, wakes for the network, never sleeps. Lemon only reads
# them (check_reachable); install.sh --keep-awake sets them, once, when asked
KEEP_AWAKE = {'autorestart': '1', 'womp': '1', 'sleep': '0'}
KEEP_AWAKE_COMMAND = [PMSET, '-a'] + [part for item in KEEP_AWAKE.items() for part in item]
ALWAYS_ON_DOC = 'docs/always-on.md'
FIX_ALL = 'lemon doctor --fix'
KEY_EXCHANGE_NAMES = {
    tls.KEX_HYBRID: 'post-quantum hybrid key exchange',
    tls.KEX_CLASSICAL: 'classical TLS 1.3',
    tls.KEX_TLS12: 'TLS 1.2',
    '': 'not measured (no answer)',
}
OWN_HTTPS = "Lemon's own HTTPS"
# How each way in gets the hybrid when it is measured without it
BETTER_KEY_EXCHANGE = {
    'Tailscale': 'update Tailscale',
    OWN_HTTPS: 'run Lemon on a Python built with OpenSSL 3.5 or newer (brew install python), then from your copy of Lemon: ./install.sh --python auto',
}
REINSTALL = 'lemon update   (or run install.sh again from your copy of Lemon)'


def check(check_id, title, ok, detail='', problem='', fix='', sudo=None, pane='', auto=''):
    is_failing = ok is False
    return {
        'id': check_id, 'title': title, 'ok': ok, 'detail': detail,
        'problem': problem if is_failing else '', 'fix': fix if is_failing else '',
        'sudo': (sudo or []) if is_failing else [], 'pane': pane if is_failing else '',
        'auto': auto if is_failing else '',
    }


def is_listening(port):
    try:
        with socket.create_connection((LISTEN_HOST, port), CONNECT_TIMEOUT_S):
            return True
    except OSError:
        return False


class SudoError(Exception):
    """sudo could not run, and what the person should do instead."""


def sudo_line(commands):
    """Several root commands as the one line a person can paste: a single password prompt."""
    if len(commands) == 1:
        return 'sudo ' + shlex.join(commands[0])
    return 'sudo sh -c ' + shlex.quote(' && '.join(shlex.join(command) for command in commands))


def run_sudo(commands):
    """
    Run these commands as root with one sudo, in this terminal (sudo asks for
    the password itself; Lemon never sees or keeps it). Without a terminal
    there is nobody to ask: the error carries the line to run by hand.
    """
    line = sudo_line(commands)
    if not sys.stdin.isatty():
        raise SudoError('this needs your Mac password once. Run it yourself in Terminal:\n  ' + line)
    argv = shlex.split(line)
    if os.spawnvp(os.P_WAIT, argv[0], argv) != 0:
        raise SudoError('sudo did not run it (wrong password or cancelled)')


def job_program(name):
    """A program as Lemon's background services find it: on the PATH install.sh gave them."""
    return shutil.which(name, path=read_first_line(JOB_PATH_FILE) or None)


# ---------- the checks ----------

def check_server():
    port = listen_port()
    if is_listening(port):
        return check('server', 'Lemon server', True, f'running on port {port}')
    if not launchd.has_agent(SERVER_LABEL):
        return check('server', 'Lemon server', False, 'not installed', 'Lemon is not running on the Mac', REINSTALL)
    return check(
        'server', 'Lemon server', False, f'not answering on port {port} (log: {os.path.join(LOG_DIR, SERVER_LABEL + ".log")})',
        'Lemon is not running on the Mac', f'launchctl kickstart -k {launchd.domain()}/{SERVER_LABEL}', auto='restart-server',
    )


def check_python():
    python = job_python()
    code, out = run([python, '-c', 'import sys; print("%d.%d.%d" % sys.version_info[:3])'])
    version = tuple(int(part) for part in out.strip().split('.')) if code == 0 else ()
    if version[:2] >= MIN_PYTHON:
        return check('python', 'Python', True, f"{python} ({out.strip()})")
    wanted = '.'.join(str(part) for part in MIN_PYTHON)
    found = f'{python} is {out.strip()}, Lemon needs {wanted} or newer' if version else f'{python} is gone (upgraded or removed)'
    return check('python', 'Python', False, found, 'Lemon lost its Python on the Mac', REINSTALL)


def check_listener():
    listen = network_listen()
    if not listen:
        return check('https', OWN_HTTPS, None, 'not used (Tailscale only)')
    if is_listening(listen[1]):
        return check('https', OWN_HTTPS, True, f'listening on port {listen[1]}')
    return check(
        'https', OWN_HTTPS, False, f'nothing is listening on port {listen[1]}',
        f'{OWN_HTTPS} is not running on the Mac', f'launchctl kickstart -k {launchd.domain()}/{SERVER_LABEL}', auto='restart-server',
    )


def check_certificate():
    if not network_listen():
        return check('certificate', 'Certificate', None, "not needed: Tailscale brings its own")
    info = tls.server_info()
    names = tls.server_names()
    wanted_dns, wanted_ips = tls.wanted_names(should_note=False)
    missing = [name for name in wanted_dns + wanted_ips if name not in names]
    days_left = int((info.get('notAfter', 0) - time.time()) // DAY_S)
    if not names or days_left < 0 or missing:
        found = 'missing' if not names else 'expired' if days_left < 0 else f"does not cover {', '.join(missing)}"
        return check(
            'certificate', 'Certificate', False, found, "Lemon's certificate needs renewing on the Mac",
            'lemon cert renew', auto='renew-certificate',
        )
    uncovered = tls.uncovered_dns()
    if uncovered:
        return check(
            'certificate', 'Certificate', False, f"{', '.join(uncovered)} was added after the certificate authority was made",
            fix='lemon cert renew --new-ca   (every phone then installs the new certificate again)',
        )
    return check('certificate', 'Certificate', True, f"valid {days_left} more days for {', '.join(names)} (renews itself)")


def check_encryption():
    """
    What each way in agrees its session keys with, measured with a handshake
    (tls.key_exchange). A note, never a failure: all of them are encrypted,
    and the hybrid only adds protection against a future quantum computer.
    """
    found = {}
    if uses_tailscale():
        try:
            name = tailnet.dns_name()
        except tailnet.TailnetError:
            # check_tailscale reports that; here there is just nothing to measure
            name = ''
        found['Tailscale'] = tls.key_exchange(name, tailnet.HTTPS_PORT, name) if name else ''
    listen = network_listen()
    if listen:
        found[OWN_HTTPS] = tls.key_exchange(LISTEN_HOST, listen[1])
    if all(kex == tls.KEX_HYBRID for kex in found.values()):
        return check('encryption', 'Encryption', True, f"{KEY_EXCHANGE_NAMES[tls.KEX_HYBRID]} with phones that offer it ({' and '.join(found)})")
    detail = '; '.join(f'{way}: {KEY_EXCHANGE_NAMES[kex]}' for way, kex in found.items())
    advice = [f'on {way}, {BETTER_KEY_EXCHANGE[way]}' for way, kex in found.items() if kex not in (tls.KEX_HYBRID, '')]
    return check('encryption', 'Encryption', None, detail + (f". For the post-quantum hybrid {'; '.join(advice)}" if advice else ''))


def check_firewall():
    if not network_listen():
        return check('firewall', 'macOS firewall', None, 'not in the way: Tailscale comes in through localhost')
    found = firewall.status()
    app = found['app']
    if found['state'] == firewall.STATE_OK:
        return check('firewall', 'macOS firewall', True, 'lets phones through' if app else 'off')
    problem = "The Mac's firewall is blocking phones on Lemon's own HTTPS (on the Mac: lemon doctor --fix)"
    if found['state'] == firewall.STATE_BLOCK_ALL:
        return check(
            'firewall', 'macOS firewall', False, '"Block all incoming connections" is on', problem,
            'System Settings > Network > Firewall > Options: switch off "Block all incoming connections"', pane=FIREWALL_PANE,
        )
    commands = firewall.sudo_commands(app)
    return check(
        'firewall', 'macOS firewall', False, f'{app} is not allowed to accept connections (a Python upgrade moves it)',
        problem, sudo_line(commands), sudo=commands,
    )


def check_devices():
    """A paired phone's cookie works for the address it paired on, and nowhere else."""
    if not network_listen():
        return check('devices', 'Paired devices', None, f'{len(auth.list_devices())} (your Tailscale login needs no pairing)')
    devices = auth.list_devices()
    # Every address a phone can have paired on: the certificate's, and the tailnet one
    names = tls.server_names() + [urllib.parse.urlsplit(read_first_line(URL_FILE)).hostname]
    stranded = [d for d in devices if d.get('host') and d['host'] not in names]
    if stranded:
        listed = ', '.join(f"{d['name']} ({d['host']})" for d in stranded)
        return check(
            'devices', 'Paired devices', False, f'paired on an address this Mac no longer has: {listed}',
            fix='lemon pair   (pair it again on a current address; `lemon unpair ID` removes the old entry)',
        )
    return check('devices', 'Paired devices', True if devices else None, f'{len(devices)} paired' if devices else 'none yet: lemon pair')


def check_tailscale():
    if not uses_tailscale():
        return [check('tailscale', 'Tailscale', None, 'not used')]
    state = tailscale_state()
    if state != 'Running':
        found = f'is {state.lower()}' if state else 'is not installed'
        return [check(
            'tailscale', 'Tailscale', False, found, f'Tailscale {found} on the Mac',
            'Open Tailscale on the Mac and sign in' if state else 'Install Tailscale (https://tailscale.com/download), sign in, then: ' + FIX_ALL,
        )]
    found = [check('tailscale', 'Tailscale', True, 'connected')]
    try:
        is_published = tailnet.is_published()
        address = f'https://{tailnet.dns_name()}/'
    except tailnet.TailnetError as err:
        return found + [check('tailscale-serve', 'Tailnet address', False, str(err), 'Lemon is not published on your tailnet', FIX_ALL)]
    if is_published:
        return found + [check('tailscale-serve', 'Tailnet address', True, address)]
    return found + [check(
        'tailscale-serve', 'Tailnet address', False, 'tailscale serve does not point at Lemon',
        'Lemon is not published on your tailnet (on the Mac: lemon doctor --fix)', FIX_ALL, auto='publish',
    )]


def check_screen_sharing():
    if is_listening(VNC_PORT):
        return check('screen-sharing', 'Screen Sharing', True, 'on')
    return check(
        'screen-sharing', 'Screen Sharing', False, 'off: no trackpad or keyboard on the phone',
        'Screen Sharing is off on the Mac', 'System Settings > General > Sharing: switch on Screen Sharing', pane=SCREEN_SHARING_PANE,
    )


def screen_recording(should_request=False):
    """
    May this process record the screen? True, False, or None when macOS will
    not say. should_request also shows the system prompt and puts this Python
    on the Screen Recording list, so the person only has to flip its switch.
    """
    function = 'CGRequestScreenCaptureAccess' if should_request else 'CGPreflightScreenCaptureAccess'
    try:
        code = subprocess.run(
            [sys.executable, '-c', SCREEN_CAPTURE_SNIPPET, function], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=SCREEN_CAPTURE_TIMEOUT_S,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(code)


def request_screen_recording():
    """What POST /cli/screen-recording runs, inside the server (see the module note)."""
    return bool(screen_recording(should_request=True))


def check_screen_recording(is_server):
    title = 'Screen Recording permission'
    is_granted = screen_recording() if is_server else None
    if is_granted is None:
        return check('screen-recording', title, None, 'unknown: only the running server can tell')
    if is_granted:
        return check('screen-recording', title, True, 'granted: smooth video')
    return check(
        'screen-recording', title, False, 'not granted: the screen works, on the slower classic picture',
        'Smooth video needs the Screen Recording permission on the Mac',
        'System Settings > Privacy & Security > Screen & System Audio Recording: switch on Python (or python3)',
        pane=SCREEN_RECORDING_PANE, auto='request-screen-recording',
    )


def check_programs():
    found = []
    ffmpeg = job_program('ffmpeg')
    found.append(
        check('ffmpeg', 'ffmpeg', True, ffmpeg) if ffmpeg
        else check('ffmpeg', 'ffmpeg', False, 'not found: no smooth video', 'ffmpeg is missing on the Mac', 'brew install ffmpeg && ' + REINSTALL)
    )
    try:
        found.append(check('tmux', 'tmux', True, sessions.tmux_binary()))
    except sessions.SessionError:
        found.append(check(
            'tmux', 'tmux', False if sessions.load() else None, 'not installed: no sessions, and the Terminal ends when the connection drops',
            'tmux is missing on the Mac, so sessions cannot run', 'brew install tmux && ' + REINSTALL,
        ))
    else:
        is_ready = launchd.is_loaded(sessions.RESTORE_LABEL)
        found.append(check(
            'sessions-restore', 'Sessions after a restart', is_ready, 'reopened at login' if is_ready else 'the job that reopens them at login is not loaded',
            fix=FIX_ALL, auto='sessions-restore',
        ))
    found.append(
        check('terminal', 'Terminal files (xterm.js)', True, 'installed') if os.path.exists(XTERM_FILE)
        else check('terminal', 'Terminal files (xterm.js)', False, 'missing: the download failed at install', fix=REINSTALL)
    )
    found.append(check(
        'notifications', 'Notifications (Web Push)', True if is_push_ready() else None,
        'ready' if is_push_ready() else 'not set up (optional; needs the internet once): ' + REINSTALL,
    ))
    return found


def pmset_values():
    """The live power settings that decide whether the Mac stays reachable, e.g. {'autorestart': '1', 'womp': '1', 'sleep': '0'}."""
    _, out = run([PMSET, '-g'])
    values = {}
    for key in KEEP_AWAKE:
        match = re.search(rf'^\s*{key}\s+(\d+)', out, re.MULTILINE)
        values[key] = match.group(1) if match else ''
    return values


def is_desktop():
    """A Mac with no battery (mini, Studio, iMac): the kind that is left running with nobody at it."""
    return 'InternalBattery' not in run([PMSET, '-g', 'batt'])[1]


def filevault_on():
    _, out = run(['/usr/bin/fdesetup', 'status'])
    return 'FileVault is On' in out


def should_offer_keep_awake():
    """Is this a desktop Mac that would sleep, or stay off after a power cut? (install.sh asks about it once.)"""
    return is_desktop() and pmset_values() != KEEP_AWAKE


def check_reachable():
    """
    Advice, never a failure: Lemon works the same on a Mac that sleeps, and a
    laptop that sleeps is normal. Lemon changes none of this by itself.
    """
    values = pmset_values()
    gaps = []
    if values['sleep'] != KEEP_AWAKE['sleep']:
        gaps.append('sleeps when idle')
    if values['autorestart'] != KEEP_AWAKE['autorestart']:
        gaps.append('stays off after a power cut')
    if values['womp'] != KEEP_AWAKE['womp']:
        gaps.append('does not wake for the network')
    unlock = '; FileVault is on, so after a power cut someone must unlock it at the Mac' if filevault_on() else ''
    if not gaps:
        return check('reachable', 'Stays reachable', True, 'never sleeps, restarts after a power cut' + unlock)
    found = f"this Mac {', '.join(gaps)}"
    if not is_desktop():
        return check('reachable', 'Stays reachable', None, f'{found} (normal for a laptop; see {ALWAYS_ON_DOC})')
    return check('reachable', 'Stays reachable', None, f'{found}{unlock}. To change that: {sudo_line([KEEP_AWAKE_COMMAND])}  (see {ALWAYS_ON_DOC})')


def check_display():
    """
    "Match my phone's shape" (display.py). Off is how Lemon comes, and never a
    failure; on, the one thing that can be wrong is the helper that makes the display.
    """
    title = "Match my phone's shape"
    found = display.status()
    if not found['match']:
        why = ' (it switched itself off when the display could not be made; `lemon display match on` tries again)' if found['note'] else ''
        return check('display', title, None, f'off: the Mac keeps its own screen{why}')
    problem = "Your Mac cannot take your phone's shape right now"
    if not display.is_helper_built():
        if display.has_developer_tools():
            return check('display', title, True, 'on; its helper is built when a phone next connects')
        return check(
            'display', title, False, "on, but its helper cannot be built: Apple's command line tools are missing", problem,
            'xcode-select --install   (or switch it off: lemon display match off)',
        )
    if not display.helper_works():
        return check(
            'display', title, False, 'on, but this macOS no longer lets Lemon make a display', problem,
            'lemon display match off   (the Mac keeps its own screen, as it does by default)',
        )
    size = found['size']
    return check('display', title, True, f"on: the Mac's screen is {size[0]}x{size[1]} for the phone right now" if size else 'on: helper built and working')


def check_machine():
    found = []
    usage = shutil.disk_usage('/')
    free_gb = usage.free // GB
    found.append(check(
        'disk', 'Disk', usage.free >= DISK_LOW_BYTES, f'{free_gb} GB free of {usage.total // GB} GB',
        f'The Mac\'s disk is almost full ({free_gb} GB free)', 'Free some space on the Mac',
    ))
    mode = os.stat(CONFIG_DIR).st_mode & 0o777 if os.path.isdir(CONFIG_DIR) else PRIVATE_DIR_MODE
    found.append(check(
        'private-files', 'Settings folder', mode == PRIVATE_DIR_MODE, f'{CONFIG_DIR} is private to you' if mode == PRIVATE_DIR_MODE else f'{CONFIG_DIR} is open to others (mode {mode:o})',
        fix=f'chmod -R go-rwx {CONFIG_DIR}', auto='private-files',
    ))
    return found


def checks(is_server=False):
    """Every check, in the order a person would fix them. `is_server`: called from inside the running server."""
    return [
        check_server(), check_python(), *check_tailscale(), check_listener(), check_certificate(), check_encryption(),
        check_firewall(), check_devices(), check_screen_sharing(), check_screen_recording(is_server), *check_programs(),
        check_display(), *check_machine(), check_reachable(),
    ]


def health(found):
    """
    What /api/health and `lemon health` report: is Lemon working? `found` is
    checks(); every one that fails and matters to the person holding the
    phone becomes a warning, in plain words.
    """
    views = sessions.list_sessions()
    stale = sum(1 for view in views if view['reason'] == sessions.REASON_RESTART)
    return {
        'checked': int(time.time()),
        'sessions': sessions.summary(views),
        'checks': found,
        'warnings': [c['problem'] for c in found if c['ok'] is False and c['problem']]
        + ([f'{stale} session(s) stopped by a restart'] if stale else []),
    }


# ---------- fixes that need nobody ----------

def restart_server():
    run(['launchctl', 'kickstart', '-k', f'{launchd.domain()}/{SERVER_LABEL}'])


def make_files_private():
    for folder, _, files in os.walk(CONFIG_DIR):
        os.chmod(folder, PRIVATE_DIR_MODE)
        for name in files:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                os.chmod(path, os.stat(path).st_mode & 0o700)


# Name (a check's `auto`) -> what to run. 'request-screen-recording' is not
# here: only the server can ask for it, so the CLI sends it there (bin/lemon)
AUTO_FIXES = {
    'restart-server': restart_server,
    'renew-certificate': lambda: tls.ensure_certs(should_force=True),
    'publish': tailnet.publish,
    'private-files': make_files_private,
    'sessions-restore': sessions.ensure_restore_agent,
}
