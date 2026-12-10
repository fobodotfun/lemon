import { replayClass } from './dom.js'
import { BUTTON } from './pointer.js'

const TAP_MAX_MS = 220
const TAP_SLOP_PX = 7
const TAP_DRAG_WINDOW_MS = 280
const TWO_TAP_MAX_MS = 300
// Finger travel per wheel notch. VNC only has notches, so smaller = finer scrolling
const SCROLL_STEP_PX = 9
// A scroll sticks to one axis unless the other clearly dominates (stops diagonal jitter)
const AXIS_LOCK_RATIO = 1.6
// Momentum after the fingers lift, like a real trackpad
const MOMENTUM_MIN_SPEED = 0.5
const MOMENTUM_FRICTION_PER_MS = 0.007
const MOMENTUM_MAX_MS = 800
// Momentum ends once it has slowed to this share of the speed that starts it
const MOMENTUM_STOP_SHARE = 0.25
const VELOCITY_SMOOTHING = 0.35
// Fingers spreading/closing by this much (more than they slide) = pinch, not scroll
const PINCH_SLOP_PX = 34
// ...and the spread must clearly beat the slide, or sloppy scrolling turns into zooming
const PINCH_OVER_SLIDE = 1.5
// Three or more fingers moving this far together = a swipe gesture
const SWIPE_PX = 50
const MULTI_TAP_MAX_MS = 300
// Pointer acceleration: faster finger = more travel per pixel, up to ACCEL_MAX
const ACCEL_BASE = 0.45
const ACCEL_GAIN = 0.55
const ACCEL_MAX = 3
// Finger speed (px/ms) that counts as one unit of acceleration
const ACCEL_SPEED_UNIT = 1.2
// Before the first picture there is no Mac width yet; assume a common one
const FALLBACK_MAC_WIDTH = 1920
// Never divide by a pad narrower than this (a layout mid-change)
const MIN_PAD_WIDTH = 200

/**
 * Laptop-style trackpad: drag moves, tap clicks, tap-then-drag drags,
 * two-finger tap right-clicks, two-finger drag scrolls, pinch zooms the Mac
 * view. Once zoomed, two fingers move and zoom the view like a map.
 * Three or four fingers: swipe for Mission Control / App Exposé / switching
 * desktops, tap for a middle click.
 */
export class Trackpad {
    constructor({ el, pointer, session, rippleEl, getSettings, zoom, onTap, onSwipe }) {
        this.el = el
        this.pointer = pointer
        this.session = session
        this.rippleEl = rippleEl
        this.getSettings = getSettings
        this.zoom = zoom
        this.onTap = onTap
        this.onSwipe = onSwipe
        this.touches = new Map()
        this.gesture = null
        this.lastTapAt = 0
        this.momentumFrame = 0
    }

    handleDown(e) {
        this.stopMomentum()
        this.touches.set(e.pointerId, { x: e.clientX, y: e.clientY, t: e.timeStamp })
        this.el.classList.add('active')
        this.moveGlow(e)

        if (this.touches.size === 1) {
            const isTapDrag = e.timeStamp - this.lastTapAt < TAP_DRAG_WINDOW_MS
            this.gesture = {
                kind: 'one',
                startX: e.clientX,
                startY: e.clientY,
                lastX: e.clientX,
                lastY: e.clientY,
                lastT: e.timeStamp,
                startT: e.timeStamp,
                hasMoved: false,
                isDragging: isTapDrag,
            }
            if (isTapDrag) {
                this.pointer.down(BUTTON.LEFT)
            }
            return
        }

        if (this.touches.size === 2) {
            if (this.gesture && this.gesture.isDragging) {
                this.pointer.up(BUTTON.LEFT)
            }
            const mid = this.midpoint()
            this.gesture = {
                kind: 'two',
                mode: null,
                startT: e.timeStamp,
                startX: mid.x,
                startY: mid.y,
                startDist: Math.max(1, this.spread()),
                lastX: mid.x,
                lastY: mid.y,
                lastT: e.timeStamp,
                accX: 0,
                accY: 0,
                velX: 0,
                velY: 0,
                axis: null,
                hasMoved: false,
            }
            if (this.zoom.isZoomed()) {
                // Zoomed in: two fingers drive the view (pan + pinch), not the Mac's scroll
                this.gesture.mode = 'view'
                this.gesture.anchor = this.zoom.defaultAnchor()
                this.zoom.startZoom(this.gesture.anchor)
            }
            return
        }

        // Three or more fingers: drop whatever two fingers were doing and track a swipe
        if (this.gesture && (this.gesture.mode === 'view' || this.gesture.mode === 'pinch')) {
            this.zoom.endZoom()
        }
        const mid = this.midpoint()
        this.gesture = {
            kind: 'multi',
            startT: e.timeStamp,
            startX: mid.x,
            startY: mid.y,
            hasMoved: false,
            hasFired: false,
            isLifting: false,
        }
    }

    handleMove(e) {
        const touch = this.touches.get(e.pointerId)
        if (!touch || !this.gesture) {
            return
        }
        touch.x = e.clientX
        touch.y = e.clientY
        this.moveGlow(e)
        const g = this.gesture

        if (g.kind === 'one') {
            const dx = e.clientX - g.lastX
            const dy = e.clientY - g.lastY
            const dt = Math.max(1, e.timeStamp - g.lastT)
            g.lastX = e.clientX
            g.lastY = e.clientY
            g.lastT = e.timeStamp
            if (Math.hypot(e.clientX - g.startX, e.clientY - g.startY) > TAP_SLOP_PX) {
                g.hasMoved = true
            }
            const speed = Math.hypot(dx, dy) / dt
            const gain = this.gain() * (ACCEL_BASE + ACCEL_GAIN * Math.min(speed / ACCEL_SPEED_UNIT, ACCEL_MAX))
            this.pointer.moveBy(dx * gain, dy * gain)
            return
        }

        if (g.kind === 'multi') {
            this.trackSwipe(g)
            return
        }

        if (g.kind === 'two' && this.touches.size === 2) {
            const mid = this.midpoint()
            const spreadDelta = Math.abs(this.spread() - g.startDist)
            const slide = Math.hypot(mid.x - g.startX, mid.y - g.startY)
            if (g.mode === 'view') {
                if (spreadDelta > TAP_SLOP_PX || slide > TAP_SLOP_PX) {
                    g.hasMoved = true
                }
                this.zoom.zoomBy(this.spread() / g.startDist, {
                    x: g.anchor.x + mid.x - g.startX,
                    y: g.anchor.y + mid.y - g.startY,
                })
                return
            }
            if (!g.mode && spreadDelta > PINCH_SLOP_PX && spreadDelta > slide * PINCH_OVER_SLIDE) {
                g.mode = 'pinch'
                g.hasMoved = true
                // Measure from here so the zoom doesn't jump by the slop distance
                g.startDist = Math.max(1, this.spread())
                this.zoom.startZoom(this.zoom.defaultAnchor())
            } else if (!g.mode && slide > TAP_SLOP_PX) {
                g.mode = 'scroll'
            }
            if (g.mode === 'pinch') {
                this.zoom.zoomBy(this.spread() / g.startDist)
                return
            }
            const dt = Math.max(1, e.timeStamp - g.lastT)
            const dx = mid.x - g.lastX
            const dy = mid.y - g.lastY
            g.lastX = mid.x
            g.lastY = mid.y
            g.lastT = e.timeStamp
            if (slide > TAP_SLOP_PX) {
                g.hasMoved = true
            }
            if (g.mode !== 'scroll') {
                return
            }
            // Smoothed finger speed, for the momentum after release
            g.velX += (dx / dt - g.velX) * VELOCITY_SMOOTHING
            g.velY += (dy / dt - g.velY) * VELOCITY_SMOOTHING
            this.scrollBy(g, dx, dy)
        }
    }

    /**
     * Turn finger travel into wheel notches, locked to the dominant axis.
     * Fingers up = page moves up = wheel down, like a Mac trackpad.
     */
    scrollBy(g, dx, dy) {
        const sign = this.getSettings().isReverseScroll ? -1 : 1
        if (!g.axis) {
            const travelX = Math.abs(g.lastX - g.startX)
            const travelY = Math.abs(g.lastY - g.startY)
            g.axis = travelX > travelY * AXIS_LOCK_RATIO ? 'x' : 'y'
        }
        if (g.axis === 'y') {
            g.accY = this.sendNotches(g.accY + dy * sign, BUTTON.WHEEL_DOWN, BUTTON.WHEEL_UP)
        } else {
            g.accX = this.sendNotches(g.accX + dx * sign, BUTTON.WHEEL_RIGHT, BUTTON.WHEEL_LEFT)
        }
    }

    /**
     * Spend accumulated travel on whole wheel notches; returns what is left over.
     */
    sendNotches(travel, negativeButton, positiveButton) {
        let left = travel
        while (left <= -SCROLL_STEP_PX) {
            this.pointer.wheel(negativeButton)
            left += SCROLL_STEP_PX
        }
        while (left >= SCROLL_STEP_PX) {
            this.pointer.wheel(positiveButton)
            left -= SCROLL_STEP_PX
        }
        return left
    }

    /**
     * Keep scrolling after a flick, slowing down with friction. Any new touch stops it.
     */
    startMomentum(g) {
        const speed = g.axis === 'x' ? Math.abs(g.velX) : Math.abs(g.velY)
        if (g.mode !== 'scroll' || speed < MOMENTUM_MIN_SPEED) {
            return
        }
        const startedAt = performance.now()
        let last = startedAt
        const step = (now) => {
            const dt = now - last
            last = now
            const decay = Math.exp(-MOMENTUM_FRICTION_PER_MS * dt)
            g.velX *= decay
            g.velY *= decay
            const current = g.axis === 'x' ? Math.abs(g.velX) : Math.abs(g.velY)
            if (current < MOMENTUM_MIN_SPEED * MOMENTUM_STOP_SHARE || now - startedAt > MOMENTUM_MAX_MS) {
                this.momentumFrame = 0
                return
            }
            this.scrollBy(g, g.velX * dt, g.velY * dt)
            this.momentumFrame = requestAnimationFrame(step)
        }
        this.momentumFrame = requestAnimationFrame(step)
    }

    stopMomentum() {
        if (this.momentumFrame) {
            cancelAnimationFrame(this.momentumFrame)
            this.momentumFrame = 0
        }
    }

    handleUp(e, isCancel = false) {
        if (!this.touches.has(e.pointerId)) {
            return
        }
        this.touches.delete(e.pointerId)
        const g = this.gesture

        if (g && g.kind === 'one' && this.touches.size === 0) {
            const isTap = !isCancel && !g.hasMoved && e.timeStamp - g.startT < TAP_MAX_MS
            if (g.isDragging) {
                this.pointer.up(BUTTON.LEFT)
                // Tap-drag that didn't move is the second half of a double click
                this.lastTapAt = 0
            } else if (isTap) {
                this.pointer.click(BUTTON.LEFT)
                this.lastTapAt = e.timeStamp
                this.ripple(e.clientX, e.clientY)
                this.onTap()
            }
        }

        if (g && g.kind === 'two' && this.touches.size <= 1) {
            if (g.mode === 'pinch' || g.mode === 'view') {
                this.zoom.endZoom()
            }
            if (!isCancel) {
                this.startMomentum(g)
            }
            if (!isCancel && !g.hasMoved && e.timeStamp - g.startT < TWO_TAP_MAX_MS) {
                this.pointer.click(BUTTON.RIGHT)
                this.ripple(e.clientX, e.clientY)
            }
            // Ignore the remaining finger until everything lifts
            this.gesture = { kind: 'done' }
        }

        if (g && g.kind === 'multi') {
            // Once a finger lifts, the remaining ones must not start a new swipe
            g.isLifting = true
            const isTap = !isCancel && !g.hasMoved && !g.hasFired && e.timeStamp - g.startT < MULTI_TAP_MAX_MS
            if (isTap && this.touches.size === 0) {
                this.pointer.click(BUTTON.MIDDLE)
                this.ripple(e.clientX, e.clientY)
            }
        }

        if (this.touches.size === 0) {
            this.gesture = null
            this.el.classList.remove('active')
        }
    }

    moveGlow(e) {
        const rect = this.el.getBoundingClientRect()
        this.el.style.setProperty('--gx', `${e.clientX - rect.left}px`)
        this.el.style.setProperty('--gy', `${e.clientY - rect.top}px`)
    }

    /**
     * One swipe per gesture: fires as soon as the fingers have clearly gone
     * one way, like the Mac's own trackpad gestures.
     */
    trackSwipe(g) {
        if (g.isLifting || g.hasFired) {
            return
        }
        const mid = this.midpoint()
        const dx = mid.x - g.startX
        const dy = mid.y - g.startY
        if (Math.abs(dx) > TAP_SLOP_PX || Math.abs(dy) > TAP_SLOP_PX) {
            g.hasMoved = true
        }
        if (Math.max(Math.abs(dx), Math.abs(dy)) < SWIPE_PX) {
            return
        }
        g.hasFired = true
        const isHorizontal = Math.abs(dx) > Math.abs(dy)
        const direction = isHorizontal ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up')
        this.onSwipe(direction)
    }

    spread() {
        const [a, b] = [...this.touches.values()]
        return a && b ? Math.hypot(a.x - b.x, a.y - b.y) : 0
    }

    midpoint() {
        let x = 0
        let y = 0
        for (const t of this.touches.values()) {
            x += t.x
            y += t.y
        }
        return { x: x / this.touches.size, y: y / this.touches.size }
    }

    gain() {
        const fb = this.session.framebufferSize()
        const width = fb ? fb.width : FALLBACK_MAC_WIDTH
        // Map one pad width to roughly one screen width at medium speed
        return (width / Math.max(MIN_PAD_WIDTH, this.el.clientWidth)) * this.getSettings().pointerSpeed
    }

    ripple(clientX, clientY) {
        const rect = this.el.getBoundingClientRect()
        const r = this.rippleEl
        r.style.left = `${clientX - rect.left}px`
        r.style.top = `${clientY - rect.top}px`
        replayClass(r, 'go')
    }
}
