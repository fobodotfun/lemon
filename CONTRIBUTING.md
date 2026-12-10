# Contributing to Lemon

Thanks for wanting to help. Lemon is small on purpose: one Python server
(standard library only), one command, a web app without a build step. Please
keep it that way.

## Setting up

```bash
git clone https://github.com/fobodotfun/lemon lemon && cd lemon
./tests/run.sh          # under a minute
```

The tests need Python 3.9 or newer, `git` and, for the session tests, `tmux`.
They run everything in a throwaway HOME under `/tmp` (own config, own server
on free ports, own tmux server) and never touch a real install. The first run
fetches the pinned websockify into `tests/.cache` unless Lemon is installed.

```bash
./tests/run.sh -k pairing                       # only tests whose name matches
LEMON_TEST_PYTHON=/opt/homebrew/bin/python3 ./tests/run.sh   # another Python
```

By default they run on Apple's `/usr/bin/python3` (3.9), the oldest Python
Lemon supports, so they also catch syntax that is too new. The encryption
tests expect what the Python they run on can do (TLS 1.2 on Apple's,
post-quantum hybrid key exchange on OpenSSL 3.5 or newer), so run both before
changing anything about TLS. One notification test needs the `cryptography`
package and is skipped unless Lemon is installed (its venv has it).

"Match my phone's shape" is tested with a helper that only pretends
(`tests/fake_display_helper.py`; every test gets it through
`LEMON_DISPLAY_HELPER`), so no test can change the display of the Mac it runs
on. The real thing has its own check, which does change the Mac's screen for a
few seconds at a time and then proves it is back exactly as it was, also
after the server, the supervisor and the helper are each killed:

```bash
./tests/real_display.py    # after touching server/display.py or display_helper.m, and after a macOS update
```

Whether the pointer is right cannot be proved by a pretend Mac either. One
more check drives the installed app in a browser, moves the pointer the way a
finger does, and after every move asks macOS where the cursor really is (no
click, no key). `--match` takes the same session through "Match my phone's
shape" and back:

```bash
./tests/real_pointer.py            # after touching pointer.js, screen.js, server/screens.py; in every arrangement (monitor in, monitor out)
./tests/real_pointer.py --match    # and after anything to do with the display
```

It needs Playwright with a Chromium (`npx playwright install chromium`) and
the Mac's login for Screen Sharing: see the top of the file.

## Trying your change for real

`./install.sh` deploys the working copy to `~/Library/Application Support/Lemon`
and restarts the server; it keeps every setting, so it is safe to run on the
Mac you use.

To try the **install itself** (a first install, an update, an uninstall)
without touching your real one, use a sandboxed second install. It gets its
own HOME, its own LaunchAgents (renamed) and its own tmux server:

```bash
sandbox() { env HOME=/tmp/lemon-sandbox LEMON_LABEL_PREFIX=com.lemon-sandbox. LEMON_TMUX_SOCKET=lemon-sandbox "$@"; }

sandbox ./install.sh --yes --no-pair --network local --port 17080 --network-port 17443
sandbox "/tmp/lemon-sandbox/Library/Application Support/Lemon/bin/lemon" doctor
sandbox "/tmp/lemon-sandbox/Library/Application Support/Lemon/bin/lemon" uninstall --purge
rm -rf /tmp/lemon-sandbox
```

Always pass all three variables, to every command, the uninstall included.
Use `--network local` in a sandbox: `tailscale serve` has one address per
Mac, so a sandbox with Tailscale would take over the real install's.

## House rules

**Code**

- `server/` and `bin/lemon`: Python standard library only, and it must run on
  Python 3.9 (no `match`, no `X | Y` types). The one exception is
  `server/push.py`, which runs in its own venv. 4 spaces, single quotes.
- `web/`: plain ES modules, no framework, no build step, no semicolons.
- One source of truth. Who may do what is decided in `server/auth.py` and
  nowhere else; every check and its fix lives in `server/doctor.py`; defaults
  shared with the shell scripts come from `server/common.py`. If you find
  yourself copying a constant or a rule, move it instead.
- No dead code, no compatibility shims. Comments say *why*, not what.
- Fail safely and say what to do: an error a person sees should name the fix.
- Nothing personal or machine-specific: no user names, host names, addresses,
  emails or absolute home paths, in code, comments, tests or docs.

**Security-sensitive changes** (anything in `auth.py`, `tls.py`, `serve.py`,
`api.py`, `store.py`, `terminal.py`, `display.py`): add or extend a test in
`tests/test_auth.py` or `tests/test_server.py` that fails without your change.
Read [SECURITY.md](SECURITY.md) first.

**Dependencies:** none for the server. Third-party code the app needs (noVNC,
websockify, xterm.js) is fetched by `install.sh` at the exact versions in
`vendor.lock`, checksummed where it is a tarball, and never committed.

**Version:** `BUILD` in `web/app/app.js`, together with every `?v=` in
`web/index.html`.

**Browser tests and screenshots of the app on a phone.** A phone-sized,
touch-emulating browser gets the "Add Lemon to your Home Screen" page, as a
real phone's browser tab does (`web/app/gate.js`). To get the app, tell the
page it is the installed one the way iOS does, before it loads (Playwright,
any engine; Chrome cannot emulate the `display-mode` media feature):

```js
await context.addInitScript(() => Object.defineProperty(navigator, 'standalone', { value: true }))
```

The screenshot script (kept with the website, in its own repository) does this. There is no address flag for it on purpose.

A browser with empty storage then gets the first-run intro (`web/app/intro.js`)
over Home. To start on Home instead, mark it as seen in the same init script:

```js
localStorage.setItem('lemon.intro', '1')
```

## Pull requests

- One change per pull request, with what it does and how you tried it.
- `./tests/run.sh` passes.
- If it changes what a user sees or types, update `README.md`, and
  `SKILL.md` + `AGENTS.md` (they share their text: change both).
- Commit messages: `type: description` (`fix:`, `feat:`, `refactor:`,
  `chore:`, `docs:`), no full stop.

## Reporting bugs

Include the output of `lemon doctor` and `lemon version`, your macOS and iOS
versions, and how the phone reaches the Mac (Tailscale, Wi-Fi, which VPN).
`lemon doctor` prints nothing secret. For anything that could be a security
problem, do not open a public issue: see [SECURITY.md](SECURITY.md).
