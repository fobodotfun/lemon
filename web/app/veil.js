// The copy of the Mac's picture under the veil is blurred anyway: this many px on its longer side is plenty
const FRAME_PX = 320
// The sharp copy, shown as it is while the Mac changes its screen: plenty for a phone, little to copy
const SHARP_PX = 2048
// A wait this long deserves a word; a shorter one is better left silent
const SLOW_MS = 1500
// Up for at least this long, so a quick change reads as one soft blink and not as a flash
const MIN_SHOWN_MS = 260

/**
 * What the app shows instead of shuffling: while the phone changes shape
 * (and, with "Match my phone's shape", while the Mac changes its own), the
 * last picture of the Mac, blurred and dimmed, with a small waiting mark.
 * The app lays itself out underneath, once, and the veil lifts. It covers the
 * real window, which mid-turn is not the one the app is laid out in, so the
 * app tells it the size: show({ source, size, isNight }), place(size).
 * `source` is the element showing the Mac (or null: a plain veil, dark with
 * isNight); `shown` and `hidden` count, for tests. While only the Mac changes
 * (isSharp) its picture stays as it was, sharp and fitted whole into the
 * window: the phone has its new shape at once and the Mac's new screen replaces it.
 */
export class Veil {
    constructor({ el, frameEl }) {
        this.el = el
        this.frameEl = frameEl
        this.isShown = false
        this.shown = 0
        this.hidden = 0
    }

    show({ source, size, isNight, isSharp = false }) {
        clearTimeout(this.hideTimer)
        this.place(size)
        if (this.isShown) {
            // Up already for the turn, blurred: the Mac's change that follows shows the picture sharp
            if (isSharp && !this.el.classList.contains('sharp')) {
                const hasFrame = this.copy(source, SHARP_PX)
                this.el.classList.toggle('has-frame', hasFrame)
                this.el.classList.toggle('sharp', hasFrame)
            }
            return
        }
        this.isShown = true
        this.shown += 1
        this.shownAt = performance.now()
        const hasFrame = this.copy(source, isSharp ? SHARP_PX : FRAME_PX)
        this.el.classList.toggle('has-frame', hasFrame)
        this.el.classList.toggle('sharp', isSharp && hasFrame)
        this.el.classList.toggle('night', isNight && !hasFrame)
        this.el.classList.add('show')
        this.slowTimer = setTimeout(() => this.el.classList.add('slow'), SLOW_MS)
    }

    /**
     * Follow the real window: { width, height } in CSS px.
     */
    place({ width, height }) {
        this.el.style.setProperty('--veil-w', `${width}px`)
        this.el.style.setProperty('--veil-h', `${height}px`)
    }

    /**
     * Keep the Mac's last frame, at most maxPx on its longer side. False when there is none to keep.
     */
    copy(source, maxPx) {
        if (!source || !source.width || !source.height) {
            return false
        }
        const scale = Math.min(1, maxPx / Math.max(source.width, source.height))
        this.frameEl.width = Math.round(source.width * scale)
        this.frameEl.height = Math.round(source.height * scale)
        this.frameEl.getContext('2d').drawImage(source, 0, 0, this.frameEl.width, this.frameEl.height)
        return true
    }

    hide() {
        if (!this.isShown) {
            return
        }
        clearTimeout(this.hideTimer)
        const wait = Math.max(0, MIN_SHOWN_MS - (performance.now() - this.shownAt))
        this.hideTimer = setTimeout(() => {
            this.isShown = false
            this.hidden += 1
            clearTimeout(this.slowTimer)
            this.el.classList.remove('show', 'slow', 'sharp')
        }, wait)
    }
}
