"""
A notification says "a request is waiting" and which tool to open, and never
anything about the request: not the secret, not its name, not a note, not a
file's name or contents. Held to that at both ends: what the server hands to
push.py, and what push.py puts in the message before encrypting it.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest

import helpers

import common
import store

# Everything about the requests below that a notification must not carry
SECRET_NAME = 'SENTINEL_SECRET_NAME'
SECRET_VALUE = b'sentinel-secret-value'
NOTES = ('sentinel-secret-note', 'sentinel-ask-note', 'sentinel-send-note')
FILE_NAME = 'sentinel-file-name.txt'
FILE_CONTENTS = b'sentinel-file-contents'
UPLOAD_NAME = 'sentinel-upload-name.txt'
UPLOAD_CONTENTS = b'sentinel-upload-contents'
SENTINELS = [SECRET_NAME, SECRET_VALUE.decode(), *NOTES, FILE_NAME, FILE_CONTENTS.decode(), UPLOAD_NAME, UPLOAD_CONTENTS.decode()]
TOOLS = ('secrets', 'files')
SUBSCRIPTION = {'endpoint': 'https://web.push.apple.com/x', 'keys': {'p256dh': 'x', 'auth': 'x'}}
CALL_END = 'END-OF-CALL'
# Stands in for the push venv's python: notes all a child process can be
# handed (arguments, environment, standard input) instead of sending anything
RECORDER = f'''#!/bin/sh
{{ printf 'arg=%s\\n' "$@"; env; cat; echo {CALL_END}; }} >> "$HOME/push-calls"
'''
# Run on a Python that has `cryptography`: the plaintext push.py would encrypt for each argument
PLAINTEXT_SNIPPET = '''
import json, sys
sys.path.insert(0, sys.argv[1])
import push
from cryptography.hazmat.primitives.asymmetric import ec
seen = []
push.encrypt = lambda plaintext, subscription: seen.append(plaintext.decode()) or b''
key = ec.generate_private_key(ec.SECP256R1())
for tool in sys.argv[2:]:
    push.build_request({'endpoint': 'https://push.example.com/x'}, key, tool)
print(json.dumps(seen))
'''


class Notifications(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()
        cls.server = helpers.Server()
        cls.calls_file = os.path.join(helpers.HOME, 'push-calls')
        # The server looks for push's Python beside its own real folder, so for
        # this test it runs from a copy: the recorder then sits in the
        # sandbox, not in the working copy
        cls.server_link = os.path.join(cls.server.app_dir, 'server')
        os.unlink(cls.server_link)
        shutil.copytree(helpers.SERVER_DIR, cls.server_link, ignore=shutil.ignore_patterns('__pycache__'))
        recorder = os.path.join(cls.server.app_dir, 'venv', 'bin', 'python')
        os.makedirs(os.path.dirname(recorder))
        with open(recorder, 'w') as f:
            f.write(RECORDER)
        os.chmod(recorder, 0o700)
        # The rest of what common.is_push_ready looks for, and a phone to notify
        helpers.write_config(os.path.basename(common.VAPID_PRIVATE_FILE), 'not a real key')
        helpers.write_config(os.path.basename(common.VAPID_PUBLIC_FILE), 'not-a-real-key')
        store.save_subscription(SUBSCRIPTION)
        cls.server.start()
        cls.cookie = cls.server.pair()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        store.remove_subscription(SUBSCRIPTION['endpoint'])
        # Back to how helpers.Server sets the sandbox up, for the test classes after this one
        shutil.rmtree(os.path.join(cls.server.app_dir, 'venv'))
        shutil.rmtree(cls.server_link)
        os.symlink(helpers.SERVER_DIR, cls.server_link)

    def owner(self):
        return {'Cookie': self.cookie, 'Origin': self.server.origin()}

    def pushes(self, count):
        """What the recorder noted, once `count` pushes were started."""
        deadline = time.monotonic() + helpers.REQUEST_TIMEOUT_S
        while time.monotonic() < deadline:
            if os.path.exists(self.calls_file):
                with open(self.calls_file) as f:
                    noted = f.read()
                if noted.count(CALL_END) >= count:
                    return noted
            time.sleep(0.1)
        self.fail(f'fewer than {count} pushes were started')

    def run_cli_meanwhile(self, *args):
        cli = threading.Thread(target=helpers.run_cli, args=args)
        cli.start()
        return cli

    def test_the_server_tells_push_only_which_tool(self):
        # A secret asked for by the CLI and answered on the phone
        cli = self.run_cli_meanwhile('secret', 'ask', SECRET_NAME, '--note', NOTES[0], '--into', os.path.join(helpers.HOME, 'sentinel.env'))
        request = self.server.wait_for_request(self.cookie)
        self.assertEqual(self.server.request('POST', f"/api/requests/{request['id']}/answer", SECRET_VALUE, self.owner())[0], 200)
        cli.join(20)
        self.pushes(1)
        # A file asked for by the CLI and sent from the phone
        cli = self.run_cli_meanwhile('file', 'ask', '--note', NOTES[1])
        request = self.server.wait_for_request(self.cookie)
        status, _, data = self.server.request('POST', f"/api/upload?name={UPLOAD_NAME}&request={request['id']}", UPLOAD_CONTENTS, self.owner())
        self.assertEqual((status, data['isAnswer']), (200, True))
        cli.join(20)
        self.pushes(2)
        # A file sent to the phone
        source = os.path.join(helpers.HOME, FILE_NAME)
        with open(source, 'wb') as f:
            f.write(FILE_CONTENTS)
        self.assertEqual(helpers.run_cli('file', 'send', source, '--note', NOTES[2], '--no-wait')[0], 0)
        noted = self.pushes(3)

        arguments = [line[len('arg='):] for line in noted.splitlines() if line.startswith('arg=')]
        script = os.path.join(os.path.realpath(self.server_link), os.path.basename(common.PUSH_SCRIPT))
        self.assertEqual(arguments, [script, 'send', 'secrets', script, 'send', 'files', script, 'send', 'files'])
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, noted)

    def test_the_message_is_fixed_whatever_push_is_told(self):
        candidates = [sys.executable, os.environ.get('LEMON_TEST_PUSH_PYTHON') or '']
        python = next((c for c in candidates if c and subprocess.run([c, '-c', 'import cryptography'], stderr=subprocess.DEVNULL).returncode == 0), '')
        if not python:
            self.skipTest('no Python with the cryptography package (an installed Lemon has one in its venv)')
        told = ['secrets', 'files', '', *SENTINELS, json.dumps({'body': SECRET_VALUE.decode()})]
        done = subprocess.run([python, '-B', '-c', PLAINTEXT_SNIPPET, helpers.SERVER_DIR, *told], stdout=subprocess.PIPE, universal_newlines=True, check=True)
        messages = [json.loads(plaintext) for plaintext in json.loads(done.stdout)]
        self.assertEqual(len(messages), len(told))
        for tool, message in zip(told, messages):
            self.assertEqual(message, {'title': 'Lemon', 'body': 'A request is waiting on your Mac', 'tool': tool if tool in TOOLS else ''})


if __name__ == '__main__':
    unittest.main()
