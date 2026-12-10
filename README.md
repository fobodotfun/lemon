# Lemon

Manage the agents on your Mac from your phone. Free and open source, on your
own network: Tailscale or any VPN. Nothing goes through a cloud, and there is
no App Store app to buy or install.

**Website: [lemon.fobo.fun](https://lemon.fobo.fun)**

<p align="center"><img src="docs/screenshots/home.png" width="320" alt="Lemon's Home on a phone: the Mac live on top, what is waiting for you and the sessions running below"></p>

Lemon is a web app you add to your phone's home screen, plus one small server
on your Mac (a Mac mini or a MacBook). It does five things:

- **Terminal**: a real shell on the Mac that survives the phone locking or
  the connection dropping. The keyboard comes up when you ask for it; a row
  of keys above it adds esc, tab, ctrl and the arrows, and Commands sends
  the rest with a tap.
- **Screen**: the Mac, and two small buttons. Drag to move the pointer, tap
  the keyboard button to type: your phone's own keyboard, or on an unfolded
  phone a full MacBook keyboard and trackpad under the Mac. Your Mac's
  display is left exactly as it is; the app adapts to its shape (unless you
  switch on [Match my phone's shape](#match-my-phones-shape)). Smooth
  hardware-encoded video (30 fps), not VNC pictures.
- **Files** both ways between the phone and the Mac.
- **Secrets**: an agent runs `lemon secret ask OPENAI_API_KEY --into .env`;
  you get a notification, type the value on your phone, and it lands in the
  file. The agent only ever sees "saved, 51 characters".
- **Sessions**: Claude Code, Codex or any command as a named session that
  keeps running, shows its last line on Home, and comes back with its
  conversation after a restart. Home also lists every other agent already
  running on the Mac, so you see all of them from the phone.

That is all it does. It is not another chat client for agents, and it does
not manage your Mac: to keep a Mac mini awake and reachable, macOS has the
settings already, and [docs/always-on.md](docs/always-on.md) lists them.

Built for foldables in laptop pose; works on any iPhone.

## Quick start

**Ask your agent** (Claude Code or Codex, on the Mac):

> Install Lemon from https://github.com/fobodotfun/lemon

It follows [SKILL.md](SKILL.md) / [AGENTS.md](AGENTS.md), installs what is
missing, and tells you the two or three things only a person can do.

**Or by hand:**

```bash
git clone https://github.com/fobodotfun/lemon lemon && cd lemon
./install.sh
```


It asks how your phone reaches the Mac, installs what is missing (it asks
first), and ends with a QR code for the phone. Scan it: the page shows how to
add Lemon to the Home Screen. On a phone or tablet Lemon only runs from that
icon (notifications and full screen need it); in a browser tab it shows the
steps and nothing else. On a laptop it works in a tab.

The first time it opens, Lemon asks three things (how your Mac's screen
should look on the phone, whether to send notifications, what you run on the
Mac) and shows where the keyboard and the menu are. Every answer can be
changed later, and Settings › About plays the intro again.

Run `./install.sh` again any time: it keeps every choice you made.

## What you need

- A Mac (Apple silicon recommended) and an iPhone
  (iOS 16.4 or later for notifications).
- A private way from the phone to the Mac: [Tailscale](https://tailscale.com/download)
  (simplest), or the same Wi-Fi, or a VPN such as NordVPN Meshnet, ZeroTier
  or WireGuard.

The installer takes care of the rest, and says so before it does anything:

| Needed | For | If it is missing |
|---|---|---|
| Apple's developer tools (`git`, `python3`) | the server itself | opens Apple's installer, waits for it |
| `ffmpeg` | smooth video | offers `brew install ffmpeg` |
| `tmux` | sessions, and a Terminal that survives a dropped connection | offers `brew install tmux` |
| Homebrew | installing those two | prints the one command to install it |

Lemon runs without `ffmpeg` (slower picture) and without `tmux` (no sessions).
The server is standard-library Python. It uses Apple's own `/usr/bin/python3`,
so a Homebrew upgrade never breaks it. One exception: with Lemon's own HTTPS
(`local` or `both`) a first install takes Homebrew's Python when it is
installed, because its TLS library brings a stronger key exchange (`--python`
under [Install options](#install-options)).

**What only you can do** (the installer opens the right System Settings page
for each and waits):

1. **Screen Sharing** on: System Settings > General > Sharing.
2. **Screen Recording** for Python: System Settings > Privacy & Security >
   Screen & System Audio Recording. (Without it Lemon still works, on the
   slower classic picture.)
3. **Your Mac password, at most once**, and only if something needs it: an
   exception in the macOS firewall (only if you turned the firewall on *and*
   Lemon runs on a Python Apple did not sign), or the power settings if you
   said yes to keeping a desktop Mac awake. Everything else runs as you,
   without `sudo`.

## How your phone reaches the Mac

Pick one at install (`--network`); change it later by running the installer
again with another choice.

| | Tailscale | Your own network ("local") |
|---|---|---|
| Works from | anywhere | the same Wi-Fi, or anywhere your VPN reaches |
| On the phone | the Tailscale app, same account | nothing extra |
| Certificate step on the phone | **none** | once per phone (about a minute) |
| Pairing | none for your own Tailscale login | once per phone: `lemon pair` |
| How | `tailscale serve` publishes Lemon to your tailnet only; the server listens on localhost | Lemon's own HTTPS on port 6443, with its own small certificate authority |

`--network both` runs the two side by side.

### Tailscale

Open the address the installer prints (`https://your-mac.your-tailnet.ts.net/`)
in Safari on the phone, add it to the Home Screen as the page shows, and open
Lemon from the icon. That is all: Tailscale brings a real certificate, and
your own login needs no pairing. Other people's phones can be paired with
`lemon pair`.

### Your own network: pairing a phone

```bash
lemon pair
```

It shows one QR code (`lemon pair --window` shows it as a picture on the Mac's
screen, which scans better than a terminal's text). Scan it with the phone's
Camera:

1. **Trust the certificate.** The page (once per phone) installs this Mac's
   certificate: tap the button, then in the Settings app tap **Profile
   Downloaded > Install**, then switch it on under **General > About >
   Certificate Trust Settings**. iOS requires these taps for any private
   HTTPS; Lemon cannot do them for you.
2. **Open Lemon.** Back on the page, tap **Open Lemon**.
3. **Add to Home Screen.** The page shows the steps for that phone (iPhone:
   **Share > Add to Home Screen > Add**).
4. **Open Lemon from the icon.** It is paired: the icon carried a one-time
   install ticket from the link. If the app asks for a code instead (the
   ticket lasts 10 minutes), type the one `lemon pair` shows.

Good to know:

- **A pairing works for one address.** `lemon pair` picks the best one for
  you: the Mac's VPN address when it has one (works at home and away, as long
  as the VPN is on), otherwise its `.local` name (same Wi-Fi only). It lists
  the others; choose one with `lemon pair --host ADDRESS`.
- **Another phone?** `lemon pair` again, or on a paired phone: Settings >
  Pair another phone shows a code to type on the new one.
- `lemon devices` lists paired phones (`lemon devices rename ID NAME`);
  `lemon unpair ID` removes one, and anything it has open closes within
  seconds.
- The certificate renews itself, also when the Mac's addresses change. The
  phone keeps trusting it.
- A VPN's own name for the Mac (not `.local`, not an address):
  `./install.sh --host NAME`.

## When something is wrong: `lemon doctor`

```bash
lemon doctor          # is Lemon working? Prints the exact fix for each ✗
lemon doctor --fix    # does the fixes itself: one password prompt for all that
                      # need it, and the right System Settings page for the rest
lemon doctor --pointer   # is the Mac's real cursor under the pointer on the phone?
```

The phone shows the same checks: a card appears on Home only when something
needs attention, and Settings > Lemon on your Mac lists them all.

| Check | What it means when it fails | Fix |
|---|---|---|
| Lemon server | the background service is not running | `lemon doctor --fix` (log: `~/Library/Logs/Lemon/com.lemon.server.log`) |
| Python | the Python Lemon was installed with is gone | `lemon update` |
| Tailscale / Tailnet address | Tailscale is signed out, or no longer points at Lemon | sign in to Tailscale; `lemon doctor --fix` |
| Lemon's own HTTPS / Certificate | the listener is down or the certificate is stale | `lemon doctor --fix` |
| macOS firewall | the firewall is on and drops phones on port 6443 | `lemon doctor --fix` (asks for your password) |
| Paired devices | a phone was paired on an address the Mac no longer has | `lemon pair` again |
| Screen Sharing | off: no trackpad or keyboard | switch it on (the fix opens the page) |
| Screen Recording | not granted: slow classic picture | switch on Python (the fix opens the page) |
| ffmpeg / tmux / Terminal files / Notifications | an optional part is missing | `brew install ffmpeg tmux`, then `lemon update` |
| Sessions after a restart | the login job that reopens sessions is not loaded | `lemon doctor --fix` |
| Disk | too little room left for Lemon to run | free some space |

Two lines are advice, never a failure. **Stays reachable** says whether this
Mac would sleep or stay off after a power cut, with the one command that
changes it. See [docs/always-on.md](docs/always-on.md). **Encryption** says
what each way in agrees its keys with, measured with a real handshake:
post-quantum hybrid key exchange, classical TLS 1.3 or TLS 1.2, and how to get
the first where it is not there yet.

Other things people hit:

- **The phone shows the pairing screen again.** It opened Lemon at another
  address than the one it paired on (see "A pairing works for one address").
  Pair it there too.
- **The phone only shows "Add Lemon to your Home Screen".** It is open in a
  browser tab. Follow the steps and open Lemon from the icon.
- **"This connection is not private" on the phone.** The certificate step was
  not finished: the switch under Certificate Trust Settings is the one people
  miss. With Tailscale you never see this.
- **The pointer on the phone is not where the Mac's cursor is.** Run
  `lemon doctor --pointer` on the Mac, open the Screen on the phone and move
  the pointer to each corner, resting a moment at each. For a minute it prints
  where the phone says its pointer is beside where macOS says the cursor is,
  with the Mac's displays, and marks every one that is more than 2 points off.
- **Phone cannot connect at all on your own network, firewall on.** macOS
  drops the connection silently. `lemon doctor` shows it; `--fix` repairs it.
- **After a restart nothing works until someone logs in.** Lemon runs as you,
  so the Mac must log in on its own: System Settings > Users & Groups >
  automatic login. With FileVault on that is impossible by design:
  [docs/always-on.md](docs/always-on.md) explains the trade-off.
- **Tailscale says HTTPS is not enabled.** The installer prints a link; open
  it once to switch HTTPS on for your tailnet, then `lemon doctor --fix`.

## Updating and uninstalling

```bash
lemon update              # git pull + install; every setting and pairing is kept
lemon version
lemon uninstall           # services, sessions, tailnet address, command, installed copy
lemon uninstall --purge   # also settings, pairings, certificates, saved secrets, logs
```

Uninstall leaves nothing running (the Mac's screen is its own again if it
was in a phone's shape) and prints the few things it cannot undo for
you (anything that needed your password, and the certificate on each phone).
Files you received stay in `~/Lemon/Inbox`.

## Install options

Only for changing something; with no options the installer asks, or keeps
what was chosen before.

| Option | What it does |
|---|---|
| `--network tailscale\|local\|both` | How the phone reaches the Mac (above). |
| `--install-tailscale` | Install the Tailscale app with Homebrew if it is missing. |
| `--host NAME` | Another name or address phones may use for this Mac, e.g. its Meshnet name. Repeatable. |
| `--auto-sign-in` | Asks for your Mac password once and stores it on the Mac (mode 600), so your own devices connect to the screen without typing it. |
| `--keep-awake` | Also set the Mac to never sleep and to restart after a power cut (one `pmset` command, [docs/always-on.md](docs/always-on.md)). Without it nothing about power is changed. |
| `--port N`, `--network-port N` | Ports (defaults 6080 on localhost, 6443 for Lemon's own HTTPS). |
| `--python PATH` | The Python for the server. A reinstall keeps the one it has. A first install takes Apple's; with `local` or `both` it takes a newer installed Python (Homebrew's) when that one's TLS library does post-quantum hybrid key exchange. `system` = Apple's, `auto` = choose again as a first install would. |
| `--no-pair` | Do not show pairing codes at the end. |
| `--yes` | Ask nothing: for agents and scripts. Missing tools are installed with Homebrew; anything only a person can do is printed. |

Lemon is copied to `~/Library/Application Support/Lemon` and runs from there,
so the folder you cloned can live anywhere. Settings are in `~/.config/lemon`,
logs in `~/Library/Logs/Lemon`.

## Keeping a Mac mini always on

Lemon does not do this for you, because macOS already can: one `pmset`
command, `caffeinate`, a choice about FileVault and Tailscale's start at
login. [docs/always-on.md](docs/always-on.md) has the commands. On a desktop
Mac the installer offers to run the `pmset` one for you; `lemon doctor` only
tells you where you stand.

## Using it

<p align="center">
  <img src="docs/screenshots/screen.png" width="250" alt="Screen: the Mac filling the phone, the keyboard button and the menu button in the corners">
  <img src="docs/screenshots/terminal.png" width="250" alt="Terminal: a shell on the Mac, with the same two buttons">
  <img src="docs/screenshots/secrets.png" width="250" alt="Secrets: answering a key the Mac asked for">
</p>

The app opens on **Home**: the Mac live on top, then what the Mac is waiting
for from you, then your sessions and every other agent running on the Mac.
The tab bar has **Screen**, **Terminal**,
**Files** and **Secrets**; Settings is the button at the top right.

| Where | Gesture | Result |
|---|---|---|
| Trackpad | drag / tap | move / click |
| Trackpad | tap, then drag | drag |
| Trackpad | two fingers | scroll, or tap for right-click |
| Trackpad | pinch | zoom the Mac view |
| Trackpad | three fingers | Mission Control, App Exposé, desktops; tap for middle click |
| Mac view | tap / long-press | click / right-click there |
| Mac view | drag, or two fingers | move around the Mac when it is bigger than its area |

The Screen and the Terminal show the Mac or the shell and two floating
buttons: the **keyboard** at the bottom left, and **more** at the bottom right
(Home, Commands, Fit / Fill; in the Terminal copy, paste and text size). They
dim when left alone.

<p align="center"><img src="docs/screenshots/laptop.png" width="380" alt="An unfolded phone held like a laptop: the Mac on the top half, Lemon's MacBook keyboard and trackpad on the bottom half"></p>

**On a screen big enough for real keys** (an unfolded phone held either way,
a tablet) the keyboard button brings up Lemon's own: a MacBook keyboard, and
upright a trackpad under it, with the Mac ending at the fold. Keys act as you
touch them and repeat while held. `⌘ ⌥ ⌃ ⇧ fn` are sticky (tap, then the key;
twice to lock) and can also be held with one finger while another presses a
key. `fn` turns the number row into F1 to F12, delete into forward delete and
the arrows into home, end and page up or down. The top row is one-tap
shortcuts (Mission Control, Spotlight, the app switcher, a screenshot, lock;
in the Terminal `⌃C`, `⌃D`, `⌃L`, `⌃R`), then a key for the phone's own
keyboard (dictation, emoji) and one that puts the keyboard away. Whether you
left it up is remembered.

**Everywhere else typing** is your phone's own keyboard: tap the shell, or the
keyboard button, and type. Dictation, paste and emoji work as they do in any
app. Lemon adds two things on top of it:

- **The key row**, right above the keyboard: `esc`, `tab`, the arrows and the
  modifiers (`ctrl` in the Terminal; `⌘ cmd`, `⌥ opt`, `⌃ ctrl`, `⇧ shift` on
  the Screen). A modifier is sticky: tap it, then the key (it turns yellow
  while it waits); tap it twice to keep it on. In the Terminal the row also has
  the symbols the iOS keyboard hides: `| ~ / - _ $` `` ` `` `*`.
- **Commands** (the yellow button on the row, also behind **more**): a list you
  can search, each command with the key it stands for. In the Terminal: Stop
  (Ctrl C), End input, Clear screen, Search history, start Claude Code or
  Codex, and **Your commands**: your own snippets, typed for you with one
  tap (or typed and left for you to finish). On the Screen: Copy, Paste,
  Undo, Switch apps, Spotlight, Mission Control, Screenshot, Lock screen,
  Force quit and the like.

Your commands are kept on the Mac, so every paired phone shows the same ones;
`lemon command add` saves one from a shell. In a desktop browser a hardware
keyboard simply types, shortcuts included.

- **Screen** only streams while it (or Home) is showing, so it is light on
  mobile data. As it comes, Lemon never changes the Mac's resolution:
  whatever shape its screen is (16:9, a MacBook, an ultrawide, a monitor on
  its side), the **Fit / Fill** button in the dock chooses between seeing all of it (Fit) and
  having it cover its area edge to edge (Fill; it follows the pointer). The
  choice is remembered for upright and sideways separately. Upright on an
  unfolded phone, Fill ends the Mac exactly at the fold; sideways the Mac
  takes the whole screen and the controls float over it. The
  phone's keyboard (and Lemon's, sideways) never resizes the Mac: the picture
  stays where it is under the keys and moves only to keep the pointer in
  sight, to be dragged or pinched from there.
- **Terminal** is your login shell. With tmux installed it is kept on the Mac:
  lock the phone, lose signal, come back, and it is where you left it.
- **Files**: what the Mac sent you, and **Send to Mac** (lands in
  `~/Lemon/Inbox`).
- **Secrets**: requests from the Mac with Send / Decline, and "Send a secret
  to your Mac" (saved to `~/.config/lemon/secrets/NAME`).

### Match my phone's shape

A wide Mac on an upright phone is either a thin band (Fit) or cropped (Fill).
**Settings > Match my phone's shape** (or `lemon display match on`) fixes that
from the other side: while your phone is connected, the Mac's screen takes
the shape of its area on the phone, so the Mac fills it edge to edge with
nothing cut off. Upright it is the whole phone; with Lemon's keyboard up on an
unfolded phone, the half above the fold; sideways, the whole phone sideways.
Turn or unfold the phone and the Mac follows in about a second. The phone's own
keyboard coming up changes nothing. When you leave, the Mac's screen is its own
again 5 minutes later (at once if you switch the setting off).

It is **off unless you switch it on**, and it is the Mac's setting: every
paired phone gets it, and when two are connected the Mac takes the shape of
the one that asked last. What to know before you switch it on:

- **A monitor plugged into the Mac shows the phone-shaped picture while you
  are connected** (with black beside it), and is back to normal when you
  leave. There is one desktop, and it cannot be two shapes at once. Windows
  are moved by macOS to fit the new shape and are not always put back where
  they were.
- **It uses a private macOS API** (`CGVirtualDisplay`, the one BetterDisplay
  and DeskPad use) to make a virtual display that the monitor mirrors. A macOS
  update can take that away. If the display cannot be made, the setting
  switches itself off, the phone says so in one line, and everything else
  carries on with the Mac's own screen.
- **Its helper is compiled on your Mac** the first time you switch the
  setting on, with Apple's developer tools (the ones the installer already
  asked for). Nothing is built, and nothing about the display is touched,
  until then.
- **It cannot get stuck.** The display exists only while its helper process
  runs, and the helper ends when Lemon's server does, however that happens
  (a crash, `kill -9`, an update, an uninstall). The screen is kept awake
  while the Mac is in the phone's shape, because macOS only changes displays
  while it is awake.
- The Mac's screen is a pixel for every half point of the phone (an upright
  phone is a Mac about 860 x 1870), not Retina: sharp on the phone, and a
  quarter of the video a doubled screen would need.

## The `lemon` command

For you and for agents working on the Mac. Every command but `pair`, `update` and `uninstall` takes `--json`.

```bash
lemon doctor [--fix]                 # is Lemon working? Fix what can be fixed
lemon doctor --pointer [SEC]         # watch the phone's pointer against the Mac's real cursor
lemon pair [--host HOST]             # pair a phone (one-time code + QR)
lemon devices                        # paired phones; devices rename ID NAME; unpair ID
lemon secret ask NAME [--into FILE]  # ask the phone for a secret
lemon file send PATH                 # put a file on the phone
lemon file ask [--into DIR]          # ask the phone for a file or photo
lemon session new NAME (--claude | --codex | -- CMD...) [--cwd DIR]
lemon session list | stop NAME | reopen NAME | rm NAME | adopt TMUX_SESSION
lemon command add NAME "TEXT" [--insert] | list | rm NAME   # your own commands in the app's Terminal
lemon health | status | url [--qr] | requests
lemon update | version | uninstall [--purge]
lemon cert [renew [--new-ca]]        # Lemon's own HTTPS certificate
lemon config trust-network [on|off]  # everyone on the network counts as you (off by default; read SECURITY.md)
lemon display match [on|off|status]  # the Mac takes the phone's shape while a phone is connected (off by default)
```

- `secret ask` writes the value straight into `FILE`: for `.env`-style names
  it replaces the `NAME=` line or appends one; otherwise the value becomes
  the whole file (mode 600). Without `--into` it goes to
  `~/.config/lemon/secrets/NAME`. It prints the name, where it went and the
  length, never the value.
- `file send` waits until the phone has fetched the file (it stays available
  for a day). `file ask` prints the path of what the phone sent.
- A session lives on Lemon's own tmux server (`tmux -L lemon`), never mixed
  with yours. `--claude` starts Claude Code with Remote Control on and a
  reopen resumes the same chat; `--codex` resumes with `codex resume`; a
  command is run again. After a restart, every session that was running is
  reopened when you log in. `adopt` only records a session already running in
  your own tmux; it is never moved. Agents you started yourself show up on the
  phone without adopting them: Lemon lists them and can open them, nothing
  more (adopt one to have it reopened after a restart).
- `command add` saves a snippet for the app's Commands sheet (Terminal > Your
  commands), in `~/.config/lemon/commands.json`. A tap types it and presses
  Return; with `--insert` it is typed and left on the prompt. Nothing here
  runs anything on its own: the phone types the text into its terminal.
- Exit codes: `0` done, `1` error, `2` bad usage, `3` declined on the phone,
  `4` timed out, `5` the server is not running.

## How it works

```
phone (the Home Screen app; in a browser tab only the "add it" page)
   |  HTTPS inside your tailnet        |  HTTPS on your network (own certificate)
tailscale serve :443                   |
   |                                   |
server/serve.py  on 127.0.0.1:6080     and, with --network local or both, on :6443
   |- /             the web app (web/)
   |- /websockify   WebSocket <-> Screen Sharing (VNC) on localhost: input, and the fallback picture
   |- /api/video    WebSocket <- ffmpeg (VideoToolbox H.264) <- screen capture
   |- /api/display  "Match my phone's shape": the switch, and the shape the phone asks for
   |- /api/terminal WebSocket <-> a shell kept in tmux (?session=NAME: that session)
   |- /api/...      inbox, secrets, files, sessions, devices, health, push (the phone)
   |- /api/pair     trade a one-time code (or the icon's install ticket) for a paired-device cookie
   '- /cli/...      the same queue, for the `lemon` command (this Mac only)
```

| File | What it is |
|---|---|
| `server/serve.py`, `api.py` | the server and its routes |
| `server/auth.py` | who is the owner, for every route |
| `server/tls.py` | Lemon's certificate authority |
| `server/tailnet.py` | publishing through `tailscale serve` |
| `server/sessions.py`, `terminal.py` | sessions and the shell, on tmux |
| `server/found.py` | agents running on the Mac that Lemon did not start (Claude Code's own registry, codex processes) |
| `server/display.py`, `display_helper.m` | "Match my phone's shape": the supervisor, and the helper that holds the display |
| `server/screens.py`, `pointercheck.py` | the Mac's displays as macOS has them and what the app checks its session against (`GET /api/screen`); `lemon doctor --pointer` |
| `server/doctor.py`, `firewall.py` | the checks behind `lemon doctor` and the phone |
| `server/launchd.py` | Lemon's background services (LaunchAgents) |
| `server/store.py`, `push.py` | the request queue, Web Push |
| `bin/lemon` | the command |
| `web/` | the app (plain ES modules on noVNC and xterm.js) |
| `tests/` | `./tests/run.sh` |

## Security, in short

- **Tailscale mode:** nothing listens on your network. The server binds to
  localhost, and only requests that really came through `tailscale serve`
  are believed about who they are.
- **Own-network mode:** HTTPS only, and an unpaired device gets the app's
  static files and the pairing screen, nothing else.
- **Everything is owner-only** (screen, terminal, files, secrets), and only
  answers Lemon's own page, so no other website on the phone can reach it.
- **Secrets** are never logged, never returned by the API, never in chat.
- **Encryption:** TLS everywhere, with post-quantum hybrid key exchange
  (X25519 with ML-KEM-768) where the phone and the Mac both support it, so
  traffic recorded today stays closed to a future quantum computer.
  Certificates are still classical. [What that means](SECURITY.md#how-it-works).
- A paired phone has a shell as you. Treat the home-screen app like an SSH key.

The threat model, the details and how to report a problem: [SECURITY.md](SECURITY.md).

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md): how to run the tests, how to try an
install in a sandbox without touching your real one, and the house style.

## Credits

Lemon is free and open source under the [MIT licence](LICENSE).

Built on [noVNC](https://github.com/novnc/noVNC) (MPL-2.0),
[websockify](https://github.com/novnc/websockify) (LGPL-3.0) and
[xterm.js](https://github.com/xtermjs/xterm.js) (MIT), fetched at install
time at pinned versions (`vendor.lock`) and not included in this repository.
The QR encoder follows Project Nayuki's reference implementation (MIT).
