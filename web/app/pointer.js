export const BUTTON = {
    LEFT: 1,
    MIDDLE: 2,
    RIGHT: 4,
    WHEEL_UP: 8,
    WHEEL_DOWN: 16,
    WHEEL_LEFT: 32,
    WHEEL_RIGHT: 64,
}

const CLICK_GAP_MS = 30
// A pointer that has not moved for this long has come to rest
const REST_MS = 150

/**
 * The single source of truth for the remote pointer: position in framebuffer
 * pixels, held buttons, and the on-screen cursor we draw over the canvas.
 * Trackpad and direct screen taps both drive it.
 */
export class Pointer {
    constructor({ session, cursorEl, screenEl, onMove, onSend }) {
        this.session = session
        this.cursorEl = cursorEl
        this.screenEl = screenEl
        this.onMove = onMove
        // After every position or button sent to the Mac
        this.onSend = onSend
        this.x = 0
        this.y = 0
        this.mask = 0
        this.hasPosition = false
        // The framebuffer the position was last sent in: { width, height }
        this.fbSize = null
        this.frame = 0
    }

    reset() {
        const fb = this.session.framebufferSize()
        if (!fb) {
            return
        }
        if (!this.hasPosition) {
            this.x = Math.round(fb.width / 2)
            this.y = Math.round(fb.height / 2)
            this.hasPosition = true
        } else if (this.fbSize && (this.fbSize.width !== fb.width || this.fbSize.height !== fb.height)) {
            // The Mac's screen changed size under the pointer: it stays on the same spot of the picture
            this.x = (this.x / this.fbSize.width) * fb.width
            this.y = (this.y / this.fbSize.height) * fb.height
        }
        this.fbSize = { width: fb.width, height: fb.height }
        this.clamp(fb)
        this.send()
        this.render()
    }

    clamp(fb) {
        this.x = Math.max(0, Math.min(fb.width - 1, this.x))
        this.y = Math.max(0, Math.min(fb.height - 1, this.y))
    }

    moveBy(dx, dy) {
        const fb = this.session.framebufferSize()
        if (!fb) {
            return
        }
        this.x += dx
        this.y += dy
        this.clamp(fb)
        this.hasPosition = true
        this.send()
        this.scheduleRender(true)
    }

    moveTo(x, y) {
        const fb = this.session.framebufferSize()
        if (!fb) {
            return
        }
        this.x = x
        this.y = y
        this.clamp(fb)
        this.hasPosition = true
        this.send()
        this.scheduleRender(false)
    }

    /**
     * Move to a point on the phone screen (client px), if it lands on the Mac.
     */
    moveToClient(clientX, clientY) {
        const fb = this.session.framebufferSize()
        if (!fb) {
            return false
        }
        const rect = fb.canvas.getBoundingClientRect()
        if (clientX < rect.left || clientX > rect.right || clientY < rect.top || clientY > rect.bottom) {
            return false
        }
        this.moveTo(
            ((clientX - rect.left) / rect.width) * fb.width,
            ((clientY - rect.top) / rect.height) * fb.height
        )
        return true
    }

    down(button) {
        this.mask |= button
        this.send()
        this.paintPressed()
    }

    up(button) {
        this.mask &= ~button
        this.send()
        this.paintPressed()
    }

    paintPressed() {
        this.cursorEl.classList.toggle('pressed', Boolean(this.mask & BUTTON.LEFT))
    }

    click(button = BUTTON.LEFT) {
        this.down(button)
        setTimeout(() => this.up(button), CLICK_GAP_MS)
    }

    /**
     * One wheel notch. VNC has no smooth scrolling: each press+release is a step.
     */
    wheel(button) {
        this.session.sendPointer(Math.round(this.x), Math.round(this.y), this.mask | button)
        this.session.sendPointer(Math.round(this.x), Math.round(this.y), this.mask)
    }

    releaseAll() {
        if (this.mask) {
            this.mask = 0
            this.send()
        }
        this.paintPressed()
    }

    send() {
        this.session.sendPointer(Math.round(this.x), Math.round(this.y), this.mask)
        this.onSend()
    }

    scheduleRender(shouldFollow) {
        if (shouldFollow) {
            this.shouldFollow = true
        }
        if (this.frame) {
            return
        }
        this.frame = requestAnimationFrame(() => {
            this.frame = 0
            this.render()
            if (this.shouldFollow) {
                this.shouldFollow = false
                this.onMove(this.clientPosition())
            }
        })
    }

    clientPosition() {
        const fb = this.session.framebufferSize()
        if (!fb) {
            return null
        }
        const rect = fb.canvas.getBoundingClientRect()
        return {
            x: rect.left + (this.x / fb.width) * rect.width,
            y: rect.top + (this.y / fb.height) * rect.height,
        }
    }

    render() {
        const pos = this.clientPosition()
        if (!pos || !this.hasPosition) {
            this.cursorEl.classList.remove('visible')
            return
        }
        const host = this.screenEl.getBoundingClientRect()
        this.cursorEl.style.transform = `translate3d(${pos.x - host.left}px, ${pos.y - host.top}px, 0)`
        this.cursorEl.classList.add('visible')
    }
}

/**
 * `lemon doctor --pointer` on the Mac: for as long as the Mac asks (seconds
 * left, with every inbox reply), tell it where the pointer is each time it
 * comes to rest, so it can put that beside its real cursor. getReport()
 * returns what to say ({ x, y } in points on the Mac's desktop, and what was
 * sent), or null when there is nothing exact to say. Nothing is sent, and
 * no timer runs, outside a check.
 */
export class PointerCheck {
    constructor({ api, getReport }) {
        this.api = api
        this.getReport = getReport
        this.until = 0
        this.timer = null
    }

    setSecondsLeft(seconds) {
        this.until = seconds ? performance.now() + seconds * 1000 : 0
    }

    /**
     * The pointer was just sent to the Mac.
     */
    note() {
        if (performance.now() >= this.until) {
            return
        }
        clearTimeout(this.timer)
        this.timer = setTimeout(() => this.report(), REST_MS)
    }

    async report() {
        const report = this.getReport()
        if (!report) {
            return
        }
        try {
            await this.api.reportPointer(report)
        } catch (err) {
            // A check on the Mac reads nothing for this spot; the next rest reports again
            console.error('[pointer]', err.message)
        }
    }
}
