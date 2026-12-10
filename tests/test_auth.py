"""Who gets in: origins, the three ways to be the owner, the CLI's door, pairing and devices."""
import json
import time
import unittest

import helpers  # noqa: F401  (first: it points HOME at the sandbox)

import auth
import common
import store

IPHONE_SAFARI = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'
IPHONE_APP = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148'
MAC_CHROME = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'
OWNER = 'owner@example.com'


def clear_devices():
    for device in auth.list_devices():
        auth.remove_device(device['id'])


class SameOrigin(unittest.TestCase):
    def test_origin_must_match_host(self):
        self.assertTrue(auth.is_same_origin({'Origin': 'https://mac.local:6443', 'Host': 'mac.local:6443'}, False))
        self.assertFalse(auth.is_same_origin({'Origin': 'https://evil.example', 'Host': 'mac.local:6443'}, False))
        self.assertFalse(auth.is_same_origin({'Origin': 'null', 'Host': 'mac.local:6443'}, False))

    def test_no_origin_is_only_good_for_reading(self):
        self.assertTrue(auth.is_same_origin({'Host': 'mac.local'}, True))
        self.assertFalse(auth.is_same_origin({'Host': 'mac.local'}, False))

    def test_cross_site_read_is_refused(self):
        self.assertFalse(auth.is_same_origin({'Host': 'mac.local', 'Sec-Fetch-Site': 'cross-site'}, True))
        self.assertTrue(auth.is_same_origin({'Host': 'mac.local', 'Sec-Fetch-Site': 'same-origin'}, True))


class Identity(unittest.TestCase):
    def setUp(self):
        store.init()
        clear_devices()
        helpers.write_config('allowed-login', OWNER)
        auth.set_network_trusted(False)

    def test_nobody_by_default(self):
        self.assertIsNone(auth.identify({}, is_network=False))
        self.assertIsNone(auth.identify({}, is_network=True))

    def test_tailscale_login_only_counts_through_the_door(self):
        headers = {'Tailscale-User-Login': OWNER}
        self.assertEqual(auth.identify(headers, False, is_via_serve=True)['via'], auth.VIA_TAILSCALE)
        # The same header typed by a program on the Mac, or sent to the network listener, is just text
        self.assertIsNone(auth.identify(headers, False, is_via_serve=False))
        self.assertIsNone(auth.identify(headers, True))

    def test_another_tailscale_user_is_not_the_owner(self):
        self.assertIsNone(auth.identify({'Tailscale-User-Login': 'guest@example.com'}, False, is_via_serve=True))

    def test_trust_network_never_covers_bare_localhost(self):
        auth.set_network_trusted(True)
        try:
            self.assertEqual(auth.identify({}, True)['via'], auth.VIA_NETWORK)
            self.assertEqual(auth.identify({}, False, is_via_serve=True)['via'], auth.VIA_NETWORK)
            self.assertIsNone(auth.identify({}, False, is_via_serve=False))
        finally:
            auth.set_network_trusted(False)

    def test_device_cookie(self):
        device, cookie = auth.add_device('Test phone')
        headers = {'Cookie': f'{auth.COOKIE_NAME}={cookie}'}
        identity = auth.identify(headers, True)
        self.assertEqual((identity['via'], identity['device']), (auth.VIA_DEVICE, device['id']))
        self.assertTrue(auth.is_still_valid(identity))
        # A right id with a wrong secret, and junk, are nobody
        self.assertIsNone(auth.identify({'Cookie': f"{auth.COOKIE_NAME}={device['id']}.wrong"}, True))
        self.assertIsNone(auth.identify({'Cookie': f'{auth.COOKIE_NAME}=../../etc/passwd.x'}, True))
        auth.remove_device(device['id'])
        self.assertIsNone(auth.identify(headers, True))
        self.assertFalse(auth.is_still_valid(identity))

    def test_cookie_is_locked_down(self):
        cookie = auth.device_cookie('id.secret')
        for flag in ('__Host-', 'HttpOnly', 'Secure', 'SameSite=Strict', 'Path=/'):
            self.assertIn(flag, cookie)


class CliDoor(unittest.TestCase):
    def setUp(self):
        self.token = common.load_cli_token(should_create=True)

    def test_token_opens_it(self):
        self.assertTrue(auth.is_cli_request({common.CLI_TOKEN_HEADER: self.token}, False))

    def test_wrong_or_missing_token(self):
        self.assertFalse(auth.is_cli_request({}, False))
        self.assertFalse(auth.is_cli_request({common.CLI_TOKEN_HEADER: 'x' * len(self.token)}, False))

    def test_never_through_a_proxy_or_the_network(self):
        good = {common.CLI_TOKEN_HEADER: self.token}
        self.assertFalse(auth.is_cli_request({**good, 'X-Forwarded-For': '100.64.0.2'}, False))
        self.assertFalse(auth.is_cli_request({**good, 'Tailscale-User-Login': OWNER}, False))
        self.assertFalse(auth.is_cli_request(good, True))
        self.assertFalse(auth.is_cli_request(good, False, is_via_serve=True))


class Pairing(unittest.TestCase):
    def setUp(self):
        store.init()
        clear_devices()

    def test_code_shape(self):
        code, pairing_id, expires = auth.new_pair_code()
        self.assertEqual(len(code), auth.PAIR_CODE_LENGTH)
        self.assertTrue(set(code) <= set(auth.PAIR_CODE_ALPHABET))
        self.assertEqual(auth.normalize_code(auth.format_code(code).lower()), code)
        self.assertGreater(expires, time.time())
        self.assertEqual(auth.pairing_status(pairing_id)['status'], 'pending')

    def test_a_code_pairs_exactly_once(self):
        code, pairing_id, _ = auth.new_pair_code()
        device, cookie = auth.redeem_pair_code(auth.format_code(code), IPHONE_APP, 'mac.local')
        self.assertEqual(device['host'], 'mac.local')
        self.assertIsNotNone(auth.device_from_cookie(f'{auth.COOKIE_NAME}={cookie}'))
        self.assertEqual(auth.pairing_status(pairing_id), {'status': 'paired', 'device': device['name']})
        with self.assertRaises(auth.PairError) as refused:
            auth.redeem_pair_code(code, IPHONE_APP)
        self.assertEqual(refused.exception.status, 403)
        self.assertEqual(len(auth.list_devices()), 1)

    def test_cancelled_and_expired_codes_are_dead(self):
        code, pairing_id, _ = auth.new_pair_code()
        auth.cancel_pairing(pairing_id)
        with self.assertRaises(auth.PairError):
            auth.redeem_pair_code(code, IPHONE_APP)
        code, pairing_id, _ = auth.new_pair_code()
        common.write_private(auth._pairing_path(pairing_id), b'{"expires": 1}')
        self.assertEqual(auth.pairing_status(pairing_id)['status'], 'expired')
        with self.assertRaises(auth.PairError):
            auth.redeem_pair_code(code, IPHONE_APP)

    def test_an_install_ticket_pairs_exactly_once(self):
        code, pairing_id, _ = auth.new_pair_code()
        ticket, expires = auth.new_install_ticket(auth.format_code(code))
        self.assertTrue(auth.is_ticket_shaped(ticket))
        self.assertGreater(expires, time.time())
        self.assertEqual(auth.pairing_status(pairing_id)['status'], 'installing')
        device, cookie = auth.redeem_install_ticket(ticket, IPHONE_APP, 'mac.local')
        self.assertEqual(device['host'], 'mac.local')
        self.assertIsNotNone(auth.device_from_cookie(f'{auth.COOKIE_NAME}={cookie}'))
        self.assertEqual(auth.pairing_status(pairing_id), {'status': 'paired', 'device': device['name']})
        # One pairing, two keys: using either ends both
        for redeem, proof in ((auth.redeem_install_ticket, ticket), (auth.redeem_pair_code, code)):
            with self.assertRaises(auth.PairError) as refused:
                redeem(proof, IPHONE_APP)
            self.assertEqual(refused.exception.status, 403)
        with self.assertRaises(auth.PairError):
            auth.new_install_ticket(code)
        self.assertEqual(len(auth.list_devices()), 1)

    def test_the_typed_code_still_works_after_a_ticket_and_ends_it(self):
        code, _, _ = auth.new_pair_code()
        ticket, _ = auth.new_install_ticket(code)
        auth.redeem_pair_code(code, IPHONE_APP)
        with self.assertRaises(auth.PairError):
            auth.redeem_install_ticket(ticket, IPHONE_APP)
        self.assertEqual(len(auth.list_devices()), 1)

    def test_wrong_replaced_expired_and_cancelled_tickets_are_dead(self):
        code, pairing_id, _ = auth.new_pair_code()
        first, _ = auth.new_install_ticket(code)
        second, _ = auth.new_install_ticket(code)
        forged = f"{pairing_id}.{'A' * 43}"
        for bad in (first, forged, pairing_id, '', None, '../../x.' + 'A' * 43):
            with self.assertRaises(auth.PairError) as refused:
                auth.redeem_install_ticket(bad, IPHONE_APP)
            self.assertEqual(refused.exception.status, 403)
        # Wrong tickets are not guesses at a code: they never lock pairing
        for _ in range(auth.MAX_PAIR_FAILURES + 1):
            with self.assertRaises(auth.PairError):
                auth.redeem_install_ticket(forged, IPHONE_APP)
        record = common.read_json(auth._pairing_path(pairing_id))
        common.write_private(auth._pairing_path(pairing_id), json.dumps({**record, 'ticketExpires': 1}).encode())
        with self.assertRaises(auth.PairError):
            auth.redeem_install_ticket(second, IPHONE_APP)
        third, _ = auth.new_install_ticket(code)
        auth.cancel_pairing(pairing_id)
        with self.assertRaises(auth.PairError):
            auth.redeem_install_ticket(third, IPHONE_APP)
        self.assertEqual(auth.list_devices(), [])

    def test_a_ticket_needs_a_good_code_and_wrong_ones_count(self):
        auth.new_pair_code()
        for _ in range(auth.MAX_PAIR_FAILURES):
            with self.assertRaises(auth.PairError) as refused:
                auth.new_install_ticket('AAAA-AAAA-AAAA')
            self.assertEqual(refused.exception.status, 403)
        with self.assertRaises(auth.PairError) as refused:
            auth.new_install_ticket('AAAA-AAAA-AAAA')
        self.assertEqual(refused.exception.status, 429)

    def test_wrong_codes_lock_pairing_and_burn_open_codes(self):
        code, pairing_id, _ = auth.new_pair_code()
        for _ in range(auth.MAX_PAIR_FAILURES):
            with self.assertRaises(auth.PairError) as refused:
                auth.redeem_pair_code('AAAA-AAAA-AAAA', IPHONE_APP)
            self.assertEqual(refused.exception.status, 403)
        # Locked: even the right code is refused now, and it was burned anyway
        with self.assertRaises(auth.PairError) as locked:
            auth.redeem_pair_code(code, IPHONE_APP)
        self.assertEqual(locked.exception.status, 429)
        self.assertEqual(auth.pairing_status(pairing_id)['status'], 'expired')
        # Asking for a new code (only the owner can) lifts the lock
        code, _, _ = auth.new_pair_code()
        auth.redeem_pair_code(code, IPHONE_APP)

    def test_bad_ids_never_reach_the_disk(self):
        for bad in ('../x', '', 'a' * 63, None):
            with self.assertRaises(ValueError):
                auth.pairing_status(bad)
        with self.assertRaises(ValueError):
            auth.remove_device('../../etc/passwd')


class Devices(unittest.TestCase):
    def setUp(self):
        store.init()
        clear_devices()

    def test_names_tell_devices_apart(self):
        today = time.strftime('%-d %b')
        self.assertEqual(auth.device_name(IPHONE_APP), f'iPhone app, {today}')
        self.assertEqual(auth.device_name(IPHONE_SAFARI), f'iPhone Safari, {today}')
        self.assertEqual(auth.device_name(MAC_CHROME), f'Mac Chrome, {today}')
        self.assertEqual(auth.device_name(None), f'Browser, {today}')

    def test_same_name_twice_gets_a_number(self):
        first, _ = auth.add_device('Phone')
        second, _ = auth.add_device('Phone')
        third, _ = auth.add_device('Phone')
        self.assertEqual([first['name'], second['name'], third['name']], ['Phone', 'Phone #2', 'Phone #3'])

    def test_rename(self):
        device, cookie = auth.add_device('Phone')
        self.assertEqual(auth.rename_device(device['id'], '  Work\x00 phone \n'), 'Work phone')
        self.assertEqual(auth.list_devices()[0]['name'], 'Work phone')
        # Still the same device: its cookie works, and no secret hash leaks into the listing
        self.assertIsNotNone(auth.device_from_cookie(f'{auth.COOKIE_NAME}={cookie}'))
        self.assertNotIn('secretHash', auth.list_devices()[0])
        with self.assertRaises(ValueError):
            auth.rename_device(device['id'], '   ')

    def test_rename_cannot_bring_back_an_unpaired_device(self):
        device, _ = auth.add_device('Phone')
        auth.remove_device(device['id'])
        self.assertIsNone(auth.rename_device(device['id'], 'Ghost'))
        self.assertEqual(auth.list_devices(), [])


if __name__ == '__main__':
    unittest.main()
