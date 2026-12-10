import { INSTALL_PARAM, INSTALL_TICKET_URL, PAIR_URL, requestPairing, takeLinkedCode } from './pairing.js'

// How a page knows it runs from the Home Screen icon: the manifest's display mode,
// or iOS's own flag. Tests emulate exactly these (see CONTRIBUTING.md)
const INSTALLED_QUERY = '(display-mode: standalone), (display-mode: fullscreen)'
// A phone or tablet: its main pointer is a finger. A laptop with a touchscreen
// still has a fine main pointer, and keeps Lemon in a tab
const HANDHELD_QUERY = '(pointer: coarse)'

// Which steps the page shows (index.html marks each line with data-for)
const DEVICE = {
    iosSafari: 'ios-safari',
    iosBrowser: 'ios-browser',
    iosInApp: 'ios-inapp',
    android: 'android',
}
const IOS_UA = /iPhone|iPad|iPod/
// An iPad asking for desktop sites says it is a Mac; only a real one has no touch
const IPAD_AS_MAC_UA = /Macintosh/
// Browsers on iOS that have Add to Home Screen in their Share sheet (iOS 16.4 and later)
const IOS_BROWSER_UA = /CriOS|FxiOS|EdgiOS/
// Safari itself names both; an app's built-in browser leaves at least one out
const IOS_SAFARI_UA = /Version\/.*Safari\//
const SHARE_PLACE = { phone: 'in the bottom bar', tablet: 'at the top' }
const COPIED_MS = 2000
const NOTE = {
    installed: 'Lemon is installed. Open it from your Home Screen.',
    expiredLink: 'That pairing link has expired. Add Lemon anyway, then run lemon pair on your Mac and type the code in the app.',
}

function isIos() {
    const agent = navigator.userAgent
    return IOS_UA.test(agent) || (IPAD_AS_MAC_UA.test(agent) && navigator.maxTouchPoints > 1)
}

function isTablet() {
    return !/iPhone|iPod/.test(navigator.userAgent)
}

function deviceKind() {
    const agent = navigator.userAgent
    if (!isIos()) {
        return DEVICE.android
    }
    if (IOS_BROWSER_UA.test(agent)) {
        return DEVICE.iosBrowser
    }
    return IOS_SAFARI_UA.test(agent) ? DEVICE.iosSafari : DEVICE.iosInApp
}

/**
 * Is this page running from the Home Screen icon?
 */
function isInstalled() {
    return navigator.standalone === true || matchMedia(INSTALLED_QUERY).matches
}

/**
 * A phone or tablet: typing there means the on-screen keyboard.
 */
export function isHandheld() {
    return matchMedia(HANDHELD_QUERY).matches
}

/**
 * On a phone or tablet Lemon only runs from its Home Screen icon:
 * notifications and the full screen do not exist in a browser tab. A tab
 * there gets this one page, how to add the icon, and nothing of the app.
 *
 * A pairing link (`#pair=CODE`) opened in that tab must not be lost on the
 * way to the icon. Android's installed app shares the browser's cookies, so
 * the tab pairs as usual. iOS gives the app nothing from Safari: the tab
 * trades the code for an install ticket and reloads at `?install=TICKET`,
 * where the server names a manifest that starts at that same address. The
 * icon then opens the app with the ticket, and pairing.js redeems it.
 */
export class InstallGate {
    constructor({ appEl, sheetEl, pageEl, noteEl, shareWhereEl, installEl, copyEl, linkEl }) {
        this.appEl = appEl
        this.sheetEl = sheetEl
        this.pageEl = pageEl
        this.noteEl = noteEl
        this.shareWhereEl = shareWhereEl
        this.installEl = installEl
        this.copyEl = copyEl
        this.linkEl = linkEl
        this.device = deviceKind()
        this.installPrompt = null
    }

    isNeeded() {
        return !isInstalled() && isHandheld()
    }

    /**
     * Show the page for this device, then see a pairing link through.
     */
    async open() {
        this.pageEl.dataset.device = this.device
        this.shareWhereEl.textContent = isTablet() ? SHARE_PLACE.tablet : SHARE_PLACE.phone
        this.appEl.classList.add('gated')
        this.sheetEl.classList.add('open')
        this.copyEl.addEventListener('click', () => this.copyLink())
        this.installEl.addEventListener('click', () => this.install())
        // Chrome, Edge and Samsung Internet offer their own install sheet; keep the offer for our button
        window.addEventListener('beforeinstallprompt', (e) => {
            e.preventDefault()
            this.installPrompt = e
            this.installEl.classList.remove('hidden')
        })
        window.addEventListener('appinstalled', () => {
            this.installEl.classList.add('hidden')
            this.showNote(NOTE.installed, false)
        })
        // A pairing link opened in this same tab only changes the fragment: no reload
        window.addEventListener('hashchange', () => this.carryPairing())
        await this.carryPairing()
    }

    async carryPairing() {
        const code = takeLinkedCode()
        if (!code) {
            return
        }
        try {
            if (isIos()) {
                const { ticket } = await requestPairing(INSTALL_TICKET_URL, { code })
                location.replace(`${location.pathname}?${INSTALL_PARAM}=${ticket}`)
            } else {
                await requestPairing(PAIR_URL, { code })
            }
        } catch (err) {
            console.error('[gate] pairing link refused', err.message)
            this.showNote(NOTE.expiredLink, true)
        }
    }

    install() {
        if (!this.installPrompt) {
            return
        }
        const prompt = this.installPrompt
        // One offer, one use
        this.installPrompt = null
        this.installEl.classList.add('hidden')
        prompt.prompt()
    }

    /**
     * The address to open in Safari, install ticket included. Shown as text
     * too when the clipboard is refused, so it can still be copied by hand.
     */
    async copyLink() {
        try {
            await navigator.clipboard.writeText(location.href)
            this.copyEl.textContent = 'Copied'
            setTimeout(() => {
                this.copyEl.textContent = 'Copy link'
            }, COPIED_MS)
        } catch (err) {
            console.error('[gate] could not copy the link', err.message)
            this.linkEl.textContent = location.href
            this.linkEl.classList.remove('hidden')
        }
    }

    showNote(text, isError) {
        this.noteEl.textContent = text
        this.noteEl.classList.toggle('error', isError)
        this.noteEl.classList.toggle('fine', !isError)
        this.noteEl.classList.remove('hidden')
    }
}
