#!/usr/bin/env python3
"""
Is the Mac's REAL cursor under Lemon's drawn pointer, and is the picture the
screen that cursor is on? On this Mac, through the installed app:

    ./tests/real_pointer.py [--match] [URL]

Not part of ./tests/run.sh: it needs the installed Lemon running, a signed-in
Mac with Screen Sharing on, and Playwright with a Chromium
(`npx playwright install chromium`). Run it on a real Mac after touching
pointer.js, screen.js, server/screens.py or anything to do with displays,
in every arrangement that Mac can be put in (monitor plugged in, unplugged).

It opens the app in a browser as the owner (URL: the one `lemon url` gives,
which signs this Mac's own browser in), opens the Screen and puts the pointer
on the corners and the centre of the picture the way a finger does. After
every move it asks macOS where the cursor really is (CoreGraphics: no
permission needed) and compares that with where Lemon drew its own pointer.
What Lemon sent is never the evidence: only where the Mac's cursor went.

--match also goes through "Match my phone's shape" in the same browser
session, the way a phone does: the setting is switched on, the Mac takes the
browser window's shape, and the pointer is measured again on that screen;
then it is switched off, and the pointer is measured once more on the Mac's
own screen, which must be exactly as it was found. The Mac's screen (a
monitor plugged into it too) changes shape for about half a minute.

It moves the pointer and nothing else: no click, no key.

`lemon doctor --pointer` asks the same question with a real phone in a
person's hand, and needs none of this. This is the unattended version.

Screen Sharing wants the Mac's login. An install with --auto-sign-in hands it
to the app by itself; otherwise put the password in a file only you can read
and name it in LEMON_TEST_PASSWORD_FILE (it is given to the test's own
browser, as if typed into the app's sign-in sheet, and goes nowhere else).
"""
import getpass
import glob
import json
import os
import shutil
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'server'))

import screens  # noqa: E402

URL_FILE = os.path.expanduser('~/.config/lemon/url')
PLAYWRIGHT_GLOB = os.path.expanduser('~/.npm/_npx/*/node_modules/playwright')
CHROME_GLOB = os.path.expanduser('~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/*.app/Contents/MacOS/*')
# Where on the picture the pointer is put, as shares of its width and height.
# Not the very edge: the last pixel is the Dock's and the menu bar's hot corner
TARGETS = {'top left': (0.02, 0.03), 'top right': (0.98, 0.03), 'centre': (0.5, 0.5), 'bottom left': (0.02, 0.97), 'bottom right': (0.98, 0.97), 'off centre': (0.31, 0.72)}
# The Mac's cursor may be this far from Lemon's pointer, in points of the Mac's screen
TOLERANCE_POINTS = 2
# Screen Sharing moves the cursor a moment after the message is sent
MOVE_WAIT_S = 0.6
DRIVER_TIMEOUT_S = 60

# A new shape is a new display, a new capture and a new Screen Sharing session
CHANGE_WAIT_S = 45
LEMON_CLI = os.path.join(REPO, 'bin', 'lemon')

# The browser side, one line in, one line out. {"move": [u, v]} (shares of the
# picture) touches the Mac view there the way a finger does: down, a short drag
# so it is no tap and no long press, up. {"match": bool} switches "Match my
# phone's shape" as the app's own switch does. {"settle": [width, height]}
# waits for the app to show a picture of that size through a connected
# session. Each answers with what Lemon then shows: {"drawn": [u, v] of its
# own pointer on the picture, "picture": the picture's pixels, "framebuffer":
# Screen Sharing's, "isVideo"}.
DRIVER = r"""
const { chromium } = require('playwright')
const readline = require('readline')

const VIEWPORT = { width: 1280, height: 800 }
const CONNECT_TIMEOUT_MS = 30000
const VIDEO_TIMEOUT_MS = 8000
const SETTLE_TIMEOUT_MS = 40000
// Further than screen.js's tap slop, so lifting the finger clicks nothing
const DRAG_PX = 14
const SETTLE_MS = 250
// After a change the app re-fits its picture and may open a new session: let it finish
const QUIET_MS = 2500

const reply = (data) => process.stdout.write(`${JSON.stringify(data)}\n`)

function readState() {
    const app = document.getElementById('app')
    const isVideo = app.classList.contains('video-live')
    const framebuffer = document.querySelector('#rfb canvas')
    const picture = isVideo ? document.getElementById('mac-video') : framebuffer
    if (!picture || !framebuffer) {
        return { isConnected: false, picture: [0, 0], framebuffer: [0, 0], isVideo }
    }
    const rect = picture.getBoundingClientRect()
    const screen = document.getElementById('screen').getBoundingClientRect()
    const drawn = new DOMMatrixReadOnly(getComputedStyle(document.getElementById('cursor')).transform)
    return {
        isConnected: app.classList.contains('connected'),
        rect: [rect.left, rect.top, rect.width, rect.height],
        drawn: [(screen.left + drawn.m41 - rect.left) / rect.width, (screen.top + drawn.m42 - rect.top) / rect.height],
        picture: [picture.width, picture.height],
        framebuffer: [framebuffer.width, framebuffer.height],
        isVideo,
    }
}

async function move(page, [u, v]) {
    const [left, top, width, height] = (await page.evaluate(readState)).rect
    const x = left + u * width
    const y = top + v * height
    await page.mouse.move(x, y)
    await page.mouse.down()
    // Towards the middle, so the drag stays on the picture
    await page.mouse.move(x + (u > 0.5 ? -DRAG_PX : DRAG_PX), y, { steps: 2 })
    await page.mouse.up()
    await page.waitForTimeout(SETTLE_MS)
}

async function settle(page, [width, height]) {
    const deadline = Date.now() + SETTLE_TIMEOUT_MS
    let state = await page.evaluate(readState)
    while (!(state.isConnected && state.picture[0] === width && state.picture[1] === height)) {
        if (Date.now() > deadline) {
            console.error('[real_pointer] the app never showed a picture of that size')
            break
        }
        await page.waitForTimeout(SETTLE_MS)
        state = await page.evaluate(readState)
    }
    await page.waitForTimeout(QUIET_MS)
}

async function main() {
    const browser = await chromium.launch({ executablePath: process.env.CHROME || undefined })
    const context = await browser.newContext({ viewport: VIEWPORT, ignoreHTTPSErrors: true })
    await context.addInitScript((creds) => {
        if (creds) {
            localStorage.setItem('lemon.creds', creds)
        }
        // Past the Home Screen gate and the first-run intro; the whole Mac showing, so every corner can be touched
        Object.defineProperty(navigator, 'standalone', { get: () => true })
        localStorage.setItem('lemon.intro', '1')
        for (const pose of ['portrait', 'landscape']) {
            localStorage.setItem(`lemon.fit.${pose}`, 'fit')
        }
    }, process.env.LEMON_CREDS || '')
    const page = await context.newPage()
    await page.goto(`${process.env.APP_URL}#/screen`)
    await page.waitForFunction(() => {
        const canvas = document.querySelector('#rfb canvas')
        return document.getElementById('app').classList.contains('connected') && canvas && canvas.width > 300
    }, null, { timeout: CONNECT_TIMEOUT_MS })
    // The video takes a moment longer than Screen Sharing; a browser without H.264 never gets it
    try {
        await page.waitForSelector('#app.video-live', { timeout: VIDEO_TIMEOUT_MS })
    } catch (err) {
        console.error('[real_pointer] no live video in this browser: measuring on the classic picture')
    }
    await page.waitForTimeout(QUIET_MS)
    reply(await page.evaluate(readState))
    for await (const line of readline.createInterface({ input: process.stdin })) {
        const command = JSON.parse(line)
        if (command.move) {
            await move(page, command.move)
        } else if (command.settle) {
            await settle(page, command.settle)
        } else {
            await page.evaluate((isOn) => fetch('/api/display', { method: 'POST', body: JSON.stringify({ match: isOn }) }), command.match)
        }
        reply(await page.evaluate(readState))
    }
    await browser.close()
}

main().catch((err) => {
    console.error('[real_pointer]', err.message)
    process.exit(1)
})
"""


def newest(pattern):
    found = sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)
    return found[0] if found else None


def saved_login():
    """The Mac login for the app's sign-in, as the app keeps it, when LEMON_TEST_PASSWORD_FILE names one; else ''."""
    path = os.environ.get('LEMON_TEST_PASSWORD_FILE')
    if not path:
        return ''
    with open(path) as f:
        return json.dumps({'username': getpass.getuser(), 'password': f.read().strip('\n')})


class Driver:
    """The browser with the app in it, told where to put the pointer one line at a time."""

    def __init__(self, url):
        playwright = os.environ.get('PLAYWRIGHT_MODULES') or (os.path.dirname(newest(PLAYWRIGHT_GLOB) or '') or None)
        node = shutil.which('node')
        if not playwright or not node:
            sys.exit("Playwright not found: run 'npx playwright install chromium' once, or set PLAYWRIGHT_MODULES")
        env = {**os.environ, 'NODE_PATH': playwright, 'APP_URL': url, 'CHROME': os.environ.get('CHROME') or newest(CHROME_GLOB) or '', 'LEMON_CREDS': saved_login()}
        self.process = subprocess.Popen([node, '-e', DRIVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True)

    def read(self):
        line = self.process.stdout.readline()
        if not line:
            sys.exit('FAILED: the browser ended before it answered (is Lemon running, and is this Mac signed in to it?)')
        return json.loads(line)

    def ask(self, command):
        """One command (see DRIVER); returns what the app shows after it."""
        self.process.stdin.write(json.dumps(command) + '\n')
        self.process.stdin.flush()
        return self.read()

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(DRIVER_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()


def wait_for(condition, what):
    deadline = time.monotonic() + CHANGE_WAIT_S
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.1)
    sys.exit(f'FAILED: timed out waiting for {what}\n  the displays now: {screens.layout()}')


def check(driver, title):
    """
    Measure in the arrangement the Mac is in now and print it. Returns what
    is wrong (empty: all good): the picture is not of the screen the pointer
    is on, or the Mac's cursor is not where Lemon drew its own.
    """
    layout = screens.layout()
    shown = screens.mapping(layout)['screen']
    x, y, width, height = shown['bounds']
    first = driver.ask({'settle': shown['pixels']})
    print(f'{title}')
    print(f'  displays: {layout}')
    print(f"  the screen: display {shown['display']}, {shown['pixels'][0]}x{shown['pixels'][1]} pixels, {width:.0f}x{height:.0f} points")
    print(f"  Lemon shows: {first['picture'][0]}x{first['picture'][1]} ({'video' if first['isVideo'] else 'classic picture'}); Screen Sharing's framebuffer: {first['framebuffer'][0]}x{first['framebuffer'][1]}")
    problems = []
    if first['picture'] != shown['pixels']:
        problems.append(f"{title}: the picture is {first['picture'][0]}x{first['picture'][1]}, the screen {shown['pixels'][0]}x{shown['pixels'][1]}: not a picture of that screen")
    for name, target in TARGETS.items():
        drawn = driver.ask({'move': target})['drawn']
        time.sleep(MOVE_WAIT_S)
        real = screens.cursor()
        wanted = (x + drawn[0] * width, y + drawn[1] * height)
        off = max(abs(real[0] - wanted[0]), abs(real[1] - wanted[1]))
        print(f"  {name:<13} Lemon's pointer at ({wanted[0]:7.1f}, {wanted[1]:7.1f})   the Mac's cursor at ({real[0]:7.1f}, {real[1]:7.1f})   off by {off:.1f}{'   <-- WRONG' if off > TOLERANCE_POINTS else ''}")
        if off > TOLERANCE_POINTS:
            problems.append(f"{title}, {name}: the Mac's cursor is {off:.1f} points from Lemon's pointer")
    return problems


def main():
    arguments = sys.argv[1:]
    should_match = '--match' in arguments
    urls = [argument for argument in arguments if argument != '--match']
    if urls:
        url = urls[0]
    else:
        try:
            with open(URL_FILE) as f:
                url = f.read().strip()
        except OSError:
            sys.exit('usage: real_pointer.py [--match] URL   (no installed Lemon found to take the address from)')
    before = screens.layout()
    driver = Driver(url)
    try:
        driver.read()
        problems = check(driver, "The Mac's own screen")
        if should_match:
            driver.ask({'match': True})
            wait_for(lambda: any(display['virtual'] and display['id'] == screens.layout()['main'] for display in screens.layout()['displays']), "the Mac to take the browser's shape")
            problems += check(driver, "Matching the phone's shape")
            driver.ask({'match': False})
            wait_for(lambda: screens.layout() == before, 'the Mac to be back exactly as it was')
            problems += check(driver, 'Back on its own screen')
    finally:
        driver.close()
        if should_match:
            # Whatever happened above, the setting is not left on
            subprocess.run([LEMON_CLI, 'display', 'match', 'off'], stdout=subprocess.DEVNULL)
    if should_match and screens.layout() != before:
        problems.append(f'the Mac is not as it was found: {screens.layout()}')
    if problems:
        sys.exit('FAILED:\n  ' + '\n  '.join(problems))
    print('PASSED')


if __name__ == '__main__':
    main()
