"""
Lemon's LaunchAgents, written and removed in one place: the server
(install.sh) and the job that reopens sessions at login (sessions.py) both
come through here.

  launchd.py write LABEL -- PROGRAM ARGS...
  launchd.py remove LABEL

Every agent runs as the user, gets the PATH install.sh found python and
ffmpeg on, and logs to ~/Library/Logs/Lemon/LABEL.log.
"""
import argparse
import os
import plistlib
import sys

from common import JOB_PATH_FILE, LABEL_PREFIX, LAUNCH_AGENTS_DIR, LOG_DIR, listen_port, read_first_line, run

THROTTLE_S = 10
DEFAULT_JOB_PATH = '/usr/bin:/bin:/usr/sbin:/sbin'
# A sandboxed second install (CONTRIBUTING.md) is one whose labels were renamed.
# Its services must stay in the sandbox too, so they are handed the same overrides
SANDBOX_MARK = 'LEMON_LABEL_PREFIX'
SANDBOX_VARIABLES = ('HOME', 'LEMON_LABEL_PREFIX', 'LEMON_TMUX_SOCKET', 'TMUX_TMPDIR')


def plist_path(label):
    return os.path.join(LAUNCH_AGENTS_DIR, label + '.plist')


def domain():
    return f'gui/{os.getuid()}'


def agent_plist(label, args, is_once=False):
    """A long-running job (KeepAlive) by default; with is_once, a job that runs once at login."""
    log = os.path.join(LOG_DIR, label + '.log')
    plist = {
        'Label': label,
        'ProgramArguments': list(args),
        'EnvironmentVariables': {
            'PATH': os.environ.get('LEMON_JOB_PATH') or read_first_line(JOB_PATH_FILE) or DEFAULT_JOB_PATH,
            'LEMON_PORT': str(listen_port()),
            **({name: os.environ[name] for name in SANDBOX_VARIABLES if name in os.environ} if SANDBOX_MARK in os.environ else {}),
        },
        'RunAtLoad': True,
        'StandardOutPath': log,
        'StandardErrorPath': log,
    }
    if not is_once:
        plist['KeepAlive'] = True
        plist['ThrottleInterval'] = THROTTLE_S
    return plist


def write_agent(label, args, is_once=False):
    """Write the agent's plist and (re)load it, so it runs now and at every login."""
    if not label.startswith(LABEL_PREFIX):
        raise ValueError(f'not a Lemon label: {label}')
    os.makedirs(LAUNCH_AGENTS_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    path = plist_path(label)
    with open(path, 'wb') as f:
        plistlib.dump(agent_plist(label, args, is_once), f)
    run(['launchctl', 'bootout', domain(), path])
    code, _ = run(['launchctl', 'bootstrap', domain(), path])
    if code != 0:
        # The usual reason: run over SSH while nobody is logged in at the Mac's screen
        raise RuntimeError(f'launchctl could not load {label}. Lemon runs as you, in your login session: log in on the '
                           "Mac's screen (or over Screen Sharing) as this user, then run this again")


def remove_agent(label):
    """Unload and delete an agent. True if it was there."""
    path = plist_path(label)
    if not os.path.exists(path):
        return False
    run(['launchctl', 'bootout', domain(), path])
    os.unlink(path)
    return True


def has_agent(label):
    return os.path.exists(plist_path(label))


def is_current(label, args, is_once=False):
    """Is the agent's plist on disk exactly what write_agent would write now?"""
    try:
        with open(plist_path(label), 'rb') as f:
            return plistlib.load(f) == agent_plist(label, args, is_once)
    except (OSError, plistlib.InvalidFileException):
        return False


def is_loaded(label):
    """Does launchd know the agent right now (installed and not booted out)?"""
    return run(['launchctl', 'print', f'{domain()}/{label}'])[0] == 0


def main():
    parser = argparse.ArgumentParser(prog='launchd.py')
    commands = parser.add_subparsers(dest='command', required=True)
    write = commands.add_parser('write')
    write.add_argument('label')
    write.add_argument('program', nargs=argparse.REMAINDER)
    remove = commands.add_parser('remove')
    remove.add_argument('label')
    args = parser.parse_args()
    if args.command == 'write':
        program = args.program[1:] if args.program[:1] == ['--'] else args.program
        if not program:
            parser.error('write needs -- PROGRAM ARGS...')
        write_agent(args.label, program)
    else:
        remove_agent(args.label)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as err:
        sys.exit(f'launchd.py: {err}')
