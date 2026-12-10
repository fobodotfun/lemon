"""The request queue on disk: asks, answers, secrets in handoff, the outbox."""
import io
import os
import time
import unittest

import helpers  # noqa: F401  (first: it points HOME at the sandbox)

import common
import store


class Requests(unittest.TestCase):
    def setUp(self):
        store.init()

    def test_secret_from_ask_to_handoff(self):
        record = store.create_request(store.KIND_SECRET, 'API_KEY', 'note', '~/.env', 600)
        request_id = record['id']
        self.assertIn(request_id, [r['id'] for r in store.pending_requests()])
        self.assertEqual(store.request_status(request_id), {'status': store.STATUS_PENDING})
        self.assertIsNotNone(store.claim_request(request_id, store.KIND_SECRET))
        # Claimed: off the phone's list, but the waiting CLI still sees "pending", never a gap
        self.assertNotIn(request_id, [r['id'] for r in store.pending_requests()])
        self.assertEqual(store.request_status(request_id), {'status': store.STATUS_PENDING})
        store.finish_request(request_id, {'status': store.STATUS_DONE, 'length': 6}, secret=b'hunter')
        self.assertEqual(store.request_status(request_id), {'status': store.STATUS_DONE, 'length': 6})
        handoff = store.handoff_path(request_id)
        with open(handoff, 'rb') as f:
            self.assertEqual(f.read(), b'hunter')
        self.assertEqual(os.stat(handoff).st_mode & 0o777, common.PRIVATE_FILE_MODE)
        # The value is in the handoff file only, never in the result the server sends back
        with open(os.path.join(store.RESULTS_DIR, request_id + '.json')) as f:
            self.assertNotIn('hunter', f.read())
        store.delete_request(request_id)
        self.assertFalse(os.path.exists(handoff))
        self.assertEqual(store.request_status(request_id), {'status': store.STATUS_GONE})

    def test_only_one_answer_wins(self):
        request_id = store.create_request(store.KIND_SECRET, 'A', '', '', 600)['id']
        self.assertIsNotNone(store.claim_request(request_id))
        self.assertIsNone(store.claim_request(request_id))

    def test_claim_checks_the_kind(self):
        request_id = store.create_request(store.KIND_FILE, '', '', '', 600)['id']
        self.assertIsNone(store.claim_request(request_id, store.KIND_SECRET))
        self.assertIsNotNone(store.claim_request(request_id, store.KIND_FILE))

    def test_expired_and_abandoned_requests_disappear(self):
        expired = store.create_request(store.KIND_SECRET, 'OLD', '', '', -1)['id']
        abandoned = store.create_request(store.KIND_SECRET, 'DEAD_CLI', '', '', 600)['id']
        long_ago = time.time() - store.STALE_REQUEST_S - 1
        os.utime(os.path.join(store.REQUESTS_DIR, abandoned + '.json'), (long_ago, long_ago))
        alive = store.create_request(store.KIND_SECRET, 'ALIVE', '', '', 600)['id']
        store.keep_alive(alive)
        pending = [r['id'] for r in store.pending_requests()]
        self.assertNotIn(expired, pending)
        self.assertNotIn(abandoned, pending)
        self.assertIn(alive, pending)

    def test_ids_from_urls_cannot_leave_the_state_folder(self):
        for bad in ('../../etc/passwd', '..', 'a/b', '', 'short', 'x' * 64, None):
            for call in (store.request_status, store.claim_request, store.delete_request, store.get_file, store.keep_alive):
                with self.assertRaises(ValueError, msg=f'{call.__name__}({bad!r})'):
                    call(bad)

    def test_every_change_moves_the_stamp(self):
        before = store.stamp()
        store.create_request(store.KIND_FILE, '', '', '', 600)
        self.assertNotEqual(store.stamp(), before)


class Outbox(unittest.TestCase):
    def setUp(self):
        store.init()

    def test_file_to_the_phone(self):
        record = store.add_file('report.pdf', 'note', io.BytesIO(b'12345'), 5)
        found, path = store.get_file(record['id'])
        self.assertEqual(found['name'], 'report.pdf')
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'12345')
        self.assertIsNone(found['picked_up'])
        store.mark_picked_up(record['id'])
        self.assertTrue(store.get_file(record['id'])[0]['picked_up'])
        store.remove_file(record['id'])
        self.assertEqual(store.get_file(record['id']), (None, None))

    def test_short_upload_leaves_nothing_behind(self):
        before = set(os.listdir(store.OUTBOX_DIR))
        with self.assertRaises(OSError):
            store.add_file('big.bin', '', io.BytesIO(b'123'), 10)
        self.assertEqual(set(os.listdir(store.OUTBOX_DIR)), before)

    def test_old_files_expire(self):
        record = store.add_file('old.txt', '', io.BytesIO(b'x'), 1)
        record['created'] -= store.OUTBOX_KEEP_S + 1
        store._write_json(os.path.join(store.OUTBOX_DIR, record['id'] + '.json'), record)
        self.assertNotIn(record['id'], [f['id'] for f in store.sent_files()])
        self.assertEqual(store.get_file(record['id']), (None, None))

    def test_subscriptions_are_capped(self):
        for i in range(store.MAX_SUBSCRIPTIONS + 3):
            store.save_subscription({'endpoint': f'https://web.push.apple.com/{i}', 'keys': {}})
        self.assertEqual(len(store.subscriptions()), store.MAX_SUBSCRIPTIONS)
        newest = store.subscriptions()[-1]['endpoint']
        store.remove_subscription(newest)
        self.assertNotIn(newest, [s['endpoint'] for s in store.subscriptions()])


class Files(unittest.TestCase):
    """common.py's helpers that everything above writes through."""

    def test_private_write_refuses_a_symlink(self):
        target = os.path.join(helpers.HOME, 'target.txt')
        link = os.path.join(helpers.HOME, 'link.txt')
        with open(target, 'w') as f:
            f.write('untouched')
        os.symlink(target, link)
        with self.assertRaises(PermissionError):
            common.write_private(link, b'overwritten')
        with open(target) as f:
            self.assertEqual(f.read(), 'untouched')

    def test_filenames_from_the_phone_are_made_harmless(self):
        self.assertEqual(common.clean_filename('../../etc/passwd'), 'passwd')
        self.assertEqual(common.clean_filename('..\\..\\boot.ini'), 'boot.ini')
        self.assertEqual(common.clean_filename('.zshrc'), 'zshrc')
        self.assertEqual(common.clean_filename('a\x00b:c\n.png'), 'abc.png')
        self.assertEqual(common.clean_filename(''), 'file')
        self.assertLessEqual(len(common.clean_filename('x' * 500 + '.png')), common.MAX_FILENAME_CHARS)

    def test_unique_path_never_overwrites(self):
        folder = os.path.join(helpers.HOME, 'unique')
        os.makedirs(folder, exist_ok=True)
        first = common.unique_path(folder, 'a.png')
        open(first, 'w').close()
        second = common.unique_path(folder, 'a.png')
        self.assertEqual(os.path.basename(second), 'a (2).png')


if __name__ == '__main__':
    unittest.main()
