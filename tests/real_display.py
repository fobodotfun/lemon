#!/usr/bin/env python3
"""
"Match my phone's shape" with the real helper, on this Mac's real display:

    ./tests/real_display.py

Not part of ./tests/run.sh: it changes the Mac's screen for a few seconds at
a time (a monitor plugged in shows it), and machines that run the tests
unattended have no screen to change. Run it on a Mac after touching
server/display.py or server/display_helper.m, and after a macOS update.

A sandboxed server (throwaway HOME, as in the tests) gets a viewer that asks
for an upright phone, then a sideways one. Each time the Mac's screen must
become that size; then the server, the supervisor and the helper are killed
in turn, and each time the Mac must be back exactly as it was found:
the same displays, sizes, arrangement and mirroring.
"""
import os
import signal
import subprocess
import sys
import time

# websockify as ./tests/run.sh finds it: the installed copy, else the one it fetched (asked before helpers moves HOME)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBSOCKIFY = next((path for path in (
    os.path.expanduser('~/Library/Application Support/Lemon/vendor/websockify'), os.path.join(REPO, 'tests', '.cache', 'websockify'),
) if os.path.isdir(os.path.join(path, 'websockify'))), None)
if not WEBSOCKIFY:
    sys.exit('websockify is missing: run ./tests/run.sh once, it fetches it')
os.environ.setdefault('LEMON_WEBSOCKIFY', WEBSOCKIFY)

import helpers  # noqa: E402

# The tests' pretend helper and made-up displays are the default in the sandbox: this is the one run that wants the real ones
os.environ.pop('LEMON_DISPLAY_HELPER')
os.environ.pop('LEMON_SCREEN_LAYOUT')

import display  # noqa: E402
import screens  # noqa: E402
import store  # noqa: E402

# Waking a sleeping monitor is most of the first one
CHANGE_WAIT_S = 40
RESTORE_WAIT_S = 15
UPRIGHT = {'width': 430, 'height': 932}
SIDEWAYS = {'width': 932, 'height': 430}


def main_size():
    """The main display's pixels, or None in the moment macOS swaps one display for another and has none."""
    found = screens.layout()
    return next((tuple(shown['pixels']) for shown in found['displays'] if shown['id'] == found['main']), None)


def wait_for(condition, what, wait_s):
    """Seconds until condition() held; ends the run when it never did."""
    started = time.monotonic()
    while time.monotonic() - started < wait_s:
        if condition():
            return time.monotonic() - started
        time.sleep(0.05)
    sys.exit(f'FAILED: timed out waiting for {what}\n  the screen now: {screens.layout()}')


class Run:
    def __init__(self):
        self.before = screens.layout()
        self.server = None
        self.viewer = None

    def start(self):
        store.init()
        self.server = helpers.Server().start()
        self.headers = {'Cookie': self.server.pair(), 'Origin': self.server.origin()}
        self.post('/api/display', {'match': True})
        self.viewer = helpers.WebSocket(self.server.port, '/api/video-test', {'Host': f'127.0.0.1:{self.server.port}', **self.headers})

    def post(self, path, body):
        status, _, data = self.server.request('POST', path, body, self.headers)
        if status != 200:
            sys.exit(f'FAILED: POST {path} answered {status}: {data}')
        return data

    def stop(self):
        if self.viewer:
            self.viewer.close()
        if self.server:
            self.server.stop()
            try:
                os.killpg(self.server.process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def ask(self, name, shape):
        wanted = display.size_for(shape['width'], shape['height'])
        self.post('/api/display/shape', shape)
        took = wait_for(lambda: main_size() == wanted and display.state()['size'] == list(wanted), f'the screen to become {wanted}', CHANGE_WAIT_S)
        print(f'  {name}: the screen is {wanted[0]}x{wanted[1]} after {took:.1f} s')

    def expect_restored(self, after):
        took = wait_for(lambda: screens.layout() == self.before, 'the Mac to be back as it was', RESTORE_WAIT_S)
        print(f'  {after}: the Mac is exactly as it was after {took:.1f} s')

    def child(self, pattern, parent):
        found = subprocess.run(['/usr/bin/pgrep', '-P', str(parent), '-f', pattern], stdout=subprocess.PIPE).stdout.split()
        return int(found[0]) if found else None

    def supervisor(self):
        return self.child('display.py supervise', self.server.process.pid)

    def helper(self):
        return self.child('lemon-display', self.supervisor())


def main():
    run = Run()
    print(f"before: {run.before}")
    try:
        print('a viewer, upright then sideways, then it switches the setting off')
        run.start()
        run.ask('upright', UPRIGHT)
        run.ask('sideways', SIDEWAYS)
        run.ask('upright again', UPRIGHT)
        run.post('/api/display', {'match': False})
        run.expect_restored('switched off')

        print('the helper is killed')
        run.post('/api/display', {'match': True})
        run.ask('upright', UPRIGHT)
        os.kill(run.helper(), signal.SIGKILL)
        run.expect_restored('helper killed')
        wait_for(lambda: display.settings()['note'], 'the setting to switch itself off', RESTORE_WAIT_S)
        print('  and the setting switched itself off, with its note for the phone')

        print('the supervisor is killed')
        run.post('/api/display', {'match': True})
        run.ask('upright', UPRIGHT)
        os.kill(run.supervisor(), signal.SIGKILL)
        run.expect_restored('supervisor killed')
        wait_for(lambda: main_size() == display.size_for(UPRIGHT['width'], UPRIGHT['height']), 'the new supervisor to bring the shape back', CHANGE_WAIT_S)
        print('  and the server started another, which brought the shape back for the viewer still there')

        print('the server is killed')
        os.kill(run.server.process.pid, signal.SIGKILL)
        run.expect_restored('server killed')
        run.stop()

        print('the server, its supervisor and every connection are killed in the same instant')
        run.start()
        run.ask('upright', UPRIGHT)
        helper = run.helper()
        for pid in (run.server.process.pid, run.supervisor()):
            os.kill(pid, signal.SIGKILL)
        run.expect_restored('both killed')
        wait_for(lambda: not display.is_alive(helper), 'the helper to end', RESTORE_WAIT_S)
    finally:
        run.stop()
    run.expect_restored('at the end')
    print('PASSED')


if __name__ == '__main__':
    main()
