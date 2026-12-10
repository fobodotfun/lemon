"""Agents Lemon did not start: read from Claude Code's registry in the sandbox HOME, never from this Mac's own chats."""
import json
import os
import unittest

import helpers  # noqa: F401  (first: it points HOME at the sandbox)

import found
import sessions

DEAD_PID = 2 ** 22 + 12345


def register(chat_id, **fields):
    os.makedirs(sessions.CLAUDE_LIVE_DIR, exist_ok=True)
    live = {
        'pid': os.getpid(), 'sessionId': chat_id, 'cwd': os.path.join(helpers.HOME, 'code', 'api'), 'kind': 'interactive',
        'startedAt': 1796000000000, 'status': 'idle', 'name': chat_id, 'nameSource': 'user', **fields,
    }
    with open(os.path.join(sessions.CLAUDE_LIVE_DIR, f'{chat_id}.json'), 'w') as handle:
        json.dump(live, handle)


class Found(unittest.TestCase):
    def setUp(self):
        for name in os.listdir(sessions.CLAUDE_LIVE_DIR) if os.path.isdir(sessions.CLAUDE_LIVE_DIR) else []:
            os.remove(os.path.join(sessions.CLAUDE_LIVE_DIR, name))

    def chats(self, known_ids=(), tty_of_pid=None, own_ttys=(), open_panes=None):
        chats = found.claude_chats(set(known_ids), tty_of_pid or {}, set(own_ttys), open_panes or {})
        return {chat['name']: chat for chat in chats}

    def test_a_live_chat_is_listed_with_what_claude_says_about_it(self):
        register('deploy', status='busy', bridgeSessionId='session_abc')
        chat = self.chats()['deploy']
        self.assertEqual((chat['agent'], chat['folder'], chat['state'], chat['line']), ('claude', 'api', sessions.STATE_RUNNING, found.LINE_WORKING))
        self.assertEqual((chat['isFound'], chat['isBusy'], chat['hasTerminal']), (True, True, False))
        self.assertEqual(chat['link'], sessions.CLAUDE_CODE_URL + 'session_abc')
        self.assertEqual(chat['started'], 1796000000)

    def test_only_chats_a_person_would_look_for(self):
        register('gone', pid=DEAD_PID)
        register('no-process', pid=0)
        register('lemons-own')
        register('tool', cwd=os.path.join(helpers.HOME, '.some-tool', 'observer'))
        register('batch', kind='print')
        register('kept')
        self.assertEqual(list(self.chats(known_ids=['lemons-own'])), ['kept'])

    def test_an_entry_in_a_shape_we_do_not_know_is_left_out(self):
        register('kept')
        register('odd-times', startedAt='yesterday')
        register('odd-link', bridgeSessionId=7)
        for name, body in (('list', '[1, 2]'), ('text', '"hello"'), ('broken', '{')):
            with open(os.path.join(sessions.CLAUDE_LIVE_DIR, f'{name}.json'), 'w') as handle:
                handle.write(body)
        chats = self.chats()
        self.assertEqual(sorted(chats), ['kept', 'odd-link'])
        self.assertEqual(chats['odd-link']['link'], '')

    def test_a_name_derived_from_the_folder_is_shown_as_the_folder(self):
        register('x1', name='api-4f', nameSource='derived')
        chat = self.chats()['api']
        self.assertEqual((chat['name'], chat['isNamed']), ('api', False))

    def test_a_chat_typed_into_a_tmux_pane_has_a_terminal(self):
        pane = {'socket': sessions.DEFAULT_SOCKET, 'session': 'work', 'id': '%3'}
        register('mine', entrypoint='cli')
        # One a Remote Control server runs shares that server's terminal: it has none of its own
        register('under-a-server', entrypoint='sdk-cli')
        chats = self.chats(tty_of_pid={os.getpid(): '/dev/ttys001'}, open_panes={'/dev/ttys001': pane})
        self.assertEqual((chats['mine']['hasTerminal'], chats['mine']['pane']), (True, pane))
        self.assertEqual(chats['under-a-server']['hasTerminal'], False)

    def test_a_chat_in_one_of_lemons_own_sessions_is_that_session(self):
        register('inside', entrypoint='cli')
        self.assertEqual(self.chats(tty_of_pid={os.getpid(): '/dev/ttys001'}, own_ttys=['/dev/ttys001']), {})

    def test_codex_is_one_row_per_terminal_outside_lemons_sessions(self):
        listed = [
            {'pid': os.getpid(), 'tty': '/dev/ttys004', 'program': 'codex'},
            {'pid': os.getpid(), 'tty': '/dev/ttys004', 'program': 'codex'},
            {'pid': os.getpid(), 'tty': '/dev/ttys005', 'program': 'codex'},
            {'pid': os.getpid(), 'tty': '/dev/ttys006', 'program': 'zsh'},
        ]
        runs = found.codex_runs(listed, {'/dev/ttys005'}, {})
        self.assertEqual([(run['id'], run['agent'], run['hasTerminal']) for run in runs], [(found.ID_PREFIX + 'codex.ttys004', 'codex', False)])

    def test_the_phone_gets_a_found_agent_in_the_shape_of_a_session(self):
        register('mine', entrypoint='cli')
        pane = {'socket': sessions.DEFAULT_SOCKET, 'session': 'work', 'id': '%3'}
        view = found.public(self.chats(tty_of_pid={os.getpid(): '/dev/ttys001'}, open_panes={'/dev/ttys001': pane})['mine'])
        self.assertEqual(set(view), set(sessions.view(sessions.new_record('a', 'command', helpers.HOME, 'true', '', sessions.LEMON_SOCKET, 'a'))))

    def test_attach_refuses_what_is_not_there_or_has_no_terminal(self):
        register('no-pane')
        with self.assertRaises(sessions.SessionError):
            found.attach_argv(found.ID_PREFIX + 'claude.nope')
        with self.assertRaises(sessions.SessionError) as refused:
            found.attach_argv(found.ID_PREFIX + 'claude.no-pane')
        self.assertEqual(str(refused.exception), found.NO_TERMINAL)
        with self.assertRaises(sessions.SessionError):
            found.attach_argv('not-a-session')


if __name__ == '__main__':
    unittest.main()
