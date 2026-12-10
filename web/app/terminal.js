const FRAME_INPUT = 0
const FRAME_RESIZE = 1
const SCROLLBACK_LINES = 5000
const FONT_SIZE_KEY = 'lemon.termFontSize'
const FONT_SIZE_PX = 13
const FONT_SIZE_MIN_PX = 9
const FONT_SIZE_MAX_PX = 22
const FIT_DEBOUNCE_MS = 80
// A session outlives its connection: after a drop (phone asleep, network
// switch, server restart) attach again on its own, this long after
const REATTACH_DELAY_MS = 2000
// The server's close codes that mean "do not retry": refused, or no such session
// Same numbers as WS_CLOSE_* in server/common.py
const CLOSE_NORMAL = 1000
const CLOSE_REFUSED = 1008
const CLOSE_SERVER_ERROR = 1011
// A finger drag, as the mouse wheel a program inside asked to hear about (SGR
// mouse reports). tmux scrolls its history this many lines per wheel click,
// so one click per that much finger travel keeps the text under the finger
const WHEEL_UP = 64
const WHEEL_DOWN = 65
const LINES_PER_WHEEL = 5
const MOUSE_OFF = 'none'
// Readable on dark glass; the lemon accent (cursor, selection) comes from the CSS variable
const ANSI_COLOURS = {
    black: '#2b2b30',
    red: '#ff6b62',
    green: '#5fd97a',
    yellow: '#f5d76e',
    blue: '#6cb2ff',
    magenta: '#e58ad8',
    cyan: '#6fd6d0',
    white: '#d9d9de',
    brightBlack: '#77777f',
    brightRed: '#ff8f88',
    brightGreen: '#8be89f',
    brightYellow: '#ffe98f',
    brightBlue: '#9ccbff',
    brightMagenta: '#f0aee6',
    brightCyan: '#9be6e1',
    brightWhite: '#ffffff',
}

/**
 * A shell on the Mac, shown where the Mac's screen normally is. xterm.js
 * (fetched by the installer, loaded by plain script tags) draws it; one
 * WebSocket carries keystrokes up and output down. Typing does not go
 * through xterm: the app's own hidden field takes it (keys.js) and send()
 * gets the bytes. The shell ends with the connection, so use tmux inside it
 * for anything that should survive the phone going to sleep.
 */
export class TerminalView {
    constructor({ hostEl, noteEl, noteTextEl, startEl, url, onToast }) {
        this.hostEl = hostEl
        this.noteEl = noteEl
        this.noteTextEl = noteTextEl
        this.url = url
        // The plain shell; attach() points url at one of Lemon's sessions instead
        this.baseUrl = url
        this.onToast = onToast
        this.term = null
        // How many times the shell's text was laid out again, for tests: once per change of shape
        this.reflows = 0
        this.socket = null
        this.sessionName = ''
        this.startEl = startEl
        this.encoder = new TextEncoder()
        this.fontSize = Number(localStorage.getItem(FONT_SIZE_KEY)) || FONT_SIZE_PX
        startEl.addEventListener('click', () => this.connect())
    }

    /**
     * False when the installer could not fetch xterm.js.
     */
    isAvailable() {
        return Boolean(window.Terminal && window.FitAddon)
    }

    /**
     * Called whenever the terminal becomes visible: build it the first time,
     * reconnect if the shell is gone, and fit it to the space it now has.
     */
    show() {
        if (!this.isAvailable()) {
            this.showNote('The terminal files are missing on the Mac. Run install.sh again.', false)
            return
        }
        if (!this.term) {
            this.build()
        }
        if (!this.socket) {
            this.connect()
        }
        this.fit()
    }

    build() {
        // The app's own tokens (lemon.css), so the shell matches the rest of Lemon
        const tokens = getComputedStyle(document.documentElement)
        const accent = tokens.getPropertyValue('--lemon').trim()
        this.term = new window.Terminal({
            allowTransparency: true,
            cursorBlink: true,
            // xterm itself never has the focus (keys.js types), and its cursor should not look switched off
            cursorInactiveStyle: 'block',
            fontFamily: tokens.getPropertyValue('--mono').trim(),
            fontSize: this.fontSize,
            scrollback: SCROLLBACK_LINES,
            macOptionIsMeta: true,
            theme: {
                ...ANSI_COLOURS,
                background: 'rgba(0, 0, 0, 0)',
                foreground: '#f2f2f4',
                cursor: accent,
                cursorAccent: '#1c1a05',
                selectionBackground: `${accent}55`,
            },
        })
        this.fitAddon = new window.FitAddon.FitAddon()
        this.term.loadAddon(this.fitAddon)
        this.term.open(this.hostEl)
        // xterm's own field must never take the focus: the app's hidden field does the
        // typing (keys.js), and a tap on the shell that moved focus here first would
        // drop the iOS keyboard for a moment every time
        this.term.textarea.disabled = true
        this.term.onData((data) => this.send(data))
        this.term.onBinary((data) => this.sendFrame(FRAME_INPUT, Uint8Array.from(data, (ch) => ch.charCodeAt(0))))
        this.term.onResize((size) => {
            this.reflows += 1
            this.sendResize(size)
        })
        this.bindTouchScroll()
        new ResizeObserver(() => {
            clearTimeout(this.fitTimer)
            this.fitTimer = setTimeout(() => this.fit(), FIT_DEBOUNCE_MS)
        }).observe(this.hostEl)
    }

    /**
     * Scrolling with a finger. xterm scrolls its own scrollback, but a shell
     * inside tmux keeps its history in tmux, and tmux only scrolls for a
     * mouse wheel. So while the program inside listens to the mouse, a drag
     * is sent to it as wheel clicks; otherwise xterm handles the touch itself.
     */
    bindTouchScroll() {
        // Wheel clicks sent up and not yet taken back: how far the history is scrolled
        this.wheelsUp = 0
        this.scrollTravel = 0
        let lastY = null
        // Capture phase: ahead of xterm's own touch scrolling
        this.hostEl.addEventListener('touchstart', (e) => {
            lastY = e.touches.length === 1 ? e.touches[0].clientY : null
            this.scrollTravel = 0
        }, { capture: true, passive: true })
        this.hostEl.addEventListener('touchmove', (e) => {
            if (lastY === null || !this.isMouseWanted()) {
                return
            }
            e.preventDefault()
            e.stopPropagation()
            const touch = e.touches[0]
            this.scrollBy(touch.clientY - lastY, touch)
            lastY = touch.clientY
        }, { capture: true, passive: false })
    }

    /**
     * A second place to scroll from: the pad under Lemon's keyboard, where a
     * laptop has its trackpad. A finger dragged there moves the shell's
     * history as if it were dragged on the shell itself.
     */
    bindScrollPad(padEl) {
        let lastY = null
        padEl.addEventListener('pointerdown', (e) => {
            e.preventDefault()
            padEl.setPointerCapture(e.pointerId)
            lastY = e.clientY
            this.scrollTravel = 0
        })
        padEl.addEventListener('pointermove', (e) => {
            if (lastY === null || !this.term) {
                return
            }
            const box = this.hostEl.getBoundingClientRect()
            this.scrollBy(e.clientY - lastY, { clientX: box.left + box.width / 2, clientY: box.top + box.height / 2 })
            lastY = e.clientY
        })
        const stop = () => {
            lastY = null
        }
        padEl.addEventListener('pointerup', stop)
        padEl.addEventListener('pointercancel', stop)
    }

    /**
     * Is the program inside (tmux, vim) listening to the mouse, and so keeping its own history?
     */
    isMouseWanted() {
        return this.term.modes.mouseTrackingMode !== MOUSE_OFF
    }

    /**
     * Scroll by a finger's travel (px; down pulls older lines into view), `point`
     * being where on the shell the wheel turns: wheel clicks for a program
     * that listens to the mouse, xterm's own scrollback otherwise.
     */
    scrollBy(dy, point) {
        const isForProgram = this.isMouseWanted()
        const lineHeight = this.hostEl.clientHeight / this.term.rows
        const step = isForProgram ? lineHeight * LINES_PER_WHEEL : lineHeight
        this.scrollTravel += dy
        while (Math.abs(this.scrollTravel) >= step) {
            const isUp = this.scrollTravel > 0
            this.scrollTravel -= isUp ? step : -step
            if (isForProgram) {
                this.sendWheel(isUp, point)
            } else {
                this.term.scrollLines(isUp ? -1 : 1)
            }
        }
    }

    sendWheel(isUp, touch) {
        const box = this.hostEl.getBoundingClientRect()
        const col = Math.min(this.term.cols, Math.max(1, Math.ceil(((touch.clientX - box.left) / box.width) * this.term.cols)))
        const row = Math.min(this.term.rows, Math.max(1, Math.ceil(((touch.clientY - box.top) / box.height) * this.term.rows)))
        this.wheelsUp = Math.max(0, this.wheelsUp + (isUp ? 1 : -1))
        this.sendFrame(FRAME_INPUT, this.encoder.encode(`\x1b[<${isUp ? WHEEL_UP : WHEEL_DOWN};${col};${row}M`))
    }

    /**
     * Back to the newest line before anything is typed: tmux leaves its
     * history view when it is scrolled to the bottom, and keys typed while
     * it is still up there would be taken as its commands.
     */
    scrollToNewest() {
        const middle = { clientX: this.hostEl.getBoundingClientRect().left + 1, clientY: this.hostEl.getBoundingClientRect().top + 1 }
        while (this.wheelsUp > 0) {
            this.sendWheel(false, middle)
        }
    }

    fit() {
        // Fitting a hidden terminal would shrink it to nothing
        if (this.term && this.hostEl.clientWidth > 0 && this.hostEl.clientHeight > 0) {
            this.fitAddon.fit()
        }
    }

    /**
     * Point the terminal at a session, by its id (or back at the plain shell
     * with none). sessionName is what its notes call it.
     * Drops the current connection; show() reconnects to the new target.
     */
    attach(sessionId, sessionName = sessionId) {
        this.sessionName = sessionId ? sessionName : ''
        clearTimeout(this.reattachTimer)
        this.url = sessionId ? `${this.baseUrl}?session=${encodeURIComponent(sessionId)}` : this.baseUrl
        if (this.socket) {
            // Cleared first so the close handler doesn't report "The shell ended."
            const old = this.socket
            this.socket = null
            old.close()
        }
    }

    connect() {
        clearTimeout(this.reattachTimer)
        this.hideNote()
        this.term.reset()
        this.wheelsUp = 0
        const socket = new WebSocket(this.url)
        socket.binaryType = 'arraybuffer'
        socket.addEventListener('open', () => {
            this.sendResize({ cols: this.term.cols, rows: this.term.rows })
        })
        socket.addEventListener('message', (e) => this.term.write(new Uint8Array(e.data)))
        socket.addEventListener('close', (e) => {
            if (this.socket !== socket) {
                return
            }
            this.socket = null
            if (e.code === CLOSE_REFUSED) {
                this.showNote('Only the owner of this Mac can open a terminal.', true)
            } else if (!this.sessionName) {
                this.showNote('The shell ended.', true)
            } else if (e.code === CLOSE_NORMAL) {
                // tmux attach ended by itself: detached, or the session closed
                this.showNote(`Left ${this.sessionName}.`, true)
            } else if (e.code === CLOSE_SERVER_ERROR) {
                // e.g. the session was stopped: the server says why
                this.showNote(e.reason || `${this.sessionName} is not running.`, true)
            } else {
                this.showNote(`Reconnecting to ${this.sessionName}…`, true)
                // Only while the terminal is on screen; show() reconnects later otherwise
                this.reattachTimer = setTimeout(() => {
                    if (!this.socket && this.hostEl.clientWidth > 0) {
                        this.connect()
                    }
                }, REATTACH_DELAY_MS)
            }
        })
        this.socket = socket
    }

    showNote(text, canRestart) {
        this.startEl.textContent = this.sessionName ? 'Reconnect' : 'New shell'
        this.noteTextEl.textContent = text
        this.noteEl.classList.toggle('no-restart', !canRestart)
        this.noteEl.classList.remove('hidden')
    }

    hideNote() {
        this.noteEl.classList.add('hidden')
    }

    sendFrame(type, payload) {
        if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
            return
        }
        const frame = new Uint8Array(payload.length + 1)
        frame[0] = type
        frame.set(payload, 1)
        this.socket.send(frame)
    }

    /**
     * Send text to the shell as if typed.
     */
    send(text) {
        if (this.term) {
            this.scrollToNewest()
            this.term.scrollToBottom()
        }
        this.sendFrame(FRAME_INPUT, this.encoder.encode(text))
    }

    sendResize({ cols, rows }) {
        this.sendFrame(FRAME_RESIZE, this.encoder.encode(JSON.stringify({ cols, rows })))
    }

    usesApplicationCursor() {
        return Boolean(this.term && this.term.modes.applicationCursorKeysMode)
    }

    /**
     * Text size, a step at a time (+1 / -1); the shell gets the new rows and columns.
     */
    changeFontSize(step) {
        const size = Math.min(FONT_SIZE_MAX_PX, Math.max(FONT_SIZE_MIN_PX, this.fontSize + step))
        if (size === this.fontSize) {
            return
        }
        this.fontSize = size
        localStorage.setItem(FONT_SIZE_KEY, String(size))
        if (this.term) {
            this.term.options.fontSize = size
            this.fit()
        }
    }

    /**
     * What is on screen right now, as text (touch cannot select in xterm).
     */
    visibleText() {
        const buffer = this.term.buffer.active
        const lines = []
        for (let row = 0; row < this.term.rows; row += 1) {
            const line = buffer.getLine(buffer.viewportY + row)
            lines.push(line ? line.translateToString(true) : '')
        }
        return lines.join('\n').replace(/\n+$/, '')
    }

    /**
     * What the last command printed: the lines between the prompt it was
     * typed at and the prompt waiting now. Found by looking up for a line
     * that starts like the current prompt; null when there is no such line
     * (no prompt showing, a full-screen program, or it scrolled away).
     */
    lastOutput() {
        const buffer = this.term.buffer.active
        const cursorRow = buffer.baseY + buffer.cursorY
        const prompt = buffer.getLine(cursorRow).translateToString(true).slice(0, buffer.cursorX).trimEnd()
        if (!prompt) {
            return null
        }
        for (let row = cursorRow - 1; row >= 0; row -= 1) {
            if (buffer.getLine(row).translateToString(true).startsWith(prompt)) {
                const lines = []
                for (let out = row + 1; out < cursorRow; out += 1) {
                    lines.push(buffer.getLine(out).translateToString(true))
                }
                const text = lines.join('\n').trim()
                return text || null
            }
        }
        return null
    }

    /**
     * Copy the selection (mouse), else what the last command printed, else
     * everything visible (touch cannot select in xterm).
     */
    async copy() {
        if (!this.term) {
            return
        }
        let text = this.term.getSelection()
        let what = 'the selection'
        if (!text) {
            text = this.lastOutput()
            what = 'the last output'
        }
        if (!text) {
            text = this.visibleText()
            what = 'what is on screen'
        }
        try {
            await navigator.clipboard.writeText(text)
            this.onToast(`Copied ${what}`, 'ok')
        } catch (err) {
            console.error('[terminal] copy failed', err.message)
            this.onToast('Could not copy', 'bad')
        }
    }

    /**
     * Text as a paste: wrapped the way the running program asked for (bracketed paste).
     */
    pasteText(text) {
        if (this.term) {
            this.term.paste(text)
        }
    }

    async paste() {
        try {
            this.pasteText(await navigator.clipboard.readText())
        } catch (err) {
            console.error('[terminal] paste failed', err.message)
            this.onToast('Could not paste', 'bad')
        }
    }
}
