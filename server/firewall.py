"""
Will the macOS firewall let phones reach Lemon's own HTTPS listener?

Only matters for the network listener (install.sh --network local or both):
`tailscale serve` connects to Lemon on localhost, which the firewall never
filters. With the firewall off (the macOS default) there is nothing to do.

The firewall decides per app, and the app here is the Python that runs the
server. Which Python that is makes all the difference:

  - Apple's own (/usr/bin/python3, from the developer tools) is signed by
    Apple, so the firewall's "automatically allow built-in software" (on by
    default) lets it through with no prompt and no exception, and its path
    never changes.
  - Homebrew's is only ad-hoc signed and lives in a folder named after its
    version. It needs an exception, and every `brew upgrade python` moves it
    to a new folder, which silently drops the exception again. install.sh
    still prefers it for this listener when it is installed: its TLS library
    does post-quantum hybrid key exchange, Apple's does not (tls.py).

Reading the firewall needs no sudo; changing it does. So this module only
says what is wrong and which commands fix it (`sudo_commands`); doctor.py
runs them, together with anything else that needs the password.
"""
import os

from common import job_python, network_listen, run

SOCKETFILTERFW = '/usr/libexec/ApplicationFirewall/socketfilterfw'
CODESIGN = '/usr/bin/codesign'
ALLOWED_MARK = 'Allow incoming connections'
BLOCKED_MARK = 'Block incoming connections'
# `socketfilterfw --getallowsigned` prints one line for each kind of signed software
BUILT_IN_MARK = 'built-in signed software enabled'
DOWNLOADED_MARK = 'downloaded signed software enabled'
# codesign requirements: Apple's own software, and anything signed with an Apple-issued certificate
APPLE_REQUIREMENT = 'anchor apple'
DEVELOPER_REQUIREMENT = 'anchor apple generic'

STATE_OK = 'ok'
STATE_BLOCK_ALL = 'block-all'
STATE_BLOCKED = 'blocked'


def server_app():
    """
    What the firewall sees accepting the connections: the server's Python
    (the one install.sh chose, which may not be the one running this). A
    framework Python (Apple's, Homebrew's, python.org's) runs as the
    Python.app inside its framework, anything else as the binary itself.
    """
    code, out = run([job_python(), '-c', 'import sys; print(sys.base_prefix); print(sys.executable)'])
    prefix, executable = (out.split('\n') + ['', ''])[:2] if code == 0 else ('', job_python())
    app = os.path.join(prefix, 'Resources', 'Python.app')
    # The real path: that is what the process runs as (Homebrew's opt/ is a symlink)
    return os.path.realpath(app if os.path.isdir(app) else executable)


def is_enabled(output):
    return 'enabled' in output.lower() and 'disabled' not in output.lower()


def listed_apps():
    """{real path: is_allowed} for every app on the firewall's list."""
    _, listing = run([SOCKETFILTERFW, '--listapps'])
    apps = {}
    path = ''
    for line in listing.splitlines():
        head, sep, rest = line.partition(' : ')
        if sep and head.strip().isdigit():
            path = rest.strip()
        elif path and (ALLOWED_MARK in line or BLOCKED_MARK in line):
            apps[os.path.realpath(path)] = ALLOWED_MARK in line
            path = ''
    return apps


def is_signed(app, requirement):
    return run([CODESIGN, '--verify', f'-R={requirement}', app], should_merge_stderr=True)[0] == 0


def is_allowed_as_signed(app):
    """Does the firewall let this app in on its signature alone, with no exception?"""
    _, allow_signed = run([SOCKETFILTERFW, '--getallowsigned'])
    allow_signed = allow_signed.lower()
    if BUILT_IN_MARK in allow_signed and is_signed(app, APPLE_REQUIREMENT):
        return True
    return DOWNLOADED_MARK in allow_signed and is_signed(app, DEVELOPER_REQUIREMENT)


def status():
    """
    {'state': STATE_OK | STATE_BLOCK_ALL | STATE_BLOCKED, 'app': path}.
    STATE_OK also when the firewall is off or cannot be read, and when there
    is no network listener to reach.
    """
    if not network_listen() or not os.access(SOCKETFILTERFW, os.X_OK):
        return {'state': STATE_OK, 'app': ''}
    if not is_enabled(run([SOCKETFILTERFW, '--getglobalstate'])[1]):
        return {'state': STATE_OK, 'app': ''}
    app = server_app()
    if is_enabled(run([SOCKETFILTERFW, '--getblockall'])[1]):
        return {'state': STATE_BLOCK_ALL, 'app': app}
    is_allowed = listed_apps().get(app)
    if is_allowed or (is_allowed is None and is_allowed_as_signed(app)):
        return {'state': STATE_OK, 'app': app}
    return {'state': STATE_BLOCKED, 'app': app}


def sudo_commands(app):
    """The commands (each an argv, to run as root) that let `app` accept connections."""
    return [[SOCKETFILTERFW, '--add', app], [SOCKETFILTERFW, '--unblockapp', app]]
