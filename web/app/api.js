const INBOX_URL = '/api/inbox'
const REQUESTS_URL = '/api/requests'
const SECRETS_URL = '/api/secrets'
const FILES_URL = '/api/files'
const UPLOAD_URL = '/api/upload'
const RECEIVED_URL = '/api/received'
const PUSH_URL = '/api/push'
const HEALTH_URL = '/api/health'
const SESSIONS_URL = '/api/sessions'
const DEVICES_URL = '/api/devices'
const PAIR_CODE_URL = '/api/pair/code'
const COMMANDS_URL = '/api/commands'
const DISPLAY_URL = '/api/display'
const SCREEN_URL = '/api/screen'
const POINTER_URL = '/api/pointer'
// Where the phone's own measurements go, into the Mac's log (viewport.js, taptest.js)
export const REPORT_URL = '/api/report'
const FALLBACK_TYPE = 'application/octet-stream'
export const STATUS_DENIED = 403
const GATEWAY_STATUSES = [502, 503, 504]
const RESTARTING_TEXT = 'Lemon on your Mac is restarting. Try again in a few seconds.'

/**
 * A WebSocket URL on this same origin (wss on HTTPS), e.g. socketUrl('/api/video').
 */
export function socketUrl(path) {
    return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${path}`
}

/**
 * The Mac's HTTP API as the phone sees it: pending requests, secrets, files
 * and push subscriptions. Every call throws an Error with a readable message
 * and the HTTP `status` when the Mac says no.
 */
export class MacApi {
    async call(url, options = {}) {
        const res = await fetch(url, { cache: 'no-store', ...options })
        if (!res.ok) {
            const err = new Error(await this.readError(res))
            err.status = res.status
            throw err
        }
        return res
    }

    async readError(res) {
        // Not from Lemon: the proxy in front of it (tailscale serve) answers while Lemon restarts
        if (GATEWAY_STATUSES.includes(res.status)) {
            return RESTARTING_TEXT
        }
        try {
            return (await res.json()).error || `HTTP ${res.status}`
        } catch (err) {
            console.error('[api] error reply was not JSON', err.message)
            return `HTTP ${res.status}`
        }
    }

    async post(url, body) {
        const res = await this.call(url, { method: 'POST', body })
        return res.json()
    }

    /**
     * Pending requests and sent files. With `since`, the Mac holds the reply
     * until something changes, so one call replaces constant polling.
     */
    async inbox(since, signal) {
        const res = await this.call(since ? `${INBOX_URL}?since=${encodeURIComponent(since)}` : INBOX_URL, { signal })
        return res.json()
    }

    answer(requestId, value) {
        return this.post(`${REQUESTS_URL}/${requestId}/answer`, value)
    }

    decline(requestId) {
        return this.post(`${REQUESTS_URL}/${requestId}/decline`, '')
    }

    sendSecret(name, value) {
        return this.post(`${SECRETS_URL}/${encodeURIComponent(name)}`, value)
    }

    /**
     * Upload a file to the Mac's inbox; with requestId it answers a `lemon file ask`.
     */
    upload(file, requestId, onProgress) {
        const query = new URLSearchParams({ name: file.name })
        if (requestId) {
            query.set('request', requestId)
        }
        return this.send(`${UPLOAD_URL}?${query}`, file, onProgress)
    }

    /**
     * POST a body while saying how far it is: onProgress(share), 0 to 1.
     * fetch cannot report that, so this one call goes through XMLHttpRequest.
     * Resolves with the Mac's JSON reply; rejects like call() does.
     */
    send(url, body, onProgress) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest()
            const fail = (message, status) => {
                const err = new Error(message)
                err.status = status
                reject(err)
            }
            xhr.open('POST', url)
            xhr.responseType = 'json'
            xhr.upload.addEventListener('progress', (e) => {
                if (e.lengthComputable) {
                    onProgress(e.loaded / e.total)
                }
            })
            xhr.addEventListener('load', () => {
                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve(xhr.response)
                } else if (GATEWAY_STATUSES.includes(xhr.status)) {
                    fail(RESTARTING_TEXT, xhr.status)
                } else {
                    fail((xhr.response && xhr.response.error) || `HTTP ${xhr.status}`, xhr.status)
                }
            })
            xhr.addEventListener('error', () => fail('the connection dropped', 0))
            xhr.addEventListener('abort', () => fail('stopped', 0))
            xhr.send(body)
        })
    }

    /**
     * Fetch a file the Mac sent, as a File ready to share or save.
     */
    async download(entry) {
        return this.fetchFile(`${FILES_URL}/${entry.id}`, entry.name)
    }

    /**
     * Fetch back a file the phone sent to the Mac's inbox, as a File.
     */
    async downloadReceived(name) {
        return this.fetchFile(`${RECEIVED_URL}?${new URLSearchParams({ name })}`, name)
    }

    async fetchFile(url, name) {
        const res = await this.call(url)
        const blob = await res.blob()
        return new File([blob], name, { type: blob.type || FALLBACK_TYPE })
    }

    dismiss(fileId) {
        return this.post(`${FILES_URL}/${fileId}/dismiss`, '')
    }

    subscribePush(subscription) {
        return this.post(`${PUSH_URL}/subscribe`, JSON.stringify(subscription))
    }

    unsubscribePush(endpoint) {
        return this.post(`${PUSH_URL}/unsubscribe`, JSON.stringify({ endpoint }))
    }

    /**
     * Is Lemon working on the Mac: { checks, warnings, sessions, checked }.
     */
    async health() {
        const res = await this.call(HEALTH_URL)
        return res.json()
    }

    /**
     * Start a session: { name, kind, cwd, command }.
     */
    startSession(body) {
        return this.post(SESSIONS_URL, JSON.stringify(body))
    }

    /**
     * stop, reopen or remove one session.
     */
    sessionAction(name, action) {
        return this.post(`${SESSIONS_URL}/${encodeURIComponent(name)}/${action}`, '')
    }

    /**
     * Every phone and app paired with the Mac: [{ id, name, created, lastSeen, isThis }].
     */
    async devices() {
        const res = await this.call(DEVICES_URL)
        return (await res.json()).devices
    }

    renameDevice(deviceId, name) {
        return this.post(`${DEVICES_URL}/${encodeURIComponent(deviceId)}/rename`, JSON.stringify({ name }))
    }

    unpairDevice(deviceId) {
        return this.post(`${DEVICES_URL}/${encodeURIComponent(deviceId)}/unpair`, '')
    }

    /**
     * A one-time pairing code for another phone: { code, expires }.
     */
    pairCode() {
        return this.post(PAIR_CODE_URL, '')
    }

    /**
     * The user's own commands, in their order: [{ id, name, text, run }].
     */
    async commands() {
        const res = await this.call(COMMANDS_URL)
        return (await res.json()).commands
    }

    /**
     * Each change answers { commands }: the whole list as it is now.
     */
    addCommand(body) {
        return this.post(COMMANDS_URL, JSON.stringify(body))
    }

    updateCommand(commandId, body) {
        return this.post(`${COMMANDS_URL}/${encodeURIComponent(commandId)}`, JSON.stringify(body))
    }

    deleteCommand(commandId) {
        return this.post(`${COMMANDS_URL}/${encodeURIComponent(commandId)}/delete`, '')
    }

    orderCommands(ids) {
        return this.post(`${COMMANDS_URL}/order`, JSON.stringify({ ids }))
    }

    /**
     * How the Mac's displays are arranged right now, and the framebuffer a
     * pointer position is exact in: { displays, screen, framebuffer } (server/screens.py).
     */
    async screen() {
        const res = await this.call(SCREEN_URL)
        return res.json()
    }

    /**
     * Where the pointer rests, for `lemon doctor --pointer` on the Mac: { x, y, sent, framebuffer }.
     */
    reportPointer(report) {
        return this.post(POINTER_URL, JSON.stringify(report))
    }

    /**
     * Switch "Match my phone's shape" on the Mac. Answers { match, note }, as sendShape does.
     */
    setDisplayMatch(isOn) {
        return this.post(DISPLAY_URL, JSON.stringify({ match: isOn }))
    }

    /**
     * Tell the Mac the shape of its area on this phone: { width, height } in CSS px.
     */
    sendShape(area) {
        return this.post(`${DISPLAY_URL}/shape`, JSON.stringify(area))
    }
}
