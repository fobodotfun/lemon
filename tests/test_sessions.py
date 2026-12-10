"""Sessions on a throwaway tmux server: start, stop, reopen, exit, restore, and the Terminal's own shell."""
import shutil
import time
import unittest

import helpers  # noqa: F401  (first: it points HOME at the sandbox)

import sessions
import store

WAIT_S = 10


def wait_for(condition, what):
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.1)
    raise AssertionError(f'timed out waiting for {what}')


def state_of(name):
    return next(v for v in sessions.list_sessions() if v['name'] == name)


@unittest.skipUnless(shutil.which('tmux'), 'tmux is not installed')
class Sessions(unittest.TestCase):
    def setUp(self):
        store.init()
        for name in list(sessions.load()):
            sessions.remove(name)

    def tearDown(self):
        for name in list(sessions.load()):
            sessions.remove(name)

    def test_running_stopped_reopened_removed(self):
        view = sessions.create('job', sessions.KIND_COMMAND, helpers.HOME, 'echo started-ok; sleep 300')
        self.assertEqual((view['state'], view['agent'], view['isAdopted']), (sessions.STATE_RUNNING, 'command', False))
        wait_for(lambda: state_of('job')['line'] == 'started-ok', 'the last line')
        stopped = sessions.stop('job')
        self.assertEqual((stopped['state'], stopped['reason']), (sessions.STATE_STOPPED, sessions.REASON_STOPPED))
        self.assertIsNone(sessions.pane_info(sessions.get('job')))
        reopened = sessions.reopen('job')
        self.assertEqual(reopened['state'], sessions.STATE_RUNNING)
        # Reopening a running one changes nothing
        self.assertEqual(sessions.reopen('job')['started'], reopened['started'])
        sessions.remove('job')
        self.assertEqual(sessions.list_sessions(), [])
        with self.assertRaises(sessions.SessionError):
            sessions.stop('job')

    def test_a_command_that_ends_is_exited_with_its_status(self):
        sessions.create('short', sessions.KIND_COMMAND, helpers.HOME, 'exit 3')
        wait_for(lambda: state_of('short')['state'] == sessions.STATE_STOPPED, 'the command to exit')
        view = state_of('short')
        self.assertEqual((view['reason'], view['exitStatus']), (sessions.REASON_EXITED, 3))
        with self.assertRaises(sessions.SessionError):
            sessions.attach_argv('nope')

    def test_names_cannot_smuggle_anything_into_tmux_or_a_shell(self):
        for bad in ('', 'a b', 'a;b', '$(id)', '-t', '_shell', 'a.b', 'a:b', '../x', 'x' * 41, 'a\nb'):
            with self.assertRaises(sessions.SessionError, msg=repr(bad)):
                sessions.create(bad, sessions.KIND_COMMAND, helpers.HOME, 'true')
        self.assertEqual(sessions.load(), {})

    def test_refusals(self):
        with self.assertRaises(sessions.SessionError):
            sessions.create('x', 'python', helpers.HOME, 'true')
        with self.assertRaises(sessions.SessionError):
            sessions.create('x', sessions.KIND_COMMAND, helpers.HOME, '')
        with self.assertRaises(sessions.SessionError):
            sessions.create('x', sessions.KIND_COMMAND, '/no/such/folder', 'true')
        with self.assertRaises(sessions.SessionError):
            sessions.create('x', sessions.KIND_COMMAND, helpers.HOME, 'x' * (sessions.MAX_COMMAND_CHARS + 1))
        sessions.create('twice', sessions.KIND_COMMAND, helpers.HOME, 'sleep 300')
        with self.assertRaises(sessions.SessionError):
            sessions.create('twice', sessions.KIND_COMMAND, helpers.HOME, 'sleep 300')

    def test_restore_reopens_what_a_restart_stopped(self):
        sessions.create('survivor', sessions.KIND_COMMAND, helpers.HOME, 'sleep 300')
        sessions.create('stopped-by-hand', sessions.KIND_COMMAND, helpers.HOME, 'sleep 300')
        sessions.stop('stopped-by-hand')
        # A restart: tmux is gone, and the record says it was started before this boot
        records = sessions.load()
        sessions.kill(records['survivor'])
        records['survivor']['started'] = 1
        sessions.save(records)
        self.assertEqual(state_of('survivor')['reason'], sessions.REASON_RESTART)
        self.assertEqual(sessions.restore(should_wait=False), ['survivor'])
        self.assertEqual(state_of('survivor')['state'], sessions.STATE_RUNNING)
        self.assertEqual(state_of('stopped-by-hand')['state'], sessions.STATE_STOPPED)
        self.assertEqual(sessions.restore(should_wait=False), [])

    def test_the_terminal_shell_survives_and_is_not_a_session(self):
        argv = sessions.shell_argv()
        self.assertEqual(argv[-3:], ['attach-session', '-t', '=' + sessions.SHELL_SESSION])
        code, _ = sessions.tmux_run(sessions.LEMON_SOCKET, 'has-session', '-t', '=' + sessions.SHELL_SESSION)
        self.assertEqual(code, 0)
        self.assertEqual(sessions.list_sessions(), [])
        # Asking again attaches to the same shell instead of starting another
        sessions.shell_argv()
        _, out = sessions.tmux_run(sessions.LEMON_SOCKET, 'list-sessions', '-F', '#{session_name}')
        self.assertEqual(out.split().count(sessions.SHELL_SESSION), 1)


if __name__ == '__main__':
    unittest.main()
