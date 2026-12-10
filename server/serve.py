"""
Lemon server: the web app, the VNC bridge and the live video stream.

Always on 127.0.0.1 (6080): `tailscale serve` publishes that port to your
tailnet (under a secret path prefix, the door: see auth.py), and the `lemon`
CLI talks to it. Optionally also on the network
(~/.config/lemon/network-listen, e.g. 0.0.0.0:6443) with Lemon's own HTTPS
(tls.py), for phones on a home network or another mesh VPN. That listener is
a second process with the same routes.

  /                 the web app (web/), sent with Cache-Control: no-cache so
                    the home-screen app never runs a stale copy
  /?install=TICKET  the same page, naming a manifest whose start_url is this
                    address: how a pairing reaches the Home Screen app on
                    iOS (send_install_variant)
  /websockify       WebSocket <-> the Mac's Screen Sharing (VNC) on localhost
  /api/video        WebSocket carrying the screen as H.264 (owner only);
                    the capture behind it is restarted in place when the
                    Mac's screen changes shape (display.py)
  /api/terminal     WebSocket to a shell on the Mac (owner only), kept in
                    tmux when there is one so it outlives the connection;
                    ?session=NAME attaches to that Lemon session instead
  /api/sign-in      the saved Mac login (owner only)
  /api/report       layout diagnostics from the phone (owner only)
  /api/..., /cli/...  pairing, secrets, files and push for the phone and the
                    `lemon` command: see api.py

"Owner" is decided in auth.py: a paired device's cookie, or the Tailscale
login in ~/.config/lemon/allowed-login (only through tailscale serve's door,
where Tailscale vouches for the header). That identity belongs to the phone,
not to a page, so every WebSocket must also be opened by Lemon's own page
(same Origin): otherwise any website open on the phone could watch the screen
or get a shell. An open WebSocket re-checks its owner every few seconds, so
`lemon unpair` ends it.

The static web app is public (an unpaired phone needs the pairing screen);
everything behind it is not.
"""
import json
import multiprocessing
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WEB_DIR = os.path.join(REPO, 'web')
sys.path.insert(0, os.path.join(REPO, 'vendor', 'websockify'))
# Lemon's frames are small; numpy would only speed up unmasking big ones
warnings.filterwarnings('ignore', message="no 'numpy' module")

from websockify.websocketproxy import ProxyRequestHandler, WebSocketProxy  # noqa: E402

import auth  # noqa: E402
import display  # noqa: E402
import found  # noqa: E402
import sessions  # noqa: E402
import store  # noqa: E402
import terminal  # noqa: E402
import tls  # noqa: E402
from api import ApiMixin  # noqa: E402
from common import (  # noqa: E402
    LISTEN_HOST, LOCALHOST_NAMES, LOG_DIR, MB, PASSWORD_FILE, VNC_PORT, WS_CLOSE_REFUSED, WS_CLOSE_SERVER_ERROR,
    listen_port, load_cli_token, network_listen, read_first_line, serve_door,
)

VNC_HOST = 'localhost'

MAC_USERNAME = os.environ.get('USER') or os.path.basename(os.path.expanduser('~'))

VIDEO_LOG = os.path.join(LOG_DIR, 'video.log')
REPORT_LOG = os.path.join(LOG_DIR, 'report.log')
REPORT_MAX_BYTES = 4096
# Logs are cut back to their newest part when the server starts and once an hour after
LOG_MAX_BYTES = 5 * MB
LOG_KEEP_BYTES = MB
LOG_TRIM_S = 60 * 60
# A client that stops talking mid-handshake, mid-request or mid-download is
# dropped after this long. Every connection is a process, so one that could
# stall forever would be a way to pile them up. Idle WebSockets and long-polls
# are not affected: the timeout only counts while a read or write is blocked.
SOCKET_TIMEOUT_S = 120

SIGN_IN_PATH = '/api/sign-in'
REPORT_PATH = '/api/report'
# WebSocket paths that get the screen as video instead of a VNC connection
CAPTURE_SCRIPT = os.path.join(HERE, 'capture.sh')
VIDEO_SOURCES = {'/api/video': 'screen', '/api/video-test': 'test'}
CAPTURE_STOP_TIMEOUT_S = 3
# How often a capture looks whether the Mac's screen changed shape under it
DISPLAY_WATCH_S = 0.25
TERMINAL_PATH = '/api/terminal'
NO_STORE_PREFIXES = ('/api/', '/cli/')
# The app's page and its manifest, and the address parameter that carries an
# install ticket through both (web/app/pairing.js reads the same one)
INDEX_ROUTES = ('/', '/index.html')
INDEX_FILE = os.path.join(WEB_DIR, 'index.html')
MANIFEST_NAME = 'manifest.webmanifest'
MANIFEST_FILE = os.path.join(WEB_DIR, MANIFEST_NAME)
MANIFEST_TYPE = 'application/manifest+json'
INSTALL_PARAM = 'install'
# How often an open WebSocket re-checks that its device is still paired
REVOKE_CHECK_S = 2
# How often the network listener checks whether its certificate needs remaking
# (new IP address, near expiry)
CERT_CHECK_S = 5 * 60
MISDIRECTED = 421

# The network listener's process, watched by the localhost one (parent only)
network_process = None
# display.py's supervisor, started and watched by the localhost listener too
display_process = None


class LemonHandler(ApiMixin, ProxyRequestHandler):
    def route(self):
        return self.path.split('?')[0]

    def handle(self):
        try:
            super().handle()
        except self.server.Terminate:
            # The server is being stopped (a restart, an update) under this open
            # connection. Its cleanup (the shell, ffmpeg) has run on the way here;
            # end this process without a traceback in the log
            print('[serve] stopping: closed an open connection', flush=True)
            raise SystemExit(0) from None

    def parse_request(self):
        """
        Two things before any routing. A request that came through tailscale
        serve carries the door prefix: note it and take it off. And only
        answer to a name this listener goes by: a page on another site that
        points its DNS at this Mac (DNS rebinding) is turned away.
        """
        if not super().parse_request():
            return False
        self.is_via_serve = not self.is_network and self.take_door()
        if not self.is_via_serve and not self.is_known_host():
            self.send_error(MISDIRECTED)
            return False
        return True

    def take_door(self):
        """True, with the prefix removed from the path, when the request came in under the door."""
        door = serve_door()
        if not door:
            return False
        prefix = '/' + door
        if self.path != prefix and not self.path.startswith((prefix + '/', prefix + '?')):
            return False
        rest = self.path[len(prefix):]
        self.path = rest if rest.startswith('/') else '/' + rest
        return True

    def request_host(self):
        """The name the client used for this Mac, without the port."""
        host = (self.headers.get('Host') or '').lower()
        if host.startswith('['):
            return host[1:].partition(']')[0]
        return host.rpartition(':')[0] if ':' in host else host

    def is_known_host(self):
        """
        Lemon's own HTTPS answers to the names in its certificate. Plain
        localhost answers to localhost (the CLI), and to those names too, for
        anyone who put their own reverse proxy in front of it.
        """
        name = self.request_host()
        return name in tls.server_names() or (not self.is_network and name in LOCALHOST_NAMES)

    def do_GET(self):
        if self.route() == SIGN_IN_PATH:
            self.send_sign_in()
            return
        # WebSocket upgrades also arrive as GETs; those go to websockify
        if not self.headers.get('Upgrade') and (self.handle_api('GET') or self.send_install_variant()):
            return
        super().do_GET()

    def send_install_variant(self):
        """
        The page and manifest for a phone that holds an install ticket
        (auth.py). iOS gives the Home Screen app none of Safari's cookies; the
        one thing that crosses over is the icon's address. So the page at
        /?install=T names a manifest whose start_url is that same address, in
        the HTML itself (Safari may read the manifest before any script
        runs), and the installed app opens carrying the ticket. It is only
        echoed here, never checked: redeeming it is POST /api/pair. Returns
        False for every other request.
        """
        ticket = self.query_value(INSTALL_PARAM)
        route = self.route()
        if not auth.is_ticket_shaped(ticket) or route not in (*INDEX_ROUTES, '/' + MANIFEST_NAME):
            return False
        suffix = f'{INSTALL_PARAM}={ticket}'
        if route in INDEX_ROUTES:
            with open(INDEX_FILE, encoding='utf-8') as f:
                body = f.read().replace(f'{MANIFEST_NAME}?', f'{MANIFEST_NAME}?{suffix}&').encode()
            content_type = 'text/html; charset=utf-8'
        else:
            with open(MANIFEST_FILE, encoding='utf-8') as f:
                manifest = json.load(f)
            manifest['start_url'] += '?' + suffix
            body = json.dumps(manifest).encode()
            content_type = MANIFEST_TYPE
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def do_DELETE(self):
        if not self.handle_api('DELETE'):
            self.send_error(404)

    def do_POST(self):
        if self.route() == REPORT_PATH:
            self.save_report()
        elif not self.handle_api('POST'):
            self.send_error(404)

    def save_report(self):
        if not self.is_owner() or not self.is_same_origin(False):
            self.send_error(403)
            return
        length = self.headers.get('Content-Length') or ''
        size = min(int(length), REPORT_MAX_BYTES) if length.isdigit() else 0
        body = self.rfile.read(size).decode('utf-8', 'replace')
        with open(REPORT_LOG, 'a') as f:
            f.write(time.strftime('%H:%M:%S ') + body + '\n')
        self.send_response(204)
        self.end_headers()

    def send_sign_in(self):
        password = read_first_line(PASSWORD_FILE)
        # Same-origin too: the Mac's password goes to Lemon's own page only
        if not password or not self.is_owner() or not self.is_same_origin(True):
            self.send_error(403)
            return
        self.send_json({'username': MAC_USERNAME, 'password': password})

    def end_headers(self):
        # Revalidate every load; unchanged files still come back as a cheap 304.
        # API replies (the sign-in above all) and anything naming an install
        # ticket must never be stored at all.
        is_private = self.route().startswith(NO_STORE_PREFIXES) or INSTALL_PARAM in self.query()
        self.send_header('Cache-Control', 'no-store' if is_private else 'no-cache')
        super().end_headers()

    def new_websocket_client(self):
        # Video and the terminal have no password in front of them, and VNC's
        # own password is no reason to let an unpaired device try it: all owner-only
        identity = self.identity()
        if not identity or not self.is_same_origin(False):
            raise self.CClose(WS_CLOSE_REFUSED, 'not allowed')
        self.close_when_revoked(identity)
        route = self.route()
        if route == TERMINAL_PATH:
            self.open_terminal()
            return
        # Video and VNC are someone looking at the Mac's screen: while either is
        # open the screen may take the phone's shape (display.py)
        with display.watching():
            if route in VIDEO_SOURCES:
                self.stream_video(VIDEO_SOURCES[route])
            else:
                super().new_websocket_client()

    def open_terminal(self):
        name = self.query_value('session')
        try:
            # No name: the plain Terminal. With tmux it is a shell that survives
            # the connection; without, a shell that lives as long as it (None)
            argv = found.attach_argv(name) if name else sessions.shell_argv()
        except sessions.SessionError as err:
            raise self.CClose(WS_CLOSE_SERVER_ERROR, str(err)) from None
        terminal.bridge(self, argv)

    def close_when_revoked(self, identity):
        """
        Watch the identity for as long as this connection lives; once it is no
        longer valid (unpaired), shut the socket under the proxy loop so it
        ends and its cleanup (ffmpeg, the shell) runs as on any disconnect.
        """
        def watch():
            while auth.is_still_valid(identity):
                time.sleep(REVOKE_CHECK_S)
            print('[auth] access revoked: closing an open connection', flush=True)
            try:
                # A duplicate of the descriptor, so the TLS object in use is left alone
                with socket.socket(fileno=os.dup(self.request.fileno())) as sock:
                    sock.shutdown(socket.SHUT_RDWR)
            except OSError as err:
                print(f'[auth] could not close a revoked connection: {err}', flush=True)

        threading.Thread(target=watch, daemon=True).start()

    def stream_video(self, source):
        # ffmpeg writes into one end of a socket pair; websockify's own proxy
        # loop forwards the other end to the viewer as binary frames
        ours, theirs = socket.socketpair()
        capture = Capture(source, theirs)
        self.request.setsockopt(socket.SOL_TCP, socket.TCP_NODELAY, 1)
        try:
            self.do_proxy(ours)
        finally:
            capture.stop()
            ours.close()
            theirs.close()


class Capture:
    """
    One viewer's capture.sh, writing into `out`. When the Mac's screen changes
    shape (display.py) the capture is replaced by a new one on the same
    socket: the viewer's stream carries on with a keyframe at the new size,
    over the same connection. A capture that ends for any other reason ends
    the stream, and the viewer connects again as it always did.
    """

    def __init__(self, source, out):
        self.source = source
        self.out = out
        self.lock = threading.Lock()
        self.is_stopped = False
        self.generation = display.state()['generation']
        self.process = self.start()
        threading.Thread(target=self.watch, daemon=True).start()

    def start(self, is_again=False):
        with open(VIDEO_LOG, 'a') as log:
            # Its own process group, so ffmpeg and caffeinate go with it (see capture.sh)
            return subprocess.Popen(
                [CAPTURE_SCRIPT, self.source] + (['again'] if is_again else []),
                stdin=subprocess.DEVNULL, stdout=self.out.fileno(), stderr=log, start_new_session=True,
            )

    def watch(self):
        while True:
            time.sleep(DISPLAY_WATCH_S)
            found = display.state()
            if found['changing']:
                # The screen is being swapped right now: the capture may die of it, and is replaced once it is over
                continue
            with self.lock:
                if self.is_stopped:
                    return
                if found['generation'] != self.generation:
                    self.generation = found['generation']
                    stop_capture(self.process)
                    self.process = self.start(is_again=True)
                elif self.process.poll() is not None:
                    # Nothing writes any more: end the stream, as the capture closing its end used to
                    self.out.shutdown(socket.SHUT_WR)
                    return

    def stop(self):
        with self.lock:
            self.is_stopped = True
            stop_capture(self.process)


def stop_capture(capture):
    """End a capture and everything it started; ffmpeg can ignore SIGTERM, so SIGKILL follows."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(capture.pid, sig)
        except ProcessLookupError:
            break
        try:
            capture.wait(CAPTURE_STOP_TIMEOUT_S)
            break
        except subprocess.TimeoutExpired:
            continue
    # The group may outlive its leader for a moment; make sure nothing is left
    try:
        os.killpg(capture.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # Nothing left to kill: macOS answers "not permitted" when all that remains of the group has exited already
        pass


def trim_logs():
    """
    Keep Lemon's logs from growing forever: any over LOG_MAX_BYTES keeps only
    its newest LOG_KEEP_BYTES. Rewritten in place, because launchd and the
    running jobs keep them open for appending.
    """
    for name in os.listdir(LOG_DIR):
        path = os.path.join(LOG_DIR, name)
        try:
            if not name.endswith('.log') or os.path.getsize(path) <= LOG_MAX_BYTES:
                continue
            with open(path, 'r+b') as f:
                f.seek(-LOG_KEEP_BYTES, os.SEEK_END)
                tail = f.read()
                f.seek(0)
                f.truncate()
                f.write(tail)
        except OSError as err:
            print(f'[serve] could not trim {name}: {err.strerror}', flush=True)


class NetworkHandler(LemonHandler):
    """Requests on the network listener: no Tailscale header is trusted, no CLI door."""

    is_network = True


class LemonServer(WebSocketProxy):
    """What both listeners share: no client may stall a connection for ever."""

    def do_handshake(self, sock, address):
        # Set before TLS starts; the wrapped socket and the request handler inherit it
        sock.settimeout(SOCKET_TIMEOUT_S)
        return super().do_handshake(sock, address)


class LocalServer(LemonServer):
    """
    127.0.0.1: tailscale serve and the CLI. Exits if the network listener
    dies, so launchd restarts both. Also keeps the logs trimmed.
    """

    def started(self):
        super().started()
        self.next_log_trim = time.monotonic() + LOG_TRIM_S

    def poll(self):
        super().poll()
        if network_process and not network_process.is_alive():
            print('[serve] the network listener stopped; restarting everything', flush=True)
            raise self.Terminate()
        global display_process
        if display_process.poll() is not None:
            # It took its display with it, so the Mac is on its own screen; nothing else depends on it
            print(f'[serve] the display supervisor stopped (exit {display_process.returncode}); starting it again', flush=True)
            display_process = display.start_supervisor()
        if time.monotonic() >= self.next_log_trim:
            self.next_log_trim = time.monotonic() + LOG_TRIM_S
            trim_logs()


class NetworkServer(LemonServer):
    """The HTTPS listener for phones on the network. Keeps its certificate current."""

    def started(self):
        super().started()
        self.next_cert_check = time.monotonic() + CERT_CHECK_S

    def poll(self):
        super().poll()
        if time.monotonic() < self.next_cert_check:
            return
        self.next_cert_check = time.monotonic() + CERT_CHECK_S
        try:
            # Each new connection loads the file again, so a new certificate needs no restart
            tls.ensure_certs()
        except tls.TlsError as err:
            print(f'[tls] {err}', flush=True)


def serve(server_class, handler_class, host, port, **options):
    server_class(
        RequestHandlerClass=handler_class,
        listen_host=host,
        listen_port=port,
        target_host=VNC_HOST,
        target_port=VNC_PORT,
        web=WEB_DIR,
        # No directory listings: the app's files are public, a browsable index of them need not be
        file_only=True,
        **options,
    ).start_server()


def serve_network(host, port):
    serve(NetworkServer, NetworkHandler, host, port, cert=tls.SERVER_FILE, ssl_only=True, ssl_options=tls.server_context_options())


if __name__ == '__main__':
    # websockify runs every connection in its own process. macOS defaults to
    # 'spawn', a fresh interpreter that imports everything again: ~100 ms on
    # every request and WebSocket. This process touches no macOS frameworks
    # and runs no threads, so fork is safe and near instant.
    multiprocessing.set_start_method('fork')
    os.makedirs(LOG_DIR, exist_ok=True)
    trim_logs()
    store.init()
    load_cli_token(should_create=True)
    display_process = display.start_supervisor()
    listen = network_listen()
    if listen:
        # Here, not in the child, so a broken certificate stops the start loudly
        tls.ensure_certs()
        network_process = multiprocessing.Process(target=serve_network, args=listen, name='lemon-network')
        network_process.start()
    serve(LocalServer, LemonHandler, LISTEN_HOST, listen_port())
