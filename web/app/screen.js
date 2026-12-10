import { BUTTON } from './pointer.js'

const MIN_ZOOM = 1
const MAX_ZOOM = 6
// A zoom this small is an accident (a sloppy scroll), so snap back to fit
const SNAP_BACK_ZOOM = 1.12
// What still counts as a tap: this short, and the finger this still
export const TAP_MAX_MS = 250
export const TAP_SLOP_PX = 8
const LONG_PRESS_MS = 520
const FOLLOW_MARGIN_PX = 36
// A view that changes height by this much has a keyboard coming or going
const KEYBOARD_MIN_PX = 80
// Sub-pixel rounding: a Mac this close to the view's size counts as fitting
const FIT_EPSILON_PX = 0.5

/**
 * The Mac view: the Mac's picture, whatever its shape, laid into the view.
 * It fits (all of it shows, centred) or fills (it covers the view, the
 * overflow cropped); a pinch zooms further in from either. Drag to pan
 * whenever the Mac is bigger than the view, tap to click where you touch,
 * long-press to right-click. All of it is the size and offset of the canvas,
 * so a touch always maps straight back to a point on the Mac.
 */
export class ScreenView {
    constructor({ touchEl, stageEl, videoEl, pointer, onZoomChange, isFill, getScaleBox, onTap, onMacResize }) {
        this.touchEl = touchEl
        this.stageEl = stageEl
        // Shown instead of the canvas while the video stream is live; same geometry
        this.videoEl = videoEl
        this.pointer = pointer
        this.onZoomChange = onZoomChange
        // Fill = cover the whole view (crop the overflow, follow the cursor) instead of fit
        this.isFill = isFill
        // { width, height } to size the picture for instead of the view (a keyboard is over part of it), or null
        this.getScaleBox = getScaleBox
        // The base scale the picture was last laid out at
        this.fittedScale = null
        this.fittedHeight = 0
        this.onTap = onTap
        // Zoom on top of the fit or the fill: 1 = exactly that
        this.zoom = MIN_ZOOM
        this.tx = 0
        this.ty = 0
        this.isAutoFit = true
        this.touches = new Map()
        // Re-fit when the view box changes size (rotation, keyboard, layout)
        new ResizeObserver(() => this.refit()).observe(stageEl)
        // noVNC resets the canvas CSS size on its own resizes; put ours back
        this.canvasObserver = new ResizeObserver(() => {
            // refit: a Mac that changed resolution has another base scale
            this.refit()
            this.reportMacSize()
        })
        this.onMacResize = onMacResize
        this.macSize = ''
        this.watchedCanvas = null
        this.gesture = null
        this.longPressTimer = null

        // Safari's own pinch would zoom the whole page
        touchEl.addEventListener('gesturestart', (e) => e.preventDefault())
    }

    handleDown(e) {
        this.touches.set(e.pointerId, { x: e.clientX, y: e.clientY })
        clearTimeout(this.longPressTimer)

        if (this.touches.size === 1) {
            // Hover there right away so the Mac's cursor shape (arrow vs text
            // I-beam) is known by the time the finger lifts
            this.pointer.moveToClient(e.clientX, e.clientY)
            this.gesture = {
                kind: 'one',
                startX: e.clientX,
                startY: e.clientY,
                lastX: e.clientX,
                lastY: e.clientY,
                startT: e.timeStamp,
                hasMoved: false,
            }
            this.longPressTimer = setTimeout(() => {
                if (this.gesture && this.gesture.kind === 'one' && !this.gesture.hasMoved) {
                    this.gesture.kind = 'done'
                    if (this.pointer.moveToClient(e.clientX, e.clientY)) {
                        this.pointer.click(BUTTON.RIGHT)
                    }
                }
            }, LONG_PRESS_MS)
            return
        }

        if (this.touches.size === 2) {
            const [a, b] = [...this.touches.values()]
            this.gesture = {
                kind: 'pinch',
                startDist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
            }
            this.startZoom({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })
        }
    }

    handleMove(e) {
        const touch = this.touches.get(e.pointerId)
        if (!touch || !this.gesture) {
            return
        }
        touch.x = e.clientX
        touch.y = e.clientY
        const g = this.gesture

        if (g.kind === 'one') {
            if (Math.hypot(e.clientX - g.startX, e.clientY - g.startY) > TAP_SLOP_PX) {
                g.hasMoved = true
                clearTimeout(this.longPressTimer)
            }
            if (g.hasMoved && this.overflows()) {
                this.tx += e.clientX - g.lastX
                this.ty += e.clientY - g.lastY
                this.apply()
            }
            g.lastX = e.clientX
            g.lastY = e.clientY
            return
        }

        if (g.kind === 'pinch' && this.touches.size === 2) {
            const [a, b] = [...this.touches.values()]
            const dist = Math.hypot(a.x - b.x, a.y - b.y)
            this.zoomBy(dist / g.startDist, { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })
        }
    }

    handleUp(e, isCancel = false) {
        if (!this.touches.has(e.pointerId)) {
            return
        }
        this.touches.delete(e.pointerId)
        clearTimeout(this.longPressTimer)
        const g = this.gesture

        if (g && g.kind === 'one' && this.touches.size === 0) {
            const isTap = !isCancel && !g.hasMoved && e.timeStamp - g.startT < TAP_MAX_MS
            if (isTap && this.pointer.moveToClient(e.clientX, e.clientY)) {
                this.pointer.click(BUTTON.LEFT)
                this.onTap()
            }
        }
        if (g && g.kind === 'pinch') {
            this.endZoom()
            // Don't let the lifted pinch turn into a pan or a tap
            this.gesture = { kind: 'done' }
        }
        if (this.touches.size === 0) {
            this.gesture = null
        }
    }

    /**
     * Begin a zoom gesture anchored at a phone-screen point (fingers on the
     * Mac view, or the cursor when pinching on the trackpad).
     */
    startZoom(clientPoint) {
        const origin = this.localPoint(clientPoint)
        const s = this.effectiveScale()
        this.zoomGesture = {
            origin,
            startZoom: this.zoom,
            // Point of the Mac under the anchor, in framebuffer px
            anchorX: (origin.x - this.tx) / s,
            anchorY: (origin.y - this.ty) / s,
        }
    }

    /**
     * Zoom relative to where the gesture started; the anchor follows clientPoint if given.
     */
    zoomBy(factor, clientPoint = null) {
        const z = this.zoomGesture
        if (!z) {
            return
        }
        const origin = clientPoint ? this.localPoint(clientPoint) : z.origin
        this.isAutoFit = false
        this.zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, z.startZoom * factor))
        const s = this.effectiveScale()
        this.tx = origin.x - z.anchorX * s
        this.ty = origin.y - z.anchorY * s
        this.apply()
    }

    endZoom() {
        this.zoomGesture = null
        // Pinched all the way out (or two fingers only panned): back to auto-fit, so
        // rotations/resizes re-fit again. The pan stays where the fingers left it
        if (this.zoom <= SNAP_BACK_ZOOM) {
            this.resetZoom()
        }
    }

    isZoomed() {
        return this.zoom > SNAP_BACK_ZOOM
    }

    /**
     * Where a zoom started away from the Mac view (trackpad) should centre:
     * the cursor if it's on screen, else the middle of the view.
     */
    defaultAnchor() {
        const rect = this.stageEl.getBoundingClientRect()
        const pos = this.pointer.clientPosition()
        const isVisible = pos && pos.x >= rect.left && pos.x <= rect.right && pos.y >= rect.top && pos.y <= rect.bottom
        return isVisible ? pos : { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
    }

    localPoint(p) {
        const rect = this.stageEl.getBoundingClientRect()
        return { x: p.x - rect.left, y: p.y - rect.top }
    }

    canvas() {
        const canvas = this.stageEl.querySelector('.rfb canvas')
        if (canvas && canvas !== this.watchedCanvas) {
            // Each connection brings a new canvas
            this.canvasObserver.disconnect()
            this.canvasObserver.observe(canvas)
            this.watchedCanvas = canvas
        }
        return canvas && canvas.width ? canvas : null
    }

    /**
     * Tell the app when the Mac's own resolution changes (a monitor plugged
     * in, a new resolution picked), so the layout can follow its new shape.
     */
    reportMacSize() {
        const canvas = this.canvas()
        const size = canvas ? `${canvas.width}x${canvas.height}` : ''
        if (size && size !== this.macSize) {
            this.macSize = size
            this.onMacResize()
        }
    }

    /**
     * Scale that fits the whole Mac in the view, or (Fill) the smallest one
     * that covers it. The canvas bitmap is always full framebuffer size
     * (scaleViewport off); we set its CSS size to the zoomed size so Safari
     * resamples the real pixels at every zoom level.
     */
    baseScale() {
        const canvas = this.canvas()
        if (!canvas) {
            return 1
        }
        const box = this.getScaleBox() || { width: this.stageEl.offsetWidth, height: this.stageEl.offsetHeight }
        const scaleX = box.width / canvas.width
        const scaleY = box.height / canvas.height
        return this.isFill() ? Math.max(scaleX, scaleY) : Math.min(scaleX, scaleY)
    }

    effectiveScale() {
        return this.baseScale() * this.zoom
    }

    /**
     * Is the Mac bigger than the view right now (Fill, or zoomed in), so there is something to pan?
     */
    overflows() {
        const canvas = this.canvas()
        if (!canvas) {
            return false
        }
        const s = this.effectiveScale()
        return canvas.width * s > this.stageEl.offsetWidth + FIT_EPSILON_PX || canvas.height * s > this.stageEl.offsetHeight + FIT_EPSILON_PX
    }

    /**
     * Along each axis: centre the Mac when it is smaller than the view (under
     * a keyboard: where it sits without one, as long as all of it shows),
     * otherwise never show empty space past its edges.
     */
    clamp() {
        const canvas = this.canvas()
        if (!canvas) {
            this.tx = 0
            this.ty = 0
            return
        }
        const s = this.effectiveScale()
        const view = { width: this.stageEl.offsetWidth, height: this.stageEl.offsetHeight }
        // Where the picture is centred: the view, or the bigger box it is sized for while a keyboard covers part of that
        const rest = this.getScaleBox() || view
        const fitAxis = (t, size, viewSize, restSize) => {
            const scaled = size * s
            if (scaled <= viewSize + FIT_EPSILON_PX) {
                // Where it sits without the keyboard, moved up only if its lower edge would be covered.
                // Whole pixels: half a pixel of offset would blur the entire picture
                return Math.round(Math.max(0, Math.min((restSize - scaled) / 2, viewSize - scaled)))
            }
            return Math.min(0, Math.max(viewSize - scaled, t))
        }
        this.tx = fitAxis(this.tx, canvas.width, view.width, rest.width)
        this.ty = fitAxis(this.ty, canvas.height, view.height, rest.height)
    }

    apply() {
        this.clamp()
        const canvas = this.canvas()
        if (canvas) {
            // Size, not a scale transform: a scaled layer gets rasterized once and
            // stretched (jagged when shrunk, blurry when zoomed)
            const s = this.effectiveScale()
            const width = `${canvas.width * s}px`
            const height = `${canvas.height * s}px`
            if (canvas.style.width !== width) {
                canvas.style.width = width
            }
            if (canvas.style.height !== height) {
                canvas.style.height = height
            }
            canvas.style.transform = `translate3d(${this.tx}px, ${this.ty}px, 0)`
            this.videoEl.style.width = width
            this.videoEl.style.height = height
            this.videoEl.style.transform = canvas.style.transform
        }
        this.pointer.render()
        this.onZoomChange(this.isZoomed())
    }

    /**
     * Re-fit after the view changes size; keeps a manual pinch zoom if there
     * is one. A view that changed size around a picture that did not (a
     * keyboard came or went) leaves the picture where it is, and
     * only pans it enough to keep the cursor in sight.
     */
    refit() {
        const scale = this.baseScale()
        if (this.isAutoFit && scale !== this.fittedScale) {
            this.zoom = MIN_ZOOM
            this.centerOnPointer()
        }
        this.fittedScale = scale
        this.apply()
        // Only for a real change of the view (a keyboard): a bar coming or going must not pull a panned picture back
        const height = this.stageEl.offsetHeight
        const isBigChange = Math.abs(height - this.fittedHeight) >= KEYBOARD_MIN_PX
        this.fittedHeight = height
        if (isBigChange && this.pointer.hasPosition) {
            this.follow(this.pointer.clientPosition())
        }
    }

    /**
     * When the Mac overflows the view (Fill), start with the cursor in
     * the middle instead of showing the left/top edge.
     */
    centerOnPointer() {
        const canvas = this.canvas()
        if (!canvas) {
            return
        }
        const s = this.effectiveScale()
        const x = this.pointer.hasPosition ? this.pointer.x : canvas.width / 2
        const y = this.pointer.hasPosition ? this.pointer.y : canvas.height / 2
        this.tx = this.stageEl.offsetWidth / 2 - x * s
        this.ty = this.stageEl.offsetHeight / 2 - y * s
    }

    resetZoom() {
        this.isAutoFit = true
        this.zoom = MIN_ZOOM
        this.apply()
    }

    /**
     * When the Mac is bigger than the view (zoomed, or Fill), pan so the
     * trackpad-driven cursor never leaves the view.
     */
    follow(pos) {
        if (!pos || !this.overflows()) {
            return
        }
        const rect = this.stageEl.getBoundingClientRect()
        const right = rect.right - FOLLOW_MARGIN_PX
        let dx = 0
        let dy = 0
        if (pos.x < rect.left + FOLLOW_MARGIN_PX) {
            dx = rect.left + FOLLOW_MARGIN_PX - pos.x
        } else if (pos.x > right) {
            dx = right - pos.x
        }
        if (pos.y < rect.top + FOLLOW_MARGIN_PX) {
            dy = rect.top + FOLLOW_MARGIN_PX - pos.y
        } else if (pos.y > rect.bottom - FOLLOW_MARGIN_PX) {
            dy = rect.bottom - FOLLOW_MARGIN_PX - pos.y
        }
        if (dx || dy) {
            this.tx += dx
            this.ty += dy
            this.apply()
        }
    }
}
