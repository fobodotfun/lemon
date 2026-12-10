"""
Web Push for Lemon: "a request is waiting" on the phone's lock screen.

Runs in Lemon's own venv (it needs the `cryptography` package); the server
itself never imports this, so Lemon works without push if the venv is missing.

  push.py init   create this install's VAPID keys (once)
  push.py send [TOOL]   notify every subscribed phone; TOOL (secrets or
                        files) is where a tap on the notification lands

The notification text is fixed. It never contains a secret, a name, a path or
anything else about the request: the push service only ever sees ciphertext,
and the lock screen only ever shows the generic line below.

Implements RFC 8291 (message encryption, aes128gcm) and RFC 8292 (VAPID).
"""
import base64
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import store
from common import (
    CONFIG_DIR, PUSH_CONTACT_FILE, VAPID_PRIVATE_FILE, VAPID_PUBLIC_FILE,
    b64url_decode, ensure_private_dir, read_first_line, write_private,
)

NOTIFICATION = {'title': 'Lemon', 'body': 'A request is waiting on your Mac'}
# The only thing a push says about the request: which tool to open
TOOLS = ('secrets', 'files')
# VAPID wants a contact address for the sender. The default says nothing
# about you; Apple refuses made-up domains such as .invalid or localhost, so it
# has to be a real one. To use your own, put a mailto: or https: address in
# ~/.config/lemon/push-contact
DEFAULT_CONTACT = 'mailto:lemon@example.com'
RECORD_SIZE = 4096
SALT_BYTES = 16
KEY_BYTES = 16
NONCE_BYTES = 12
SECRET_BYTES = 32
P256_COORD_BYTES = 32
# The last-record marker RFC 8188 puts after the plaintext
PADDING_DELIMITER = b'\x02'
TOKEN_LIFETIME_S = 12 * 60 * 60
# How long the push service keeps trying if the phone is offline
MESSAGE_TTL_S = 60 * 60
SEND_TIMEOUT_S = 15
GONE_STATUSES = (404, 410)


def b64url(data):
    """Unpadded base64url, the encoding everything in Web Push uses."""
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def public_bytes(key):
    """An EC public key as the 65-byte uncompressed point browsers expect."""
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def hkdf(salt, info, length, secret):
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def init_keys():
    """Create the VAPID key pair for this install, unless it already has one."""
    if os.path.exists(VAPID_PRIVATE_FILE) and read_first_line(VAPID_PUBLIC_FILE):
        return
    ensure_private_dir(CONFIG_DIR)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    write_private(VAPID_PRIVATE_FILE, pem)
    write_private(VAPID_PUBLIC_FILE, (b64url(public_bytes(key)) + '\n').encode())


def load_vapid_key():
    with open(VAPID_PRIVATE_FILE, 'rb') as f:
        return serialization.load_pem_private_key(f.read(), password=None)


def encrypt(plaintext, subscription):
    """Encrypt a message for one subscription (RFC 8291). Returns the request body."""
    phone_public = b64url_decode(subscription['keys']['p256dh'])
    auth_secret = b64url_decode(subscription['keys']['auth'])
    # A fresh key pair per message: the phone combines it with its own
    sender = ec.generate_private_key(ec.SECP256R1())
    sender_public = public_bytes(sender)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_public))
    key_material = hkdf(auth_secret, b'WebPush: info\x00' + phone_public + sender_public, SECRET_BYTES, shared)
    salt = os.urandom(SALT_BYTES)
    content_key = hkdf(salt, b'Content-Encoding: aes128gcm\x00', KEY_BYTES, key_material)
    nonce = hkdf(salt, b'Content-Encoding: nonce\x00', NONCE_BYTES, key_material)
    ciphertext = AESGCM(content_key).encrypt(nonce, plaintext + PADDING_DELIMITER, None)
    header = salt + struct.pack('>IB', RECORD_SIZE, len(sender_public)) + sender_public
    return header + ciphertext


def vapid_header(vapid_key, endpoint):
    """The Authorization header that proves to the push service who is sending (RFC 8292)."""
    parts = urllib.parse.urlsplit(endpoint)
    claims = {
        'aud': f'{parts.scheme}://{parts.netloc}',
        'exp': int(time.time()) + TOKEN_LIFETIME_S,
        'sub': read_first_line(PUSH_CONTACT_FILE) or DEFAULT_CONTACT,
    }
    signing_input = '.'.join(b64url(json.dumps(part, separators=(',', ':')).encode()) for part in ({'typ': 'JWT', 'alg': 'ES256'}, claims))
    r, s = decode_dss_signature(vapid_key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    signature = r.to_bytes(P256_COORD_BYTES, 'big') + s.to_bytes(P256_COORD_BYTES, 'big')
    return f'vapid t={signing_input}.{b64url(signature)}, k={b64url(public_bytes(vapid_key))}'


def build_request(subscription, vapid_key, tool=''):
    """The complete HTTP request for one subscription."""
    message = {**NOTIFICATION, 'tool': tool if tool in TOOLS else ''}
    return urllib.request.Request(
        subscription['endpoint'],
        data=encrypt(json.dumps(message).encode(), subscription),
        method='POST',
        headers={
            'Authorization': vapid_header(vapid_key, subscription['endpoint']),
            'Content-Encoding': 'aes128gcm',
            'Content-Type': 'application/octet-stream',
            'TTL': str(MESSAGE_TTL_S),
            'Urgency': 'high',
        },
    )


def send_one(subscription, vapid_key, tool):
    """Send to one phone. Returns the push service's HTTP status."""
    try:
        with urllib.request.urlopen(build_request(subscription, vapid_key, tool), timeout=SEND_TIMEOUT_S) as res:
            return res.status
    except urllib.error.HTTPError as err:
        return err.code


def send_all(tool):
    """
    Notify every subscribed phone; forget subscriptions the service says are dead.
    """
    vapid_key = load_vapid_key()
    for subscription in store.subscriptions():
        host = urllib.parse.urlsplit(subscription['endpoint']).hostname
        try:
            status = send_one(subscription, vapid_key, tool)
        except OSError as err:
            print(f'{time.strftime("%H:%M:%S")} [push] {host}: {err}', flush=True)
            continue
        print(f'{time.strftime("%H:%M:%S")} [push] {host}: HTTP {status}', flush=True)
        if status in GONE_STATUSES:
            store.remove_subscription(subscription['endpoint'])


if __name__ == '__main__':
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    if command == 'init':
        init_keys()
    elif command == 'send':
        send_all(sys.argv[2] if len(sys.argv) > 2 else '')
    else:
        sys.exit('usage: push.py init | send [TOOL]')
