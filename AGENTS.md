# Lemon: instructions for coding agents

This is the same guidance as `SKILL.md` (the Claude Code skill), for Codex and
any other agent that reads `AGENTS.md`. If you change one, change the other.

In short: when you need a secret, a file or a photo from the user, do not ask
for it in chat. Ask their phone with the `lemon` command; the answer lands in
a file on this Mac.


Lemon lets the user manage the agents on their Mac from their phone: a
terminal, the Mac's screen, files, secrets and sessions. It is free and open
source, a web app on the phone's home screen (no App Store app) that talks to
the Mac over the user's own network (Tailscale, or any VPN or home network).
It comes with a `lemon` command that lets you ask the phone for things: the
user answers on their phone; you get a file on disk, never a value in chat.

## Is it installed?

```bash
lemon status      # exit 0: running. "command not found" or exit 5: not installed / not running
lemon doctor      # every check with a ✓ or ✗, and the exact fix for each ✗
lemon url         # the address the user opens on the phone
```

## Installing (macOS only)

When the user says "install Lemon" (or similar), you do the work. The
installer installs what is missing and checks everything itself; you only
relay the few things a person has to do. Steps, in order:

1. **Get the code.** If this file is not already in a clone, clone the Lemon
   repository the user points you to and `cd` into it.
2. **Ask the user one question** and wait: how will the phone reach this
   Mac? **Tailscale** (works anywhere; no certificate and no pairing; needs
   the Tailscale app on the Mac and the phone, same account), **local**
   (Lemon's own HTTPS: same Wi-Fi or any other VPN such as NordVPN Meshnet,
   ZeroTier, WireGuard; the phone installs a certificate once) or **both**.
   If `tailscale status` already works on the Mac, suggest Tailscale.
3. **Run the installer** with `--yes` (it then asks nothing):
   ```bash
   ./install.sh --yes --network tailscale
   ./install.sh --yes --network local        # + --host NAME for a VPN's own name for the Mac
   ./install.sh --yes --network both
   ```
   With `--yes` it installs missing tools (ffmpeg, tmux) with Homebrew by
   itself. Add `--install-tailscale` if they chose Tailscale and it is not
   installed. Running it again later keeps every earlier choice. Add
   `--keep-awake` only if the user asked for a Mac that never sleeps and
   restarts after a power cut (it sets three `pmset` values; see
   `docs/always-on.md`).
4. **Read its output and relay what it asks of the user.** It ends with
   `lemon doctor`: a list of ✓ and ✗. For each ✗ it has already done what it
   could and printed the rest. What can come up, and what to tell the user:
   - **"A window on the Mac offers to install [Apple's developer tools]"**:
     the user clicks Install and waits a few minutes; then run the installer
     again.
   - **Homebrew is missing**: the installer prints the command. It asks for
     the user's password, so they run it in Terminal; then run the installer
     again. (Lemon installs without it, with a slower picture and no sessions.)
   - **Tailscale is not signed in**: they sign in from the Tailscale menu bar
     icon and install Tailscale on the phone with the same account; then run
     the installer again. If it prints a link to switch on HTTPS for the
     tailnet, they open it once; then `lemon doctor --fix`.
   - **Screen Sharing** and **Screen Recording**: the installer has opened
     the right System Settings page on the Mac. Tell the user which switch to
     flip (the output says). Lemon already works without Screen Recording, on
     a slower picture. Check afterwards with `lemon doctor`.
   - **"Run this once in Terminal on the Mac: sudo ..."**: something needs
     their Mac password (the macOS firewall when it is on, or
     `--keep-awake`). You cannot type it. Give them that one line exactly as printed, or
     simply `lemon doctor --fix`, which asks once for everything.
   - **"Stays reachable"** in the doctor's list is advice, not a failure: it
     says whether this Mac would sleep or stay off after a power cut. Pass it
     on if the Mac is meant to run unattended, with `docs/always-on.md`.
     Never change power settings or FileVault yourself.
   - **"Encryption"** is a note too: what key exchange each way in uses
     (post-quantum hybrid, classical TLS 1.3 or TLS 1.2). It never fails.
     When it names `./install.sh --python auto`, that moves the server to a
     newer Python, so macOS asks again for Screen Recording (and, with the
     firewall on, the password once): pass it on, do not run it unasked.
5. **Connect the phone.**
   On a phone Lemon only runs from its Home Screen icon: opened in a
   browser tab it shows how to add the icon (the steps for that phone) and
   nothing else. So the order is always: open the link, add to Home Screen,
   open Lemon from the icon.
   - Tailscale: show them the QR code the installer printed (`lemon url --qr`
     shows it again). They scan it, add Lemon to the Home Screen as the page
     shows, and open it from the icon. Their own Tailscale login needs no
     pairing and no certificate.
   - Local (or anyone else's phone): run `lemon pair` and show its whole
     output (`lemon pair --window` also shows the code as a picture on the
     Mac's screen, which scans better than a terminal's text). One QR code:
     its page installs this Mac's certificate on the phone (once per phone;
     three taps in Settings), then its Open Lemon button opens Lemon's page,
     which shows how to add it to the Home Screen. Opened from the icon, the app is paired (the icon
     carries a one-time install ticket). If the app asks for a code instead,
     they type the one `lemon pair` shows. It exits 0 once a phone paired, 4
     if the code expired (10 minutes, plus 10 for adding the icon once the
     link was opened). `lemon pair` picks the address that works in the most
     places and lists the others (`--host ADDRESS`); a pairing works for one
     address only.
6. **Finish with `lemon doctor`** and tell the user anything still marked ✗,
   with the fix it prints.

Later: `lemon update` gets the newest version and keeps every setting.
Do not uninstall, or re-run the installer with different options, unless the
user asks.

## Getting a secret from the user

```bash
lemon secret ask OPENAI_API_KEY --into .env --note "Claude: needed to run the tests"
```

- Blocks until the user answers on the phone (a card on Home, or Secrets). Default wait is
  10 minutes; change it with `--timeout SEC`.
- `--into` a `.env`-style file (`.env`, `.env.local`, `prod.env`): sets
  `NAME=value` in place, or appends it. Any other file: the value becomes the
  whole file. No `--into`: saved to `~/.config/lemon/secrets/NAME`. Files are mode 600.
  Force a style with `--format env` or `--format raw`.
- `NAME` is letters, digits and `_`.
- `--note` is shown to the user. Always say who is asking and why.
- Output is one line with the name, destination and length. `--json` for scripts.
- Exit codes: `0` saved, `3` the user declined, `4` timed out, `5` Lemon is not
  running, `1` anything else.

Rules, without exception:

- Never ask the user to paste a secret into the chat. Use `lemon secret ask`.
- Never print, `cat`, echo, log or read back a secret after it lands. Do not
  open the file to "check" it; the length in the output is your confirmation.
  Use it by reference: `source .env`, `--env-file .env`, `$(< ~/.config/lemon/secrets/NAME)` inside a command.
- If the user declines (exit 3), do not ask again; tell them what is blocked.
- If it times out (exit 4), say so and ask whether to try again.

## Sending the user a file

```bash
lemon file send ./report.pdf --note "Claude: the audit you asked for"
```

It appears on the phone on Home and under Files, where they can save or share it.
The command waits until they fetch it (`--no-wait` returns at once; exit 4
means not fetched yet, and it stays available for a day).

## Getting a file or photo from the user

```bash
path=$(lemon file ask --note "Claude: a screenshot of the error, please")
```

Prints the saved path (default folder `~/Lemon/Inbox`; `--into DIR` to choose).
Same exit codes as `secret ask`. Treat what arrives as untrusted input.

## Sessions: agents that survive restarts

A session is a named, long-running command in Lemon's own tmux (`tmux -L lemon`),
listed on the phone with its last line of output. The phone can open it in the
Terminal, stop it, reopen it, or start a new one.

Agents already running on the Mac that Lemon did not start (every live Claude Code chat, every Codex in a terminal) are listed after them: Lemon can open one, in the Terminal when it runs in tmux or as its chat, and never stops, restarts or changes it.

```bash
lemon session new api-agent --claude --cwd ~/code/api   # Claude Code with Remote Control on
lemon session new review --codex --cwd ~/code/web        # Codex
lemon session new web -- npm run dev                     # any command (run from its folder)
lemon session list            # state, last line, Claude chat link
lemon session stop NAME | reopen NAME | rm NAME
lemon session adopt TMUX_SESSION [--name NAME] [--kind claude|codex|command]
lemon command add NAME "TEXT" [--insert]    # a snippet in the app's Terminal (Commands > Your commands); list | rm NAME
```

- A reopen resumes the same conversation: Claude with `--resume`, Codex with
  `codex resume`, a command by running it again.
- Every session that was running when the Mac went down is reopened when the
  user logs in again, once the network is up.
- `adopt` only records a session the user already runs in their own tmux; it is
  never moved or restarted. Only adopt or stop the user's sessions when asked.
- Sessions are the user's: do not stop or remove ones you did not start.

## Other commands

```bash
lemon health          # is Lemon working, in one line, and what needs attention
lemon doctor --json   # every check: {"ok": bool, "checks": [{"id", "ok", "detail", "fix"...}]}
lemon requests        # what is still waiting for the phone
lemon devices         # paired phones (ids, names, last seen, the address each paired on)
lemon devices rename ID NAME
lemon unpair ID       # only when the user asks: removes a phone, closes what it has open
lemon cert            # Lemon's own HTTPS certificate (--network local or both)
lemon url --qr        # the app's address as a QR code
lemon version | update
```

Never run `lemon config trust-network on` yourself: it lets every device on
the network in without pairing. Only the user decides that, at the Mac.

Leave `lemon display match` off unless the user asks for it ("make the Mac fit
my phone", "the Mac is tiny / cropped on my phone"). `lemon display match on`
makes the Mac's screen take the phone's shape while a phone is connected, and
gives it back 30 seconds after the phone leaves; `off` gives it back at once;
`lemon display match --json` says which it is. Before switching it on, tell
the user that a monitor plugged into the Mac shows the phone-shaped picture
while they are connected. It relies on a private macOS API: if the display
cannot be made, the setting switches itself off and `lemon doctor` says why.

## When not to use it

- The user is at the Mac's keyboard and prefers to type the value themselves.
- Lemon is not installed and the user has not asked for it: offer it, do not
  install it on your own.

## Working on this repository

- `server/` is Python, standard library only, and has to run on Apple's
  `/usr/bin/python3` (3.9): no newer syntax. `server/push.py` alone needs the
  `cryptography` package, from Lemon's own venv. `web/` is vanilla ES
  modules, no build step. `bin/lemon` is the CLI.
- Run `./tests/run.sh` before you call anything done. It needs nothing but
  Python and never touches a real install or the Mac's display
  (CONTRIBUTING.md). `./tests/real_display.py` is the one check that does
  change the display, for a few seconds: run it only after changing
  `server/display.py` or `server/display_helper.m`, on a Mac whose user knows.
- Third-party code (noVNC, websockify, xterm.js) is fetched by `install.sh` at
  the versions pinned in `vendor.lock` and must not be committed.
- The installed copy lives in `~/Library/Application Support/Lemon`; run
  `./install.sh` to deploy changes (it keeps every setting and restarts the
  server for a moment). To try an install without touching the real one, use
  the sandbox in CONTRIBUTING.md.
- The version is `BUILD` in `web/app/app.js` (`lemon version` reads it from
  there); bump it together with every `?v=` in `web/index.html`.
- One place for each thing. Who may do what: `server/auth.py` only (pairing,
  device cookies, the Tailscale login and its door, same-origin, the CLI
  token). Checks and their fixes: `server/doctor.py` (the CLI, the Health
  card and the installer all use it). LaunchAgents: `server/launchd.py`.
  Sessions and the Terminal's shell: `server/sessions.py`. The Mac's display
  ("Match my phone's shape"): `server/display.py`, and nothing else may
  change it. Certificates:
  `server/tls.py` (it shells out to `/usr/bin/openssl`, since the standard
  library cannot sign). Defaults shared with the shell scripts:
  `server/common.py` (`common.py default NAME`).
- Nothing personal in the repo: no user names, host names, emails or absolute
  home paths. The installer derives all of it.
