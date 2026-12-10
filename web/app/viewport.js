import { REPORT_URL } from './api.js'

// iOS re-measures its window by a pixel or two all the time: the phone has not changed shape for that
const JITTER_PX = 4
// A rotation or a fold arrives as several sizes, one after the other. They count once they have held still this long
const QUIET_MS = 200
// iOS changes outerWidth and outerHeight without saying so: while the sizes are moving, look this often
const POLL_MS = 50
// innerWidth and outerWidth turn at different moments. Past this long they are taken as they are, agreeing or not
const MAX_SETTLE_MS = 1800
// The page is shorter than the window by a status bar at most. A bigger gap is a page that
// has not turned yet (seen on the iPhone Duo: 282 px, for many seconds), never a cut to lay out around
const MAX_BAR_PX = 120
// A change this big is a rotation or a fold, worth covering; anything smaller is a bar coming or going
const BIG_CHANGE_PX = 48
// Lemon's own keyboard has real, full-size keys: fourteen and a half across, six rows. On a
// screen smaller than this (CSS px, either way) they would be too small to hit
const ROOMY_MIN_PX = 600
// A screen that counted as big enough stays so until it is clearly smaller: no flip-flop at the edge
const ROOMY_SLACK_PX = 24
// A window this close to square keeps the orientation it had
const TURN_RATIO = 1.08
// Mid-rotation iOS reports a visible height of 0, or a huge negative number
const MIN_VISIBLE_HEIGHT_PX = 120
// iOS keeps animating its keyboard after the event: look again at these moments
const KEYBOARD_FOLLOW_MS = [60, 250, 500, 900]
// How many of a settle's steps go into the report
const MAX_TRACE_STEPS = 16

/**
 * The phone's shape, decided once per real change: the single source of truth
 * for it. iOS reports a rotation or a fold late and in several steps (inner
 * and outer sizes turn separately, the visible height is garbage in between,
 * and bars come and go by a few px afterwards). Every one of those signals
 * ends up here; the app hears nothing until they have stopped, and then
 * once: onSettled({ hasChanged }). Until then onSettling({ size, isBig })
 * says the window is moving, so the app can cover itself.
 *
 * pose: { width, height } the real window, pageWidth the part of its width
 * that takes touches, cutY how much of its height lies under the page,
 * isLandscape, isRoomy (big enough for Lemon's keyboard). Published as
 * --appw/--apph and --cut-x/--cut-y: iOS lays its status panel beyond the
 * page (the folded iPhone Duo upright: a strip 84 wide), where the page is
 * painted but gets no touches, so only the sky shows there.
 *
 * The iOS keyboard is another matter and never a change of pose: it only
 * moves --vvh, the visible height, so the key strip sits right on top of it.
 */
export class Viewport {
    constructor({ appEl, build, onSettling, onSettled }) {
        this.appEl = appEl
        this.build = build
        this.onSettling = onSettling
        this.onSettled = onSettled
        this.vv = window.visualViewport
        this.lastReport = ''
        this.isSettling = false
        this.poseChanges = 0
        // The steps of the last settle, for the report: what this phone really sends
        this.trace = null
        this.pose = this.derive(this.read(), null)
        this.paint()
        this.bind()
    }

    bind() {
        const notice = () => this.notice()
        window.addEventListener('resize', notice)
        window.addEventListener('orientationchange', notice)
        if (this.vv) {
            this.vv.addEventListener('resize', notice)
            this.vv.addEventListener('scroll', () => this.followKeyboard())
        }
        // The document is bigger than iOS's layout box, so never let it scroll
        window.addEventListener('scroll', () => this.pin())
        this.followKeyboard()
    }

    /**
     * The window as iOS reports it this instant. iOS home-screen apps report
     * innerWidth/innerHeight short by the status panel; outerWidth/outerHeight
     * is the true window. isAgreed: the two describe the same window (mid-turn
     * one is still the old way up).
     */
    read() {
        const hasOuter = Boolean(navigator.standalone) && outerWidth > 0 && outerHeight > 0
        const width = hasOuter ? Math.max(innerWidth, outerWidth) : innerWidth
        const height = hasOuter ? Math.max(innerHeight, outerHeight) : innerHeight
        const gap = height - Math.min(innerHeight, height)
        const isBar = gap <= MAX_BAR_PX
        const isAgreed = !hasOuter || ((innerWidth > innerHeight) === (outerWidth > outerHeight) && innerWidth <= outerWidth + JITTER_PX && innerHeight <= outerHeight + JITTER_PX)
        return { width, height, pageWidth: Math.min(innerWidth, width), cutY: isBar ? gap : 0, isAgreed }
    }

    /**
     * Is this another shape than the pose? The cut at the bottom only counts
     * when it grows: iOS flips the page between the whole height and the
     * height less its status bar while nothing moves, and a control must
     * never be left where touches do not land, nor bounce back and forth.
     */
    differs(raw, pose) {
        return this.windowChange(raw, pose) > JITTER_PX || raw.cutY > pose.cutY + JITTER_PX
    }

    windowChange(raw, pose) {
        return Math.max(Math.abs(raw.width - pose.width), Math.abs(raw.height - pose.height), Math.abs(raw.pageWidth - pose.pageWidth))
    }

    /**
     * The pose for a window, judged once. Orientation and "big enough for
     * Lemon's keyboard" lean towards what they were, so a window near a threshold does not flip.
     */
    derive(raw, previous) {
        const ratio = raw.width / raw.height
        const wasLandscape = previous ? previous.isLandscape : ratio > 1
        const isLandscape = ratio > TURN_RATIO || (ratio >= 1 / TURN_RATIO && wasLandscape)
        const roomyMin = previous && previous.isRoomy ? ROOMY_MIN_PX - ROOMY_SLACK_PX : ROOMY_MIN_PX
        const isSameWindow = previous && this.windowChange(raw, previous) <= JITTER_PX
        return {
            width: raw.width,
            height: raw.height,
            pageWidth: raw.pageWidth,
            cutY: isSameWindow ? Math.max(raw.cutY, previous.cutY) : raw.cutY,
            isLandscape,
            isRoomy: Math.min(raw.pageWidth, raw.height) >= roomyMin,
        }
    }

    /**
     * Any sign that the window may have changed. The keyboard is followed at
     * once; a new shape starts a settle, and a settle under way looks for itself.
     */
    notice() {
        this.followKeyboard()
        if (this.isSettling) {
            return
        }
        const raw = this.read()
        if (!this.differs(raw, this.pose)) {
            return
        }
        this.isSettling = true
        this.startedAt = performance.now()
        this.trace = []
        this.last = null
        this.step(raw)
        this.poll = setInterval(() => this.step(this.read()), POLL_MS)
    }

    /**
     * One look at the window while it settles: done once it has held still,
     * with inner and outer agreeing (or after waiting long enough for that).
     */
    step(raw) {
        const now = performance.now()
        const sizes = [innerWidth, innerHeight, outerWidth, outerHeight]
        // A pixel or two of re-measuring along the way is not a step: it must not keep the app waiting
        if (!this.last || sizes.some((size, i) => Math.abs(size - this.last[i]) > JITTER_PX)) {
            this.last = sizes
            this.changedAt = now
            if (this.trace.length < MAX_TRACE_STEPS) {
                this.trace.push([Math.round(now - this.startedAt), ...sizes, this.vv ? Math.round(this.vv.height) : null])
            }
            this.onSettling({ size: { width: raw.width, height: raw.height }, isBig: this.windowChange(raw, this.pose) >= BIG_CHANGE_PX })
            return
        }
        const isQuiet = now - this.changedAt >= QUIET_MS
        if (isQuiet && (raw.isAgreed || now - this.startedAt >= MAX_SETTLE_MS)) {
            this.finish(raw)
        }
    }

    finish(raw) {
        clearInterval(this.poll)
        this.isSettling = false
        // The window may have come back to what it was: then nothing happened
        const hasChanged = this.differs(raw, this.pose)
        if (hasChanged) {
            this.pose = this.derive(raw, this.pose)
            this.poseChanges += 1
            this.paint()
        }
        this.followKeyboard()
        this.onSettled({ hasChanged })
    }

    paint() {
        const root = document.documentElement.style
        root.setProperty('--appw', `${this.pose.width}px`)
        root.setProperty('--apph', `${this.pose.height}px`)
        // The window beyond the page: shown, but iOS takes the touches there
        root.setProperty('--cut-x', `${this.pose.width - this.pose.pageWidth}px`)
        root.setProperty('--cut-y', `${this.pose.cutY}px`)
    }

    /**
     * The visible height: all of the window, or what the iOS keyboard leaves
     * of it. Left alone while the window settles, when iOS reports nonsense.
     */
    followKeyboard() {
        if (!this.vv || this.isSettling) {
            return
        }
        const height = Math.round(this.vv.height)
        if (height >= MIN_VISIBLE_HEIGHT_PX && height !== this.visibleHeight) {
            this.visibleHeight = height
            this.appEl.style.setProperty('--vvh', `${height}px`)
        }
        this.pin()
    }

    /**
     * iOS scrolls the page to reveal a focused field; keep it where it is.
     */
    pin() {
        if (window.scrollX || window.scrollY || (this.vv && (this.vv.offsetTop || this.vv.offsetLeft))) {
            window.scrollTo(0, 0)
        }
    }

    /**
     * The iOS keyboard was asked up or away: measure again while it animates.
     */
    watchKeyboard() {
        KEYBOARD_FOLLOW_MS.forEach((ms) => setTimeout(() => this.followKeyboard(), ms))
    }

    /**
     * The real window, as settled.
     */
    fullSize() {
        return { width: this.pose.width, height: this.pose.height }
    }

    /**
     * The part of the window that takes touches, which the views are laid
     * out in: the page's width, the window's height.
     */
    mainSize() {
        return { width: this.pose.pageWidth, height: this.pose.height }
    }

    /**
     * Send the sizes iOS reports to the Mac's log, so layout problems on the
     * phone can be diagnosed without screenshots. Sizes only, no content;
     * `extra` adds app state ({ kb, cursor }). `settle` is how the last
     * change of shape arrived: [ms, inner w, h, outer w, h, visible h] per
     * step. Skipped when nothing changed.
     */
    async report(extra) {
        const probe = document.createElement('div')
        probe.style.cssText = 'position:fixed;visibility:hidden;padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)'
        document.body.appendChild(probe)
        const cs = getComputedStyle(probe)
        const insets = [cs.paddingTop, cs.paddingRight, cs.paddingBottom, cs.paddingLeft].map(parseFloat)
        probe.remove()
        const vv = this.vv
        const body = JSON.stringify({
            build: this.build,
            inner: [innerWidth, innerHeight],
            outer: [outerWidth, outerHeight],
            doc: [document.documentElement.clientWidth, document.documentElement.clientHeight],
            screen: [screen.width, screen.height, screen.availWidth, screen.availHeight],
            vv: vv ? [Math.round(vv.width), Math.round(vv.height), Math.round(vv.offsetLeft), Math.round(vv.offsetTop)] : null,
            insets,
            dpr: devicePixelRatio,
            angle: screen.orientation ? screen.orientation.angle : null,
            standalone: navigator.standalone,
            pose: [this.pose.width, this.pose.height, this.pose.pageWidth, this.pose.cutY],
            settle: this.trace,
            ...extra,
        })
        if (body === this.lastReport) {
            return
        }
        this.lastReport = body
        try {
            await fetch(REPORT_URL, { method: 'POST', body })
        } catch (err) {
            console.error('[viewport] report failed', err.message)
        }
    }

    /**
     * The sizes in play, for the diagnostics in Settings: [[label, value]].
     */
    describe() {
        return [
            ['Page', `${innerWidth} × ${innerHeight}`],
            ['Window', `${outerWidth} × ${outerHeight}`],
            ['App height', String(Math.round(this.appEl.getBoundingClientRect().height))],
            ['Changes of shape', String(this.poseChanges)],
        ]
    }
}
