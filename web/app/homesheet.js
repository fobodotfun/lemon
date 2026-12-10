// A drag this short on the handle is a tap: it flips the sheet
const TAP_SLOP_PX = 6
// Released this far (share of the way) towards the other end, the sheet goes there
const SNAP_SHARE = 0.3
// With the list at its top, a pull down this long lets the sheet back down
const PULL_DOWN_PX = 56
// Room between the Mac's name and the sheet when it is up
const HEAD_GAP_PX = 10

/**
 * Home's sheet, upright: at rest it starts where the Mac's picture ends
 * (--home-h); pulled up it covers the picture, up to the Mac's name. The
 * handle drags it or, tapped, flips it; scrolling the list down pulls it up,
 * and pulling the list down from its top lets it back. Sideways the sheet is
 * a column beside the Mac and none of this shows (lemon.css).
 */
export class HomeSheet {
    constructor({ viewEl }) {
        this.viewEl = viewEl
        this.sheetEl = viewEl.querySelector('.home-sheet')
        this.headEl = viewEl.querySelector('.home-head')
        this.grabEl = viewEl.querySelector('.grab-zone')
        this.scrollEl = viewEl.querySelector('.home-scroll')
        this.isUp = false
        this.drag = null
        this.pull = null
        this.grabEl.addEventListener('pointerdown', (e) => this.handleDown(e))
        this.grabEl.addEventListener('pointermove', (e) => this.handleMove(e))
        this.grabEl.addEventListener('pointerup', (e) => this.handleUp(e))
        this.grabEl.addEventListener('pointercancel', (e) => this.handleUp(e))
        this.scrollEl.addEventListener('scroll', () => this.handleScroll(), { passive: true })
        this.scrollEl.addEventListener('touchstart', (e) => this.handleTouchStart(e), { passive: true })
        this.scrollEl.addEventListener('touchmove', (e) => this.handleTouchMove(e), { passive: true })
    }

    /**
     * Where the sheet's top edge is, up and at rest, in px from the view's top.
     */
    ends() {
        const up = this.headEl.offsetTop + this.headEl.offsetHeight + HEAD_GAP_PX
        const rest = parseFloat(getComputedStyle(this.viewEl).getPropertyValue('--home-h')) || this.viewEl.offsetHeight / 2
        return { up, rest: Math.max(rest, up) }
    }

    setUp(isUp) {
        this.isUp = isUp
        this.viewEl.style.setProperty('--home-up', `${this.ends().up}px`)
        this.viewEl.classList.toggle('sheet-up', isUp)
    }

    handleDown(e) {
        const { up, rest } = this.ends()
        this.drag = { startY: e.clientY, from: this.isUp ? up : rest, up, rest, top: this.isUp ? up : rest }
        this.grabEl.setPointerCapture(e.pointerId)
        this.sheetEl.classList.add('dragging')
    }

    handleMove(e) {
        const drag = this.drag
        if (!drag) {
            return
        }
        drag.top = Math.max(drag.up, Math.min(drag.rest, drag.from + e.clientY - drag.startY))
        this.sheetEl.style.top = `${drag.top}px`
    }

    handleUp(e) {
        const drag = this.drag
        if (!drag) {
            return
        }
        this.drag = null
        this.sheetEl.classList.remove('dragging')
        this.sheetEl.style.top = ''
        const moved = drag.top - drag.from
        if (e.type === 'pointerup' && Math.abs(e.clientY - drag.startY) <= TAP_SLOP_PX) {
            this.setUp(!this.isUp)
            return
        }
        const isFar = Math.abs(moved) >= (drag.rest - drag.up) * SNAP_SHARE
        this.setUp(isFar ? moved < 0 : this.isUp)
    }

    /**
     * The list was scrolled down: there is more to read than fits, so the sheet comes up for it.
     */
    handleScroll() {
        if (!this.isUp && this.scrollEl.scrollTop > 0) {
            this.setUp(true)
        }
    }

    handleTouchStart(e) {
        this.pull = this.isUp && this.scrollEl.scrollTop <= 0 ? { startY: e.touches[0].clientY } : null
    }

    handleTouchMove(e) {
        if (this.pull && this.scrollEl.scrollTop <= 0 && e.touches[0].clientY - this.pull.startY >= PULL_DOWN_PX) {
            this.pull = null
            this.setUp(false)
        }
    }
}
