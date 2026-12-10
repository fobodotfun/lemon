import { el, icon } from './dom.js'

// A drag this far down, or a flick this fast, closes the sheet; anything less springs back
const CLOSE_DISTANCE_PX = 96
const CLOSE_SPEED_PX_MS = 0.55
const CLOSED_CLASS_MS = 420

/**
 * How every sheet moves: it springs up from the bottom, closes on its x, on
 * a tap beside it, or when dragged down by its handle or title. Works on a
 * sheet already in index.html (Settings) or one built by Sheet below.
 * `backdropEl` holds one `.sheet` with a `.sheet-grab` and `.sheet-head`.
 */
export function bindSheet(backdropEl, close) {
    const sheetEl = backdropEl.querySelector('.sheet')
    backdropEl.addEventListener('click', (e) => {
        if (e.target === backdropEl || e.target.closest('[data-close]')) {
            close()
        }
    })
    let drag = null
    const end = (e) => {
        if (!drag) {
            return
        }
        const moved = Math.max(0, e.clientY - drag.startY)
        const speed = moved / Math.max(1, e.timeStamp - drag.startTime)
        drag = null
        sheetEl.classList.remove('dragging')
        // Back to the stylesheet's transform, which animates to open or closed
        sheetEl.style.transform = ''
        if (moved > CLOSE_DISTANCE_PX || (moved > 24 && speed > CLOSE_SPEED_PX_MS)) {
            close()
        }
    }
    sheetEl.addEventListener('pointerdown', (e) => {
        const isHandle = e.target.closest('.sheet-grab, .sheet-head') && !e.target.closest('button')
        if (isHandle) {
            drag = { startY: e.clientY, startTime: e.timeStamp }
            sheetEl.setPointerCapture(e.pointerId)
        }
    })
    sheetEl.addEventListener('pointermove', (e) => {
        if (drag) {
            sheetEl.classList.add('dragging')
            sheetEl.style.transform = `translateY(${Math.max(0, e.clientY - drag.startY)}px)`
        }
    })
    sheetEl.addEventListener('pointerup', end)
    sheetEl.addEventListener('pointercancel', end)
}

/**
 * A glass sheet over the app, built in code: a handle, a title with a close
 * button, and a scrolling body (`bodyEl`, a form so fields submit with
 * return) for whoever extends it. One error line (`errorEl`) is theirs to place.
 */
export class Sheet {
    constructor(hostEl, title) {
        this.titleEl = el('h2', {}, title)
        this.errorEl = el('p', { class: 'error hidden', role: 'alert' })
        this.bodyEl = el('form', { class: 'sheet-body scroll', autocomplete: 'off' })
        this.bodyEl.addEventListener('submit', (e) => e.preventDefault())
        const sheetEl = el('div', { class: 'sheet', role: 'dialog' }, [
            el('span', { class: 'sheet-grab', 'aria-hidden': 'true' }),
            el('div', { class: 'sheet-head' }, [
                this.titleEl,
                el('button', { class: 'round-btn small', type: 'button', 'data-close': '', 'aria-label': 'Close' }, [icon('i-close')]),
            ]),
            this.bodyEl,
        ])
        this.backdropEl = el('div', { class: 'sheet-backdrop' }, [sheetEl])
        bindSheet(this.backdropEl, () => this.close())
        hostEl.append(this.backdropEl)
    }

    isOpen() {
        return this.backdropEl.classList.contains('open')
    }

    open() {
        this.showError('')
        this.bodyEl.scrollTop = 0
        clearTimeout(this.closedTimer)
        this.backdropEl.classList.add('open')
    }

    close() {
        if (!this.isOpen()) {
            return
        }
        // A field left focused would keep the iOS keyboard up over nothing
        if (this.backdropEl.contains(document.activeElement)) {
            document.activeElement.blur()
        }
        this.backdropEl.classList.remove('open')
        this.closedTimer = setTimeout(() => this.onClosed(), CLOSED_CLASS_MS)
    }

    /**
     * After the sheet has slid away; for whoever extends it to tidy up.
     */
    onClosed() {}

    showError(text) {
        this.errorEl.textContent = text
        this.errorEl.classList.toggle('hidden', !text)
    }

    /**
     * Run one of the Mac's actions with the buttons disabled; a refusal
     * shows in the sheet, success closes it (the inbox brings the new state).
     */
    async run(buttons, action) {
        buttons.forEach((button) => { button.disabled = true })
        try {
            await action()
            this.close()
        } catch (err) {
            console.error('[sheet]', err.message)
            this.showError(err.message)
        } finally {
            buttons.forEach((button) => { button.disabled = false })
        }
    }
}
