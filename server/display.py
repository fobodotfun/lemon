"""
"Match my phone's shape": while a phone is watching, the Mac's screen takes
the phone's shape; when nobody is, the Mac has its own screen back.

Off unless the owner switches it on (Settings in the app, or
`lemon display match on`): a property of the Mac, kept in
~/.config/lemon/display.json. With it off Lemon never touches the display.

The parts, all through files, because the server runs every connection in
its own process:

  the setting    display.json: {"match": bool, "note": why it last switched itself off}
  viewers        state/display/viewers/PID: one file per open screen
                 connection (video or VNC), held by serve.py for as long as
                 the connection lives. A dead PID does not count.
  the shape      state/display/shape.json: the Mac's area on the phone, in
                 CSS px, as the app last sent it (POST /api/display/shape).
                 Several phones at once: the one that asked last wins.
  the display    state/display/state.json, written by the supervisor: what
                 the Mac's screen is now, and a count ("generation") of every
                 change to the Mac's displays, Lemon's own or not (a monitor
                 plugged in, woken, another resolution). serve.py watches it
                 to restart a video capture on the new screen, and the phone
                 gets it with every inbox reply to check its Screen Sharing
                 session against the new arrangement (screens.py): a capture
                 or a session opened before a change keeps showing, and
                 pointing at, the screen as it was.

The supervisor (`display.py supervise SERVER_PID`, started by serve.py) is
the only thing that changes the display. A few times a second it works out
what the screen should be: the phone's shape while the setting is on and a
viewer is there (or left less than GRACE_S ago, so a reconnect or a rotation
does not flip the Mac back and forth), else the Mac's own. To change it, it
ends the helper that holds the current display and starts one for the new
size (display_helper.m: one size per process).

Nothing can leave the Mac in a phone's shape: the display lives only as long
as its helper, the helper ends when the supervisor does (it watches both the
supervisor's process and the pipe from it), and the supervisor ends when
the server does.

The helper uses a private macOS API that an update can take away. If the
display cannot be made, the setting switches itself off with a note for the
phone, and the Mac carries on with its own screen.
"""
import contextlib
import os
import select
import signal
import subprocess
import sys
import time

import screens
import store
from common import APP_DIR, CONFIG_DIR, SERVER_DIR, STATE_DIR, ensure_private_dir, read_json, remove_if_exists, run, write_json

CONFIG_FILE = os.path.join(CONFIG_DIR, 'display.json')
RUN_DIR = os.path.join(STATE_DIR, 'display')
VIEWERS_DIR = os.path.join(RUN_DIR, 'viewers')
SHAPE_FILE = os.path.join(RUN_DIR, 'shape.json')
STATE_FILE = os.path.join(RUN_DIR, 'state.json')

HELPER_SOURCE = os.path.join(SERVER_DIR, 'display_helper.m')
# Built on the Mac the first time the setting is switched on. Outside server/,
# which every install replaces. The override is for the tests: a script that
# pretends, since most machines that run them have no screen to change
GIVEN_HELPER = os.environ.get('LEMON_DISPLAY_HELPER')
HELPER_BINARY = GIVEN_HELPER or os.path.join(APP_DIR, 'display', 'lemon-display')
HELPER_FRAMEWORKS = ('Foundation', 'CoreGraphics', 'IOKit')
CLANG = '/usr/bin/clang'
BUILD_TIMEOUT_S = 120
# Waking a sleeping monitor and waiting for it to settle is most of this
HELPER_START_TIMEOUT_S = 30
HELPER_STOP_TIMEOUT_S = 10

# Mac pixels per CSS pixel of the phone. At 2 an upright phone is a Mac about
# 860 wide: macOS still fits its windows, and its text is small but sharp
SCALE = 2
# Narrower than this and macOS's own windows no longer fit
MIN_SIDE = 640
# The longest side the hardware H.264 encoder takes (capture.sh)
MAX_SIDE = 4096
# Screen capture shears the picture diagonally at other widths (1338 did, 1344 is fine)
WIDTH_STEP = 16
MAX_CSS_SIDE = 10000

TICK_S = 0.25
# A waking monitor is swapped for a stand-in display and back, in steps: an arrangement counts once it has held still this long
LAYOUT_QUIET_S = 1.0
# How long the Mac keeps the phone's shape after the last viewer left: long enough that a look at another app and back costs no change of screen
GRACE_S = 300

# One calm line for the phone (a toast), said once when the setting switches itself off
NOTE_FAILED = "Your Mac couldn't take your phone's shape. It is showing its own screen."
NO_TOOLS = "This needs Apple's command line tools on the Mac, once. On the Mac run: xcode-select --install   then switch it on again."
NO_API = 'This version of macOS no longer lets Lemon make a display, so the setting stays off.'
BUILD_FAILED = 'Lemon could not build its display helper on the Mac. `lemon doctor` on the Mac says more.'


class DisplayError(Exception):
    """The setting cannot be switched on; the text is fit to show the person."""


def log(text):
    # stderr: the server's log either way, and never in the way of `lemon --json`
    print(f'{time.strftime("%F %T")} [display] {text}', file=sys.stderr, flush=True)


# ---------- the setting ----------

def settings():
    """{'match': is the setting on, 'note': why it last switched itself off ('' when it did not)}."""
    saved = read_json(CONFIG_FILE, {})
    saved = saved if isinstance(saved, dict) else {}
    return {'match': saved.get('match') is True, 'note': str(saved.get('note') or '')}


def save_settings(is_on, note=''):
    write_json(CONFIG_FILE, {'match': is_on, 'note': note})
    # The phone hears of it through its inbox long-poll
    store.touch()


def set_match(is_on):
    """Switch the setting. On builds the helper first: raises DisplayError when this Mac cannot have one."""
    if is_on:
        build_helper()
    save_settings(is_on)


def has_developer_tools():
    """Are Apple's command line tools here? /usr/bin/clang alone proves nothing: without them it is a stub that opens an install dialog."""
    code, out = run(['/usr/bin/xcode-select', '-p'])
    return code == 0 and os.path.isdir(out.strip())


def is_helper_built():
    """Is there a helper at least as new as its source (an update brings a new source)?"""
    if GIVEN_HELPER:
        return True
    try:
        return os.path.getmtime(HELPER_BINARY) >= os.path.getmtime(HELPER_SOURCE)
    except OSError:
        return False


def helper_works():
    """Does the built helper still find the macOS API it needs? Creates nothing."""
    return run([HELPER_BINARY, 'check'])[0] == 0


def build_helper():
    """Compile the helper unless the one there is current, then make sure it works."""
    if not is_helper_built():
        if not has_developer_tools():
            raise DisplayError(NO_TOOLS)
        os.makedirs(os.path.dirname(HELPER_BINARY), exist_ok=True)
        # Built beside the old one and swapped in: a failed build leaves a working helper alone
        fresh = HELPER_BINARY + '.new'
        frameworks = [part for name in HELPER_FRAMEWORKS for part in ('-framework', name)]
        code, out = run([CLANG, '-fobjc-arc', '-O1', *frameworks, '-o', fresh, HELPER_SOURCE], timeout_s=BUILD_TIMEOUT_S, should_merge_stderr=True)
        if code != 0:
            remove_if_exists(fresh)
            log(f'the helper did not build: {out.strip()[-800:]}')
            raise DisplayError(BUILD_FAILED)
        os.replace(fresh, HELPER_BINARY)
    if not helper_works():
        raise DisplayError(NO_API)


# ---------- viewers and the shape they ask for ----------

@contextlib.contextmanager
def watching():
    """Held around a screen connection (video or VNC): this process counts as a viewer for as long."""
    ensure_private_dir(RUN_DIR)
    ensure_private_dir(VIEWERS_DIR)
    path = os.path.join(VIEWERS_DIR, str(os.getpid()))
    with open(path, 'w'):
        pass
    try:
        yield
    finally:
        remove_if_exists(path)


def is_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def viewers():
    """PIDs of the open screen connections. What a killed one left behind is swept away."""
    try:
        names = os.listdir(VIEWERS_DIR)
    except FileNotFoundError:
        return []
    found = []
    for name in names:
        if name.isdigit() and is_alive(int(name)):
            found.append(int(name))
        else:
            remove_if_exists(os.path.join(VIEWERS_DIR, name))
    return found


def size_for(css_width, css_height):
    """
    The Mac screen (width, height) for an area of the phone given in CSS px:
    the same shape at SCALE, brought inside what macOS and the video encoder
    take. The width is a multiple of WIDTH_STEP and the height follows it, so
    the shape stays the phone's to within a pixel. ValueError for nonsense.
    """
    if isinstance(css_width, bool) or isinstance(css_height, bool) or not all(isinstance(side, (int, float)) for side in (css_width, css_height)):
        raise ValueError('a shape is two numbers')
    if not (0 < css_width <= MAX_CSS_SIDE and 0 < css_height <= MAX_CSS_SIDE):
        raise ValueError('shape out of range')
    width, height = css_width * SCALE, css_height * SCALE
    fit = max(1, MIN_SIDE / min(width, height))
    fit *= min(1, MAX_SIDE / (max(width, height) * fit))
    stepped = min(MAX_SIDE, max(MIN_SIDE, round(width * fit / WIDTH_STEP) * WIDTH_STEP))
    # Only a very long, thin area still falls outside the limits here: it gets the nearest shape that is allowed
    tall = min(MAX_SIDE, max(MIN_SIDE, height * stepped / width))
    return stepped, int(round(tall / 2)) * 2


def request_shape(width, height):
    """A phone says what shape the Mac's area has on it right now, in CSS px. ValueError for nonsense."""
    size_for(width, height)
    write_json(SHAPE_FILE, {'width': width, 'height': height})


def requested_size():
    """The Mac screen the last shape asks for, or None when no phone has sent one."""
    shape = read_json(SHAPE_FILE)
    try:
        return size_for(shape['width'], shape['height'])
    except (TypeError, KeyError, ValueError):
        return None


def state():
    """What the supervisor last wrote: {'generation': changes so far, 'changing': one is under way, 'size': [w, h] or None}."""
    saved = read_json(STATE_FILE, {})
    saved = saved if isinstance(saved, dict) else {}
    size = saved.get('size')
    return {
        'generation': int(saved.get('generation') or 0),
        'changing': saved.get('changing') is True,
        'size': size if isinstance(size, list) and len(size) == 2 else None,
    }


def status():
    """Everything the app, the CLI and doctor show."""
    return {**settings(), 'size': state()['size'], 'viewers': len(viewers())}


def news():
    """What every inbox reply carries: the setting, and 'screen', which changes whenever the Mac's displays do."""
    return {**settings(), 'screen': state()['generation']}


# ---------- the supervisor ----------

class Supervisor:
    """
    Keeps the Mac's screen what it should be. step() is one look at the
    files above; everything it decides on is passed in or read there, so the
    tests drive it with a helper that only pretends.
    """

    def __init__(self):
        self.helper = None
        # What the Mac's screen is now: (width, height) while the helper holds a display, else None
        self.size = None
        self.last_viewer_at = None
        self.generation = state()['generation']
        # The displays as last published, and as last seen with the time they became so
        self.layout = self.seen_layout = screens.layout()
        self.seen_since = 0
        # Whatever a previous supervisor was in the middle of ended with it
        self.publish(is_changing=False)

    def publish(self, is_changing):
        """Tell serve.py's captures and the phones. They act on a new generation, and the captures wait while a change is under way."""
        if not is_changing:
            self.generation += 1
        write_json(STATE_FILE, {'generation': self.generation, 'changing': is_changing, 'size': list(self.size) if self.size else None})
        if not is_changing:
            # The phones hear of it through their inbox long-poll
            store.touch()

    def watch_layout(self, now):
        """Publish a change of the Mac's displays that was not this supervisor's doing, once it has settled."""
        found = screens.layout()
        if found != self.seen_layout:
            self.seen_layout, self.seen_since = found, now
        if found != self.layout and now - self.seen_since >= LAYOUT_QUIET_S:
            self.layout = found
            log('the displays changed')
            self.publish(is_changing=False)

    def wanted(self, now):
        """The size the Mac's screen should have now, or None for its own."""
        if not settings()['match']:
            return None
        if viewers():
            self.last_viewer_at = now
        if self.last_viewer_at is None or now - self.last_viewer_at > GRACE_S:
            return None
        return requested_size()

    def step(self, now):
        if self.helper and self.helper.poll() is not None:
            # Killed, crashed, or macOS took the display back: the Mac is on its own screen already
            log(f'the helper stopped by itself (exit {self.helper.returncode})')
            self.helper = None
            self.size = None
            self.give_up()
            return
        self.watch_layout(now)
        wanted = self.wanted(now)
        if wanted is None and self.size is None:
            return
        if wanted != self.size:
            self.change(wanted)

    def change(self, size):
        self.publish(is_changing=True)
        self.stop_helper()
        problem = self.start_helper(size) if size else ''
        if not size:
            # The next viewer says its own shape: the last phone's must not be waiting for it
            remove_if_exists(SHAPE_FILE)
            self.last_viewer_at = None
            log("the Mac has its own screen back")
        # Published with this change. What macOS still rearranges after it (a monitor that
        # joins the mirroring a moment later) differs from this and is published when it settles
        self.layout = screens.layout()
        if problem:
            log(f'could not make a {size[0]}x{size[1]} display: {problem}')
            self.give_up()
        else:
            self.publish(is_changing=False)

    def give_up(self):
        """The display cannot be had: the setting goes off, with a line for the phone, and the Mac keeps its own screen."""
        remove_if_exists(SHAPE_FILE)
        self.last_viewer_at = None
        save_settings(False, NOTE_FAILED)
        self.publish(is_changing=False)

    def start_helper(self, size):
        """Start a helper holding a display of this size. Returns '' once the Mac's screen is that size, else why not."""
        try:
            build_helper()
            # stderr stays the server's log
            helper = subprocess.Popen([HELPER_BINARY, str(size[0]), str(size[1])], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except DisplayError as err:
            return str(err)
        except OSError as err:
            return f'the helper did not start ({type(err).__name__})'
        self.helper = helper
        ready, _, _ = select.select([helper.stdout], [], [], HELPER_START_TIMEOUT_S)
        answer = helper.stdout.readline().decode('utf-8', 'replace').strip() if ready else 'error no answer in time'
        if answer == f'ok {size[0]} {size[1]}':
            self.size = size
            log(f"the Mac's screen is {size[0]}x{size[1]} for the phone")
            return ''
        self.stop_helper()
        if answer.startswith('error '):
            return answer[len('error '):]
        return f'unexpected answer: {answer[:80]!r}' if answer else 'the helper ended without an answer'

    def stop_helper(self):
        """End the helper, and with it the display. Closing its stdin is the polite way; it gets no second one."""
        helper, self.helper, self.size = self.helper, None, None
        if not helper:
            return
        try:
            helper.stdin.close()
        except OSError:
            pass
        try:
            helper.wait(HELPER_STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            helper.kill()
            helper.wait()
        helper.stdout.close()


def supervise(server_pid):
    """Run until the server is gone (or this is told to stop), then leave the Mac on its own screen."""
    def stop(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    ensure_private_dir(STATE_DIR)
    ensure_private_dir(RUN_DIR)
    supervisor = Supervisor()
    try:
        while is_alive(server_pid) and os.getppid() == server_pid:
            try:
                supervisor.step(time.monotonic())
            except OSError as err:
                # A full disk, a file that cannot be written: said, and tried again
                log(f'{type(err).__name__}: {err}')
            time.sleep(TICK_S)
    finally:
        supervisor.stop_helper()
        supervisor.publish(is_changing=False)


def start_supervisor():
    """What serve.py runs: the supervisor as a process of its own, sharing nothing with the server but its log."""
    # -B when the server runs with it (the tests: nothing is left in the working copy)
    options = ['-B'] if sys.dont_write_bytecode else []
    return subprocess.Popen([sys.executable, *options, os.path.abspath(__file__), 'supervise', str(os.getpid())], stdin=subprocess.DEVNULL)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'supervise' and sys.argv[2].isdigit():
        supervise(int(sys.argv[2]))
    else:
        sys.exit('usage: display.py supervise SERVER_PID')
