#!/usr/bin/env python3
"""
Stands in for server/display_helper.m in the tests: the same command line and
the same promises, without a display.

  fake_display_helper.py check           exit 0, or 1 when the mode file says `no-api`
  fake_display_helper.py WIDTH HEIGHT    answer "ok WIDTH HEIGHT", then stay until
                                         stdin closes or the parent is gone

While it "holds a display" the file $HOME/fake-display.now reads
"WIDTH HEIGHT PID". $HOME/fake-display.mode makes it misbehave: `fail` (it
answers with an error) or `silent` (it never answers).
"""
import os
import select
import sys

HOME = os.environ['HOME']
NOW_FILE = os.path.join(HOME, 'fake-display.now')
MODE_FILE = os.path.join(HOME, 'fake-display.mode')
PARENT_CHECK_S = 0.1


def mode():
    try:
        with open(MODE_FILE) as f:
            return f.read().strip()
    except OSError:
        return ''


def wait_for_the_end():
    parent = os.getppid()
    while os.getppid() == parent:
        if select.select([sys.stdin], [], [], PARENT_CHECK_S)[0]:
            return


def main():
    if sys.argv[1:] == ['check']:
        return 1 if mode() == 'no-api' else 0
    width, height = sys.argv[1:]
    if mode() == 'fail':
        print('error pretending the display could not be made', flush=True)
        return 1
    if mode() == 'silent':
        wait_for_the_end()
        return 0
    with open(NOW_FILE, 'w') as f:
        f.write(f'{width} {height} {os.getpid()}')
    print(f'ok {width} {height}', flush=True)
    wait_for_the_end()
    os.unlink(NOW_FILE)
    return 0


if __name__ == '__main__':
    sys.exit(main())
