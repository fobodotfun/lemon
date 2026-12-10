"""
What the phone is told about the Mac's displays (server/screens.py), on
made-up arrangements: one plain display, a HiDPI one, a monitor mirroring
Lemon's own display, two side by side. And that the Mac says so when the
arrangement changes, whoever changed it.

The arrangements a real Mac can be put in are checked against its real
cursor by ./tests/real_pointer.py, which is not part of this suite.
"""
import time
import unittest

import helpers
from helpers import a_display

import display
import screens

PLAIN = helpers.PLAIN_LAYOUT
# A 4K monitor at "looks like 1920 x 1080"
HIDPI = {'main': 1, 'displays': [a_display(1, (0, 0, 1920, 1080), scale=2)]}
# "Match my phone's shape": Lemon's display is the screen, the monitor shows a copy of it
MIRRORED = {'main': 7, 'displays': [a_display(1, (0, 0, 1344, 956), mirrors=7), a_display(7, (0, 0, 1344, 956), is_virtual=True)]}
WAIT_S = 10
SIDE_BY_SIDE = {'main': 1, 'displays': [a_display(1, (0, 0, 1920, 1080), scale=2), a_display(2, (1920, 0, 2560, 1440))]}


class Mapping(unittest.TestCase):
    def test_one_plain_display_is_its_own_framebuffer(self):
        found = screens.mapping(PLAIN)
        self.assertEqual(found['screen'], {'display': 1, 'bounds': [0, 0, 1920, 1080], 'pixels': [1920, 1080]})
        self.assertEqual(found['framebuffer'], {'width': 1920, 'height': 1080})

    def test_a_hidpi_display_counts_in_its_real_pixels_not_its_points(self):
        found = screens.mapping(HIDPI)
        self.assertEqual(found['screen']['bounds'], [0, 0, 1920, 1080])
        self.assertEqual(found['screen']['pixels'], [3840, 2160])
        self.assertEqual(found['framebuffer'], {'width': 3840, 'height': 2160})

    def test_a_mirroring_monitor_adds_nothing_the_screen_is_the_display_it_copies(self):
        found = screens.mapping(MIRRORED)
        self.assertEqual(found['screen'], {'display': 7, 'bounds': [0, 0, 1344, 956], 'pixels': [1344, 956]})
        self.assertEqual(found['framebuffer'], {'width': 1344, 'height': 956})

    def test_displays_side_by_side_have_no_single_framebuffer_to_promise(self):
        found = screens.mapping(SIDE_BY_SIDE)
        self.assertEqual(found['screen']['display'], 1)
        self.assertIsNone(found['framebuffer'])

    def test_every_display_is_listed_as_it_is(self):
        self.assertEqual(screens.mapping(SIDE_BY_SIDE)['displays'], SIDE_BY_SIDE['displays'])

    def test_a_mac_with_no_display_at_all_promises_nothing(self):
        self.assertEqual(screens.mapping({'main': 0, 'displays': []}), {'displays': [], 'screen': None, 'framebuffer': None})


class Changes(unittest.TestCase):
    """The supervisor's count of display changes, one step at a time, with the clock in the test's hands."""

    def setUp(self):
        helpers.set_layout(PLAIN)
        self.addCleanup(helpers.set_layout, PLAIN)
        self.supervisor = display.Supervisor()
        self.now = 1000.0

    def step(self, seconds=0.0):
        self.now += seconds
        self.supervisor.step(self.now)
        return display.state()['generation']

    def test_nothing_changes_nothing_is_said(self):
        before = self.step()
        self.assertEqual(self.step(10 * display.LAYOUT_QUIET_S), before)

    def test_a_monitor_plugged_in_is_said_once_it_has_settled(self):
        before = self.step()
        helpers.set_layout(HIDPI)
        self.assertEqual(self.step(), before)
        self.assertEqual(self.step(display.LAYOUT_QUIET_S / 2), before)
        self.assertEqual(self.step(display.LAYOUT_QUIET_S), before + 1)
        self.assertEqual(self.step(display.LAYOUT_QUIET_S), before + 1)

    def test_a_display_that_comes_and_goes_while_waking_is_said_once(self):
        before = self.step()
        for layout in (HIDPI, SIDE_BY_SIDE, HIDPI):
            helpers.set_layout(layout)
            self.assertEqual(self.step(display.LAYOUT_QUIET_S / 2), before)
        self.assertEqual(self.step(display.LAYOUT_QUIET_S), before + 1)

    def test_back_as_it_was_before_it_settled_is_no_change(self):
        before = self.step()
        helpers.set_layout(HIDPI)
        self.step(display.LAYOUT_QUIET_S / 2)
        helpers.set_layout(PLAIN)
        self.assertEqual(self.step(10 * display.LAYOUT_QUIET_S), before)


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.set_layout(PLAIN)
        cls.server = helpers.Server().start()
        cls.cookie = cls.server.pair()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        helpers.set_layout(PLAIN)

    def setUp(self):
        helpers.set_layout(PLAIN)
        # Whatever the test before changed has been seen and said by now
        time.sleep(display.LAYOUT_QUIET_S + 4 * display.TICK_S)

    def owner(self):
        return {'Cookie': self.cookie, 'Origin': self.server.origin()}

    def get(self, path):
        status, _, data = self.server.request('GET', path, headers=self.owner())
        self.assertEqual(status, 200)
        return data

    def test_only_the_owner(self):
        for headers in ({}, {'Cookie': self.cookie, 'Origin': 'https://evil.example'}):
            self.assertEqual(self.server.request('GET', '/api/screen', headers=headers)[0], 403)

    def test_the_phone_gets_the_mapping_of_the_displays_as_they_are_now(self):
        self.assertEqual(self.get('/api/screen'), screens.mapping(PLAIN))
        helpers.set_layout(HIDPI)
        self.assertEqual(self.get('/api/screen'), screens.mapping(HIDPI))

    def test_the_inbox_says_when_the_displays_changed(self):
        before = after = self.get('/api/inbox')
        helpers.set_layout(MIRRORED)
        # The long-poll: each reply is held until something changed, and one of them is this
        deadline = time.monotonic() + WAIT_S
        while after['display']['screen'] == before['display']['screen'] and time.monotonic() < deadline:
            after = self.get(f"/api/inbox?since={after['stamp']}")
        self.assertGreater(after['display']['screen'], before['display']['screen'])


if __name__ == '__main__':
    unittest.main()
