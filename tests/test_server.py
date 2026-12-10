"""A real server in the sandbox: every door, from the outside, the way a phone, a proxy or an attacker meets it."""
import json
import os
import socket
import subprocess
import threading
import time
import unittest

import helpers

import auth
import common
import sessions
import store
import usercommands

IPHONE_APP = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148'


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()
        cls.server = helpers.Server().start()
        cls.cookie = cls.server.pair()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def owner(self, **headers):
        """Headers of a paired phone making a same-origin request."""
        return {'Cookie': self.cookie, 'Origin': self.server.origin(), **headers}


class StaticFiles(ServerCase):
    def test_the_app_is_public(self):
        status, _, body = self.server.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'<html', body)

    def test_no_directory_listings(self):
        self.assertEqual(self.server.request('GET', '/app/')[0], 404)

    def test_no_way_out_of_the_web_folder(self):
        for path in ('/../server/serve.py', '/..%2f..%2fetc/passwd', '/app/../../bin/lemon', '//etc/passwd'):
            status, _, body = self.server.request('GET', path)
            self.assertNotEqual(status, 200, path)
            self.assertNotIn(b'root:', body if isinstance(body, bytes) else b'')

    def test_never_cached_api_always_revalidated_app(self):
        self.assertEqual(self.server.request('GET', '/')[1].getheader('Cache-Control'), 'no-cache')
        self.assertEqual(self.server.request('GET', '/api/whoami')[1].getheader('Cache-Control'), 'no-store')


class Doors(ServerCase):
    def test_unpaired_phone_gets_whoami_and_nothing_else(self):
        status, _, who = self.server.request('GET', '/api/whoami')
        self.assertEqual((status, who['isOwner']), (200, False))
        self.assertTrue(who['hint'])
        for path in ('/api/inbox', '/api/health', '/api/sessions', '/api/devices', '/api/sign-in', '/api/files/AAAAAAAAAAAA'):
            self.assertEqual(self.server.request('GET', path)[0], 403, path)
        for path in ('/api/sessions', '/api/upload', '/api/pair/code', '/api/secrets/X', '/api/report'):
            self.assertEqual(self.server.request('POST', path, {}, {'Origin': self.server.origin()})[0], 403, path)

    def test_paired_phone_is_the_owner(self):
        status, _, who = self.server.request('GET', '/api/whoami', headers={'Cookie': self.cookie})
        self.assertEqual((who['isOwner'], who['via'], who['hint']), (True, 'device', ''))
        status, _, inbox = self.server.request('GET', '/api/inbox', headers={'Cookie': self.cookie})
        self.assertEqual(status, 200)
        self.assertEqual(inbox['requests'], [])

    def test_another_website_cannot_use_the_phones_cookie(self):
        evil = {'Cookie': self.cookie, 'Origin': 'https://evil.example'}
        self.assertEqual(self.server.request('GET', '/api/inbox', headers=evil)[0], 403)
        self.assertEqual(self.server.request('POST', '/api/sessions', {'name': 'x', 'kind': 'command', 'command': 'id'}, evil)[0], 403)
        # No Origin at all is fine for reading, never for changing anything
        self.assertEqual(self.server.request('POST', '/api/sessions', {'name': 'x', 'kind': 'command', 'command': 'id'}, {'Cookie': self.cookie})[0], 403)
        self.assertNotIn('x', sessions.load())

    def test_tailscale_header_is_only_believed_through_the_door(self):
        forged = {'Tailscale-User-Login': self.server.OWNER_LOGIN}
        self.assertEqual(self.server.request('GET', '/api/inbox', headers=forged)[0], 403)
        self.assertEqual(self.server.tls_request('GET', '/api/inbox', headers=forged)[0], 403)
        status, _, who = self.server.serve_request('GET', '/api/whoami?x=1')
        self.assertEqual((status, who['isOwner'], who['via']), (200, True, 'tailscale'))
        self.assertEqual(self.server.serve_request('GET', '/api/inbox', headers={'Tailscale-User-Login': 'guest@example.com'})[0], 403)
        # The app itself is served under the door too
        self.assertEqual(self.server.serve_request('GET', '/')[0], 200)
        self.assertEqual(self.server.request('GET', '/wrong-door/api/whoami')[0], 404)

    def test_dns_rebinding_is_turned_away(self):
        self.assertEqual(self.server.request('GET', '/api/whoami', host='evil.example:80')[0], 421)
        self.assertEqual(self.server.request('GET', '/', host='evil.example')[0], 421)
        self.assertEqual(self.server.tls_request('GET', '/', headers={'Host': 'evil.example'})[0], 421)
        self.assertEqual(self.server.request('GET', '/', host='localhost:1')[0], 200)

    def test_cli_door(self):
        token = {common.CLI_TOKEN_HEADER: self.server.token}
        self.assertEqual(self.server.request('GET', '/cli/status')[0], 403)
        self.assertEqual(self.server.request('GET', '/cli/status', headers={common.CLI_TOKEN_HEADER: 'wrong'})[0], 403)
        self.assertEqual(self.server.request('GET', '/cli/status', headers={'Cookie': self.cookie})[0], 403)
        self.assertEqual(self.server.request('GET', '/cli/status', headers=token)[0], 200)
        self.assertEqual(self.server.request('GET', '/cli/status', headers={**token, 'X-Forwarded-For': '1.2.3.4'})[0], 403)
        self.assertEqual(self.server.serve_request('GET', '/cli/status', headers=token)[0], 403)
        self.assertEqual(self.server.tls_request('GET', '/cli/status', headers=token)[0], 403)

    def test_own_https_serves_a_phone_that_trusts_the_ca(self):
        names = self.server.tls_names()
        self.assertTrue(names)
        # Every name and address in the certificate checks out against Lemon's CA
        for name in names:
            self.assertEqual(self.server.verified_status(name), 200, name)
        # A name the certificate does not carry, or a client without Lemon's CA: refused
        self.assertEqual(self.server.verified_status('other-mac.local'), 0)
        self.assertEqual(self.server.verified_status(names[0], should_trust_lemon=False), 0)
        status, _, who = self.server.tls_request('GET', '/api/whoami')
        self.assertEqual((status, who['isOwner']), (200, False))
        # Plain HTTP on the HTTPS port gets nothing
        with socket.create_connection(('127.0.0.1', self.server.tls_port), 5) as raw:
            raw.sendall(b'GET /api/whoami HTTP/1.1\r\nHost: x\r\n\r\n')
            raw.settimeout(5)
            try:
                self.assertEqual(raw.recv(100), b'')
            except ConnectionResetError:
                pass


class PairingOverHttp(ServerCase):
    def test_pairing_needs_lemons_own_page_and_a_good_code(self):
        code, _, _ = auth.new_pair_code()
        self.assertEqual(self.server.request('POST', '/api/pair', {'code': code}, {'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.server.request('POST', '/api/pair', {'code': code})[0], 403)
        status, _, data = self.server.request('POST', '/api/pair', {'code': 'AAAA-AAAA-AAAA'}, {'Origin': self.server.origin()})
        self.assertEqual(status, 403)
        self.assertNotIn('AAAA', json.dumps(data))
        status, res, data = self.server.request('POST', '/api/pair', {'code': code}, {'Origin': self.server.origin(), 'User-Agent': IPHONE_APP})
        self.assertEqual(status, 200)
        self.assertTrue(data['name'].startswith('iPhone app'))
        cookie = res.getheader('Set-Cookie')
        for flag in ('__Host-lemon-device=', 'HttpOnly', 'Secure', 'SameSite=Strict'):
            self.assertIn(flag, cookie)
        auth.new_pair_code()

    def test_a_pairing_link_reaches_the_home_screen_app_as_an_install_ticket(self):
        code, pairing_id, _ = auth.new_pair_code()
        page = {'Origin': self.server.origin()}
        self.assertEqual(self.server.request('POST', '/api/pair/ticket', {'code': code}, {'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.server.request('POST', '/api/pair/ticket', {'code': 'AAAA-AAAA-AAAA'}, page)[0], 403)
        status, _, data = self.server.request('POST', '/api/pair/ticket', {'code': code}, page)
        self.assertEqual(status, 200)
        ticket = data['ticket']
        self.assertEqual(auth.pairing_status(pairing_id)['status'], 'installing')
        # The page at ?install=T names a manifest that starts at that same address
        status, res, body = self.server.request('GET', f'/?install={ticket}')
        self.assertEqual((status, res.getheader('Cache-Control')), (200, 'no-store'))
        self.assertIn(f'href="manifest.webmanifest?install={ticket}&'.encode(), body)
        status, res, manifest = self.server.request('GET', f'/manifest.webmanifest?install={ticket}&v=1')
        self.assertEqual((status, res.getheader('Cache-Control')), (200, 'no-store'))
        self.assertEqual(manifest['start_url'], f'./?install={ticket}')
        self.assertEqual(manifest['display'], 'standalone')
        # The app opened from the icon trades it in, once
        self.assertEqual(self.server.request('POST', '/api/pair', {'ticket': ticket}, {'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.server.request('POST', '/api/pair', {'ticket': ticket[:-1] + ('A' if ticket[-1] != 'A' else 'B')}, page)[0], 403)
        status, res, data = self.server.request('POST', '/api/pair', {'ticket': ticket}, {**page, 'User-Agent': IPHONE_APP})
        self.assertEqual(status, 200)
        self.assertTrue(data['name'].startswith('iPhone app'))
        cookie = res.getheader('Set-Cookie').split(';')[0]
        self.assertTrue(self.server.request('GET', '/api/whoami', headers={'Cookie': cookie})[2]['isOwner'])
        status, _, data = self.server.request('POST', '/api/pair', {'ticket': ticket}, page)
        self.assertEqual(status, 403)
        self.assertNotIn(ticket, json.dumps(data))
        self.assertEqual(self.server.request('POST', '/api/pair', {'code': code}, page)[0], 403)
        with open(os.path.join(helpers.HOME, 'server.log')) as f:
            self.assertNotIn(ticket.split('.')[1], f.read())
        auth.new_pair_code()

    def test_only_a_ticket_shaped_value_changes_the_page_or_the_manifest(self):
        _, _, plain = self.server.request('GET', '/manifest.webmanifest')
        self.assertEqual(plain['start_url'], './')
        for value in ('x', '%22%3E%3Cscript%3E', 'a' * 64 + '.' + '%22' * 43):
            _, _, manifest = self.server.request('GET', f'/manifest.webmanifest?install={value}')
            self.assertEqual(manifest, plain)
            _, _, body = self.server.request('GET', f'/?install={value}')
            self.assertNotIn(b'webmanifest?install=', body)

    def test_devices_can_be_listed_renamed_and_unpaired_from_the_phone(self):
        cookie = self.server.pair()
        _, _, listing = self.server.request('GET', '/api/devices', headers={'Cookie': cookie})
        mine = [d for d in listing['devices'] if d['isThis']]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]['host'], '127.0.0.1')
        self.assertNotIn('secretHash', mine[0])
        device_id = mine[0]['id']
        headers = {'Cookie': cookie, 'Origin': self.server.origin()}
        status, _, data = self.server.request('POST', f'/api/devices/{device_id}/rename', {'name': 'Pocket phone'}, headers)
        self.assertEqual((status, data['name']), (200, 'Pocket phone'))
        self.assertEqual(self.server.request('POST', '/api/devices/AAAAAAAAAAAA/rename', {'name': 'x'}, headers)[0], 404)
        self.assertEqual(self.server.request('POST', '/api/devices/..%2f..%2fx/rename', {'name': 'x'}, headers)[0], 400)
        self.assertEqual(self.server.request('POST', f'/api/devices/{device_id}/unpair', {}, headers)[0], 200)
        self.assertEqual(self.server.request('GET', '/api/inbox', headers={'Cookie': cookie})[0], 403)


class OwnCommands(ServerCase):
    def setUp(self):
        for command in usercommands.load():
            usercommands.remove(command['id'])

    def post(self, path, body, headers=None):
        status, _, data = self.server.request('POST', path, body, headers or self.owner())
        return status, data

    def test_only_the_owner_on_lemons_own_page_reads_or_changes_them(self):
        usercommands.add('Deploy', 'npm run deploy')
        self.assertEqual(self.server.request('GET', '/api/commands')[0], 403)
        self.assertEqual(self.post('/api/commands', {'name': 'x', 'text': 'y'}, {'Origin': self.server.origin()})[0], 403)
        # The phone's cookie from another website: refused, and nothing saved
        self.assertEqual(self.post('/api/commands', {'name': 'x', 'text': 'y'}, {'Cookie': self.cookie, 'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.post('/api/commands', {'name': 'x', 'text': 'y'}, {'Cookie': self.cookie})[0], 403)
        self.assertEqual([c['name'] for c in usercommands.load()], ['Deploy'])
        status, _, data = self.server.request('GET', '/api/commands', headers={'Cookie': self.cookie})
        self.assertEqual((status, [c['name'] for c in data['commands']]), (200, ['Deploy']))

    def test_add_edit_reorder_delete(self):
        status, data = self.post('/api/commands', {'name': '  Deploy  it ', 'text': 'npm run deploy\r\n', 'run': True})
        self.assertEqual(status, 200)
        first = data['commands'][0]
        self.assertEqual((first['name'], first['text'], first['run']), ('Deploy it', 'npm run deploy', True))
        _, data = self.post('/api/commands', {'name': 'Commit', 'text': 'git commit -m ""', 'run': False})
        second = data['commands'][1]
        self.assertFalse(second['run'])
        status, data = self.post(f"/api/commands/{first['id']}", {'name': 'Ship', 'text': 'make ship\nmake notify', 'run': False})
        self.assertEqual((status, data['commands'][0]), (200, {'id': first['id'], 'name': 'Ship', 'text': 'make ship\nmake notify', 'run': False}))
        status, data = self.post('/api/commands/order', {'ids': [second['id'], first['id']]})
        self.assertEqual([c['name'] for c in data['commands']], ['Commit', 'Ship'])
        # An unknown or repeated id in the order changes nothing else
        _, data = self.post('/api/commands/order', {'ids': [first['id'], 'AAAAAAAAAAAA', first['id']]})
        self.assertEqual([c['name'] for c in data['commands']], ['Ship', 'Commit'])
        status, data = self.post(f"/api/commands/{first['id']}/delete", {})
        self.assertEqual((status, [c['name'] for c in data['commands']]), (200, ['Commit']))
        self.assertEqual(self.post(f"/api/commands/{first['id']}/delete", {})[0], 404)
        self.assertEqual(self.post(f"/api/commands/{first['id']}", {'name': 'x', 'text': 'y'})[0], 404)
        self.assertEqual(os.stat(usercommands.COMMANDS_FILE).st_mode & 0o777, 0o600)

    def test_refusals_change_nothing(self):
        for body in ({'name': '', 'text': 'ls'}, {'name': 'x', 'text': '  \n '}, {'name': 'x' * 41, 'text': 'ls'}, {'name': 'x', 'text': 'y' * 2001}, {'text': 'ls'}):
            self.assertEqual(self.post('/api/commands', body)[0], 400, body)
        self.assertEqual(self.post('/api/commands/order', {'ids': 'nope'})[0], 400)
        self.assertEqual(self.server.request('POST', '/api/commands', b'[1]', self.owner())[0], 400)
        self.assertEqual(usercommands.load(), [])

    def test_what_gets_typed_has_no_control_characters(self):
        _, data = self.post('/api/commands', {'name': 'Esc\x1b[2Jape', 'text': 'echo hi\x1b]0;x\x07\x00\tthere'})
        self.assertEqual((data['commands'][0]['name'], data['commands'][0]['text']), ('Esc[2Jape', 'echo hi]0;x\tthere'))

    def test_there_is_a_limit(self):
        for index in range(usercommands.MAX_COMMANDS):
            usercommands.add(f'c{index}', 'true')
        status, data = self.post('/api/commands', {'name': 'one more', 'text': 'true'})
        self.assertEqual(status, 400)
        self.assertIn('limit', data['error'])

    def test_a_damaged_file_is_an_empty_list_not_a_crash(self):
        with open(usercommands.COMMANDS_FILE, 'w') as f:
            f.write('{"not": "a list"')
        self.assertEqual(self.server.request('GET', '/api/commands', headers={'Cookie': self.cookie})[2], {'commands': []})
        with open(usercommands.COMMANDS_FILE, 'w') as f:
            json.dump([{'id': '../../etc', 'name': 'x', 'text': 'y'}, {'id': 'AAAAAAAAAAAA', 'name': 'ok', 'text': 'ls'}, 'junk'], f)
        self.assertEqual([c['name'] for c in usercommands.load()], ['ok'])


class Robustness(ServerCase):
    def assert_alive(self):
        self.assertEqual(self.server.request('GET', '/api/whoami')[0], 200)

    def raw(self, payload, port=None):
        with socket.create_connection(('127.0.0.1', port or self.server.port), 5) as sock:
            sock.sendall(payload)
            sock.settimeout(5)
            try:
                return sock.recv(65536)
            except (socket.timeout, ConnectionError):
                return b''

    def test_malformed_requests_do_not_hurt(self):
        host = f'Host: 127.0.0.1:{self.server.port}\r\n'.encode()
        cookie = f'Cookie: {self.cookie}\r\nOrigin: {self.server.origin()}\r\n'.encode()
        for payload in (
            b'\x00\x01\x02\x03 garbage\r\n\r\n',
            b'GET\r\n\r\n',
            b'GET / HTTP/9.9\r\n\r\n',
            b'GET /' + b'a' * 100000 + b' HTTP/1.1\r\n' + host + b'\r\n',
            b'GET / HTTP/1.1\r\n' + host + b'X: ' + b'y' * 200000 + b'\r\n\r\n',
            b'POST /api/sessions HTTP/1.1\r\n' + host + cookie + b'Content-Length: -5\r\n\r\n',
            b'POST /api/sessions HTTP/1.1\r\n' + host + cookie + b'Content-Length: banana\r\n\r\n',
            b'POST /api/sessions HTTP/1.1\r\n' + host + cookie + b'Content-Length: 99999999999\r\n\r\n',
            b'POST /api/sessions HTTP/1.1\r\n' + host + cookie + b'Content-Length: 9\r\n\r\n{"name": ',
            b'POST /api/sessions HTTP/1.1\r\n' + host + cookie + b'Content-Length: 4\r\n\r\n[1] ',
            b'POST /api/requests/AAAAAAAAAAAA/answer HTTP/1.1\r\n' + host + cookie + b'Content-Length: 2\r\n\r\n\xff\xfe',
            b'DELETE /api/inbox HTTP/1.1\r\n' + host + cookie + b'\r\n',
            b'PUT / HTTP/1.1\r\n' + host + b'\r\n',
        ):
            reply = self.raw(payload)
            self.assertNotIn(b' 200 ', reply.split(b'\r\n')[0], payload[:40])
            self.assertNotIn(b'Traceback', reply)
        # TLS garbage on the HTTPS listener
        self.raw(b'\x16\x03\x01\x00\x05hello', self.server.tls_port)
        self.assert_alive()

    def test_silent_and_slow_clients_do_not_block_others(self):
        idle = [socket.create_connection(('127.0.0.1', self.server.port), 5) for _ in range(20)]
        slow = socket.create_connection(('127.0.0.1', self.server.port), 5)
        slow.sendall(b'GET / HTTP/1.1\r\nHost: 127.0.')
        try:
            started = time.monotonic()
            self.assert_alive()
            self.assertLess(time.monotonic() - started, 3)
        finally:
            for sock in idle + [slow]:
                sock.close()

    def test_many_connections_leave_no_processes_behind(self):
        def hammer():
            for _ in range(15):
                self.server.request('GET', '/api/whoami')

        threads = [threading.Thread(target=hammer) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assert_alive()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            # The server, its HTTPS child and the display supervisor. Everything else was a connection
            group = subprocess.run(['/usr/bin/pgrep', '-g', str(self.server.process.pid)], stdout=subprocess.PIPE).stdout.split()
            if len(group) <= 3:
                return
            time.sleep(0.2)
        self.fail(f'{len(group)} processes still in the server group')


class Terminal(ServerCase):
    def connect(self, path='/api/terminal', **headers):
        return helpers.WebSocket(self.server.port, path, {'Host': f'127.0.0.1:{self.server.port}', **headers})

    def assert_refused(self, ws):
        try:
            self.assertEqual(ws.status, 101)
            opcode, payload = ws.receive()
            self.assertEqual(opcode, helpers.WS_OPCODE_CLOSE)
            self.assertEqual(int.from_bytes(payload[:2], 'big'), common.WS_CLOSE_REFUSED)
        finally:
            ws.close()

    def test_strangers_and_other_sites_get_no_shell(self):
        self.assert_refused(self.connect(Origin=self.server.origin()))
        self.assert_refused(self.connect(Cookie=self.cookie, Origin='https://evil.example'))
        self.assert_refused(self.connect(Cookie=self.cookie))
        self.assert_refused(self.connect('/api/video-test', Origin=self.server.origin()))
        self.assert_refused(self.connect('/websockify', Origin=self.server.origin()))

    def run_in_terminal(self, ws, command, expect):
        ws.send(bytes([0]) + command.encode() + b'\r')
        return ws.read_output_until(expect.encode())

    def test_owner_gets_a_shell_that_survives_the_connection(self):
        first = self.connect(Cookie=self.cookie, Origin=self.server.origin())
        try:
            self.assertEqual(first.status, 101)
            first.send(bytes([1]) + b'{"cols": 100, "rows": 30}')
            self.run_in_terminal(first, 'LEMON_MARK=kept-$((40+2)); echo "got $LEMON_MARK"', 'got kept-42')
        finally:
            first.close()
        if not sessions.shell_argv():
            self.skipTest('no tmux: the shell lives as long as its connection')
        # The connection is gone; the shell, and what was set in it, is not
        second = self.connect(Cookie=self.cookie, Origin=self.server.origin())
        try:
            self.run_in_terminal(second, 'echo "still $LEMON_MARK"', 'still kept-42')
        finally:
            second.close()

    def test_unpairing_closes_an_open_terminal(self):
        cookie = self.server.pair()
        ws = self.connect(Cookie=cookie, Origin=self.server.origin())
        try:
            self.assertEqual(ws.status, 101)
            _, _, listing = self.server.request('GET', '/api/devices', headers={'Cookie': cookie})
            auth.remove_device(next(d['id'] for d in listing['devices'] if d['isThis']))
            with self.assertRaises((ConnectionError, socket.timeout, TimeoutError)):
                ws.read_output_until(b'never-printed', timeout_s=8)
        finally:
            ws.close()

    def test_unknown_session_is_an_error_not_a_shell(self):
        ws = self.connect('/api/terminal?session=nope', Cookie=self.cookie, Origin=self.server.origin())
        try:
            opcode, payload = ws.receive()
            self.assertEqual(opcode, helpers.WS_OPCODE_CLOSE)
            self.assertEqual(int.from_bytes(payload[:2], 'big'), common.WS_CLOSE_SERVER_ERROR)
        finally:
            ws.close()


class SecretsAndFiles(ServerCase):
    def test_a_secret_goes_from_the_phone_into_the_file_and_nowhere_else(self):
        target = os.path.join(helpers.HOME, 'project.env')
        with open(target, 'w') as f:
            f.write('KEEP=1\nAPI_KEY=old\n')
        result = {}
        cli = threading.Thread(target=lambda: result.update(zip(('code', 'out', 'err'), helpers.run_cli('secret', 'ask', 'API_KEY', '--into', target, '--json'))))
        cli.start()
        request = self.server.wait_for_request(self.cookie)
        self.assertEqual((request['kind'], request['name']), ('secret', 'API_KEY'))
        secret = b"s3cr3t value with 'quotes' and $dollars"
        status, _, _ = self.server.request('POST', f"/api/requests/{request['id']}/answer", secret, self.owner())
        self.assertEqual(status, 200)
        # Answering twice is refused
        self.assertEqual(self.server.request('POST', f"/api/requests/{request['id']}/answer", b'again', self.owner())[0], 410)
        cli.join(20)
        self.assertEqual(result['code'], 0, result)
        self.assertNotIn('s3cr3t', result['out'] + result['err'])
        self.assertEqual(json.loads(result['out'])['length'], len(secret))
        with open(target) as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], 'KEEP=1')
        self.assertTrue(lines[1].startswith('API_KEY=') and 's3cr3t value' in lines[1])
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(store.HANDOFF_DIR), [])
        with open(os.path.join(helpers.HOME, 'server.log')) as f:
            self.assertNotIn('s3cr3t', f.read())

    def test_declining_tells_the_cli(self):
        result = {}
        cli = threading.Thread(target=lambda: result.update(code=helpers.run_cli('secret', 'ask', 'NOPE')[0]))
        cli.start()
        request = self.server.wait_for_request(self.cookie)
        self.assertEqual(self.server.request('POST', f"/api/requests/{request['id']}/decline", {}, self.owner())[0], 200)
        cli.join(20)
        self.assertEqual(result['code'], 3)

    def test_secret_names_and_upload_names_cannot_escape(self):
        self.assertEqual(self.server.request('POST', '/api/secrets/..%2f..%2fx', b'v', self.owner())[0], 400)
        self.assertEqual(self.server.request('POST', '/api/secrets/a.b', b'v', self.owner())[0], 400)
        status, _, data = self.server.request('POST', '/api/upload?name=..%2F..%2F.zshrc', b'hello', self.owner())
        self.assertEqual((status, data['name']), (200, 'zshrc'))
        saved = os.path.join(common.INBOX_DIR, 'zshrc')
        with open(saved, 'rb') as f:
            self.assertEqual(f.read(), b'hello')
        self.assertFalse(os.path.exists(os.path.join(helpers.HOME, '.zshrc')))
        # The same name again never overwrites
        _, _, again = self.server.request('POST', '/api/upload?name=zshrc', b'second', self.owner())
        self.assertEqual(again['name'], 'zshrc (2)')

    def test_inbox_lists_what_the_phone_sent_without_paths(self):
        self.server.request('POST', '/api/upload?name=photo.png', b'12345', self.owner())
        with open(os.path.join(common.INBOX_DIR, '.lemon-half.part'), 'wb') as f:
            f.write(b'x')
        _, _, inbox = self.server.request('GET', '/api/inbox', headers=self.owner())
        mine = [item for item in inbox['received'] if item['name'] == 'photo.png']
        self.assertEqual([(item['size'], sorted(item)) for item in mine], [(5, ['at', 'name', 'size'])])
        self.assertFalse([item for item in inbox['received'] if item['name'].startswith('.')])

    def test_phone_can_fetch_back_what_it_sent_and_nothing_else(self):
        self.server.request('POST', '/api/upload?name=notes.txt', b'hello', self.owner())
        status, headers, body = self.server.request('GET', '/api/received?name=notes.txt', headers=self.owner())
        self.assertEqual((status, body), (200, b'hello'))
        self.assertIn('attachment', headers.getheader('Content-Disposition') or '')
        secret = os.path.join(helpers.HOME, 'secret.txt')
        with open(secret, 'w') as f:
            f.write('no')
        os.symlink(secret, os.path.join(common.INBOX_DIR, 'link.txt'))
        for name in ('../secret.txt', '..%2Fsecret.txt', 'link.txt', '.lemon-x.part', '', 'missing.txt'):
            self.assertEqual(self.server.request('GET', '/api/received?name=' + name, headers=self.owner())[0], 404, name)
        self.assertEqual(self.server.request('GET', '/api/received?name=notes.txt')[0], 403)

    def test_file_to_the_phone_is_always_a_download(self):
        source = os.path.join(helpers.HOME, 'page.html')
        with open(source, 'w') as f:
            f.write('<script>alert(1)</script>')
        code, out, _ = helpers.run_cli('file', 'send', source, '--no-wait', '--json')
        self.assertEqual(code, 0)
        file_id = json.loads(out)['id']
        self.assertEqual(self.server.request('GET', f'/api/files/{file_id}')[0], 403)
        status, res, body = self.server.request('GET', f'/api/files/{file_id}', headers={'Cookie': self.cookie})
        self.assertEqual((status, body), (200, b'<script>alert(1)</script>'))
        self.assertTrue(res.getheader('Content-Disposition').startswith('attachment'))
        self.assertEqual(res.getheader('X-Content-Type-Options'), 'nosniff')


if __name__ == '__main__':
    unittest.main()
