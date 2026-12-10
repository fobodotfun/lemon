"""
`lemon doctor --pointer`: is the Mac's real cursor under the pointer the phone
draws? The one question no test with a pretend Mac can answer, and the one
that counts: a pointer that is off by a scale or an offset clicks the wrong thing.

While the check runs (CHECK_FILE holds the time it ends), every inbox reply
tells the app so (seconds left), and the app reports where its pointer is
each time it comes to rest: in points on the Mac's desktop, worked out the
same way it works out what to send (POST /api/pointer). Here, on the Mac,
each report is put beside where macOS says the cursor is (screens.cursor)
and the displays as they are. The person drags the pointer to the corners
on the phone; nobody has to compare anything by eye.

Outside a check the app reports nothing and this costs nothing.
"""
import os
import time

import screens
import store
from common import STATE_DIR, read_json, remove_if_exists, write_json

CHECK_FILE = os.path.join(STATE_DIR, 'pointer-check.json')
REPORT_FILE = os.path.join(STATE_DIR, 'pointer-report.json')
DEFAULT_SECONDS = 60
MAX_SECONDS = 600
# The Mac's cursor may be this far from the phone's pointer, in points
TOLERANCE_POINTS = 2
# Screen Sharing moves the cursor a moment after the phone sent the position
REST_S = 0.5
POLL_S = 0.1
# Further than any desktop reaches: a report beyond it is nonsense
MAX_COORDINATE = 100000


def start(seconds):
    """Ask the phones to report their pointer for this long."""
    remove_if_exists(REPORT_FILE)
    write_json(CHECK_FILE, {'until': time.time() + seconds})
    store.touch()


def stop():
    remove_if_exists(CHECK_FILE)
    remove_if_exists(REPORT_FILE)
    store.touch()


def seconds_left():
    """How much longer the app should report its pointer; 0 when no check runs."""
    saved = read_json(CHECK_FILE, {})
    until = saved.get('until') if isinstance(saved, dict) else None
    return max(0, round(until - time.time())) if isinstance(until, (int, float)) else 0


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > MAX_COORDINATE:
        raise ValueError('not a coordinate')
    return value


def save_report(data):
    """
    The app's pointer at rest: {'x', 'y'} in points on the Mac's desktop,
    {'sent': [x, y]} as sent to Screen Sharing and {'framebuffer': [width,
    height]} of the session it went through. ValueError for anything else;
    dropped when no check runs.
    """
    report = {
        'x': number(data.get('x')), 'y': number(data.get('y')),
        'sent': [number(value) for value in data.get('sent')], 'framebuffer': [number(value) for value in data.get('framebuffer')],
    }
    if len(report['sent']) != 2 or len(report['framebuffer']) != 2:
        raise ValueError('two numbers each')
    if seconds_left():
        write_json(REPORT_FILE, {**report, 'at': time.time()})


def judge(report, real):
    """How far the Mac's real cursor (x, y) is from where the phone says its pointer is, in points."""
    return max(abs(real[0] - report['x']), abs(real[1] - report['y']))


def describe(found):
    """The displays and what the phone is told of them, as lines for a person."""
    lines = []
    for shown in found['displays']:
        x, y, width, height = shown['bounds']
        kind = "Lemon's own" if shown['virtual'] else f"mirrors display {shown['mirrors']}" if shown['mirrors'] else 'main' if shown['id'] == found['main'] else 'beside the main one'
        lines.append(f"  display {shown['id']}: {width:.0f} x {height:.0f} points at ({x:.0f}, {y:.0f}), {shown['pixels'][0]} x {shown['pixels'][1]} pixels ({kind})")
    wanted = screens.mapping(found)['framebuffer']
    lines.append(f"  a session points exactly with a {wanted['width']} x {wanted['height']} framebuffer" if wanted else '  several displays side by side: the session covers all of them')
    return lines


def watch(seconds, say, read_cursor=screens.cursor, read_layout=screens.layout, clock=time.time, sleep=time.sleep):
    """
    Run a check for `seconds`, saying a line (say(text)) for the displays
    whenever they change and for every pointer the phone reports once it has
    rested. Returns (pointers judged, how many were wrong).
    """
    start(seconds)
    judged = wrong = 0
    try:
        deadline = clock() + seconds
        layout = None
        seen_at = None
        while clock() < deadline:
            found = read_layout()
            if found != layout:
                layout = found
                say('The Mac\'s displays:\n' + '\n'.join(describe(found)))
            report = read_json(REPORT_FILE)
            if isinstance(report, dict) and report.get('at') != seen_at and clock() - report['at'] >= REST_S:
                seen_at = report['at']
                real = read_cursor()
                off = judge(report, real)
                judged += 1
                wrong += off > TOLERANCE_POINTS
                wanted = screens.mapping(found)['framebuffer']
                stale = '' if not wanted or report['framebuffer'] == [wanted['width'], wanted['height']] else f"   (its session has a {report['framebuffer'][0]:.0f} x {report['framebuffer'][1]:.0f} framebuffer: of another screen)"
                say(f"  phone's pointer ({report['x']:7.1f}, {report['y']:7.1f})   Mac's cursor ({real[0]:7.1f}, {real[1]:7.1f})   off by {off:5.1f}   {'WRONG' if off > TOLERANCE_POINTS else 'ok'}{stale}")
            sleep(POLL_S)
    finally:
        stop()
    return judged, wrong
