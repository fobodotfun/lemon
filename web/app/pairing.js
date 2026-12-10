const WHOAMI_URL = '/api/whoami'
export const PAIR_URL = '/api/pair'
export const INSTALL_TICKET_URL = '/api/pair/ticket'
// `lemon pair` puts the one-time code in the fragment, which never reaches a server log
const PAIR_HASH = /^#pair=([A-Za-z0-9-]{1,40})$/
// The Home Screen icon's address carries the install ticket (gate.js put it there; server/serve.py reads the same name)
export const INSTALL_PARAM = 'install'
// The app reloads when the Mac starts refusing it (unpaired); never twice in a row
const DENIED_KEY = 'lemon.deniedAt'
const DENIED_RELOAD_GAP_MS = 10000

/**
 * The code from a `#pair=` link, removed from the address at once so it
 * stays out of history and bookmarks.
 */
export function takeLinkedCode() {
    const match = location.hash.match(PAIR_HASH)
    if (!match) {
        return ''
    }
    history.replaceState(null, '', location.pathname + location.search)
    return match[1]
}

/**
 * POST a code or an install ticket to one of the pairing endpoints; resolves
 * with the Mac's reply, throws its own words when it says no.
 */
export async function requestPairing(url, body) {
    const res = await fetch(url, {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    })
    const data = await res.json()
    if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`)
    }
    return data
}

/**
 * The door for a phone the Mac does not know yet. A phone is let in when it
 * is paired (a cookie only the Mac can mint, after `lemon pair`) or, on
 * Tailscale, signed in as the Mac's owner. Until then nothing but this sheet
 * runs: no screen, no inbox.
 */
export class Pairing {
    constructor({ appEl, sheetEl, formEl, codeEl, errorEl, hintEl, buttonEl }) {
        this.appEl = appEl
        this.sheetEl = sheetEl
        this.formEl = formEl
        this.codeEl = codeEl
        this.errorEl = errorEl
        this.hintEl = hintEl
        this.buttonEl = buttonEl
        formEl.addEventListener('submit', (e) => {
            e.preventDefault()
            this.submitCode(this.codeEl.value)
        })
        // A pairing link opened in this same tab only changes the fragment: no reload
        window.addEventListener('hashchange', () => {
            if (this.sheetEl.classList.contains('open')) {
                const code = takeLinkedCode()
                if (code) {
                    this.submitCode(code)
                }
            }
        })
    }

    /**
     * Resolves true when this phone may use Lemon. Otherwise shows the
     * pairing sheet and resolves false; a successful pairing reloads the app.
     */
    async isAllowed() {
        const linkedCode = takeLinkedCode()
        if (linkedCode && await this.submitCode(linkedCode)) {
            return false
        }
        let who
        try {
            const res = await fetch(WHOAMI_URL, { cache: 'no-store' })
            who = await res.json()
        } catch (err) {
            // The Mac is unreachable, not refusing: let the app start and say so
            console.error('[pairing] could not ask the Mac', err.message)
            return true
        }
        if (who.isOwner) {
            // A stale or mistyped link on a phone that is already paired
            this.hide()
            return true
        }
        // The icon keeps its ticket for good, so only a phone that is not in yet tries it
        const ticket = new URLSearchParams(location.search).get(INSTALL_PARAM)
        if (ticket && await this.submit({ ticket })) {
            return false
        }
        if (who.hint) {
            // The Mac's own words for why a phone that was paired may still land here
            this.hintEl.textContent = who.hint
        }
        this.show()
        return false
    }

    show() {
        this.appEl.classList.add('unpaired')
        this.sheetEl.classList.add('open')
    }

    hide() {
        this.appEl.classList.remove('unpaired')
        this.sheetEl.classList.remove('open')
    }

    submitCode(code) {
        if (!code.trim()) {
            this.showError('Type the code your Mac shows')
            return false
        }
        return this.submit({ code })
    }

    /**
     * Trade a code or an install ticket for this device's cookie. True when
     * paired (the app is reloading); on failure the sheet shows why.
     */
    async submit(proof) {
        this.buttonEl.disabled = true
        try {
            await requestPairing(PAIR_URL, proof)
            location.replace(location.pathname)
            return true
        } catch (err) {
            console.error('[pairing]', err.message)
            this.show()
            this.showError(err.message)
            return false
        } finally {
            this.codeEl.value = ''
            this.buttonEl.disabled = false
        }
    }

    showError(text) {
        this.errorEl.textContent = text
        this.errorEl.classList.remove('hidden')
    }
}

/**
 * The Mac refused a request the app needs (this phone was unpaired): start
 * over, which lands on the pairing sheet. Guarded so a refusal for any other
 * reason cannot turn into a reload loop.
 */
export function handleDenied() {
    const last = Number(sessionStorage.getItem(DENIED_KEY) || 0)
    if (Date.now() - last < DENIED_RELOAD_GAP_MS) {
        return
    }
    sessionStorage.setItem(DENIED_KEY, String(Date.now()))
    location.reload()
}
