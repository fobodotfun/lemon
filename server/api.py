"""
Lemon's HTTP API: what the phone app and the `lemon` CLI talk to.

Two callers, two completely separate doors (the rules are in auth.py):

  /api/...   the phone. Owner only, and anything that changes state must come
             from Lemon's own page (same-origin). Three exceptions, open to an
             unpaired phone: GET whoami (am I paired?), POST pair (trade a
             one-time code from `lemon pair`, or an install ticket, for this
             device's cookie) and POST pair/ticket (trade the code for an
             install ticket: how a pairing gets from Safari into the Home
             Screen app on iOS, see auth.py).
             POST pair/code: a phone that is already in asks for a code to
             let another phone in.
  /cli/...   the `lemon` command on this Mac: a token only this user can
             read; refused through any proxy and on the network listener.

Sessions (sessions.py) are listed in the inbox, followed by the agents found
running outside Lemon (found.py; open-only), and changed with
POST /api/sessions (new), /api/sessions/NAME/{stop,reopen,remove};
GET /api/health is whether Lemon is working (doctor.py's checks).
GET /api/devices lists the paired devices; POST /api/devices/ID/rename
({"name": ...}) and /api/devices/ID/unpair change one.
GET /api/commands lists the user's own commands (usercommands.py); POST
/api/commands adds one ({"name", "text", "run"}), /api/commands/ID changes
it, /api/commands/ID/delete forgets it, /api/commands/order ({"ids": [...]})
sorts them.
"Match my phone's shape" (display.py) reaches the phone with every inbox
reply ({"display": {match, note, screen}}; `screen` changes whenever the
Mac's displays do); POST /api/display ({"match": bool})
switches it, and POST /api/display/shape ({"width", "height"}, CSS px) says
what shape the Mac's area has on this phone. Both answer {match, note,
size, viewers}.
GET /api/screen is how the Mac's displays are arranged right now and the
framebuffer a pointer position is exact in (screens.py): the app points
through it, never through what it assumes. While `lemon doctor --pointer`
runs, the inbox says so ({"pointerCheck": seconds left}) and the app posts
where its pointer rests to /api/pointer ({"x", "y", "sent", "framebuffer"}),
to be put beside the Mac's real cursor (pointercheck.py).

Secret values are never logged, never put in a JSON reply and never kept in
the queue: see store.py.
"""
import json
import mimetypes
import os
import socket
import tempfile
import urllib.parse

import auth
import display
import doctor
import found
import pointercheck
import screens
import sessions
import store
import usercommands
from common import (
    COPY_CHUNK_BYTES, DEFAULT_TIMEOUT_S, INBOX_DIR, MAX_DEST_CHARS, MAX_FILE_BYTES, MAX_JSON_BYTES,
    MAX_NOTE_CHARS, MAX_SECRET_BYTES, MAX_TIMEOUT_S, NAME_PATTERN, PRIVATE_DIR_MODE, PRIVATE_FILE_MODE,
    SECRETS_DIR, VAPID_PUBLIC_FILE, XTERM_FILE, HttpError, b64url_decode, clean_filename, clean_text, ensure_private_dir,
    is_push_ready, network_mode, read_first_line, scutil_get, secret_file_bytes, start_push, unique_path,
    write_private,
)


PHONE_PREFIX = '/api/'
CLI_PREFIX = '/cli/'
# The only /api/ routes an unpaired phone may call
WHOAMI_ROUTE = ('GET', ['whoami'])
PAIR_ROUTE = ('POST', ['pair'])
PAIR_TICKET_ROUTE = ('POST', ['pair', 'ticket'])
PUBLIC_ROUTES = (WHOAMI_ROUTE, PAIR_ROUTE, PAIR_TICKET_ROUTE)
# Only real push services: the Mac will POST to whatever is stored here
# (jmt17.google.com is what Chromium builds without Google branding use)
PUSH_HOST_SUFFIXES = ('.push.apple.com', 'fcm.googleapis.com', 'jmt17.google.com', '.push.services.mozilla.com', '.notify.windows.com')
P256_POINT_BYTES = 65
PUSH_AUTH_BYTES = 16
MAX_SUBSCRIPTION_BYTES = 4096
# POST /api/sessions/NAME/<action>
SESSION_ACTIONS = {'stop': sessions.stop, 'reopen': sessions.reopen, 'remove': sessions.remove}
# The app's tool for each kind of request (see web/app/home.js)
TOOL_FOR_KIND = {store.KIND_SECRET: 'secrets', store.KIND_FILE: 'files'}
BAD_SECRET_NAME = 'name must be letters, digits and _'
PAIRING_HINT = (
    'A pairing belongs to one address. Already paired this phone? Open Lemon at the address you paired. '
    'Another phone is paired? Its Settings > Pair another phone shows a code too.'
)
# How many of the files the phones sent the Files page lists, newest first
RECEIVED_SHOWN = 20
NOT_WAITING = 'that request is no longer waiting'
NO_SUCH_DEVICE = 'no such device'

# Every refusal in this module; auth's pairing errors are the same kind
ApiError = HttpError


def mac_name():
    """The Mac's name as the user set it in System Settings, for the app's Home."""
    return scutil_get('ComputerName') or socket.gethostname()


def notify_phone(tool):
    """
    Fire a push ("a request is waiting") without holding up the caller. The
    text is fixed inside push.py; all that is passed along is which tool of the
    app the request belongs to, so a tap on the notification opens it.
    """
    if store.subscriptions():
        start_push('send', tool)



def received_files():
    """What the phones sent lately: the newest files in the inbox as {name, size, at}, no paths."""
    found = []
    try:
        with os.scandir(INBOX_DIR) as entries:
            for entry in entries:
                if entry.name.startswith('.') or not entry.is_file(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
                found.append({'name': entry.name, 'size': info.st_size, 'at': int(info.st_mtime)})
    except OSError:
        # No inbox yet: nothing was ever sent
        return []
    found.sort(key=lambda item: (-item['at'], item['name']))
    return found[:RECEIVED_SHOWN]


class ApiMixin:
    """
    HTTP endpoints, mixed into the websockify request handler in serve.py.
    The handler class sets is_network: True on Lemon's own HTTPS listener.
    """

    is_network = False
    # Set per request by serve.py: did it come through tailscale serve's door?
    is_via_serve = False

    def handle_api(self, method):
        """Serve an /api/ or /cli/ request. Returns False when the path is neither."""
        route = self.route()
        if not route.startswith((PHONE_PREFIX, CLI_PREFIX)):
            return False
        try:
            if route.startswith(CLI_PREFIX):
                self.require_cli()
                self.route_cli(method, route[len(CLI_PREFIX):].split('/'))
            else:
                parts = route[len(PHONE_PREFIX):].split('/')
                self.require_phone(method, parts)
                self.route_phone(method, parts)
        except HttpError as err:
            self.send_json({'error': err.reason}, err.status)
        except (ValueError, TypeError) as err:
            # Bad ids and malformed JSON end up here; never echo the input back
            self.send_json({'error': 'bad request'}, 400)
            print(f'[api] bad request on {method} {route.split("/")[1]}: {type(err).__name__}', flush=True)
        return True

    # ---------- who is asking ----------

    def identity(self):
        """How this request proves it is the owner, or None (see auth.identify)."""
        return auth.identify(self.headers, self.is_network, self.is_via_serve)

    def is_owner(self):
        return self.identity() is not None

    def is_same_origin(self, is_read_only):
        return auth.is_same_origin(self.headers, is_read_only)

    def require_cli(self):
        if not auth.is_cli_request(self.headers, self.is_network, self.is_via_serve):
            raise ApiError(403, 'not allowed')

    def require_phone(self, method, parts):
        is_public = (method, parts) in PUBLIC_ROUTES
        if not self.is_same_origin(method == 'GET') or not (is_public or self.is_owner()):
            raise ApiError(403, 'not allowed')

    # ---------- plumbing ----------

    def query(self):
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

    def query_value(self, key, default=''):
        return self.query().get(key, [default])[0]

    def body_length(self, max_bytes):
        raw = self.headers.get('Content-Length')
        if raw is None or not raw.isdigit():
            raise ApiError(411, 'length required')
        if int(raw) > max_bytes:
            raise ApiError(413, 'too large')
        return int(raw)

    def read_body(self, max_bytes):
        return self.rfile.read(self.body_length(max_bytes))

    def read_json(self):
        data = json.loads(self.read_body(MAX_JSON_BYTES) or b'{}')
        if not isinstance(data, dict):
            raise ValueError('not an object')
        return data

    def read_secret(self):
        """A secret from the request body: non-empty, bounded, plain UTF-8 text."""
        value = self.read_body(MAX_SECRET_BYTES)
        if not value or b'\0' in value:
            raise ApiError(400, 'empty or unusable value')
        value.decode('utf-8')
        return value

    def send_json(self, data, status=200, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        if cookie:
            self.send_header('Set-Cookie', cookie)
        if status != 200:
            # A refused request may have an unread body; on a reused connection
            # (tailscale serve keeps them open) it would be parsed as the next request
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    # ---------- the phone ----------

    def route_phone(self, method, parts):
        if (method, parts) == WHOAMI_ROUTE:
            self.send_whoami()
        elif (method, parts) == PAIR_ROUTE:
            self.pair()
        elif (method, parts) == PAIR_TICKET_ROUTE:
            self.send_install_ticket()
        elif method == 'POST' and parts == ['pair', 'code']:
            self.send_pair_code()
        elif method == 'GET' and parts == ['inbox']:
            self.send_inbox()
        elif method == 'GET' and len(parts) == 2 and parts[0] == 'files':
            self.send_file(parts[1])
        elif method == 'GET' and parts == ['received']:
            self.send_received(self.query_value('name'))
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'requests' and parts[2] == 'answer':
            self.answer_secret(parts[1])
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'requests' and parts[2] == 'decline':
            self.decline(parts[1])
        elif method == 'POST' and len(parts) == 2 and parts[0] == 'secrets':
            self.save_phone_secret(parts[1])
        elif method == 'POST' and parts == ['upload']:
            self.receive_upload()
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'files' and parts[2] == 'dismiss':
            store.remove_file(parts[1])
            self.send_json({'ok': True})
        elif method == 'GET' and parts == ['health']:
            self.send_json(doctor.health(doctor.checks(is_server=True)))
        elif method == 'GET' and parts == ['sessions']:
            self.send_json({'sessions': found.everything()})
        elif method == 'POST' and parts == ['sessions']:
            data = self.read_json()
            self.session_action(lambda: sessions.create(
                str(data.get('name') or ''), str(data.get('kind') or ''), str(data.get('cwd') or '~'), str(data.get('command') or ''),
            ))
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'sessions' and parts[2] in SESSION_ACTIONS:
            self.session_action(lambda: SESSION_ACTIONS[parts[2]](parts[1]))
        elif method == 'GET' and parts == ['devices']:
            self.send_devices()
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'devices' and parts[2] == 'rename':
            self.rename_device(parts[1])
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'devices' and parts[2] == 'unpair':
            if not auth.remove_device(parts[1]):
                raise ApiError(404, NO_SUCH_DEVICE)
            self.send_json({'ok': True})
        elif method == 'GET' and parts == ['commands']:
            self.send_json({'commands': usercommands.load()})
        elif method == 'POST' and parts == ['commands']:
            data = self.read_json()
            self.command_action(lambda: usercommands.add(data.get('name'), data.get('text'), data.get('run', True)))
        elif method == 'POST' and parts == ['commands', 'order']:
            ids = self.read_json().get('ids')
            self.command_action(lambda: usercommands.reorder(ids))
        elif method == 'POST' and len(parts) == 2 and parts[0] == 'commands':
            data = self.read_json()
            self.command_action(lambda: usercommands.update(parts[1], data.get('name'), data.get('text'), data.get('run', True)))
        elif method == 'POST' and len(parts) == 3 and parts[0] == 'commands' and parts[2] == 'delete':
            self.command_action(lambda: usercommands.remove(parts[1]))
        elif method == 'GET' and parts == ['screen']:
            self.send_json(screens.mapping(screens.layout()))
        elif method == 'POST' and parts == ['pointer']:
            pointercheck.save_report(self.read_json())
            self.send_json({'ok': True})
        elif method == 'POST' and parts == ['display']:
            self.set_display_match()
        elif method == 'POST' and parts == ['display', 'shape']:
            data = self.read_json()
            # Kept even while the setting is off: switching it on then needs nothing more from the phone
            display.request_shape(data.get('width'), data.get('height'))
            self.send_json(display.status())
        elif method == 'POST' and parts == ['push', 'subscribe']:
            self.subscribe_push()
        elif method == 'POST' and parts == ['push', 'unsubscribe']:
            store.remove_subscription(str(self.read_json().get('endpoint', '')))
            self.send_json({'ok': True})
        else:
            raise ApiError(404, 'not found')

    def session_action(self, action):
        """Run a sessions.py action; its refusals are fixed phrases, safe to show the phone."""
        try:
            result = action()
        except sessions.SessionError as err:
            raise ApiError(409, str(err)) from None
        self.send_json({'ok': True, 'session': result})

    def command_action(self, action):
        """Change the user's own commands and reply with the whole list, so the phone redraws from one answer."""
        try:
            action()
        except usercommands.CommandError as err:
            raise ApiError(404 if str(err) == usercommands.NO_SUCH_COMMAND else 400, str(err)) from None
        self.send_json({'ok': True, 'commands': usercommands.load()})

    def set_display_match(self):
        is_on = self.read_json().get('match')
        if not isinstance(is_on, bool):
            raise ValueError('match must be true or false')
        try:
            display.set_match(is_on)
        except display.DisplayError as err:
            # A fixed phrase from display.py, written for the person holding the phone
            raise ApiError(409, str(err)) from None
        print(f"[display] the phone switched the setting {'on' if is_on else 'off'}", flush=True)
        self.send_json(display.status())

    def send_whoami(self):
        """Is this phone allowed in, and how. Nothing else: an unpaired phone may ask."""
        identity = self.identity()
        self.send_json({
            'isOwner': identity is not None,
            'via': identity['via'] if identity else None,
            'network': network_mode(),
            # Why a phone that was paired may still land on the pairing screen
            'hint': '' if identity else PAIRING_HINT,
        })

    def send_devices(self):
        """Every paired device; isThis marks the one asking (none when it came in by Tailscale login)."""
        identity = self.identity() or {}
        self.send_json({'devices': [{**device, 'isThis': device['id'] == identity.get('device')} for device in auth.list_devices()]})

    def rename_device(self, device_id):
        name = auth.rename_device(device_id, self.read_json().get('name'))
        if name is None:
            raise ApiError(404, NO_SUCH_DEVICE)
        self.send_json({'ok': True, 'name': name})

    def pair(self):
        """
        Trade a one-time code from `lemon pair`, or the install ticket the Home
        Screen app was opened with, for this device's long-lived cookie
        (refusals are HttpErrors).
        """
        data = self.read_json()
        redeem = auth.redeem_install_ticket if 'ticket' in data else auth.redeem_pair_code
        device, cookie = redeem(data.get('ticket') or data.get('code'), self.headers.get('User-Agent'), self.request_host())
        print(f"[auth] paired a new device: {device['name']} ({device['id']})", flush=True)
        self.send_json({'ok': True, 'name': device['name']}, cookie=auth.device_cookie(cookie))

    def send_install_ticket(self):
        """A browser tab holding a pairing code is about to be added to the Home Screen (see auth.py)."""
        ticket, expires = auth.new_install_ticket(self.read_json().get('code'))
        print('[auth] a phone opened a pairing link: install ticket made', flush=True)
        self.send_json({'ticket': ticket, 'expires': expires})

    def send_pair_code(self):
        """
        A one-time code minted by a phone that is already in, for another
        phone, without going back to the Mac.
        """
        code, _, expires = auth.new_pair_code()
        print('[auth] a paired device made a pairing code', flush=True)
        self.send_json({'code': auth.format_code(code), 'expires': expires})

    def inbox(self):
        """Everything the phone lists: pending asks, files either way and sessions, without paths or secrets."""
        return {
            'requests': [{key: r[key] for key in ('id', 'kind', 'name', 'note', 'dest', 'created')} for r in store.pending_requests()],
            'files': [{key: f[key] for key in ('id', 'name', 'note', 'size', 'created', 'picked_up')} for f in store.sent_files()],
            'received': received_files(),
            'sessions': found.everything(),
        }

    def send_inbox(self):
        # The wait ends when Lemon's own state changes. An agent found outside Lemon going
        # from idle to working changes nothing of ours: the phone sees that on its next
        # poll, one long-poll wait later at most
        since = self.query_value('since')
        if since:
            store.wait_until(lambda: store.stamp() != since)
        self.send_json({
            'stamp': store.stamp(),
            **self.inbox(),
            'macName': mac_name(),
            'push': {'isReady': is_push_ready(), 'publicKey': read_first_line(VAPID_PUBLIC_FILE)},
            # With every inbox reply, so a phone hears at once when the setting changes or switches itself off
            'display': display.news(),
            # Seconds for which the app should report its pointer (`lemon doctor --pointer`); 0 nearly always
            'pointerCheck': pointercheck.seconds_left(),
        })

    def answer_secret(self, request_id):
        value = self.read_secret()
        record = store.claim_request(request_id, store.KIND_SECRET)
        if not record:
            raise ApiError(410, NOT_WAITING)
        store.finish_request(request_id, {'status': store.STATUS_DONE, 'length': len(value.decode('utf-8'))}, secret=value)
        self.send_json({'ok': True})

    def decline(self, request_id):
        if not store.claim_request(request_id):
            raise ApiError(410, NOT_WAITING)
        store.finish_request(request_id, {'status': store.STATUS_DECLINED})
        self.send_json({'ok': True})

    def save_phone_secret(self, name):
        """A secret started on the phone: lands in ~/.config/lemon/secrets/NAME."""
        if not NAME_PATTERN.match(name):
            raise ApiError(400, BAD_SECRET_NAME)
        value = self.read_secret()
        ensure_private_dir(SECRETS_DIR)
        try:
            write_private(os.path.join(SECRETS_DIR, name), secret_file_bytes(value))
        except OSError as err:
            print(f'[secrets] could not save {name}: {type(err).__name__}', flush=True)
            raise ApiError(500, 'could not save') from err
        self.send_json({'ok': True, 'name': name, 'length': len(value.decode('utf-8'))})

    def send_file(self, file_id):
        record, path = store.get_file(file_id)
        if not record:
            raise ApiError(404, 'that file is no longer available')
        self.stream_file(path, record['name'])
        store.mark_picked_up(file_id)

    def send_received(self, name):
        """A file the phone sent earlier, back from the inbox (to save or open on the phone). Only a plain file directly in it."""
        path = os.path.join(INBOX_DIR, name)
        is_plain = bool(name) and name == clean_filename(name) and not os.path.islink(INBOX_DIR) and os.path.isfile(path) and not os.path.islink(path)
        if not is_plain:
            raise ApiError(404, 'that file is no longer in the inbox')
        self.stream_file(path, name)

    def stream_file(self, path, name):
        self.send_response(200)
        self.send_header('Content-Type', mimetypes.guess_type(name)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(os.path.getsize(path)))
        # Always a download: a sent .html must never run as a page of this app
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        with open(path, 'rb') as f:
            while True:
                chunk = f.read(COPY_CHUNK_BYTES)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def receive_upload(self):
        """
        A file from the phone. It only ever lands in the inbox, under a
        cleaned-up name that cannot overwrite anything; `lemon file ask --into`
        moves it afterwards, as the local user.
        """
        size = self.body_length(MAX_FILE_BYTES)
        if os.path.islink(INBOX_DIR):
            raise ApiError(500, 'inbox is a symlink')
        os.makedirs(INBOX_DIR, mode=PRIVATE_DIR_MODE, exist_ok=True)
        fd, part = tempfile.mkstemp(prefix='.lemon-', suffix='.part', dir=INBOX_DIR)
        try:
            os.fchmod(fd, PRIVATE_FILE_MODE)
            remaining = size
            with os.fdopen(fd, 'wb') as out:
                while remaining > 0:
                    chunk = self.rfile.read(min(COPY_CHUNK_BYTES, remaining))
                    if not chunk:
                        raise ApiError(400, 'upload ended early')
                    out.write(chunk)
                    remaining -= len(chunk)
            filename = clean_filename(self.query_value('name'))
            final = self.place_upload(part, filename)
        finally:
            if os.path.exists(part):
                os.unlink(part)
        request_id = self.query_value('request')
        is_answer = bool(request_id) and bool(store.claim_request(request_id, store.KIND_FILE))
        if is_answer:
            # The name as sent too: the inbox may have added " (2)" that the target folder does not need
            store.finish_request(request_id, {'status': store.STATUS_DONE, 'path': final, 'name': filename, 'size': size})
        # The phones list what is in the inbox: tell them it changed
        store.touch()
        self.send_json({'ok': True, 'name': os.path.basename(final), 'size': size, 'isAnswer': is_answer})

    def place_upload(self, part, filename):
        """Give a finished upload its name. link() fails rather than overwrite."""
        while True:
            final = unique_path(INBOX_DIR, filename)
            try:
                os.link(part, final)
                return final
            except FileExistsError:
                continue

    def subscribe_push(self):
        subscription = json.loads(self.read_body(MAX_SUBSCRIPTION_BYTES))
        endpoint = urllib.parse.urlsplit(str(subscription.get('endpoint', '')))
        keys = subscription.get('keys') or {}
        host = endpoint.hostname or ''
        if endpoint.scheme != 'https' or not host.endswith(PUSH_HOST_SUFFIXES):
            raise ApiError(400, 'unknown push service')
        if len(b64url_decode(str(keys.get('p256dh', '')))) != P256_POINT_BYTES or len(b64url_decode(str(keys.get('auth', '')))) != PUSH_AUTH_BYTES:
            raise ApiError(400, 'bad subscription keys')
        store.save_subscription({'endpoint': endpoint.geturl(), 'keys': {'p256dh': keys['p256dh'], 'auth': keys['auth']}})
        self.send_json({'ok': True})

    # ---------- the CLI ----------

    def route_cli(self, method, parts):
        if method == 'GET' and parts == ['status']:
            self.send_json({
                'ok': True,
                **{key: len(items) for key, items in self.inbox().items()},
                # `lemon session list` is Lemon's own sessions; the agents found beside them are counted apart
                'sessions': len(sessions.list_sessions()),
                'foundAgents': len(found.list_found()),
                'subscriptions': len(store.subscriptions()),
                'isPushReady': is_push_ready(),
                'hasTerminal': os.path.exists(XTERM_FILE),
            })
        elif method == 'GET' and parts == ['doctor']:
            # Run here, in the server: Screen Recording is granted to this process, not to the CLI's
            self.send_json({'checks': doctor.checks(is_server=True)})
        elif method == 'POST' and parts == ['screen-recording']:
            self.send_json({'isGranted': doctor.request_screen_recording()})
        elif method == 'GET' and parts == ['requests']:
            self.send_json(self.inbox())
        elif method == 'POST' and parts == ['requests']:
            self.create_request()
        elif method == 'GET' and len(parts) == 2 and parts[0] == 'requests':
            self.wait_for_request(parts[1])
        elif method == 'DELETE' and len(parts) == 2 and parts[0] == 'requests':
            store.delete_request(parts[1])
            self.send_json({'ok': True})
        elif method == 'POST' and parts == ['files']:
            self.stage_file()
        elif method == 'GET' and len(parts) == 2 and parts[0] == 'files':
            self.wait_for_pickup(parts[1])
        else:
            raise ApiError(404, 'not found')

    def create_request(self):
        data = self.read_json()
        kind = data.get('kind')
        name = str(data.get('name') or '')
        if kind not in (store.KIND_SECRET, store.KIND_FILE):
            raise ApiError(400, 'unknown kind')
        if kind == store.KIND_SECRET and not NAME_PATTERN.match(name):
            raise ApiError(400, BAD_SECRET_NAME)
        timeout_s = min(max(int(data.get('timeout') or DEFAULT_TIMEOUT_S), 1), MAX_TIMEOUT_S)
        record = store.create_request(
            kind,
            name if kind == store.KIND_SECRET else '',
            clean_text(data.get('note'), MAX_NOTE_CHARS),
            clean_text(data.get('dest'), MAX_DEST_CHARS),
            timeout_s,
        )
        notify_phone(TOOL_FOR_KIND[kind])
        self.send_json({'id': record['id']})

    def wait_for_request(self, request_id):
        """Long-poll for the phone's answer. The reply never contains a secret."""
        store.keep_alive(request_id)
        if self.query_value('wait'):
            store.wait_until(lambda: store.request_status(request_id)['status'] != store.STATUS_PENDING)
        self.send_json(store.request_status(request_id))

    def stage_file(self):
        size = self.body_length(MAX_FILE_BYTES)
        name = clean_filename(self.query_value('name'))
        record = store.add_file(name, clean_text(self.query_value('note'), MAX_NOTE_CHARS), self.rfile, size)
        notify_phone(TOOL_FOR_KIND[store.KIND_FILE])
        self.send_json({'id': record['id'], 'name': name})

    def wait_for_pickup(self, file_id):
        def pickup_status():
            record, _ = store.get_file(file_id)
            if not record:
                return store.STATUS_GONE
            return store.STATUS_DONE if record['picked_up'] else store.STATUS_PENDING

        if self.query_value('wait'):
            store.wait_until(lambda: pickup_status() != store.STATUS_PENDING)
        self.send_json({'status': pickup_status()})
