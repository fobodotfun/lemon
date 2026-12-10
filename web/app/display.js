// Several layout passes can follow one another in a frame or two: the Mac is asked once, after them
const SETTLE_MS = 60
// The Mac only changes its screen for a real change of shape: this share of either side
const MIN_CHANGE_SHARE = 0.04

/**
 * "Match my phone's shape": while this phone is looking at the Mac, the Mac's
 * screen takes the shape of its area here, so it shows edge to edge with
 * nothing cropped. The setting lives on the Mac (off unless switched on);
 * this tells the Mac the shape, again whenever it really changes. getArea()
 * returns the Mac's area as laid out now ({ width, height } in CSS px), or
 * null while it says nothing about the pose the phone is held in.
 * onReshape(area) says the Mac was just asked for another screen (it takes
 * seconds), onReshape(null) that it will not come.
 */
export class ShapeMatch {
    constructor({ api, getArea, onNote, onReshape }) {
        this.api = api
        this.getArea = getArea
        this.onNote = onNote
        this.onReshape = onReshape
        this.isOn = false
        this.sent = null
        this.timer = null
        this.isSending = false
        this.isDue = false
    }

    /**
     * What the Mac says of the setting: with every inbox reply and in the
     * answer to every change. A note comes when the Mac could not make the
     * display and switched the setting off itself.
     */
    update({ match, note }) {
        const wasOn = this.isOn
        this.isOn = match
        if (match && !wasOn) {
            this.forget()
            this.request()
        } else if (wasOn && !match) {
            this.onReshape(null)
            if (note) {
                this.onNote(note)
            }
        }
    }

    async setOn(isOn) {
        this.update(await this.api.setDisplayMatch(isOn))
    }

    /**
     * The layout was applied, perhaps several times in a row: look once it has stopped.
     */
    request() {
        clearTimeout(this.timer)
        this.timer = setTimeout(() => this.consider(), SETTLE_MS)
    }

    /**
     * The Mac may have gone back to its own screen since (it does when
     * nobody watches for a while): the next shape is sent even if it is the same.
     */
    forget() {
        this.sent = null
    }

    /**
     * The area is final right now (the phone's pose has settled and the app
     * is laid out): tell the Mac if it is really another shape than the one
     * it has. One request at a time; a change during one is looked at after it.
     */
    consider() {
        clearTimeout(this.timer)
        if (this.isSending) {
            this.isDue = true
            return
        }
        const area = this.isOn ? this.getArea() : null
        if (area && (!this.sent || this.isOtherShape(area, this.sent))) {
            this.send(area)
        }
    }

    isOtherShape(area, sent) {
        return Math.abs(area.width - sent.width) >= sent.width * MIN_CHANGE_SHARE || Math.abs(area.height - sent.height) >= sent.height * MIN_CHANGE_SHARE
    }

    async send(area) {
        this.isSending = true
        this.sent = area
        this.onReshape(area)
        try {
            this.update(await this.api.sendShape(area))
        } catch (err) {
            // Never in the way of the connection: the Mac just keeps the shape it has
            console.error('[display]', err.message)
            this.forget()
            this.onReshape(null)
        }
        this.isSending = false
        if (this.isDue) {
            this.isDue = false
            this.consider()
        }
    }
}

/**
 * The Mac's own word on its screen (server/screens.py): which display the
 * phone looks at, and the size Screen Sharing's framebuffer has when a
 * pointer position in it lands on the same spot of that display. The app
 * never takes that for granted: a session opened before the Mac's screen
 * changed (a monitor plugged in, another resolution, "Match my phone's
 * shape") keeps its old framebuffer, and every position sent through it
 * lands somewhere else. So each time the Mac says its displays changed
 * (follow) or its picture changes size the Mac is asked again, and a
 * session whose framebuffer is not the one it names is reported stale: getFramebuffer() returns the session's
 * { width, height } (or null), onStale() should open a new one. onMap()
 * follows every answer.
 */
export class MacScreen {
    constructor({ api, getFramebuffer, onStale, onMap }) {
        this.api = api
        this.getFramebuffer = getFramebuffer
        this.onStale = onStale
        this.onMap = onMap
        this.map = null
        this.isAsking = false
        this.shouldAskAgain = false
        this.reported = ''
        this.stamp = null
    }

    /**
     * With every inbox reply: the Mac's count of the changes to its displays.
     */
    follow(stamp) {
        if (stamp !== this.stamp) {
            this.stamp = stamp
            this.refresh()
        }
    }

    /**
     * Ask the Mac again, then check the session against the answer.
     */
    async refresh() {
        if (this.isAsking) {
            // The picture changed again while the Mac was answering: that answer may be old already
            this.shouldAskAgain = true
            return
        }
        this.isAsking = true
        try {
            this.map = await this.api.screen()
        } catch (err) {
            // The session still works as it did; the next change of the picture asks again
            console.error('[screen]', err.message)
        }
        this.isAsking = false
        if (this.shouldAskAgain) {
            this.shouldAskAgain = false
            this.refresh()
            return
        }
        this.onMap()
        this.check()
    }

    /**
     * Do the video (one display) and the session (the pointer) show the same
     * screen? Yes when the Mac's desktop is one display; with several side
     * by side the session is all of them. Null until the Mac has answered.
     */
    isOneScreen() {
        return this.map ? Boolean(this.map.framebuffer) : null
    }

    /**
     * A spot on the picture, as shares of its width and height, in points on
     * the Mac's desktop: where the Mac's own cursor should then be. Null
     * when the picture is not one display the Mac has told us of.
     */
    pointOf(u, v) {
        if (!this.isOneScreen() || !this.map.screen) {
            return null
        }
        const [x, y, width, height] = this.map.screen.bounds
        return { x: x + u * width, y: y + v * height }
    }

    /**
     * Nothing more to come: the Mac has answered, and the session (if there
     * is one) is of the screen it named.
     */
    isCurrent() {
        const wanted = this.map && this.map.framebuffer
        const fb = this.getFramebuffer()
        return !this.isAsking && (!wanted || !fb || (fb.width === wanted.width && fb.height === wanted.height))
    }

    /**
     * Is the session pointing at the screen the Mac has now? Each mismatch
     * is reported once: if a new session comes back the same, the Mac's
     * arrangement is one Lemon has no exact answer for, and asking again would loop.
     */
    check() {
        const wanted = this.map && this.map.framebuffer
        const fb = this.getFramebuffer()
        if (!fb || this.isCurrent()) {
            return
        }
        const mismatch = `${fb.width}x${fb.height} for ${wanted.width}x${wanted.height}`
        if (mismatch !== this.reported) {
            this.reported = mismatch
            console.error('[screen] the session is of another screen:', mismatch)
            this.onStale()
        }
    }
}
