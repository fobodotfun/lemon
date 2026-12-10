"""
Lemon's own HTTPS, for phones that reach the Mac over something other than
Tailscale: a home network, NordVPN Meshnet, ZeroTier and the like.

iOS only gives a page a service worker, Web Push, WebCodecs and a real
home-screen app over HTTPS it trusts, and no public authority will sign a
name like my-mac.local. So Lemon is its own small certificate authority:

  ca.key, ca.pem   made once, valid 10 years. The phone trusts it by
                   installing it as a configuration profile (`lemon pair`
                   offers it). It is name-constrained to .local names, the
                   extra hosts known when it was made and private address
                   ranges, so even a stolen key cannot impersonate a public
                   website to that phone.
  server.pem       key and certificate for this Mac's current names and
                   addresses, in one file so a renewal swaps both at once.
                   Re-made when a name or address changes, or near expiry.

Everything lives in ~/.config/lemon/tls (mode 700, files 600). Certificates
are made with the openssl that ships with macOS: Python's standard library
cannot sign them.
"""
import hashlib
import ipaddress
import json
import os
import plistlib
import re
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from common import (
    CONFIG_DIR, DAY_S, HOSTS_FILE, LISTEN_HOST, PRIVATE_FILE_MODE, ensure_private_dir, network_mode, read_json, read_lines,
    run, scutil_get, tailscale_json, write_private,
)

OPENSSL = '/usr/bin/openssl'
IFCONFIG = '/sbin/ifconfig'
# Key and certificate making; generous because a busy Mac can be slow at it
COMMAND_TIMEOUT_S = 30

TLS_DIR = os.path.join(CONFIG_DIR, 'tls')
CA_KEY_FILE = os.path.join(TLS_DIR, 'ca.key')
CA_CERT_FILE = os.path.join(TLS_DIR, 'ca.pem')
# The DNS names the CA may vouch for, fixed when it is made
CA_INFO_FILE = os.path.join(TLS_DIR, 'ca.json')
SERVER_FILE = os.path.join(TLS_DIR, 'server.pem')
SERVER_INFO_FILE = os.path.join(TLS_DIR, 'server.json')

EC_CURVE = 'prime256v1'
CA_DAYS = 3650
# Apple refuses server certificates valid longer than 825 days, and 398 for
# public CAs; stay under the stricter limit so no tightening of the rules bites
SERVER_DAYS = 397
RENEW_WITHIN_S = 30 * DAY_S
SERIAL_BYTES = 16

LOCAL_DOMAIN = 'local'
# Private ranges: home networks, CGNAT space (Tailscale, NordVPN Meshnet) and link-local
PERMITTED_NETWORKS = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', '169.254.0.0/16'))
DNS_NAME_PATTERN = re.compile(r'^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$')
INET_PATTERN = re.compile(r'^\s*inet (\d+\.\d+\.\d+\.\d+)\s', re.MULTILINE)
VPN_INTERFACE_PREFIXES = ('utun', 'feth', 'zt', 'tun', 'tap', 'ipsec', 'ppp', 'wg')

PROFILE_PREFIX = 'lemon.ca'
PROFILE_MIME = 'application/x-apple-aspen-config'

# What a TLS server agrees its session keys with (key_exchange), best first:
# X25519 together with ML-KEM-768 (the post-quantum hybrid), a classical curve
# in TLS 1.3, or TLS 1.2
KEX_HYBRID = 'hybrid'
KEX_CLASSICAL = 'tls1.3'
KEX_TLS12 = 'tls1.2'
PROBE_TIMEOUT_S = 2
# The few numbers of the TLS wire format (RFC 8446) the probe speaks
TLS12 = 0x0303
TLS13 = 0x0304
RECORD_HANDSHAKE = 22
# A record's header: type, version, length
RECORD_HEADER = struct.Struct('>BHH')
RECORD_VERSION = 0x0301
HANDSHAKE_CLIENT_HELLO = 1
HANDSHAKE_SERVER_HELLO = 2
HANDSHAKE_HEADER_BYTES = 4
HELLO_RANDOM_BYTES = 32
SESSION_ID_BYTES = 32
EXT_SERVER_NAME = 0
EXT_SUPPORTED_GROUPS = 10
EXT_EC_POINT_FORMATS = 11
EXT_SIGNATURE_ALGORITHMS = 13
EXT_SUPPORTED_VERSIONS = 43
EXT_KEY_SHARE = 51
GROUP_X25519MLKEM768 = 0x11EC
# X25519 and P-256: what every phone of the last ten years can do
CLASSICAL_GROUPS = (0x001D, 0x0017)
# The three TLS 1.3 suites, and ECDHE with AES-GCM for a server that only has TLS 1.2
PROBE_CIPHER_SUITES = (0x1301, 0x1302, 0x1303, 0xC02B, 0xC02F, 0xC02C, 0xC030)
# ECDSA, RSA-PSS and RSA PKCS#1, each with SHA-256, 384 and 512
PROBE_SIGNATURE_ALGORITHMS = (0x0403, 0x0503, 0x0603, 0x0804, 0x0805, 0x0806, 0x0401, 0x0501, 0x0601)


class TlsError(Exception):
    """Making a key or certificate failed; the message says which step."""


def _run(args, step):
    try:
        subprocess.run(args, check=True, capture_output=True, timeout=COMMAND_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as err:
        detail = err.stderr.decode(errors='replace').strip() if getattr(err, 'stderr', None) else type(err).__name__
        raise TlsError(f'{step} failed: {detail}') from err


def local_host_name():
    """The Bonjour name (System Settings > Sharing > Local hostname), without .local."""
    return scutil_get('LocalHostName')


def is_permitted_ip(text):
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return any(address in network for network in PERMITTED_NETWORKS)


def is_permitted_dns(name, permitted):
    """RFC 5280 name constraints: a constraint covers itself and every subdomain."""
    return any(name == p or name.endswith('.' + p) for p in permitted)


def extra_hosts():
    """Names and addresses from ~/.config/lemon/hosts, split into (dns, ips)."""
    dns, ips = [], []
    for line in read_lines(HOSTS_FILE):
        host = line.lower().rstrip('.')
        if is_permitted_ip(host):
            ips.append(host)
        elif DNS_NAME_PATTERN.match(host):
            dns.append(host)
        else:
            print(f'[tls] ignoring {host!r} in hosts: not a name or a private address', file=sys.stderr, flush=True)
    return dns, ips


def interface_ips():
    """{ip: interface} for this Mac's private IPv4 addresses right now, on every interface (VPNs too)."""
    _, out = run([IFCONFIG])
    found = {}
    interface = ''
    for line in out.splitlines():
        if line and not line[0].isspace():
            interface = line.partition(':')[0]
        for ip in INET_PATTERN.findall(line + '\n'):
            if is_permitted_ip(ip):
                found[ip] = interface
    return found


def current_ips():
    return sorted(interface_ips())


def describe_address(name):
    """How a phone would reach this name or address, for `lemon pair` to explain the choices."""
    if name.endswith('.' + LOCAL_DOMAIN):
        return 'same Wi-Fi or network only'
    if name not in interface_ips():
        return 'a name you added with --host'
    if is_vpn_address(name):
        return 'over the VPN: at home and away'
    return 'same Wi-Fi or network only; the address can change'


def is_vpn_address(name):
    """Is this one of the Mac's addresses on a VPN interface (so reachable from anywhere the VPN is)?"""
    # Tailscale, WireGuard, NordVPN and most mesh VPNs are utun devices; ZeroTier uses feth
    return interface_ips().get(name, '').startswith(VPN_INTERFACE_PREFIXES)


def default_pairing_name():
    """
    The address `lemon pair` offers when none is asked for. A pairing works
    for one address only, so pick the one that works in the most places: the
    Mac's VPN address when it has one (at home and away, whenever the VPN is
    on), else its .local name (same Wi-Fi only). With Lemon also published
    through Tailscale, Tailscale's own address is skipped: phones on Tailscale
    use the tailnet address and need no pairing.
    """
    names = server_names()
    skipped = set((tailscale_json('status', '--self').get('Self') or {}).get('TailscaleIPs') or []) if network_mode() == 'both' else set()
    vpn = [name for name in names if name not in skipped and is_vpn_address(name)]
    return (vpn or names or [''])[0]


def wanted_names(should_note=True):
    """
    (dns, ips) the server certificate should cover now. DNS names the CA may
    not vouch for are left out (with a note): a certificate carrying one
    would be refused for every name.
    """
    host = local_host_name()
    extra_dns, extra_ips = extra_hosts()
    dns = ([f'{host.lower()}.{LOCAL_DOMAIN}'] if host else []) + extra_dns
    uncovered = uncovered_dns()
    for name in uncovered if should_note else []:
        print(f'[tls] {name} is not covered by the CA; run `lemon cert renew --new-ca` to include it', file=sys.stderr, flush=True)
    return [name for name in dict.fromkeys(dns) if name not in uncovered], sorted(set(current_ips()) | set(extra_ips))


def uncovered_dns():
    """Names in ~/.config/lemon/hosts the CA may not vouch for (it was made before they were added)."""
    permitted = (read_json(CA_INFO_FILE) or {}).get('dns', [LOCAL_DOMAIN])
    return [name for name in extra_hosts()[0] if not is_permitted_dns(name, permitted)]


def _netmask_constraint(network):
    return f'permitted;IP:{network.network_address}/{network.netmask}'


def _write_config(directory, text):
    path = os.path.join(directory, 'openssl.cnf')
    with open(path, 'w') as f:
        f.write(text)
    return path


def _make_key(path):
    _run([OPENSSL, 'ecparam', '-name', EC_CURVE, '-genkey', '-noout', '-out', path], 'making a key')
    os.chmod(path, PRIVATE_FILE_MODE)


def ca_exists():
    return os.path.exists(CA_KEY_FILE) and os.path.exists(CA_CERT_FILE)


def make_ca():
    """A new CA (replacing any old one). Phones must trust the new one again."""
    ensure_private_dir(TLS_DIR)
    host = local_host_name() or 'Mac'
    extra_dns, _ = extra_hosts()
    permitted_dns = list(dict.fromkeys([LOCAL_DOMAIN] + extra_dns))
    constraints = [f'permitted;DNS:{name}' for name in permitted_dns] + [_netmask_constraint(n) for n in PERMITTED_NETWORKS]
    with tempfile.TemporaryDirectory(dir=TLS_DIR) as tmp:
        config = _write_config(tmp, '\n'.join([
            '[req]',
            'prompt = no',
            'distinguished_name = dn',
            'x509_extensions = v3_ca',
            '[dn]',
            'O = Lemon',
            # LocalHostName is letters, digits and dashes only, so safe in this file
            f'CN = Lemon CA for {host}',
            '[v3_ca]',
            'basicConstraints = critical, CA:TRUE, pathlen:0',
            'keyUsage = critical, keyCertSign, cRLSign',
            'subjectKeyIdentifier = hash',
            'nameConstraints = critical, ' + ', '.join(constraints),
            '',
        ]))
        key = os.path.join(tmp, 'ca.key')
        cert = os.path.join(tmp, 'ca.pem')
        _make_key(key)
        _run([OPENSSL, 'req', '-x509', '-new', '-key', key, '-sha256', '-days', str(CA_DAYS), '-config', config, '-out', cert], 'making the CA certificate')
        with open(key, 'rb') as f:
            write_private(CA_KEY_FILE, f.read())
        with open(cert, 'rb') as f:
            write_private(CA_CERT_FILE, f.read())
    write_private(CA_INFO_FILE, json.dumps({'dns': permitted_dns}).encode())
    # The old server certificate was signed by the old CA
    if os.path.exists(SERVER_INFO_FILE):
        os.unlink(SERVER_INFO_FILE)


def make_server_cert(dns, ips):
    """Sign a fresh key for these names with the CA; swap it in atomically."""
    if not dns and not ips:
        raise TlsError('this Mac has no local name and no private address to put in a certificate')
    with tempfile.TemporaryDirectory(dir=TLS_DIR) as tmp:
        alt_names = [f'DNS:{name}' for name in dns] + [f'IP:{ip}' for ip in ips]
        config = _write_config(tmp, '\n'.join([
            '[req]',
            'prompt = no',
            'distinguished_name = dn',
            '[dn]',
            f'CN = {(dns or ips)[0]}',
            '[v3_server]',
            'basicConstraints = critical, CA:FALSE',
            'keyUsage = critical, digitalSignature',
            'extendedKeyUsage = serverAuth',
            'subjectKeyIdentifier = hash',
            'authorityKeyIdentifier = keyid',
            'subjectAltName = ' + ', '.join(alt_names),
            '',
        ]))
        key = os.path.join(tmp, 'server.key')
        csr = os.path.join(tmp, 'server.csr')
        cert = os.path.join(tmp, 'server.crt')
        _make_key(key)
        _run([OPENSSL, 'req', '-new', '-key', key, '-config', config, '-out', csr], 'making the certificate request')
        _run([
            OPENSSL, 'x509', '-req', '-in', csr, '-CA', CA_CERT_FILE, '-CAkey', CA_KEY_FILE,
            '-set_serial', '0x' + secrets.token_hex(SERIAL_BYTES), '-days', str(SERVER_DAYS), '-sha256',
            '-extfile', config, '-extensions', 'v3_server', '-out', cert,
        ], 'signing the server certificate')
        with open(key, 'rb') as k, open(cert, 'rb') as c:
            write_private(SERVER_FILE, k.read() + c.read())
    write_private(SERVER_INFO_FILE, json.dumps({
        'dns': dns, 'ips': ips, 'notAfter': int(time.time()) + SERVER_DAYS * DAY_S, 'ca': ca_fingerprint(),
    }).encode())


def ensure_certs(should_force=False):
    """
    Make the CA if there is none, and the server certificate if it is
    missing, near expiry, from another CA or not matching this Mac's names
    and addresses any more. Returns True when a new certificate was made.
    Cheap when nothing changed, so the server calls it every few minutes.
    """
    if not ca_exists():
        make_ca()
    dns, ips = wanted_names()
    info = server_info()
    is_current = (
        os.path.exists(SERVER_FILE)
        and info.get('dns') == dns
        and info.get('ips') == ips
        and info.get('ca') == ca_fingerprint()
        and info.get('notAfter', 0) - time.time() > RENEW_WITHIN_S
    )
    if is_current and not should_force:
        return False
    make_server_cert(dns, ips)
    print(f'[tls] new server certificate for {", ".join(dns + ips)}', file=sys.stderr, flush=True)
    return True


def server_names():
    """Names and addresses in the current server certificate: what a phone may call this Mac."""
    info = server_info()
    return info.get('dns', []) + info.get('ips', [])


def server_info():
    """What the current server certificate covers and until when ({} before the first one)."""
    return read_json(SERVER_INFO_FILE) or {}


def ca_der():
    with open(CA_CERT_FILE) as f:
        return ssl.PEM_cert_to_DER_cert(f.read())


def ca_fingerprint():
    """SHA-256 of the CA certificate, as iOS shows it under the profile's details."""
    digest = hashlib.sha256(ca_der()).hexdigest().upper()
    return ':'.join(digest[i:i + 2] for i in range(0, len(digest), 2))


def server_context_options():
    """
    TLS options for the listener: Python's defaults (no SSLv3, no compression,
    TLS 1.2 minimum). websockify would otherwise set the options to 0.

    The key exchange groups are left at the library's defaults on purpose.
    OpenSSL 3.5 and newer put the post-quantum hybrid (X25519MLKEM768) first
    and keep X25519 and P-256 behind it, so a current phone gets the hybrid
    and an old one still connects; Apple's LibreSSL has no hybrid to switch
    on. `key_exchange` measures what comes out of that (`lemon doctor` shows
    it, and tests/test_encryption.py holds the listener to it).
    """
    return ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).options


def _vector(length_bytes, data):
    """TLS's variable-length field: the data behind its own length."""
    return len(data).to_bytes(length_bytes, 'big') + data


def _uint16s(numbers):
    return b''.join(struct.pack('>H', number) for number in numbers)


def _client_hello(server_name, groups):
    """A TLS ClientHello record that offers these key exchange groups and nothing to exchange yet."""
    def extension(kind, body):
        return struct.pack('>H', kind) + _vector(2, body)

    extensions = b''.join([
        extension(EXT_SERVER_NAME, _vector(2, b'\x00' + _vector(2, server_name.encode()))) if server_name else b'',
        extension(EXT_SUPPORTED_GROUPS, _vector(2, _uint16s(groups))),
        extension(EXT_EC_POINT_FORMATS, _vector(1, b'\x00')),
        extension(EXT_SIGNATURE_ALGORITHMS, _vector(2, _uint16s(PROBE_SIGNATURE_ALGORITHMS))),
        extension(EXT_SUPPORTED_VERSIONS, _vector(1, _uint16s((TLS13, TLS12)))),
        # No key share: a TLS 1.3 server then answers with the group it picks
        # (a HelloRetryRequest), which is all the probe wants to know
        extension(EXT_KEY_SHARE, _vector(2, b'')),
    ])
    hello = (
        struct.pack('>H', TLS12) + os.urandom(HELLO_RANDOM_BYTES) + _vector(1, os.urandom(SESSION_ID_BYTES))
        + _vector(2, _uint16s(PROBE_CIPHER_SUITES)) + _vector(1, b'\x00') + _vector(2, extensions)
    )
    handshake = bytes([HANDSHAKE_CLIENT_HELLO]) + _vector(3, hello)
    return RECORD_HEADER.pack(RECORD_HANDSHAKE, RECORD_VERSION, len(handshake)) + handshake


def _server_hello(host, port, server_name, groups):
    """
    (TLS version, key exchange group) a server picks for a client offering
    these groups, or None when it turns the client down. Raises OSError when
    it does not answer.
    """
    with socket.create_connection((host, port), PROBE_TIMEOUT_S) as sock:
        sock.sendall(_client_hello(server_name, groups))
        with sock.makefile('rb') as stream:
            header = stream.read(RECORD_HEADER.size)
            if len(header) < RECORD_HEADER.size:
                return None
            kind, _, length = RECORD_HEADER.unpack(header)
            record = stream.read(length)
    # Anything but a ServerHello (an alert, most of all) is a no
    if kind != RECORD_HANDSHAKE or record[:1] != bytes([HANDSHAKE_SERVER_HELLO]):
        return None
    hello = record[HANDSHAKE_HEADER_BYTES:]
    # Version, random, session id (with its length byte), cipher suite, compression, length of the extensions
    position = 2 + HELLO_RANDOM_BYTES
    position += 1 + int.from_bytes(hello[position:position + 1], 'big') + 2 + 1 + 2
    version, group = int.from_bytes(hello[:2], 'big'), 0
    while position + 4 <= len(hello):
        kind, length = struct.unpack_from('>HH', hello, position)
        body = hello[position + 4:position + 4 + length]
        position += 4 + length
        if kind == EXT_SUPPORTED_VERSIONS:
            version = int.from_bytes(body[:2], 'big')
        elif kind == EXT_KEY_SHARE:
            group = int.from_bytes(body[:2], 'big')
    return version, group


def key_exchange(host, port, server_name=''):
    """
    What the TLS server at host:port agrees session keys with, measured by
    starting handshakes with it: KEX_HYBRID when it takes the post-quantum
    hybrid a current phone offers first, else KEX_CLASSICAL or KEX_TLS12 (what
    it does with the classical curves), or '' when it does not answer. Only
    the first step of a handshake: nothing is sent or read beyond the hellos.
    """
    try:
        if _server_hello(host, port, server_name, (GROUP_X25519MLKEM768,)) == (TLS13, GROUP_X25519MLKEM768):
            return KEX_HYBRID
        answer = _server_hello(host, port, server_name, CLASSICAL_GROUPS)
    except OSError:
        # Not running, not reachable or not a TLS server: the '' this function documents
        return ''
    if not answer:
        return ''
    return KEX_CLASSICAL if answer[0] == TLS13 else KEX_TLS12


def _answer_handshakes(listener, context, is_done):
    """Start a TLS handshake with whoever connects, until told the probe is done."""
    while True:
        connection, _ = listener.accept()
        if is_done.is_set():
            connection.close()
            return
        try:
            context.wrap_socket(connection, server_side=True).close()
        except OSError:
            # Expected every time: the probe hangs up after the server's hello
            connection.close()


def library_key_exchange():
    """
    What a listener on the Python running this would negotiate (a KEX_* value):
    a throwaway server on localhost, set up like the real one, asked like the
    real one. A version number would only be a guess; install.sh asks every
    Python it could run the server on, before any certificate exists.
    """
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.options = server_context_options()
    with tempfile.TemporaryDirectory() as tmp:
        config = _write_config(tmp, '[req]\nprompt = no\ndistinguished_name = dn\n[dn]\nCN = localhost\n')
        key = os.path.join(tmp, 'probe.key')
        cert = os.path.join(tmp, 'probe.pem')
        _make_key(key)
        _run([OPENSSL, 'req', '-x509', '-new', '-key', key, '-sha256', '-days', '1', '-config', config, '-out', cert], 'making a certificate for the probe')
        context.load_cert_chain(cert, key)
    is_done = threading.Event()
    with socket.create_server((LISTEN_HOST, 0)) as listener:
        answering = threading.Thread(target=_answer_handshakes, args=(listener, context, is_done), daemon=True)
        answering.start()
        found = key_exchange(*listener.getsockname())
        is_done.set()
        # A thread blocked in accept() only wakes for a connection, so make one
        socket.create_connection(listener.getsockname(), PROBE_TIMEOUT_S).close()
        answering.join(PROBE_TIMEOUT_S)
    return found


def mobileconfig():
    """
    The CA as an iOS configuration profile. The ids come from the
    certificate, so installing it again replaces the old one instead of
    stacking copies.
    """
    der = ca_der()
    digest = hashlib.sha256(der).hexdigest()
    host = local_host_name() or 'your Mac'
    profile = {
        'PayloadType': 'Configuration',
        'PayloadVersion': 1,
        'PayloadIdentifier': f'{PROFILE_PREFIX}.{digest[:16]}',
        'PayloadUUID': str(uuid.uuid5(uuid.NAMESPACE_OID, f'lemon-profile-{digest}')).upper(),
        'PayloadDisplayName': f'Lemon on {host}',
        'PayloadDescription': f'Lets this phone open Lemon on {host} over HTTPS. It only vouches for .local names and private network addresses.',
        'PayloadOrganization': 'Lemon',
        'PayloadContent': [{
            'PayloadType': 'com.apple.security.root',
            'PayloadVersion': 1,
            'PayloadIdentifier': f'{PROFILE_PREFIX}.{digest[:16]}.root',
            'PayloadUUID': str(uuid.uuid5(uuid.NAMESPACE_OID, f'lemon-root-{digest}')).upper(),
            'PayloadDisplayName': f'Lemon CA for {host}',
            'PayloadCertificateFileName': 'lemon-ca.cer',
            'PayloadContent': der,
        }],
    }
    return plistlib.dumps(profile)


if __name__ == '__main__':
    # install.sh asks each Python it could run the server on: exit 0 for the hybrid
    if sys.argv[1:] != ['has-hybrid']:
        sys.exit('usage: tls.py has-hybrid')
    try:
        sys.exit(0 if library_key_exchange() == KEX_HYBRID else 1)
    except TlsError as err:
        sys.exit(f'lemon: {err}')
