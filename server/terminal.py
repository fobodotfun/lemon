"""
A shell on the Mac for the phone's Terminal tab.

A pseudo-terminal, running as the user, is bridged to one WebSocket. What
runs in it is the caller's choice (serve.py):

  - `tmux attach` to the plain Terminal's shell (sessions.shell_argv) or,
    with ?session=NAME, to that Lemon session. Closing the connection only
    detaches: the shell or session keeps running and is there on reconnect.
  - nothing given (no tmux on this Mac): the user's login shell, which then
    lives exactly as long as the connection.

Frames from the phone are binary and start with one type byte:
  0x00  keystrokes, passed to the shell untouched
  0x01  JSON {"cols": N, "rows": N} when the terminal is resized
Frames to the phone are the shell's raw output.
"""
import fcntl
import json
import os
import pty
import select
import signal
import struct
import termios
import time

from common import WS_CLOSE_NORMAL, login_shell, utf8_environment

FRAME_INPUT = 0
FRAME_RESIZE = 1
READ_BYTES = 64 * 1024
SELECT_TIMEOUT_S = 1
# Keeps the connection from looking idle to the proxy and to iOS
PING_EVERY_S = 25
MIN_SIZE = 2
MAX_SIZE = 1000
EXIT_WAIT_S = 2
EXIT_POLL_S = 0.05


def shell_environment(shell):
    """launchd starts the server with a bare environment; give the shell a usable one."""
    env = utf8_environment()
    env.update({'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'TERM_PROGRAM': 'Lemon', 'SHELL': shell})
    return env


def spawn_shell(argv=None):
    """Start the login shell (or argv, e.g. a tmux attach) in a new pty. Returns (pid, master fd)."""
    shell = login_shell()
    pid, master = pty.fork()
    if pid == 0:
        try:
            os.chdir(os.path.expanduser('~'))
            if argv:
                os.execve(argv[0], argv, shell_environment(shell))
            # A leading dash is how a shell is told it is a login shell
            os.execve(shell, ['-' + os.path.basename(shell)], shell_environment(shell))
        finally:
            os._exit(127)
    os.set_blocking(master, False)
    return pid, master


def resize(master, payload):
    """Apply a resize frame; nonsense sizes are ignored."""
    try:
        size = json.loads(payload)
        cols, rows = int(size['cols']), int(size['rows'])
    except (ValueError, KeyError, TypeError):
        return
    if MIN_SIZE <= cols <= MAX_SIZE and MIN_SIZE <= rows <= MAX_SIZE:
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))


def stop_shell(pid, master):
    """Hang up on the shell (and everything in its session) and reap it."""
    os.close(master)
    try:
        os.killpg(pid, signal.SIGHUP)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + EXIT_WAIT_S
    while time.monotonic() < deadline:
        try:
            if os.waitpid(pid, os.WNOHANG)[0]:
                return
        except ChildProcessError:
            return
        time.sleep(EXIT_POLL_S)
    try:
        os.killpg(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    except (ProcessLookupError, ChildProcessError):
        pass


def bridge(handler, argv=None):
    """
    Run a shell (or argv) for one WebSocket until either side ends. `handler`
    is the websockify request handler: it owns the socket and the frame encoding.
    """
    pid, master = spawn_shell(argv)
    client = handler.request
    to_client = []
    has_unsent = False
    to_shell = b''
    next_ping = time.monotonic() + PING_EVERY_S
    try:
        while True:
            # Stop reading the shell while the phone is behind, so `yes` cannot fill memory
            readers = [client] if has_unsent else [client, master]
            writers = ([client] if to_client or has_unsent else []) + ([master] if to_shell else [])
            ins, outs, _ = select.select(readers, writers, [], SELECT_TIMEOUT_S)
            if time.monotonic() > next_ping:
                next_ping = time.monotonic() + PING_EVERY_S
                handler.send_ping()
            if client in outs:
                has_unsent = handler.send_frames(to_client)
                to_client = []
            if client in ins:
                frames, closed = handler.recv_frames()
                for frame in frames:
                    if frame[:1] == bytes([FRAME_INPUT]):
                        to_shell += frame[1:]
                    elif frame[:1] == bytes([FRAME_RESIZE]):
                        resize(master, frame[1:])
                if closed:
                    return
            if master in outs:
                to_shell = to_shell[os.write(master, to_shell):]
            if master in ins:
                try:
                    data = os.read(master, READ_BYTES)
                except OSError:
                    # macOS reports the shell's exit as an I/O error on the pty
                    data = b''
                if not data:
                    while has_unsent or to_client:
                        has_unsent = handler.send_frames(to_client)
                        to_client = []
                    raise handler.CClose(WS_CLOSE_NORMAL, 'shell ended')
                to_client.append(data)
    finally:
        stop_shell(pid, master)
