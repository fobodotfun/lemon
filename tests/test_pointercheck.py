"""
`lemon doctor --pointer` (server/pointercheck.py): the app is asked to report
its pointer only while a check runs, and each report is judged against the
Mac's cursor. Here the cursor is made up; on a real Mac it is macOS's own word.
"""
import json
import time
import unittest

import helpers
from helpers import a_display

import pointercheck
import store

HIDPI = {'main': 1, 'displays': [a_display(1, (0, 0, 1920, 1080), scale=2)]}
# The centre of that screen, sent through a session of that screen
CENTRE = {'x': 960, 'y': 540, 'sent': [1920, 1080], 'framebuffer': [3840, 2160]}


class Watching(unittest.TestCase):
    def setUp(self):
        store.init()
        pointercheck.stop()
        self.said = []

    def watch(self, reports, cursor):
        """A two-second check during which the app reports `reports`, one by one, each long enough ago to have rested."""
        waiting = list(reports)

        def sleep(_):
            if waiting:
                pointercheck.save_report(waiting.pop(0))
                # Rested: written longer ago than the Mac's cursor takes to follow
                saved = pointercheck.read_json(pointercheck.REPORT_FILE)
                pointercheck.write_json(pointercheck.REPORT_FILE, {**saved, 'at': saved['at'] - pointercheck.REST_S - len(waiting)})
            else:
                time.sleep(0.05)

        return pointercheck.watch(1, self.said.append, read_cursor=lambda: cursor, read_layout=lambda: HIDPI, sleep=sleep)

    def test_a_cursor_under_the_pointer_is_right(self):
        self.assertEqual(self.watch([CENTRE], (960.5, 539.0)), (1, 0))
        self.assertIn('ok', self.said[-1])

    def test_a_cursor_at_half_the_coordinates_is_wrong(self):
        self.assertEqual(self.watch([CENTRE], (480, 270)), (1, 1))
        self.assertIn('WRONG', self.said[-1])
        self.assertIn('480.0', self.said[-1])

    def test_a_session_of_another_screen_is_named(self):
        self.watch([{**CENTRE, 'framebuffer': [1344, 956]}], (960, 540))
        self.assertIn('of another screen', self.said[-1])

    def test_the_displays_are_described_first(self):
        self.watch([], (0, 0))
        self.assertIn('1920 x 1080 points', self.said[0])
        self.assertIn('3840 x 2160 pixels', self.said[0])
        self.assertIn('3840 x 2160 framebuffer', self.said[0])

    def test_nothing_reported_nothing_judged(self):
        self.assertEqual(self.watch([], (0, 0)), (0, 0))

    def test_the_check_is_over_when_watch_returns(self):
        self.watch([CENTRE], (960, 540))
        self.assertEqual(pointercheck.seconds_left(), 0)
        self.assertIsNone(pointercheck.read_json(pointercheck.REPORT_FILE))


class Reports(unittest.TestCase):
    def setUp(self):
        store.init()
        pointercheck.stop()
        self.addCleanup(pointercheck.stop)

    def test_outside_a_check_a_report_is_dropped(self):
        pointercheck.save_report(CENTRE)
        self.assertIsNone(pointercheck.read_json(pointercheck.REPORT_FILE))

    def test_nonsense_is_refused(self):
        pointercheck.start(30)
        for bad in ({}, {**CENTRE, 'x': '960'}, {**CENTRE, 'y': True}, {**CENTRE, 'sent': [1]}, {**CENTRE, 'framebuffer': [1, 2, 3]}, {**CENTRE, 'x': 1e9}):
            with self.assertRaises((ValueError, TypeError)):
                pointercheck.save_report(bad)
        self.assertIsNone(pointercheck.read_json(pointercheck.REPORT_FILE))

    def test_a_check_ends_by_itself(self):
        pointercheck.start(30)
        self.assertGreater(pointercheck.seconds_left(), 25)
        pointercheck.write_json(pointercheck.CHECK_FILE, {'until': time.time() - 1})
        self.assertEqual(pointercheck.seconds_left(), 0)


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()
        cls.server = helpers.Server().start()
        cls.cookie = cls.server.pair()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        pointercheck.stop()
        self.addCleanup(pointercheck.stop)

    def owner(self):
        return {'Cookie': self.cookie, 'Origin': self.server.origin()}

    def test_the_inbox_asks_for_the_pointer_only_while_a_check_runs(self):
        self.assertEqual(self.server.request('GET', '/api/inbox', headers=self.owner())[2]['pointerCheck'], 0)
        pointercheck.start(30)
        self.assertGreater(self.server.request('GET', '/api/inbox', headers=self.owner())[2]['pointerCheck'], 25)

    def test_the_owners_report_is_kept_for_the_check(self):
        pointercheck.start(30)
        self.assertEqual(self.server.request('POST', '/api/pointer', CENTRE, self.owner())[0], 200)
        saved = pointercheck.read_json(pointercheck.REPORT_FILE)
        self.assertEqual({key: saved[key] for key in CENTRE}, CENTRE)

    def test_only_the_owner_and_only_sense(self):
        pointercheck.start(30)
        for headers in ({}, {'Cookie': self.cookie, 'Origin': 'https://evil.example'}):
            self.assertEqual(self.server.request('POST', '/api/pointer', CENTRE, headers)[0], 403)
        self.assertEqual(self.server.request('POST', '/api/pointer', {'x': 1}, self.owner())[0], 400)
        self.assertIsNone(pointercheck.read_json(pointercheck.REPORT_FILE))


class Cli(unittest.TestCase):
    def test_a_check_nobody_moved_a_pointer_in_fails_and_says_so(self):
        code, out, err = helpers.run_cli('doctor', '--pointer', '1')
        self.assertEqual(code, 1)
        self.assertIn('no pointer was reported', out)
        self.assertIn("The Mac's displays", err)

    def test_json(self):
        code, out, _ = helpers.run_cli('doctor', '--pointer', '1', '--json')
        self.assertEqual(code, 1)
        self.assertEqual({key: json.loads(out)[key] for key in ('ok', 'judged', 'wrong')}, {'ok': False, 'judged': 0, 'wrong': 0})

    def test_a_length_out_of_range_is_refused(self):
        self.assertNotEqual(helpers.run_cli('doctor', '--pointer', '100000')[0], 0)


if __name__ == '__main__':
    unittest.main()
