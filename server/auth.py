"""
Who may use Lemon, in one place: the server, the API and the `lemon` CLI all
ask this module.

A phone is the owner when any of these holds:

  1. it carries a paired-device cookie. `lemon pair` on the Mac makes a
     one-time code (10 minutes, single use); the phone trades it for a
     long-lived random credential in an HttpOnly, Secure, SameSite=Strict
     cookie. The Mac keeps only a hash of it, one file per device in
     ~/.config/lemon/devices, and `lemon unpair ID` deletes that file.
     An iPhone opens the pairing link in Safari but runs Lemon from its Home
     Screen, and iOS gives that app none of Safari's cookies. So Safari
     trades the code for an install ticket instead (new_install_ticket): a
     second, longer key to the same single pairing, which rides in the Home
     Screen icon's address and is redeemed by the app on its first open.
     Whichever of the two is used first ends the pairing for both.
  2. the request came through `tailscale serve` and its Tailscale-User-Login
     header is the login in ~/.config/lemon/allowed-login. tailscale serve
     sets that header itself and strips any copy a client sends. "Came
     through tailscale serve" is proved, not assumed: serve proxies to a
     secret path prefix (the door, ~/.config/lemon/serve-door) that only it
     and this user know, so another program or user on the Mac, or a web
     page that points a hostname at 127.0.0.1, cannot fake the header.
  3. the Mac's user switched on "trust everyone on this network"
     (`lemon config trust-network on`). Off unless set from the Mac, and it
     never covers a bare connection to localhost.

Being the owner is not enough on its own: the identity rides along with every
request the phone makes, whichever web page made it, so anything that
changes state, and every WebSocket, must also come from Lemon's own page
(is_same_origin).

The `lemon` CLI has its own door (is_cli_request): a token only this user can
read, never through a proxy, never from the network listener.

No code, cookie or token is ever logged or returned in a reply.
"""
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse
from http.cookies import CookieError, SimpleCookie

import store
from common import (
    ALLOWED_LOGIN_FILE, CLI_TOKEN_HEADER, CONFIG_DIR, ID_PATTERN, PRIVATE_FILE_MODE, PROXY_HEADER_PREFIXES,
    STATE_DIR, HttpError, clean_text, ensure_private_dir, is_token_valid, new_id, read_first_line, read_json,
    remove_if_exists, write_private,
)

DEVICES_DIR = os.path.join(CONFIG_DIR, 'devices')
PAIRINGS_DIR = os.path.join(STATE_DIR, 'pairings')
PAIR_GUARD_FILE = os.path.join(STATE_DIR, 'pair-guard.json')
TRUST_NETWORK_FILE = os.path.join(CONFIG_DIR, 'trust-network')
TRUST_NETWORK_ON = 'on'

# __Host- makes the browser insist on Secure, Path=/ and no Domain, so no
# other host (or plain-HTTP page) can set or overwrite it
COOKIE_NAME = '__Host-lemon-device'
COOKIE_MAX_AGE_S = 400 * 24 * 60 * 60
DEVICE_SECRET_BYTES = 32
# The device file's last-seen is rewritten at most this often
LAST_SEEN_EVERY_S = 60

# Readable aloud and on a phone keyboard: no 0/O, 1/I
PAIR_CODE_ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
PAIR_CODE_LENGTH = 12
PAIR_CODE_GROUP = 4
PAIR_TTL_S = 10 * 60
# An install ticket lives this long from the moment the phone opened the
# pairing link: time to add Lemon to the Home Screen and open it
INSTALL_TTL_S = 10 * 60
TICKET_SECRET_BYTES = 32
# '<pairing id>.<secret>': 256 random bits, so unlike a code it needs no guess counting
TICKET_PATTERN = re.compile(r'[0-9a-f]{64}\.[A-Za-z0-9_-]{43}')
# Wrong codes allowed (from anywhere: a LAN attacker can change address)
# before every open code is burned and pairing locks for a while.
# 60-bit codes and 5 guesses leave nothing to brute-force.
MAX_PAIR_FAILURES = 5
PAIR_LOCKOUT_S = 10 * 60
PAIR_FAILURE_WINDOW_S = 10 * 60
# The guard file holds a handful of timestamps; anything bigger is not ours
PAIR_GUARD_MAX_BYTES = 64 * 1024

VIA_DEVICE = 'device'
VIA_TAILSCALE = 'tailscale'
VIA_NETWORK = 'network'
TAILSCALE_LOGIN_HEADER = 'Tailscale-User-Login'
SAME_ORIGIN_FETCH_SITES = ('same-origin', 'none')
MAX_DEVICE_NAME_CHARS = 40
# Rough device names from the User-Agent, first match wins
DEVICE_KINDS = (('iPad', 'iPad'), ('iPhone', 'iPhone'), ('Android', 'Android'), ('Macintosh', 'Mac'), ('Windows', 'Windows PC'), ('Linux', 'Linux'))
# Browsers by the token only they send, most specific first (Chrome also says Safari)
BROWSERS = (('EdgiOS', 'Edge'), ('Edg/', 'Edge'), ('FxiOS', 'Firefox'), ('Firefox/', 'Firefox'), ('CriOS', 'Chrome'), ('Chrome/', 'Chrome'), ('Safari/', 'Safari'))
IOS_KINDS = ('iPad', 'iPhone')


class PairError(HttpError):
    """A pairing attempt that failed: the HTTP status and what to tell the phone."""


def _sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


# ---------- trust everyone on the network (off by default) ----------

def is_network_trusted():
    return read_first_line(TRUST_NETWORK_FILE) == TRUST_NETWORK_ON


def set_network_trusted(is_on):
    if is_on:
        write_private(TRUST_NETWORK_FILE, (TRUST_NETWORK_ON + '\n').encode())
    else:
        remove_if_exists(TRUST_NETWORK_FILE)


# ---------- paired devices ----------

def _device_path(device_id):
    # Ids arrive in cookies and on the command line; anything else never reaches the disk
    if not ID_PATTERN.match(device_id or ''):
        raise ValueError('bad device id')
    return os.path.join(DEVICES_DIR, device_id + '.json')


def device_name(user_agent):
    """
    'iPhone app, 2 Dec', 'Mac Chrome, 2 Dec': what kind of device, which
    browser and the day it was paired. Enough to tell devices apart until one
    is renamed. On iOS the home-screen app and Safari pair separately; the
    app is the one that sends no Safari token.
    """
    agent = user_agent or ''
    kind = next((name for marker, name in DEVICE_KINDS if marker in agent), '')
    browser = next((name for marker, name in BROWSERS if marker in agent), '')
    if kind in IOS_KINDS and not browser:
        browser = 'app'
    label = ' '.join(part for part in (kind, browser) if part) or 'Browser'
    return f"{label}, {time.strftime('%-d %b')}"


def unique_device_name(name):
    """name, or 'name #2', 'name #3'... when a paired device already has it."""
    taken = {device['name'] for device in list_devices()}
    candidate = name
    counter = 2
    while candidate in taken:
        candidate = f'{name} #{counter}'
        counter += 1
    return candidate


def add_device(name, host=''):
    """
    Record a new device; returns (record, cookie value). The secret is only
    ever in the cookie. `host` is the address the phone paired on: its cookie
    works for that address only, which `lemon devices` and `lemon doctor` show.
    """
    ensure_private_dir(DEVICES_DIR)
    device_id = new_id()
    secret = secrets.token_urlsafe(DEVICE_SECRET_BYTES)
    record = {
        'id': device_id, 'name': unique_device_name(name), 'host': host, 'created': int(time.time()),
        'secretHash': _sha256(secret),
    }
    write_private(_device_path(device_id), json.dumps(record).encode())
    return record, f'{device_id}.{secret}'


def rename_device(device_id, name):
    """
    Give a paired device a name of the user's choosing. Returns the new name,
    or None when there is no such device. Written into the existing file, never
    a new one: a rename racing with an unpair must not bring the device back.
    """
    name = clean_text(name, MAX_DEVICE_NAME_CHARS)
    if not name:
        raise ValueError('empty name')
    try:
        fd = os.open(_device_path(device_id), os.O_RDWR)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'r+') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        record = json.load(f)
        record['name'] = name
        f.seek(0)
        f.truncate()
        json.dump(record, f)
    store.touch()
    return name


def list_devices():
    """Every paired device, oldest first, without the secret hashes. lastSeen is the file's mtime."""
    try:
        names = os.listdir(DEVICES_DIR)
    except FileNotFoundError:
        return []
    devices = []
    for name in names:
        path = os.path.join(DEVICES_DIR, name)
        record = read_json(path) if name.endswith('.json') else None
        if record:
            record.pop('secretHash', None)
            devices.append({**record, 'lastSeen': int(os.path.getmtime(path))})
    return sorted(devices, key=lambda r: r['created'])


def remove_device(device_id):
    """Unpair. True if it existed. Open connections notice within seconds (see is_still_valid)."""
    try:
        os.unlink(_device_path(device_id))
    except FileNotFoundError:
        return False
    # Ends the phone's inbox long-poll now; its next one is refused and the app shows pairing
    store.touch()
    return True


def device_from_cookie(cookie_header):
    """The device record for a request's cookie, or None. Constant-time on the secret."""
    try:
        jar = SimpleCookie(cookie_header or '')
    except CookieError:
        return None
    morsel = jar.get(COOKIE_NAME)
    if not morsel:
        return None
    device_id, _, secret = morsel.value.partition('.')
    if not secret or not ID_PATTERN.match(device_id):
        return None
    path = _device_path(device_id)
    record = read_json(path)
    if not record or not hmac.compare_digest(record.get('secretHash', ''), _sha256(secret)):
        return None
    try:
        # Last-seen is the mtime: utime cannot bring back a file unpaired a moment ago,
        # where rewriting the record could
        if time.time() - os.path.getmtime(path) > LAST_SEEN_EVERY_S:
            os.utime(path)
    except FileNotFoundError:
        return None
    return record


def device_cookie(value):
    """Set-Cookie value for a freshly paired device."""
    return f'{COOKIE_NAME}={value}; Path=/; Max-Age={COOKIE_MAX_AGE_S}; HttpOnly; Secure; SameSite=Strict'


# ---------- pairing codes ----------

def normalize_code(text):
    """What the phone typed, as stored: upper case, separators and spaces dropped."""
    return re.sub(r'[^A-Z0-9]', '', str(text or '').upper())


def format_code(code):
    return '-'.join(code[i:i + PAIR_CODE_GROUP] for i in range(0, len(code), PAIR_CODE_GROUP))


def _pairing_path(code_hash):
    return os.path.join(PAIRINGS_DIR, code_hash + '.json')


def _sweep_pairings():
    try:
        names = os.listdir(PAIRINGS_DIR)
    except FileNotFoundError:
        return
    for name in names:
        path = os.path.join(PAIRINGS_DIR, name)
        record = read_json(path)
        # Used ones are kept a little longer so `lemon pair` can read who paired
        if not record or max(record.get('expires', 0), record.get('ticketExpires', 0)) + PAIR_TTL_S < time.time():
            remove_if_exists(path)


class _PairGuard:
    """
    Wrong-code counting shared by every handler process (websockify runs each
    connection in its own), kept in one small file under an exclusive lock.
    """

    def __enter__(self):
        ensure_private_dir(STATE_DIR)
        self.fd = os.open(PAIR_GUARD_FILE, os.O_RDWR | os.O_CREAT, PRIVATE_FILE_MODE)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        raw = os.read(self.fd, PAIR_GUARD_MAX_BYTES)
        try:
            self.state = json.loads(raw) if raw else {}
        except ValueError:
            self.state = {}
        now = time.time()
        self.state['failures'] = [t for t in self.state.get('failures', []) if now - t < PAIR_FAILURE_WINDOW_S]
        return self

    def is_locked(self):
        return self.state.get('lockedUntil', 0) > time.time()

    def record_failure(self):
        """Count a wrong code; at the limit, burn every open code and lock."""
        self.state['failures'].append(time.time())
        if len(self.state['failures']) >= MAX_PAIR_FAILURES:
            self.state = {'failures': [], 'lockedUntil': time.time() + PAIR_LOCKOUT_S}
            for name in os.listdir(PAIRINGS_DIR) if os.path.isdir(PAIRINGS_DIR) else []:
                remove_if_exists(os.path.join(PAIRINGS_DIR, name))
            print('[auth] too many wrong pairing codes: open codes burned, pairing locked', flush=True)

    def reset(self):
        self.state = {}

    def __exit__(self, *exc):
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.ftruncate(self.fd, 0)
        os.write(self.fd, json.dumps(self.state).encode())
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)
        return False


def new_pair_code():
    """
    A fresh one-time code, for the CLI or a phone that is already the owner
    (never anyone else). Also lifts a lockout: whoever asks is the owner.
    Returns (code, pairing id, expiry); the id is the code's hash, safe to
    poll with.
    """
    ensure_private_dir(PAIRINGS_DIR)
    _sweep_pairings()
    with _PairGuard() as guard:
        guard.reset()
    code = ''.join(secrets.choice(PAIR_CODE_ALPHABET) for _ in range(PAIR_CODE_LENGTH))
    expires = int(time.time()) + PAIR_TTL_S
    code_hash = _sha256(code)
    write_private(_pairing_path(code_hash), json.dumps({'expires': expires}).encode())
    return code, code_hash, expires


def _pairing_id_path(pairing_id):
    if not re.fullmatch(r'[0-9a-f]{64}', pairing_id or ''):
        raise ValueError('bad pairing id')
    return _pairing_path(pairing_id)


def cancel_pairing(pairing_id):
    """`lemon pair` was stopped: its code must not stay usable until it expires."""
    remove_if_exists(_pairing_id_path(pairing_id))


def pairing_status(pairing_id):
    """
    For `lemon pair` to wait on: 'pending', 'installing' (the phone opened the
    link and holds an install ticket), 'paired' (with the device name) or
    'expired'.
    """
    record = read_json(_pairing_id_path(pairing_id))
    now = time.time()
    if record and record.get('device'):
        return {'status': 'paired', 'device': record['device']}
    if record and record.get('ticketExpires', 0) > now:
        return {'status': 'installing'}
    if record and record.get('expires', 0) > now:
        return {'status': 'pending'}
    return {'status': 'expired'}


def _open_pairing(guard, text):
    """
    The open pairing a typed or scanned code belongs to: (pairing id, record).
    Call under the guard's lock; a miss is counted and refused.
    """
    if guard.is_locked():
        raise PairError(429, 'Too many wrong codes. Run lemon pair on your Mac for a new one.')
    code = normalize_code(text)
    is_well_formed = len(code) == PAIR_CODE_LENGTH and all(ch in PAIR_CODE_ALPHABET for ch in code)
    pairing_id = _sha256(code)
    record = read_json(_pairing_path(pairing_id)) if is_well_formed else None
    if not record or record.get('device') or record.get('expires', 0) < time.time():
        guard.record_failure()
        raise PairError(403, 'That code is wrong or has expired.')
    return pairing_id, record


def _finish_pairing(pairing_id, record, user_agent, host):
    """Make the device and mark the pairing used, which ends its code and its ticket alike."""
    device, cookie = add_device(device_name(user_agent), host)
    # Kept, marked used, until the sweep: the waiting `lemon pair` reads who paired
    record['device'] = device['name']
    write_private(_pairing_path(pairing_id), json.dumps(record).encode())
    return device, cookie


def redeem_pair_code(text, user_agent, host=''):
    """
    Trade a code for a new device. Returns (device record, cookie value).
    Runs under the guard's lock, so two phones racing with one code cannot
    both win, and every miss is counted.
    """
    with _PairGuard() as guard:
        pairing_id, record = _open_pairing(guard, text)
        return _finish_pairing(pairing_id, record, user_agent, host)


# ---------- install tickets ----------

def is_ticket_shaped(text):
    return bool(TICKET_PATTERN.fullmatch(str(text or '')))


def new_install_ticket(text):
    """
    Trade a code for an install ticket, without using the pairing up: returns
    (ticket, expiry). The code keeps working until its own expiry, as the
    typed fallback. Asking again replaces the ticket, so one pairing never
    has two live ones.
    """
    with _PairGuard() as guard:
        pairing_id, record = _open_pairing(guard, text)
        secret = secrets.token_urlsafe(TICKET_SECRET_BYTES)
        expires = int(time.time()) + INSTALL_TTL_S
        record.update({'ticketHash': _sha256(secret), 'ticketExpires': expires})
        write_private(_pairing_path(pairing_id), json.dumps(record).encode())
    return f'{pairing_id}.{secret}', expires


def redeem_install_ticket(ticket, user_agent, host=''):
    """
    Trade an install ticket for a new device, once. Returns (device record,
    cookie value). Under the guard's lock only so it cannot race the code of
    the same pairing; a wrong ticket is not counted (nothing to brute-force).
    """
    expired = PairError(403, 'That install link has expired. Run lemon pair on your Mac and type the code here.')
    if not is_ticket_shaped(ticket):
        raise expired
    pairing_id, _, secret = ticket.partition('.')
    with _PairGuard():
        record = read_json(_pairing_path(pairing_id))
        if (not record or record.get('device') or record.get('ticketExpires', 0) < time.time()
                or not hmac.compare_digest(record.get('ticketHash', ''), _sha256(secret))):
            raise expired
        return _finish_pairing(pairing_id, record, user_agent, host)


# ---------- who is asking ----------

def identify(headers, is_network, is_via_serve=False):
    """
    How this request proves it is the owner: {'via': ..., 'device': id?},
    or None. `is_network` is True on Lemon's own HTTPS listener;
    `is_via_serve` when the request came in through tailscale serve's door.
    Anywhere else a Tailscale header is just text anyone could have typed.
    """
    device = device_from_cookie(headers.get('Cookie'))
    if device:
        return {'via': VIA_DEVICE, 'device': device['id'], 'name': device['name']}
    if is_via_serve:
        allowed = read_first_line(ALLOWED_LOGIN_FILE).lower()
        login = (headers.get(TAILSCALE_LOGIN_HEADER) or '').lower()
        if allowed and hmac.compare_digest(login.encode(), allowed.encode()):
            return {'via': VIA_TAILSCALE, 'login': allowed}
    # "The network" is a device that reached this Mac from outside, never a program on it
    if (is_network or is_via_serve) and is_network_trusted():
        return {'via': VIA_NETWORK}
    return None


def is_still_valid(identity):
    """Re-checked while a WebSocket stays open, so unpairing ends it within seconds."""
    if identity['via'] == VIA_DEVICE:
        return os.path.exists(_device_path(identity['device']))
    if identity['via'] == VIA_TAILSCALE:
        return read_first_line(ALLOWED_LOGIN_FILE).lower() == identity['login']
    return is_network_trusted()


def is_same_origin(headers, is_read_only):
    """
    Did Lemon's own page make this request? Browsers attach Origin to every
    WebSocket and every cross-site or non-GET fetch, and cannot forge it.
    """
    origin = headers.get('Origin')
    if origin:
        return urllib.parse.urlsplit(origin).netloc.lower() == (headers.get('Host') or '').lower()
    fetch_site = headers.get('Sec-Fetch-Site')
    return is_read_only and (fetch_site is None or fetch_site in SAME_ORIGIN_FETCH_SITES)


def is_cli_request(headers, is_network, is_via_serve=False):
    """
    The `lemon` command on this Mac. tailscale serve also connects from
    127.0.0.1, so "is it local?" proves nothing: the CLI must show the token,
    and a request carrying any proxy header, or arriving through tailscale
    serve or on the network listener at all, is refused.
    """
    if is_network or is_via_serve:
        return False
    if any(name.lower().startswith(PROXY_HEADER_PREFIXES) for name in headers.keys()):
        return False
    return is_token_valid(headers.get(CLI_TOKEN_HEADER))
