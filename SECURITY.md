# Security

Lemon gives a phone the screen, a shell, the files and the secrets of a Mac.
This page says who it is built to keep out, how, and what it does not try to
do. If you find a hole, please tell us privately (below).

## Reporting a vulnerability

Do not open a public issue. Use **GitHub's private vulnerability reporting**
on this repository (Security > Report a vulnerability).

<!-- SECURITY CONTACT: add an email address here if you want one besides GitHub's private reporting. -->

Please include what you did, what happened, and the output of `lemon version`
and `lemon doctor`, and give us a reasonable time to fix it before you
publish.

## What Lemon protects, and from whom

The **owner** is the person whose Mac it is. Lemon is built so that only the
owner's own devices reach anything private. It is designed to hold against:

| Attacker | What stops them |
|---|---|
| Someone on the internet | Nothing listens there. Tailscale mode binds to localhost and is published to your tailnet only; own-network mode listens on your network, not through your router. Never enable Tailscale Funnel or a port forward for Lemon. |
| Another device on the same Wi-Fi or VPN | HTTPS only. An unpaired device gets the app's static files and the pairing screen, nothing else. Pairing needs a one-time code that only the Mac (or an already paired device) can make. |
| Another website open on your phone | Every private route also checks that Lemon's own page made the request (same Origin), for every WebSocket and every change. The device key sits in a `__Host-` cookie that is HttpOnly, Secure and SameSite=Strict. |
| A website that points a hostname at your Mac (DNS rebinding) | Each listener only answers to its own names; anything else gets 421. |
| Another program or user account on the Mac | The `lemon` command proves itself with a token only your user can read. A Tailscale identity is believed only for requests that provably came through `tailscale serve` (below), so typing the header into `curl` gets nothing. Everything in `~/.config/lemon` is mode 600/700. |
| Someone who reads your chat transcripts or logs | Secrets never appear there: not in logs, not in API replies, not in the request queue. |

It is **not** built to hold against:

- **Someone holding your unlocked, paired phone.** They have a shell as you.
  Treat the home-screen app like an SSH key; `lemon unpair ID` revokes it and
  closes what it has open within seconds.
- **Malware or an agent already running as you on the Mac.** It can read the
  same files Lemon can. Lemon keeps secrets out of chat and logs; it is not a
  sandbox.
- **Someone with your Mac in hand and FileVault off.**
- **A network you told Lemon to trust.** `lemon config trust-network on` lets
  every device that reaches the Mac in without pairing. It is off by default
  and can only be switched on at the Mac.

## How it works

**Who is the owner** is decided in one file, `server/auth.py`. A request is
the owner's when one of these holds:

1. It carries a **paired device** cookie: a 256-bit random value the Mac only
   stores a SHA-256 of (`~/.config/lemon/devices`), compared in constant time.
   A cookie works for the one address it was paired on.
2. It came through **`tailscale serve`** and its `Tailscale-User-Login` is the
   login recorded at install. `tailscale serve` sets that header itself and
   strips any copy a client sends. "Came through serve" is proved: serve
   proxies to a secret path prefix (`~/.config/lemon/serve-door`, mode 600)
   that never leaves the Mac, and only requests that arrive under it are
   believed. On Lemon's own HTTPS listener the header is always ignored.
3. **trust-network** is on (see above); never for a bare connection to
   localhost.

Open WebSockets re-check their owner every 2 seconds.

**Pairing codes** are 60 bits, single use, valid 10 minutes, and travel in
the URL fragment, which is never sent to a server or logged; the app removes
it from the address at once. Five wrong codes, from anywhere, burn every open
code and lock pairing for 10 minutes.

**Install tickets.** On a phone Lemon runs from its Home Screen icon, and iOS
gives that app none of Safari's cookies. So the browser tab that opened a
pairing link trades the code for an install ticket (256 random bits, valid 10
minutes, stored hashed) and the icon's address carries it; the app redeems it
on its first open. It is a second key to the same single pairing: whichever
of code and ticket is used first ends both, and stopping `lemon pair` ends
both. The ticket is in the address of the page and of its manifest, over
HTTPS; Lemon logs no request addresses and marks those replies `no-store`.
After use the icon keeps a dead ticket.

**Lemon's certificate authority** (own-network mode, `~/.config/lemon/tls`)
is name-constrained: it can only vouch for `.local` names, hosts you listed
when it was made, and private address ranges (10/8, 172.16/12, 192.168/16,
100.64/10, 169.254/16). Even with its key stolen it could not impersonate a
public website to a phone that trusts it. Server certificates last 397 days
and renew themselves. The page that hands the certificate to a new phone is
plain HTTP and only up while `lemon pair` waits: compare the fingerprint it
shows with the one `lemon pair` printed before trusting it. Tailscale mode
uses none of this.

**Encryption in transit.** Everything between the phone and the Mac is TLS:
Tailscale's in Tailscale mode, Lemon's own in own-network mode. Where both
ends support it, the keys for a connection are agreed with a post-quantum
hybrid key exchange (X25519 together with ML-KEM-768). That protects recorded
traffic: someone who saves your connections today and has a quantum computer
later still cannot read them. The phone needs a recent system (iOS 26, or a
current Chrome or Firefox); older phones connect as before, with a classical
key exchange. On the Mac, Tailscale does the hybrid by itself, and Lemon's own
HTTPS does it when the server runs on a Python built with OpenSSL 3.5 or
newer (Homebrew's; the installer prefers it for own-network mode). On Apple's
`/usr/bin/python3` Lemon's own HTTPS is TLS 1.2 with a classical exchange.
`lemon doctor` measures which one you have, under Encryption. The limit:
certificates and their signatures are still classical, because no browser
accepts post-quantum certificates yet. So a quantum computer could one day be
used to impersonate the Mac to the phone while the attacker sits between
them, but not to open connections recorded before. In practice the part that
matters now, traffic being stored for later, is covered wherever the hybrid is
in use; impersonation is a risk only once such computers exist.

**The `lemon` command** talks to the server on localhost with a token
(`~/.config/lemon/cli-token`). Connecting from 127.0.0.1 proves nothing
(`tailscale serve` connects from there too), so `/cli/` also refuses any
request with proxy headers, any that came through serve, and does not exist
on the network listener.

**Secrets.** A value typed on the phone waits in a mode-600 hand-off file for
the instant it takes the `lemon` command to write it to its destination, then
the hand-off is deleted. The reply to the agent carries the length, never the
value. Sizes are capped (64 KB for a secret, 1 GB for a file).

**Files and paths.** The phone never chooses a path: uploads land only in
`~/Lemon/Inbox`, under a cleaned-up name, and never overwrite. Where a secret
or file ends up (`--into`) is chosen by whoever runs the command on the Mac;
a symlink as the target is refused. Files sent to the phone are always served
as downloads, never as pages. Every id that arrives in a URL or a cookie is
checked against a strict pattern before it gets near the disk.

**Sessions and the terminal** run as you, in tmux. Session names are limited
to letters, digits, `-` and `_`, and are handed to tmux as arguments, never
through a shell. The owner's phone also sees the agents running outside
Lemon (the name, folder and working/idle state of each Claude Code chat and
Codex terminal) and can open one that runs in your own tmux: Lemon lists
that tmux server's panes and attaches, and does nothing else there. Which
pane is opened is decided on the Mac, never named by the phone.

**The saved Mac password** (`--auto-sign-in`, optional) is stored in
`~/.config/lemon/password` (mode 600) and handed only to the owner's devices,
on Lemon's own page. Skip the option if you would rather type it.

**Notifications** say only "A request is waiting on your Mac": no name, no
note, no value, no file. The push service sees ciphertext only, encrypted the
classical way the Web Push standard prescribes, which is one more reason
nothing about the request is in it. Keys are made per install.

**Privileges.** Everything runs as you. `sudo` is used for two things only,
both shown before they run, in one prompt: an exception in the macOS firewall
when the firewall is on and needs one, and the power settings if you asked
the installer to keep the Mac awake (`--keep-awake`). Lemon never sees or stores your Mac password
for these: `sudo` asks for it itself.

**Supply chain.** The server has no dependencies beyond Python's standard
library. noVNC and websockify are fetched at exact commits and xterm.js as
checksummed tarballs (`vendor.lock`); the notification helper's packages are
pinned in `server/requirements-push.txt` and live in their own venv.

**Robustness.** Every connection is handled in its own process with a socket
timeout, so a stalled or hostile client cannot hold the server; request
bodies are size-capped; malformed requests get an error and nothing else.

**"Match my phone's shape".** Off unless the owner switches it on. Only the
owner can: from Lemon's own page on a paired phone (`POST /api/display`, owner
and same-origin like every other change), or with `lemon display match` at the
Mac. The same goes for the shape a phone asks for, which is two numbers,
checked and brought inside fixed limits before anything is done with them. The
helper that makes the display is compiled on the Mac from
`server/display_helper.m`, runs as the user, takes nothing but those two
numbers, listens to nothing, and ends with the server. It uses a private macOS
API (`CGVirtualDisplay`); with the setting off that code is never built or
run.

## Good practice

- Prefer Tailscale mode when you can: no listener on your network, a real
  certificate, and nothing to install on the phone.
- Keep FileVault on unless the Mac must come back by itself after a power cut.
- `lemon devices` now and then; `lemon unpair ID` for anything you do not know.
- Leave trust-network off.
- Run `lemon doctor` after changing anything about the Mac's network.
