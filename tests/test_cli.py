"""The `lemon` command against a sandbox server, plus the pieces it is built from."""
import importlib.machinery
import importlib.util
import json
import os
import plistlib
import shutil
import unittest

import helpers

import auth
import doctor
import firewall
import launchd
import qr
import store
import tls
import usercommands


def load_cli_module():
    """bin/lemon has no .py ending, so it is loaded by path."""
    loader = importlib.machinery.SourceFileLoader('lemon_cli', helpers.CLI)
    spec = importlib.util.spec_from_loader('lemon_cli', loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()
        cls.server = helpers.Server().start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def json_of(self, *args, expect=0):
        code, out, err = helpers.run_cli(*args, '--json')
        self.assertEqual(code, expect, err)
        return json.loads(out)

    def test_version(self):
        self.assertRegex(self.json_of('version')['version'], r'^\d+\.\d+\.\d+')

    def test_status(self):
        status = self.json_of('status')
        self.assertEqual((status['ok'], status['port'], status['network']), (True, self.server.port, 'local'))

    def test_devices_and_rename(self):
        for device in auth.list_devices():
            auth.remove_device(device['id'])
        self.server.pair()
        device = self.json_of('devices')['devices'][0]
        renamed = self.json_of('devices', 'rename', device['id'], 'Kitchen', 'iPad')
        self.assertEqual(renamed['name'], 'Kitchen iPad')
        code, out, _ = helpers.run_cli('devices')
        self.assertIn('Kitchen iPad', out)
        self.assertEqual(helpers.run_cli('devices', 'rename', 'AAAAAAAAAAAA', 'x')[0], 1)
        self.assertEqual(self.json_of('unpair', device['id'])['removed'], True)
        self.assertEqual(helpers.run_cli('unpair', '../../x')[0], 1)

    def test_doctor_reports_every_check_with_a_fix_for_each_failure(self):
        code, out, _ = helpers.run_cli('doctor', '--json')
        report = json.loads(out)
        self.assertEqual(code, 0 if report['ok'] else 1)
        ids = [c['id'] for c in report['checks']]
        for wanted in ('server', 'python', 'https', 'certificate', 'firewall', 'screen-sharing', 'screen-recording', 'ffmpeg', 'tmux', 'disk', 'reachable'):
            self.assertIn(wanted, ids)
        by_id = {c['id']: c for c in report['checks']}
        self.assertTrue(by_id['server']['ok'])
        self.assertTrue(by_id['certificate']['ok'], by_id['certificate'])
        # Asked inside the server, so Screen Recording has a real answer
        self.assertIn(by_id['screen-recording']['ok'], (True, False))
        for c in report['checks']:
            if c['ok'] is False:
                self.assertTrue(c['fix'], c)
        # The human form says the same, with marks
        code, out, _ = helpers.run_cli('doctor')
        self.assertIn('✓ Lemon server', out)

    def test_doctor_one_check(self):
        self.assertEqual(self.json_of('doctor', '--only', 'server')['checks'][0]['id'], 'server')
        self.assertEqual(helpers.run_cli('doctor', '--only', 'nonsense')[0], 1)

    def test_health_is_built_from_the_same_checks(self):
        health = self.json_of('health')
        failing = [c['problem'] for c in health['checks'] if c['ok'] is False and c['problem']]
        self.assertEqual(health['warnings'][:len(failing)], failing)
        _, _, from_phone = self.server.request('GET', '/api/health', headers={'Cookie': self.server.pair()})
        self.assertEqual([c['id'] for c in from_phone['checks']], [c['id'] for c in health['checks']])

    def test_sessions_from_the_cli(self):
        if not shutil.which('tmux'):
            self.skipTest('tmux is not installed')
        # --json goes before the --: everything after it is the command
        code, out, err = helpers.run_cli('session', 'new', 'cli-job', '--cwd', helpers.HOME, '--json', '--', 'sleep', '300')
        self.assertEqual(code, 0, err)
        self.assertEqual((json.loads(out)['name'], json.loads(out)['state']), ('cli-job', 'running'))
        self.assertEqual([s['name'] for s in self.json_of('session', 'list')['sessions']], ['cli-job'])
        self.assertEqual(self.json_of('session', 'stop', 'cli-job')['state'], 'stopped')
        self.assertEqual(self.json_of('session', 'rm', 'cli-job')['removed'], True)
        self.assertEqual(helpers.run_cli('session', 'new', 'bad name', '--', 'true')[0], 1)

    def test_own_commands_from_the_cli(self):
        for command in usercommands.load():
            usercommands.remove(command['id'])
        added = self.json_of('command', 'add', 'Deploy', 'npm run deploy')
        self.assertEqual((added['name'], added['text'], added['run']), ('Deploy', 'npm run deploy', True))
        typed = self.json_of('command', 'add', 'Commit', '--insert', 'git commit -m')
        self.assertEqual((typed['text'], typed['run']), ('git commit -m', False))
        self.assertEqual([c['name'] for c in self.json_of('command', 'list')['commands']], ['Deploy', 'Commit'])
        # The phone reads the same file
        cookie = self.server.pair()
        _, _, from_phone = self.server.request('GET', '/api/commands', headers={'Cookie': cookie})
        self.assertEqual([c['name'] for c in from_phone['commands']], ['Deploy', 'Commit'])
        code, out, _ = helpers.run_cli('command', 'list')
        self.assertIn('typed, not run', out)
        self.assertEqual(self.json_of('command', 'rm', 'deploy')['removed'], True)
        self.assertEqual(self.json_of('command', 'rm', typed['id'])['name'], 'Commit')
        self.assertEqual(helpers.run_cli('command', 'rm', 'Deploy')[0], 1)
        self.assertEqual(helpers.run_cli('command', 'add', 'Empty', '  ')[0], 1)

    def test_errors_have_exit_codes_not_tracebacks(self):
        for args in (['url'], ['secret', 'ask', 'bad-name'], ['file', 'send', '/no/such/file'], ['cert', 'renew', '--json'], ['update']):
            code, out, err = helpers.run_cli(*args)
            self.assertNotIn('Traceback', err, args)
            if args != ['cert', 'renew', '--json']:
                self.assertEqual(code, 1, (args, err))

    def test_doctor_still_works_when_the_server_is_down(self):
        code, out, _ = helpers.run_cli('doctor', '--json', env={'LEMON_PORT': str(helpers.free_port())})
        report = json.loads(out)
        by_id = {c['id']: c for c in report['checks']}
        self.assertEqual((code, report['ok'], by_id['server']['ok']), (1, False, False))
        self.assertTrue(by_id['server']['fix'])
        # From the outside nobody can tell about Screen Recording
        self.assertIsNone(by_id['screen-recording']['ok'])

    def test_unreachable_server_is_exit_5(self):
        code, _, err = helpers.run_cli('status', env={'LEMON_PORT': str(helpers.free_port())})
        self.assertEqual(code, 5)
        self.assertIn('cannot reach', err)


class EnvFiles(unittest.TestCase):
    """How `lemon secret ask --into .env` writes: the part of the CLI where a mistake would corrupt a file."""

    @classmethod
    def setUpClass(cls):
        cls.cli = load_cli_module()

    def test_values_are_quoted_only_when_needed(self):
        self.assertEqual(self.cli.env_line('A', 'sk-abc_123'), 'A=sk-abc_123')
        self.assertEqual(self.cli.env_line('A', 'two words'), "A='two words'")
        self.assertEqual(self.cli.env_line('A', "it's $HOME"), 'A="it\'s \\$HOME"')
        self.assertEqual(self.cli.env_line('A', 'line1\nline2'), 'A="line1\\nline2"')

    def test_merge_replaces_in_place_or_appends(self):
        self.assertEqual(self.cli.merge_env('X=1\nexport A=old\nY=2\n', 'A', 'new'), 'X=1\nexport A=new\nY=2\n')
        self.assertEqual(self.cli.merge_env('X=1', 'A', 'v'), 'X=1\nA=v\n')
        self.assertEqual(self.cli.merge_env('', 'A', 'v'), 'A=v\n')
        # A value full of backslashes and group references is written as it is
        self.assertEqual(self.cli.merge_env('A=old\n', 'A', r'\1\g<0>'), "A='\\1\\g<0>'\n")
        # AB is not A
        self.assertEqual(self.cli.merge_env('AB=1\n', 'A', 'v'), 'AB=1\nA=v\n')

    def test_env_files_are_recognised_by_name(self):
        for name, is_env in (('.env', True), ('.env.local', True), ('prod.env', True), ('token.txt', False), ('env', False)):
            self.assertEqual(self.cli.is_env_file(name, self.cli.FORMAT_AUTO), is_env, name)


class Pieces(unittest.TestCase):
    def test_one_sudo_for_several_commands(self):
        self.assertEqual(doctor.sudo_line([['/usr/bin/pmset', '-a', 'sleep', '0']]), 'sudo /usr/bin/pmset -a sleep 0')
        line = doctor.sudo_line([['/usr/bin/pmset', '-a', 'sleep', '0'], ['/x/fw', '--add', '/Apps/My Python.app']])
        self.assertTrue(line.startswith('sudo sh -c '))
        self.assertEqual(line.count('sudo'), 1)
        self.assertIn('My Python.app', line)

    def test_firewall_list_is_parsed(self):
        listing = (
            'Total number of apps = 2 \n'
            '1 : /usr/bin/nc \n             (Allow incoming connections) \n'
            '2 : /opt/tool/bin/thing \n             (Block incoming connections) \n'
        )
        original = firewall.run
        firewall.run = lambda argv, **options: (0, listing)
        try:
            self.assertEqual(firewall.listed_apps(), {os.path.realpath('/usr/bin/nc'): True, os.path.realpath('/opt/tool/bin/thing'): False})
        finally:
            firewall.run = original
        self.assertTrue(firewall.is_enabled('Firewall is enabled. (State = 1)'))
        self.assertFalse(firewall.is_enabled('Firewall is disabled. (State = 0)'))

    def test_check_carries_a_fix_only_when_failing(self):
        passing = doctor.check('x', 'X', True, 'fine', 'problem', 'fix', sudo=[['a']], pane='p', auto='a')
        self.assertEqual((passing['problem'], passing['fix'], passing['sudo'], passing['pane'], passing['auto']), ('', '', [], '', ''))
        failing = doctor.check('x', 'X', False, 'broken', 'problem', 'fix')
        self.assertEqual((failing['problem'], failing['fix']), ('problem', 'fix'))

    def test_settings_folder_open_to_others_is_caught_and_fixed(self):
        os.chmod(helpers.CONFIG_DIR, 0o755)
        loose = os.path.join(helpers.CONFIG_DIR, 'loose-file')
        with open(loose, 'w') as f:
            f.write('x')
        os.chmod(loose, 0o644)
        failing = next(c for c in doctor.check_machine() if c['id'] == 'private-files')
        self.assertEqual((failing['ok'], failing['auto']), (False, 'private-files'))
        doctor.AUTO_FIXES[failing['auto']]()
        self.assertTrue(next(c for c in doctor.check_machine() if c['id'] == 'private-files')['ok'])
        self.assertEqual(os.stat(loose).st_mode & 0o077, 0)
        os.unlink(loose)

    def test_staying_reachable_is_advice_never_a_failure(self):
        originals = (doctor.pmset_values, doctor.is_desktop, doctor.filevault_on)
        try:
            doctor.filevault_on = lambda: True
            doctor.pmset_values = lambda: {'autorestart': '0', 'womp': '1', 'sleep': '10'}
            doctor.is_desktop = lambda: True
            desktop = doctor.check_reachable()
            self.assertIsNone(desktop['ok'])
            self.assertEqual((desktop['problem'], desktop['sudo']), ('', []))
            self.assertIn('sudo /usr/bin/pmset -a autorestart 1 womp 1 sleep 0', desktop['detail'])
            self.assertIn('FileVault', desktop['detail'])
            self.assertTrue(doctor.should_offer_keep_awake())
            doctor.is_desktop = lambda: False
            laptop = doctor.check_reachable()
            self.assertIsNone(laptop['ok'])
            self.assertNotIn('sudo', laptop['detail'])
            self.assertFalse(doctor.should_offer_keep_awake())
            doctor.is_desktop = lambda: True
            doctor.pmset_values = lambda: dict(doctor.KEEP_AWAKE)
            self.assertTrue(doctor.check_reachable()['ok'])
            self.assertFalse(doctor.should_offer_keep_awake())
        finally:
            doctor.pmset_values, doctor.is_desktop, doctor.filevault_on = originals

    def test_health_only_warns_about_lemon(self):
        found = [doctor.check('a', 'A', False, 'broken', 'A is broken', 'fix a'), doctor.check('b', 'B', None, 'a note'), doctor.check_reachable()]
        report = doctor.health(found)
        self.assertEqual(sorted(report), ['checked', 'checks', 'sessions', 'warnings'])
        self.assertEqual(report['warnings'], ['A is broken'])

    def test_login_job_is_only_rewritten_when_it_changed(self):
        label = launchd.LABEL_PREFIX + 'sample'
        os.makedirs(launchd.LAUNCH_AGENTS_DIR, exist_ok=True)
        self.assertFalse(launchd.is_current(label, ['/bin/true'], is_once=True))
        with open(launchd.plist_path(label), 'wb') as f:
            plistlib.dump(launchd.agent_plist(label, ['/bin/true'], is_once=True), f)
        try:
            self.assertTrue(launchd.is_current(label, ['/bin/true'], is_once=True))
            self.assertFalse(launchd.is_current(label, ['/bin/false'], is_once=True))
            self.assertFalse(launchd.is_current(label, ['/bin/true']))
        finally:
            os.unlink(launchd.plist_path(label))

    def test_certificate_only_vouches_for_private_names(self):
        for ip, is_allowed in (('192.168.1.5', True), ('10.0.0.1', True), ('100.100.1.1', True), ('8.8.8.8', False), ('172.32.0.1', False), ('nonsense', False)):
            self.assertEqual(tls.is_permitted_ip(ip), is_allowed, ip)
        self.assertTrue(tls.is_permitted_dns('my-mac.local', ['local']))
        self.assertFalse(tls.is_permitted_dns('evil-local', ['local']))
        self.assertFalse(tls.is_permitted_dns('bank.example', ['local']))
        for name in ('mac.local', 'a-b.c.example'):
            self.assertTrue(tls.DNS_NAME_PATTERN.match(name), name)
        for name in ('-bad.local', 'bad_.local', 'a..b', 'a b', '*.local'):
            self.assertFalse(tls.DNS_NAME_PATTERN.match(name), name)

    def test_server_certificate_matches_what_is_wanted(self):
        tls.ensure_certs()
        dns, ips = tls.wanted_names(should_note=False)
        self.assertEqual(tls.server_names(), dns + ips)
        self.assertFalse(tls.ensure_certs())
        self.assertIn(tls.default_pairing_name(), tls.server_names())
        for name in ('ca.key', 'server.pem'):
            self.assertEqual(os.stat(os.path.join(tls.TLS_DIR, name)).st_mode & 0o777, 0o600)
        profile = tls.mobileconfig()
        self.assertIn(b'com.apple.security.root', profile)

    def test_qr_code_has_the_right_shape(self):
        grid = qr.matrix('https://my-mac.local:6443/#pair=ABCD-EFGH-JKLM')
        size = len(grid)
        self.assertEqual((size - 17) % 4, 0)
        self.assertTrue(all(len(row) == size for row in grid))
        # The three finder patterns: a dark 7x7 ring with a dark 3x3 centre
        for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
            self.assertTrue(all(grid[top][left + i] and grid[top + 6][left + i] and grid[top + i][left] and grid[top + i][left + 6] for i in range(7)))
            self.assertTrue(all(grid[top + 2 + y][left + 2 + x] for y in range(3) for x in range(3)))
            self.assertFalse(any(grid[top + 1][left + 1 + i] for i in range(5)))
        self.assertIn('▀', qr.terminal('x'))


if __name__ == '__main__':
    unittest.main()
