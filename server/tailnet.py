"""
Lemon on your tailnet: `tailscale serve` publishes the localhost listener as
https://<this-mac>.<tailnet>.ts.net/, reachable by your tailnet only.

serve proxies to a secret path prefix, the door (common.serve_door), not to
the bare port. A request that arrives under the door therefore came through
Tailscale, and only then is its Tailscale-User-Login header believed
(auth.py). The door never leaves the Mac: the phone sees plain paths.

  tailnet.py publish     point serve at Lemon, print the app's address
  tailnet.py unpublish   take Lemon off the tailnet again
  tailnet.py login       print the Tailscale login of this Mac's owner

install.sh, uninstall.sh and `lemon doctor --fix` all come through here.
"""
import json
import re
import subprocess
import sys
import tempfile

from common import LISTEN_HOST, find_tailscale, listen_port, run, serve_door, tailscale_json

HTTPS_PORT = 443
# `serve` answers in a second or two; it only sits and waits when the tailnet
# has HTTPS switched off, after printing the link that switches it on
PUBLISH_TIMEOUT_S = 15
ENABLE_LINK_PATTERN = re.compile(r'https://login\.tailscale\.com/\S+')


class TailnetError(Exception):
    """Tailscale could not do it; the message says what the person should do."""


def binary():
    found = find_tailscale()
    if not found:
        raise TailnetError('Tailscale is not installed')
    return found


def self_status():
    status = tailscale_json('status', '--self')
    if not status.get('Self'):
        raise TailnetError('Tailscale is not connected: open it and sign in')
    return status


def dns_name():
    """This Mac's name on the tailnet, e.g. my-mac.tail1234.ts.net."""
    name = (self_status()['Self'].get('DNSName') or '').rstrip('.')
    if not name:
        raise TailnetError('this Mac has no tailnet name yet (MagicDNS is off?)')
    return name


def owner_login():
    """The Tailscale login this Mac is signed in as: the account that gets in without pairing."""
    status = self_status()
    login = (status.get('User') or {}).get(str(status['Self'].get('UserID')), {}).get('LoginName', '')
    if not login:
        raise TailnetError('could not read your Tailscale login')
    return login


def target():
    """Where serve proxies to: the localhost listener, under the door."""
    return f'http://{LISTEN_HOST}:{listen_port()}/{serve_door(should_create=True)}'


def proxies():
    """Every proxy target in `tailscale serve status`, by 'host:port' and mount point."""
    web = tailscale_json('serve', 'status').get('Web') or {}
    return {
        (host, mount): handler.get('Proxy', '')
        for host, site in web.items() for mount, handler in (site.get('Handlers') or {}).items()
    }


def lemon_mounts():
    """The (host, mount) entries that proxy to Lemon's port, door or no door (an older install had none)."""
    bare = f'http://{LISTEN_HOST}:{listen_port()}'
    return {key: proxy for key, proxy in proxies().items() if proxy == bare or proxy.startswith(bare + '/')}


def is_published():
    """Is serve pointed at Lemon, through the current door?"""
    return target() in lemon_mounts().values()


def publish():
    """
    Point https://<this-mac>/ at Lemon. Returns the app's address. When the
    tailnet has HTTPS switched off, serve prints a link and waits for someone
    to open it: that link is passed on in the error instead of hanging here.
    """
    url = f'https://{dns_name()}/'
    with tempfile.TemporaryFile() as out:
        process = subprocess.Popen([binary(), 'serve', '--bg', target()], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        try:
            code = process.wait(PUBLISH_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            code = None
        out.seek(0)
        said = out.read().decode(errors='replace')
    if code == 0:
        return url
    link = ENABLE_LINK_PATTERN.search(said)
    if link:
        raise TailnetError(f'HTTPS is switched off for your tailnet. Open this link once to switch it on, then run this again:\n  {link.group(0)}')
    # The door is in serve's command line, so its own words are passed on without it
    detail = said.replace(serve_door(), '...').strip().splitlines()
    raise TailnetError('tailscale serve failed' + (f': {detail[-1]}' if detail else ' (no answer)'))


def unpublish():
    """Take Lemon off the tailnet. True if it was there. Other things you serve are left alone."""
    mounts = lemon_mounts()
    for host, mount in mounts:
        port = host.rpartition(':')[2]
        run([binary(), 'serve', f'--https={port}', f'--set-path={mount}', 'off'])
    return bool(mounts)


if __name__ == '__main__':
    actions = {'publish': publish, 'unpublish': unpublish, 'login': owner_login}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit('usage: tailnet.py ' + '|'.join(actions))
    try:
        result = actions[sys.argv[1]]()
    except TailnetError as err:
        sys.exit(f'lemon: {err}')
    if isinstance(result, str):
        print(result)
    else:
        print(json.dumps(result))
