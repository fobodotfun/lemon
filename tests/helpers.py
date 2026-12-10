"""
What every test shares: a throwaway HOME, and a real Lemon server running in it.

Importing this module points HOME (and Lemon's sandbox overrides) at a fresh
folder under /tmp, before any of Lemon's own modules are imported: they work
out their paths from HOME at import. So a test file starts with
`import helpers` and only then imports auth, store and the rest. Nothing a
test does can reach the real ~/.config/lemon, its services or its tmux, and
none can change the Mac's display: "Match my phone's shape" gets a helper
that only pretends (fake_display_helper.py), and the displays Lemon believes
the Mac has are the ones in a file (set_layout), not this machine's.
"""
import atexit
import base64
import http.client
import json
import os
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO, 'server')
CLI = os.path.join(REPO, 'bin', 'lemon')
FAKE_DISPLAY_HELPER = os.path.join(REPO, 'tests', 'fake_display_helper.py')
# /tmp, not $TMPDIR: tmux's socket path has to stay under the 104 bytes a unix socket allows
HOME = tempfile.mkdtemp(prefix='lemon-test-', dir='/tmp')
TMUX_SOCKET = 'lemontest'
SCREEN_LAYOUT_FILE = os.path.join(HOME, 'screen-layout.json')
START_TIMEOUT_S = 15
REQUEST_TIMEOUT_S = 10
WS_OPCODE_BINARY = 2
WS_OPCODE_CLOSE = 8
WS_MASK_BIT = 0x80

os.environ.update({
    'HOME': HOME,
    'LEMON_LABEL_PREFIX': 'com.lemontest.',
    'LEMON_TMUX_SOCKET': TMUX_SOCKET,
    'TMUX_TMPDIR': HOME,
    'LEMON_CONFIG_DIR': '',
    'LEMON_LOG_DIR': '',
    'LEMON_DISPLAY_HELPER': FAKE_DISPLAY_HELPER,
    'LEMON_SCREEN_LAYOUT': SCREEN_LAYOUT_FILE,
})
for name in ('LEMON_PORT', 'LEMON_LISTEN', 'TMUX'):
    os.environ.pop(name, None)
sys.path.insert(0, SERVER_DIR)

import common  # noqa: E402

CONFIG_DIR = common.CONFIG_DIR


def a_display(display_id, bounds, scale=1, mirrors=0, is_virtual=False):
    """One display as server/screens.py layout() lists it: bounds in points, `scale` pixels to the point."""
    return {'id': display_id, 'bounds': list(bounds), 'pixels': [int(bounds[2] * scale), int(bounds[3] * scale)], 'mirrors': mirrors, 'virtual': is_virtual}


# An ordinary Mac: one 1080p display
PLAIN_LAYOUT = {'main': 1, 'displays': [a_display(1, (0, 0, 1920, 1080))]}


def set_layout(layout):
    """The displays the Mac "has" from now on, for the server under test and for this process."""
    fresh = SCREEN_LAYOUT_FILE + '.new'
    with open(fresh, 'w') as f:
        json.dump(layout, f)
    # Swapped in whole: the supervisor reads it several times a second
    os.replace(fresh, SCREEN_LAYOUT_FILE)


set_layout(PLAIN_LAYOUT)


def cleanup():
    tmux = shutil.which('tmux')
    if tmux:
        for socket_name in (TMUX_SOCKET, 'default'):
            subprocess.run([tmux, '-L', socket_name, 'kill-server'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(HOME, ignore_errors=True)


atexit.register(cleanup)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def write_config(name, text):
    common.ensure_private_dir(CONFIG_DIR)
    common.write_private(os.path.join(CONFIG_DIR, name), (text + '\n').encode())


class Server:
    """
    serve.py running in the throwaway HOME: the localhost listener, and
    Lemon's own HTTPS listener on 127.0.0.1 with a certificate made for it.
    """

    OWNER_LOGIN = 'owner@example.com'

    def __init__(self):
        self.port = free_port()
        self.tls_port = free_port()
        self.process = None
        # serve.py finds the web app and websockify beside its own folder
        self.app_dir = os.path.join(HOME, 'app')
        os.makedirs(os.path.join(self.app_dir, 'vendor'), exist_ok=True)
        for name in ('server', 'web'):
            link = os.path.join(self.app_dir, name)
            if not os.path.islink(link):
                os.symlink(os.path.join(REPO, name), link)
        link = os.path.join(self.app_dir, 'vendor', 'websockify')
        if not os.path.islink(link):
            os.symlink(os.environ['LEMON_WEBSOCKIFY'], link)

    def start(self):
        write_config('port', str(self.port))
        write_config('network', 'local')
        write_config('network-listen', f'127.0.0.1:{self.tls_port}')
        write_config('allowed-login', self.OWNER_LOGIN)
        self.door = common.serve_door(should_create=True)
        self.token = common.load_cli_token(should_create=True)
        self.log = open(os.path.join(HOME, 'server.log'), 'ab')
        self.process = subprocess.Popen(
            [sys.executable, '-B', os.path.join(self.app_dir, 'server', 'serve.py')],
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log, start_new_session=True,
        )
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            if all(self.is_listening(port) for port in (self.port, self.tls_port)):
                return self
            time.sleep(0.1)
        self.stop()
        with open(os.path.join(HOME, 'server.log')) as f:
            raise RuntimeError('the test server did not start:\n' + f.read()[-2000:])

    @staticmethod
    def is_listening(port):
        try:
            with socket.create_connection(('127.0.0.1', port), 1):
                return True
        except OSError:
            return False

    def stop(self):
        if self.process and self.process.poll() is None:
            # The whole group: the network listener and any connection handlers
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        self.log.close()

    # ---------- plain HTTP on the localhost listener ----------

    def request(self, method, path, body=None, headers=None, host=None):
        """One request; returns (status, headers, decoded JSON or raw bytes)."""
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=REQUEST_TIMEOUT_S)
        return self.send(conn, method, path, body, {'Host': host or f'127.0.0.1:{self.port}', **(headers or {})})

    def serve_request(self, method, path, body=None, headers=None):
        """A request the way tailscale serve delivers it: under the door, with the headers serve adds."""
        return self.request(method, f'/{self.door}{path}', body, {
            'X-Forwarded-For': '100.64.0.2', 'Tailscale-User-Login': self.OWNER_LOGIN, **(headers or {}),
        }, host='mac.example.ts.net')

    def tls_names(self):
        """The names in the server's certificate: what a phone may call this Mac."""
        import tls
        return tls.server_names()

    def tls_request(self, method, path, body=None, headers=None):
        """
        A request on Lemon's own HTTPS, to test its rules. The certificate is
        not checked here (verified_status does that): Apple's Python 3.9 is
        built on a LibreSSL too old to understand the CA's name constraints.
        """
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection('127.0.0.1', self.tls_port, timeout=REQUEST_TIMEOUT_S, context=context)
        return self.send(conn, method, path, body, {'Host': f'{self.tls_names()[0]}:{self.tls_port}', **(headers or {})})

    def verified_status(self, name, should_trust_lemon=True):
        """
        The HTTP status a client that checks certificates gets for
        https://NAME/ (curl, like a phone: full chain, name and name
        constraints), or 0 when it refuses the certificate.
        """
        trust = ['--cacert', os.path.join(CONFIG_DIR, 'tls', 'ca.pem')] if should_trust_lemon else []
        done = subprocess.run(
            ['/usr/bin/curl', '-s', '-o', '/dev/null', '-w', '%{http_code}', '--max-time', str(REQUEST_TIMEOUT_S), *trust,
             '--resolve', f'{name}:{self.tls_port}:127.0.0.1', f'https://{name}:{self.tls_port}/api/whoami'],
            stdout=subprocess.PIPE, universal_newlines=True,
        )
        return int(done.stdout or 0) if done.returncode == 0 else 0

    @staticmethod
    def send(conn, method, path, body, headers):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers = {'Content-Type': 'application/json', **headers}
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for key, value in headers.items():
                conn.putheader(key, value)
            if body is not None:
                conn.putheader('Content-Length', str(len(body)))
            conn.endheaders(body)
            res = conn.getresponse()
            raw = res.read()
        finally:
            conn.close()
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw
        return res.status, res, data

    def origin(self):
        return f'http://127.0.0.1:{self.port}'

    def pair(self):
        """Pair a pretend phone on the localhost listener; returns its Cookie header value."""
        import auth
        code, _, _ = auth.new_pair_code()
        status, res, data = self.request('POST', '/api/pair', {'code': code}, {'Origin': self.origin(), 'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148'})
        assert status == 200, (status, data)
        return res.getheader('Set-Cookie').split(';')[0]

    def wait_for_request(self, cookie):
        """The first request waiting in a paired phone's inbox, once there is one."""
        deadline = time.monotonic() + REQUEST_TIMEOUT_S
        while time.monotonic() < deadline:
            _, _, inbox = self.request('GET', '/api/inbox', headers={'Cookie': cookie})
            if inbox['requests']:
                return inbox['requests'][0]
            time.sleep(0.1)
        raise TimeoutError('the request never reached the inbox')


class WebSocket:
    """Just enough of a WebSocket client to talk to the server's terminal."""

    def __init__(self, port, path, headers):
        self.sock = socket.create_connection(('127.0.0.1', port), REQUEST_TIMEOUT_S)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f'GET {path} HTTP/1.1', 'Upgrade: websocket', 'Connection: Upgrade', f'Sec-WebSocket-Key: {key}', 'Sec-WebSocket-Version: 13']
        lines += [f'{name}: {value}' for name, value in headers.items()]
        self.sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
        self.buffer = b''
        head = self.read_until(b'\r\n\r\n')
        self.status = int(head.split(b' ')[1])

    def read_until(self, mark):
        while mark not in self.buffer:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError('closed')
            self.buffer += chunk
        head, _, self.buffer = self.buffer.partition(mark)
        return head

    def read_exactly(self, count):
        while len(self.buffer) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError('closed')
            self.buffer += chunk
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def send(self, payload):
        """One masked binary frame, as a browser sends it."""
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        if len(payload) < 126:
            header = struct.pack('!BB', WS_MASK_BIT | WS_OPCODE_BINARY, WS_MASK_BIT | len(payload))
        else:
            header = struct.pack('!BBH', WS_MASK_BIT | WS_OPCODE_BINARY, WS_MASK_BIT | 126, len(payload))
        self.sock.sendall(header + mask + masked)

    def receive(self):
        """(opcode, payload) of the next frame."""
        first, second = self.read_exactly(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack('!H', self.read_exactly(2))[0]
        elif length == 127:
            length = struct.unpack('!Q', self.read_exactly(8))[0]
        return first & 0x0F, self.read_exactly(length)

    def read_output_until(self, text, timeout_s=REQUEST_TIMEOUT_S):
        """Collect binary frames until `text` shows up in them; returns everything read."""
        seen = b''
        deadline = time.monotonic() + timeout_s
        while text not in seen:
            if time.monotonic() > deadline:
                raise TimeoutError(f'never saw {text!r} in {seen[-300:]!r}')
            opcode, payload = self.receive()
            if opcode == WS_OPCODE_CLOSE:
                raise ConnectionError(f'closed: {payload!r}')
            if opcode == WS_OPCODE_BINARY:
                seen += payload
        return seen

    def close(self):
        self.sock.close()


def run_cli(*args, timeout_s=30, env=None):
    """Run the `lemon` command in the throwaway HOME; returns (exit code, stdout, stderr)."""
    done = subprocess.run(
        [sys.executable, '-B', CLI, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        universal_newlines=True, timeout=timeout_s, env={**os.environ, **(env or {})},
    )
    return done.returncode, done.stdout, done.stderr
