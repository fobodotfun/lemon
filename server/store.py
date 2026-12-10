"""
Lemon's request queue, on disk.

websockify handles every connection in its own process, so nothing can live
in memory: the phone's answer and the CLI waiting for it are two different
processes. Everything is a small file under ~/.config/lemon/state (mode 700):

  stamp                 touched on every change; long-polls watch its mtime
  requests/<id>.json    a pending ask (what, for whom, where it will land)
  results/<id>.json     how it ended: done or declined, plus length or path
  handoff/<id>          an answered secret, waiting the instant it takes the
                        CLI to move it to its destination; never in the JSON
  outbox/<id>.json/.data  files the Mac sent to the phone
  push-subscriptions.json where to send "a request is waiting"

Secrets only ever touch handoff/<id>, and that file is deleted as soon as the
CLI has delivered it (or by the sweep if the CLI died).
"""
import json
import os
import time

from common import (
    COPY_CHUNK_BYTES, ID_PATTERN, LONG_POLL_S, LONG_POLL_STEP_S, PRIVATE_FILE_MODE, STATE_DIR,
    ensure_private_dir, new_id, read_json, remove_if_exists, write_private,
)

STAMP_FILE = os.path.join(STATE_DIR, 'stamp')
REQUESTS_DIR = os.path.join(STATE_DIR, 'requests')
RESULTS_DIR = os.path.join(STATE_DIR, 'results')
HANDOFF_DIR = os.path.join(STATE_DIR, 'handoff')
OUTBOX_DIR = os.path.join(STATE_DIR, 'outbox')
SUBSCRIPTIONS_FILE = os.path.join(STATE_DIR, 'push-subscriptions.json')

KIND_SECRET = 'secret'
KIND_FILE = 'file'
STATUS_PENDING = 'pending'
STATUS_DONE = 'done'
STATUS_DECLINED = 'declined'
STATUS_GONE = 'gone'
# A request being answered right now: off the phone's list, result not written yet
CLAIMED_SUFFIX = '.claimed'

# A waiting CLI polls at least every LONG_POLL_S; one that has been silent
# this long was killed, so its request must stop showing on the phone
STALE_REQUEST_S = LONG_POLL_S * 3
# An answered secret the CLI never collected
HANDOFF_KEEP_S = 120
RESULT_KEEP_S = 60 * 60
OUTBOX_KEEP_S = 24 * 60 * 60
MAX_SUBSCRIPTIONS = 8


def init():
    """Create the state folders (private) if this is the first run."""
    for path in (STATE_DIR, REQUESTS_DIR, RESULTS_DIR, HANDOFF_DIR, OUTBOX_DIR):
        ensure_private_dir(path)
    if not os.path.exists(STAMP_FILE):
        touch()


def touch():
    """Tell every long-poll that something changed."""
    write_private(STAMP_FILE, str(time.time_ns()).encode())


def stamp():
    """Opaque version of the whole state; changes whenever anything does."""
    try:
        return str(os.stat(STAMP_FILE).st_mtime_ns)
    except OSError:
        return '0'


def wait_until(is_ready, wait_s=LONG_POLL_S):
    """Hold a long-poll open until is_ready() or the time is up."""
    deadline = time.monotonic() + wait_s
    while not is_ready() and time.monotonic() < deadline:
        time.sleep(LONG_POLL_STEP_S)


def _path(directory, item_id, suffix=''):
    # Ids arrive in URLs; anything that is not a plain id never reaches the disk
    if not ID_PATTERN.match(item_id or ''):
        raise ValueError('bad id')
    return os.path.join(directory, item_id + suffix)


def _write_json(path, data):
    write_private(path, json.dumps(data).encode())


def _age_s(path):
    return time.time() - os.stat(path).st_mtime


def _sweep(directory, keep_s):
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        try:
            if _age_s(path) > keep_s:
                os.unlink(path)
        except FileNotFoundError:
            continue


# ---------- requests (the Mac asking the phone) ----------

def create_request(kind, name, note, dest, timeout_s):
    """Queue an ask for the phone and return its record."""
    record = {
        'id': new_id(),
        'kind': kind,
        'name': name,
        'note': note,
        'dest': dest,
        'created': int(time.time()),
        'expires': int(time.time()) + timeout_s,
    }
    _write_json(_path(REQUESTS_DIR, record['id'], '.json'), record)
    touch()
    return record


def pending_requests():
    """Requests still waiting for the phone, oldest first. Drops dead ones."""
    _sweep(HANDOFF_DIR, HANDOFF_KEEP_S)
    _sweep(RESULTS_DIR, RESULT_KEEP_S)
    records = []
    for name in os.listdir(REQUESTS_DIR):
        path = os.path.join(REQUESTS_DIR, name)
        record = read_json(path) if name.endswith('.json') else None
        if not record:
            # A claim whose answer never finished (the handler died mid-way)
            if name.endswith(CLAIMED_SUFFIX) and _age_s(path) > HANDOFF_KEEP_S:
                remove_if_exists(path)
            continue
        try:
            is_dead = record['expires'] < time.time() or _age_s(path) > STALE_REQUEST_S
        except FileNotFoundError:
            continue
        if is_dead:
            remove_if_exists(path)
            continue
        records.append(record)
    return sorted(records, key=lambda r: r['created'])


def keep_alive(request_id):
    """Called by each CLI poll, so a live request never looks stale."""
    try:
        os.utime(_path(REQUESTS_DIR, request_id, '.json'))
    except FileNotFoundError:
        # Answered or expired meanwhile: request_status() says which
        return


def claim_request(request_id, kind=None):
    """
    Take a pending request off the queue so exactly one answer wins. Returns
    its record, or None if it is gone or not of the wanted kind.
    """
    path = _path(REQUESTS_DIR, request_id, '.json')
    record = read_json(path)
    if not record or (kind and record['kind'] != kind):
        return None
    try:
        # rename is atomic: a second answer finds nothing to rename. The claimed
        # file stays until the result is written, so the waiting CLI never sees
        # a moment with neither a request nor a result.
        os.rename(path, _path(REQUESTS_DIR, request_id, CLAIMED_SUFFIX))
    except FileNotFoundError:
        return None
    return record


def finish_request(request_id, result, secret=None):
    """Record how a claimed request ended. A secret goes to handoff, never into the JSON."""
    if secret is not None:
        write_private(_path(HANDOFF_DIR, request_id), secret)
    _write_json(_path(RESULTS_DIR, request_id, '.json'), result)
    remove_if_exists(_path(REQUESTS_DIR, request_id, CLAIMED_SUFFIX))
    touch()


def request_status(request_id):
    """What the waiting CLI needs to know: pending, a result, or gone."""
    result = read_json(_path(RESULTS_DIR, request_id, '.json'))
    if result:
        return result
    if any(os.path.exists(_path(REQUESTS_DIR, request_id, suffix)) for suffix in ('.json', CLAIMED_SUFFIX)):
        return {'status': STATUS_PENDING}
    return {'status': STATUS_GONE}


def handoff_path(request_id):
    """Where an answered secret waits for the CLI."""
    return _path(HANDOFF_DIR, request_id)


def delete_request(request_id):
    """Forget a request completely: the ask, its result and any uncollected secret."""
    remove_if_exists(_path(REQUESTS_DIR, request_id, '.json'))
    remove_if_exists(_path(REQUESTS_DIR, request_id, CLAIMED_SUFFIX))
    remove_if_exists(_path(RESULTS_DIR, request_id, '.json'))
    remove_if_exists(_path(HANDOFF_DIR, request_id))
    touch()


# ---------- outbox (files the Mac sent to the phone) ----------

def add_file(name, note, source, size):
    """Copy size bytes from a stream into the outbox. Returns the file's record."""
    record = {'id': new_id(), 'name': name, 'note': note, 'size': size, 'created': int(time.time()), 'picked_up': None}
    data_path = _path(OUTBOX_DIR, record['id'], '.data')
    fd = os.open(data_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE_MODE)
    remaining = size
    try:
        with os.fdopen(fd, 'wb') as out:
            while remaining > 0:
                chunk = source.read(min(COPY_CHUNK_BYTES, remaining))
                if not chunk:
                    raise OSError('upload ended early')
                out.write(chunk)
                remaining -= len(chunk)
    except OSError:
        remove_if_exists(data_path)
        raise
    _write_json(_path(OUTBOX_DIR, record['id'], '.json'), record)
    touch()
    return record


def sent_files():
    """Files waiting in the outbox, oldest first. Drops expired ones."""
    records = []
    for name in os.listdir(OUTBOX_DIR):
        if not name.endswith('.json'):
            continue
        record = read_json(os.path.join(OUTBOX_DIR, name))
        if not record:
            continue
        if record['created'] + OUTBOX_KEEP_S < time.time():
            remove_file(record['id'])
            continue
        records.append(record)
    return sorted(records, key=lambda r: r['created'])


def get_file(file_id):
    """(record, path to its bytes), or (None, None) when it is gone."""
    record = read_json(_path(OUTBOX_DIR, file_id, '.json'))
    data_path = _path(OUTBOX_DIR, file_id, '.data')
    if not record or not os.path.isfile(data_path):
        return None, None
    return record, data_path


def mark_picked_up(file_id):
    """Note the first time the phone downloaded a file; `lemon file send` waits for this."""
    record, _ = get_file(file_id)
    if record and not record['picked_up']:
        record['picked_up'] = int(time.time())
        _write_json(_path(OUTBOX_DIR, file_id, '.json'), record)
        touch()


def remove_file(file_id):
    """Take a file out of the outbox."""
    remove_if_exists(_path(OUTBOX_DIR, file_id, '.json'))
    remove_if_exists(_path(OUTBOX_DIR, file_id, '.data'))
    touch()


# ---------- push subscriptions ----------

def subscriptions():
    """The phones that asked to be notified."""
    return read_json(SUBSCRIPTIONS_FILE) or []


def save_subscription(subscription):
    """Add or refresh one phone's subscription, newest last."""
    others = [s for s in subscriptions() if s['endpoint'] != subscription['endpoint']]
    _write_json(SUBSCRIPTIONS_FILE, (others + [subscription])[-MAX_SUBSCRIPTIONS:])
    touch()


def remove_subscription(endpoint):
    """Drop a subscription the phone cancelled or the push service says is dead."""
    _write_json(SUBSCRIPTIONS_FILE, [s for s in subscriptions() if s['endpoint'] != endpoint])
    touch()
