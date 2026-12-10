const PAGE_URL = 'index.html'
// The build the Mac is serving, as index.html names it on the app's own script
const SERVED_BUILD = /app\/app\.js\?v=([^"'&\s]+)/
// The build this tab last reloaded for. A reload that did not bring that build
// (the Mac's copy names two different ones) must not be tried again every time
// the app comes forward: each try would drop the Screen and the Terminal
const TRIED_KEY = 'lemon.updateTried'
// Something being typed, or a sheet in use: a reload now would throw it away
const BUSY_SELECTOR = '.sheet-backdrop.open, input:focus, textarea:focus'

/**
 * Keeps an installed app on the build the Mac is serving. iOS keeps a Home
 * Screen app alive for days, so without this a phone stays on the code it
 * loaded before the Mac was updated. Checks each time the app comes to the
 * front and reloads once when the Mac has a different build, unless the
 * person is in the middle of something: then the next time it comes forward.
 */
export class UpdateCheck {
    /**
     * @param {object} o
     * @param {string} o.build the build this page is running
     * @param {() => void} [o.reload] how to load the new build
     */
    constructor({ build, reload = () => location.reload() }) {
        this.build = build
        this.reload = reload
        this.isChecking = false
    }

    start() {
        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) {
                this.check()
            }
        })
        // iOS can bring a frozen page back without a visibility change
        window.addEventListener('pageshow', (e) => {
            if (e.persisted) {
                this.check()
            }
        })
    }

    /**
     * @returns {Promise<string|null>} the build the Mac serves, or null when it could not be read
     */
    async servedBuild() {
        const res = await fetch(PAGE_URL, { cache: 'no-store' })
        if (!res.ok) {
            throw new Error(`the Mac answered ${res.status}`)
        }
        const match = SERVED_BUILD.exec(await res.text())
        return match ? match[1] : null
    }

    async check() {
        if (this.isChecking) {
            return
        }
        this.isChecking = true
        try {
            const served = await this.servedBuild()
            const isNew = served && served !== this.build && served !== sessionStorage.getItem(TRIED_KEY)
            if (isNew && !document.querySelector(BUSY_SELECTOR)) {
                sessionStorage.setItem(TRIED_KEY, served)
                this.reload()
            }
        } catch (err) {
            // Offline or the Mac is restarting: the next time the app comes forward asks again
            console.error('[update]', err.message)
        } finally {
            this.isChecking = false
        }
    }
}
