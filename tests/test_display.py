"""
"Match my phone's shape" with a helper that only pretends: the sizes it asks
for, the supervisor's every decision, the API and the CLI, and what happens
when the helper fails or anything in the chain is killed.
"""
import json
import os
import shutil
import signal
import subprocess
import time
import unittest
from unittest import mock

import helpers

import display
import store

WAIT_S = 10
PHONE = {'width': 430, 'height': 932}
PHONE_SIZE = (864, 1872)
SIDEWAYS = {'width': 932, 'height': 430}
SIDEWAYS_SIZE = (1856, 856)
NAL_SPS = 7


def wait_for(condition, what, wait_s=WAIT_S):
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        found = condition()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f'timed out waiting for {what}')


def fake_display():
    """What the pretend helper is "showing": (width, height, pid) of a live one, else None."""
    try:
        with open(os.path.join(helpers.HOME, 'fake-display.now')) as f:
            width, height, pid = (int(part) for part in f.read().split())
    except (OSError, ValueError):
        return None
    return (width, height, pid) if display.is_alive(pid) else None


def set_fake_mode(mode):
    with open(os.path.join(helpers.HOME, 'fake-display.mode'), 'w') as f:
        f.write(mode)


def reset():
    """Back to how Lemon comes: the setting off, no shape, a helper that behaves."""
    store.init()
    set_fake_mode('')
    display.save_settings(False)
    display.remove_if_exists(display.SHAPE_FILE)


class Sizes(unittest.TestCase):
    def test_a_phone_becomes_a_mac_screen_of_its_own_shape(self):
        self.assertEqual(display.size_for(430, 932), PHONE_SIZE)
        self.assertEqual(display.size_for(932, 430), SIDEWAYS_SIZE)
        # The upper half of an unfolded phone
        self.assertEqual(display.size_for(669, 475.5), (1344, 956))
        for css in ((393, 852), (382, 678), (669, 951), (951, 669), (1024, 1366)):
            width, height = display.size_for(*css)
            self.assertEqual((width % display.WIDTH_STEP, height % 2), (0, 0))
            # The phone's shape to within a pixel of the Mac's
            self.assertLess(abs(height - width * css[1] / css[0]), 1.01)

    def test_sizes_stay_inside_what_macos_and_the_encoder_take(self):
        self.assertEqual(display.size_for(300, 500), (640, 1066))
        self.assertEqual(display.size_for(3000, 2000), (4096, 2730))
        for css in ((1, 1), (5000, 50), (50, 5000), (10000, 10000)):
            for side in display.size_for(*css):
                self.assertTrue(display.MIN_SIDE <= side <= display.MAX_SIDE, (css, side))

    def test_nonsense_is_refused(self):
        for css in ((0, 100), (-5, 100), (100, 20000), ('430', 932), (None, 932), (True, 932), (float('nan'), 932)):
            with self.assertRaises(ValueError, msg=css):
                display.size_for(*css)


class Supervision(unittest.TestCase):
    """The supervisor, one step at a time, with the clock in the test's hands."""

    def setUp(self):
        reset()
        self.supervisor = display.Supervisor()
        self.now = 1000.0
        self.addCleanup(self.supervisor.stop_helper)

    def step(self, seconds=0.0):
        self.now += seconds
        self.supervisor.step(self.now)
        return fake_display()

    def test_off_means_the_display_is_never_touched(self):
        display.request_shape(**PHONE)
        with display.watching():
            self.assertIsNone(self.step())
        self.assertIsNone(self.supervisor.helper)
        self.assertIsNone(display.state()['size'])

    def test_no_viewer_or_no_shape_means_no_display(self):
        display.save_settings(True)
        display.request_shape(**PHONE)
        self.assertIsNone(self.step())
        display.remove_if_exists(display.SHAPE_FILE)
        with display.watching():
            self.assertIsNone(self.step())

    def test_a_viewer_gets_its_shape_and_the_mac_goes_back_after_the_grace(self):
        display.save_settings(True)
        display.request_shape(**PHONE)
        before = display.state()['generation']
        with display.watching():
            self.assertEqual(self.step()[:2], PHONE_SIZE)
            pid = fake_display()[2]
            self.assertEqual(display.state(), {'generation': before + 1, 'changing': False, 'size': list(PHONE_SIZE)})
            # Steady: nothing is restarted
            self.assertEqual(self.step(5)[2], pid)
            self.assertEqual(display.state()['generation'], before + 1)
        # Gone, but perhaps only for a moment
        self.assertEqual(self.step(display.GRACE_S - 1)[2], pid)
        with display.watching():
            self.assertEqual(self.step(5)[2], pid)
        self.assertEqual(self.step(display.GRACE_S - 1)[2], pid)
        self.assertIsNone(self.step(2))
        self.assertEqual(display.state(), {'generation': before + 2, 'changing': False, 'size': None})
        # The next viewer says its own shape
        self.assertIsNone(display.requested_size())
        with display.watching():
            self.assertIsNone(self.step())

    def test_a_new_shape_replaces_the_display_and_the_last_one_asked_wins(self):
        display.save_settings(True)
        display.request_shape(**PHONE)
        with display.watching():
            first = self.step()
            display.request_shape(width=700, height=700)
            display.request_shape(**SIDEWAYS)
            second = self.step()
        self.assertEqual(second[:2], SIDEWAYS_SIZE)
        self.assertNotEqual(first[2], second[2])
        self.assertFalse(display.is_alive(first[2]))

    def test_switching_it_off_gives_the_screen_back_at_once(self):
        display.save_settings(True)
        display.request_shape(**PHONE)
        with display.watching():
            self.assertIsNotNone(self.step())
            display.set_match(False)
            self.assertIsNone(self.step())

    def test_a_display_that_cannot_be_made_switches_the_setting_off(self):
        for mode in ('fail', 'silent'):
            with self.subTest(mode=mode):
                reset()
                display.save_settings(True)
                display.request_shape(**PHONE)
                set_fake_mode(mode)
                stamp = store.stamp()
                with display.watching(), mock.patch.object(display, 'HELPER_START_TIMEOUT_S', 0.3):
                    self.assertIsNone(self.step())
                    self.assertEqual(display.settings(), {'match': False, 'note': display.NOTE_FAILED})
                    self.assertNotEqual(store.stamp(), stamp)
                    self.assertEqual((display.state()['changing'], display.state()['size']), (False, None))
                    # And it is left alone: nothing is retried behind the owner's back
                    set_fake_mode('')
                    self.assertIsNone(self.step(1))
                self.assertIsNone(self.supervisor.helper)

    def test_a_helper_that_dies_leaves_the_setting_off_not_a_loop(self):
        display.save_settings(True)
        display.request_shape(**PHONE)
        with display.watching():
            os.kill(self.step()[2], signal.SIGKILL)
            self.supervisor.helper.wait(WAIT_S)
            self.assertIsNone(self.step())
            self.assertEqual(display.settings()['note'], display.NOTE_FAILED)
            self.assertIsNone(self.step(1))

    def test_a_killed_connection_does_not_count_as_a_viewer(self):
        gone = subprocess.Popen(['/usr/bin/true'])
        gone.wait()
        display.ensure_private_dir(display.RUN_DIR)
        display.ensure_private_dir(display.VIEWERS_DIR)
        stale = os.path.join(display.VIEWERS_DIR, str(gone.pid))
        with open(stale, 'w'):
            pass
        self.assertEqual(display.viewers(), [])
        self.assertFalse(os.path.exists(stale))

    def test_switching_on_needs_a_helper_that_works(self):
        set_fake_mode('no-api')
        with self.assertRaises(display.DisplayError) as refusal:
            display.set_match(True)
        self.assertEqual(str(refusal.exception), display.NO_API)
        self.assertFalse(display.settings()['match'])


class DisplayCase(unittest.TestCase):
    """A real server in the sandbox, with the pretend helper behind it."""

    @classmethod
    def setUpClass(cls):
        reset()
        cls.server = helpers.Server().start()
        cls.cookie = cls.server.pair()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        reset()
        wait_for(lambda: fake_display() is None and not display.viewers(), 'the test before to be over')

    def owner(self):
        return {'Cookie': self.cookie, 'Origin': self.server.origin()}

    def post(self, path, body):
        status, _, data = self.server.request('POST', path, body, self.owner())
        return status, data

    def watch(self):
        """A viewer: the test video, the way the app opens the real one."""
        ws = helpers.WebSocket(self.server.port, '/api/video-test', {'Host': f'127.0.0.1:{self.server.port}', **self.owner()})
        self.addCleanup(ws.close)
        self.assertEqual(ws.status, 101)
        return ws


class Api(DisplayCase):
    def test_only_the_owner_on_lemons_own_page(self):
        for headers in ({}, {'Origin': self.server.origin()}, {'Cookie': self.cookie, 'Origin': 'https://evil.example'}):
            self.assertEqual(self.server.request('POST', '/api/display', {'match': True}, headers)[0], 403)
            self.assertEqual(self.server.request('POST', '/api/display/shape', PHONE, headers)[0], 403)
        self.assertFalse(display.settings()['match'])
        self.assertIsNone(display.requested_size())

    def test_off_by_default_and_switched_from_the_phone(self):
        _, _, inbox = self.server.request('GET', '/api/inbox', headers=self.owner())
        self.assertEqual(inbox['display'], {'match': False, 'note': '', 'screen': display.state()['generation']})
        self.assertEqual(self.post('/api/display', {'match': True}), (200, {'match': True, 'note': '', 'size': None, 'viewers': 0}))
        _, _, inbox = self.server.request('GET', '/api/inbox', headers=self.owner())
        self.assertEqual({key: inbox['display'][key] for key in ('match', 'note')}, {'match': True, 'note': ''})
        self.assertEqual(self.post('/api/display', {'match': False})[1]['match'], False)

    def test_bad_requests_change_nothing(self):
        for body in ({}, {'match': 'yes'}, {'match': 1}):
            self.assertEqual(self.post('/api/display', body)[0], 400)
        for body in ({}, {'width': 430}, {'width': 0, 'height': 932}, {'width': '430', 'height': '932'}, {'width': 1e9, 'height': 5}):
            self.assertEqual(self.post('/api/display/shape', body)[0], 400)
        self.assertEqual(display.status(), {'match': False, 'note': '', 'size': None, 'viewers': 0})

    def test_a_mac_that_cannot_have_the_display_says_so_and_stays_off(self):
        set_fake_mode('no-api')
        self.assertEqual(self.post('/api/display', {'match': True}), (409, {'error': display.NO_API}))
        self.assertFalse(display.settings()['match'])


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is not installed')
class Watching(DisplayCase):
    def read_keyframe(self, ws):
        """Read the viewer's stream up to its next keyframe (which opens with the parameter sets): it is still coming."""
        seen = b''
        deadline = time.monotonic() + WAIT_S
        while not any(part and part[0] & 0x1F == NAL_SPS for part in seen.split(b'\x00\x00\x01')[1:]):
            self.assertLess(time.monotonic(), deadline, f'no keyframe in {len(seen)} bytes')
            opcode, payload = ws.receive()
            self.assertNotEqual(opcode, helpers.WS_OPCODE_CLOSE, 'the viewer was dropped')
            seen = seen[-8:] + payload

    def capture_pid(self):
        """The one capture.sh this test's viewer has, or None."""
        listed = subprocess.run(['/bin/ps', '-axo', 'pid=,ppid=,command='], stdout=subprocess.PIPE, universal_newlines=True).stdout.splitlines()
        # A capture whose parent is gone belonged to a viewer of an earlier test: it ends by itself within seconds
        found = [int(line.split()[0]) for line in listed if f'{self.server.app_dir}/server/capture.sh' in line and line.split()[1] != '1']
        self.assertLessEqual(len(found), 1, 'more than one capture for one viewer')
        return found[0] if found else None

    def new_capture(self, old):
        return wait_for(lambda: self.capture_pid() not in (None, old) and self.capture_pid(), 'a new capture on the new screen')

    def test_the_mac_stays_as_it_is_while_the_setting_is_off(self):
        ws = self.watch()
        self.post('/api/display/shape', PHONE)
        self.read_keyframe(ws)
        capture = self.capture_pid()
        self.assertEqual(display.status()['viewers'], 1)
        time.sleep(4 * display.TICK_S)
        self.assertIsNone(fake_display())
        self.assertIsNone(display.state()['size'])
        self.assertEqual(self.capture_pid(), capture)

    def test_a_viewer_gets_its_shape_and_keeps_its_stream_through_every_change(self):
        self.post('/api/display', {'match': True})
        ws = self.watch()
        self.read_keyframe(ws)
        first = self.capture_pid()
        self.post('/api/display/shape', PHONE)
        self.assertEqual(wait_for(fake_display, 'the display')[:2], PHONE_SIZE)
        self.assertEqual(self.post('/api/display/shape', PHONE)[1], {'match': True, 'note': '', 'size': list(PHONE_SIZE), 'viewers': 1})
        # Same connection, a new capture on the new screen: the stream starts again by itself
        second = self.new_capture(first)
        self.read_keyframe(ws)
        self.post('/api/display/shape', SIDEWAYS)
        wait_for(lambda: (fake_display() or ())[:2] == SIDEWAYS_SIZE, 'the display to turn')
        third = self.new_capture(second)
        self.read_keyframe(ws)
        # Switched off under the viewer: its own screen again, and still the same stream
        self.post('/api/display', {'match': False})
        wait_for(lambda: fake_display() is None, 'the display to go')
        self.new_capture(third)
        self.read_keyframe(ws)
        ws.close()
        wait_for(lambda: display.status()['viewers'] == 0, 'the viewer to be forgotten')
        # No capture outlives its viewer, and none of the replaced ones is left either
        wait_for(lambda: not subprocess.run(['/usr/bin/pgrep', '-f', f'{self.server.app_dir}/server/capture.sh|ffmpeg.*testsrc2'], stdout=subprocess.PIPE).stdout.split(), 'every capture and ffmpeg to end')

    def test_a_display_that_cannot_be_made_never_costs_the_connection(self):
        self.post('/api/display', {'match': True})
        set_fake_mode('fail')
        ws = self.watch()
        self.post('/api/display/shape', PHONE)
        wait_for(lambda: display.settings()['note'], 'the setting to switch itself off')
        _, _, inbox = self.server.request('GET', '/api/inbox', headers=self.owner())
        self.assertEqual({key: inbox['display'][key] for key in ('match', 'note')}, {'match': False, 'note': display.NOTE_FAILED})
        self.assertIsNone(fake_display())
        # The stream carries on (a restart of the capture on the unchanged screen at most)
        self.read_keyframe(ws)


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is not installed')
class Crashes(unittest.TestCase):
    """However Lemon dies, the helper (and with it the display) dies too."""

    def setUp(self):
        reset()
        wait_for(lambda: fake_display() is None, 'the display of the test before to go')
        self.server = helpers.Server().start()
        # A killed server leaves its listeners and connections behind: after the polite stop, the group goes with the test
        self.addCleanup(self.kill_group, self.server.process.pid)
        self.addCleanup(self.server.stop)
        headers = {'Cookie': self.server.pair(), 'Origin': self.server.origin()}
        self.server.request('POST', '/api/display', {'match': True}, headers)
        self.server.request('POST', '/api/display/shape', PHONE, headers)
        ws = helpers.WebSocket(self.server.port, '/api/video-test', {'Host': f'127.0.0.1:{self.server.port}', **headers})
        self.addCleanup(ws.close)
        self.helper_pid = wait_for(fake_display, 'the display')[2]

    @staticmethod
    def kill_group(group):
        try:
            os.killpg(group, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # Gone already (macOS answers "not permitted" for a group that is only waiting to be reaped)
            pass

    def supervisor_pid(self):
        found = subprocess.run(['/usr/bin/pgrep', '-P', str(self.server.process.pid), '-f', 'display.py supervise'], stdout=subprocess.PIPE).stdout.split()
        return int(found[0]) if found else None

    def assert_helper_goes(self):
        wait_for(lambda: not display.is_alive(self.helper_pid), 'the helper to end', wait_s=5)

    def test_the_server_is_killed(self):
        supervisor = self.supervisor_pid()
        os.kill(self.server.process.pid, signal.SIGKILL)
        self.assert_helper_goes()
        wait_for(lambda: not display.is_alive(supervisor), 'the supervisor to end', wait_s=5)

    def test_the_server_is_stopped(self):
        os.kill(self.server.process.pid, signal.SIGTERM)
        self.assert_helper_goes()

    def test_the_supervisor_is_killed(self):
        supervisor = self.supervisor_pid()
        os.kill(supervisor, signal.SIGKILL)
        self.assert_helper_goes()
        # The server starts another, and the viewer still there gets its shape back
        wait_for(lambda: self.supervisor_pid() not in (None, supervisor), 'a new supervisor')
        self.assertEqual(wait_for(fake_display, 'the display to come back')[:2], PHONE_SIZE)

    def test_the_supervisor_is_stopped(self):
        os.kill(self.supervisor_pid(), signal.SIGTERM)
        self.assert_helper_goes()

    def test_the_whole_group_is_killed_at_once(self):
        os.killpg(self.server.process.pid, signal.SIGKILL)
        self.assert_helper_goes()


class Cli(unittest.TestCase):
    def setUp(self):
        reset()

    def test_on_off_status(self):
        code, out, _ = helpers.run_cli('display', 'match', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'match': False, 'note': '', 'size': None, 'viewers': 0, 'helperBuilt': True}))
        code, out, _ = helpers.run_cli('display', 'match', 'on')
        self.assertEqual(code, 0)
        self.assertIn('is ON', out)
        self.assertTrue(display.settings()['match'])
        code, out, _ = helpers.run_cli('display', 'match', 'off')
        self.assertIn('is off', out)
        self.assertFalse(display.settings()['match'])

    def test_a_mac_that_cannot_have_it_is_told_why(self):
        set_fake_mode('no-api')
        code, _, err = helpers.run_cli('display', 'match', 'on')
        self.assertEqual(code, 1)
        self.assertIn(display.NO_API, err)
        self.assertFalse(display.settings()['match'])

    def test_doctor_shows_it_and_off_is_not_a_problem(self):
        _, out, _ = helpers.run_cli('doctor', '--only', 'display', '--json')
        check = json.loads(out)['checks'][0]
        self.assertEqual((check['ok'], check['fix']), (None, ''))
        self.assertIn('off', check['detail'])
        display.save_settings(True)
        _, out, _ = helpers.run_cli('doctor', '--only', 'display', '--json')
        self.assertIs(json.loads(out)['checks'][0]['ok'], True)
        set_fake_mode('no-api')
        _, out, _ = helpers.run_cli('doctor', '--only', 'display', '--json')
        check = json.loads(out)['checks'][0]
        self.assertIs(check['ok'], False)
        self.assertIn('lemon display match off', check['fix'])


if __name__ == '__main__':
    unittest.main()
