import { REPORT_URL } from './api.js'
import { el } from './dom.js'

const DOT_PX = 18
// Reports stay under the server's size cap
const MAX_POINTS = 120

/**
 * A diagnostic for odd screens: covers the whole window (not just the part the page is laid out
 * in) and records where touches actually arrive. On the folded iPhone Duo's Home Screen app the
 * window is wider than the page; the owner's phone takes no taps in that extra strip, which is why
 * nothing of the app is laid out there (viewport.js). Each touch leaves a dot; "Done" sends the
 * points to the Mac's report log. The note and "Done" stay within the page's width.
 */
export class TapTest {
    constructor({ onToast }) {
        this.onToast = onToast
        this.points = []
    }

    open() {
        this.points = []
        const done = el('button', { class: 'cta small', type: 'button', style: 'position:absolute;left:16px;top:60px' }, 'Done')
        const note = el('p', { style: `position:absolute;left:16px;top:110px;width:${innerWidth - 32}px;margin:0;color:#0f1e27` }, 'Tap all over the screen, edges and corners too. Every touch that arrives leaves a dot.')
        // sized from the window, which is what iOS reports for the full glass on this device
        this.overlay = el('div', { style: `position:fixed;left:0;top:0;width:${Math.max(innerWidth, outerWidth)}px;height:${Math.max(innerHeight, outerHeight)}px;z-index:1000;background:rgba(255,255,255,0.92);touch-action:none` }, [note, done])
        this.overlay.addEventListener('pointerdown', (e) => this.mark(e))
        done.addEventListener('pointerdown', (e) => e.stopPropagation())
        done.addEventListener('click', () => this.finish())
        document.body.appendChild(this.overlay)
    }

    mark(e) {
        const x = Math.round(e.clientX)
        const y = Math.round(e.clientY)
        if (this.points.length < MAX_POINTS) {
            this.points.push([x, y])
        }
        this.overlay.appendChild(el('i', { style: `position:absolute;left:${x - DOT_PX / 2}px;top:${y - DOT_PX / 2}px;width:${DOT_PX}px;height:${DOT_PX}px;border-radius:50%;background:#ffb300;pointer-events:none` }))
    }

    async finish() {
        this.overlay.remove()
        const body = JSON.stringify({ tapTest: this.points, inner: [innerWidth, innerHeight], outer: [outerWidth, outerHeight], standalone: navigator.standalone })
        try {
            const res = await fetch(REPORT_URL, { method: 'POST', body })
            this.onToast(res.ok ? `Sent ${this.points.length} taps to your Mac` : 'Could not send the taps', res.ok ? 'ok' : 'bad')
        } catch (err) {
            console.error('[taptest]', err.message)
            this.onToast('Could not send the taps', 'bad')
        }
    }
}
