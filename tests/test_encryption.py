"""
What Lemon's own HTTPS agrees its session keys with, measured on a real
listener. The answer depends on the Python the tests run on (Apple's has no
post-quantum hybrid, a Python on OpenSSL 3.5 or newer does), so what to expect
is measured too: tls.library_key_exchange asks this interpreter's TLS library.
"""
import json
import os
import unittest

import helpers

import doctor
import store
import tailnet
import tls


class Encryption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()
        cls.server = helpers.Server().start()
        cls.expected = tls.library_key_exchange()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def test_the_listener_negotiates_the_best_its_python_can(self):
        self.assertIn(self.expected, (tls.KEX_HYBRID, tls.KEX_CLASSICAL, tls.KEX_TLS12))
        self.assertEqual(tls.key_exchange('127.0.0.1', self.server.tls_port), self.expected)

    def test_a_phone_without_the_hybrid_still_connects(self):
        version, _ = tls._server_hello('127.0.0.1', self.server.tls_port, '', tls.CLASSICAL_GROUPS)
        self.assertIn(version, (tls.TLS12, tls.TLS13))

    def test_doctor_reports_it_as_a_note_never_a_failure(self):
        found = doctor.check_encryption()
        self.assertEqual((found['id'], found['title']), ('encryption', 'Encryption'))
        self.assertIn(doctor.KEY_EXCHANGE_NAMES[self.expected], found['detail'])
        if self.expected == tls.KEX_HYBRID:
            self.assertIs(found['ok'], True)
            self.assertNotIn('--python', found['detail'])
        else:
            # Not the best there is: a note that says how to get it, and still not a failure
            self.assertIsNone(found['ok'])
            self.assertIn('install.sh --python auto', found['detail'])
        code, out, _ = helpers.run_cli('doctor', '--only', 'encryption', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'ok': True, 'checks': [found]}))
        code, out, _ = helpers.run_cli('doctor', '--only', 'encryption')
        self.assertEqual(code, 0)
        self.assertIn(f"Encryption  {found['detail']}", out)

    def test_the_phone_never_shows_it_as_a_warning(self):
        _, _, health = self.server.request('GET', '/api/health', headers={'Cookie': self.server.pair()})
        found = next(c for c in health['checks'] if c['id'] == 'encryption')
        self.assertIn(doctor.KEY_EXCHANGE_NAMES[self.expected], found['detail'])
        self.assertIsNot(found['ok'], False)
        self.assertEqual((found['problem'], found['fix']), ('', ''))
        self.assertFalse([warning for warning in health['warnings'] if 'key exchange' in warning or 'TLS' in warning])

    def test_a_listener_that_is_down_is_not_guessed_at(self):
        os.environ['LEMON_LISTEN'] = f'127.0.0.1:{helpers.free_port()}'
        try:
            found = doctor.check_encryption()
        finally:
            del os.environ['LEMON_LISTEN']
        self.assertIsNone(found['ok'])
        self.assertEqual(found['detail'], f"{doctor.OWN_HTTPS}: {doctor.KEY_EXCHANGE_NAMES['']}")

    def test_each_way_in_is_reported_with_advice_only_where_it_helps(self):
        originals = (doctor.uses_tailscale, tailnet.dns_name, tls.key_exchange)
        try:
            doctor.uses_tailscale = lambda: True
            tailnet.dns_name = lambda: 'mac.example.ts.net'
            tls.key_exchange = lambda host, port, server_name='': tls.KEX_HYBRID if server_name else tls.KEX_TLS12
            mixed = doctor.check_encryption()
            tls.key_exchange = lambda host, port, server_name='': tls.KEX_HYBRID
            best = doctor.check_encryption()
        finally:
            doctor.uses_tailscale, tailnet.dns_name, tls.key_exchange = originals
        self.assertIsNone(mixed['ok'])
        self.assertIn('Tailscale: post-quantum hybrid key exchange', mixed['detail'])
        self.assertIn(f'{doctor.OWN_HTTPS}: TLS 1.2', mixed['detail'])
        self.assertIn(doctor.BETTER_KEY_EXCHANGE[doctor.OWN_HTTPS], mixed['detail'])
        self.assertNotIn(doctor.BETTER_KEY_EXCHANGE['Tailscale'], mixed['detail'])
        self.assertIs(best['ok'], True)
        self.assertIn(f'Tailscale and {doctor.OWN_HTTPS}', best['detail'])


if __name__ == '__main__':
    unittest.main()
