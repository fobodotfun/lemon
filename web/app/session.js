import RFB from '../core/rfb.js'

const CREDS_KEY = 'lemon.creds'
const AUTO_CREDS_URL = '/api/sign-in'
const RETRY_DELAYS_MS = [500, 1000, 2000, 4000, 8000]
const MAX_RETRY_DELAY_MS = 10000
const DEFAULT_NAME = 'Mac'
// The arrow is about 1.5x taller than wide; the text I-beam is 2x or more
const IBEAM_MIN_RATIO = 1.9
const IBEAM_MIN_HEIGHT = 10
const CURSOR_ALPHA_MIN = 40
// The app sets the real quality from Settings before connecting
const DEFAULT_QUALITY = 6
// Light zlib: the Mac is on a fast link, its CPU matters more
const COMPRESSION_LEVEL = 2

// noVNC asks for the next picture right after each one arrives and has no
// switch to stop. While the video stream is live we swallow those requests,
// so the Mac stops sending 3.5 MB frames nobody is looking at.
let isPicturePaused = false
const sendUpdateRequest = RFB.messages.fbUpdateRequest
RFB.messages.fbUpdateRequest = (...args) => {
    if (!isPicturePaused) {
        sendUpdateRequest(...args)
    }
}

/**
 * Owns the RFB connection: connect, saved credentials, auto-reconnect.
 * Emits state changes through the callbacks passed to the constructor.
 */
export class Session {
    constructor({ target, url, onState, onCredentials, onConnect }) {
        this.target = target
        this.url = url
        this.onState = onState
        this.onCredentials = onCredentials
        this.onConnect = onConnect
        this.rfb = null
        this.creds = this.loadCreds()
        this.shouldRemember = Boolean(this.creds)
        this.isWanted = false
        this.retry = 0
        this.retryTimer = null
        // How many times a connection was opened, for tests: a rotation must not add one
        this.opens = 0
        this.qualityLevel = DEFAULT_QUALITY

        document.addEventListener('visibilitychange', () => {
            // iOS suspends sockets in the background; reconnect as soon as we're back
            if (document.visibilityState === 'visible' && this.isWanted && !this.rfb) {
                this.reconnectNow()
            }
        })
        window.addEventListener('online', () => {
            if (this.isWanted && !this.rfb) {
                this.reconnectNow()
            }
        })
    }

    loadCreds() {
        try {
            const raw = localStorage.getItem(CREDS_KEY)
            return raw ? JSON.parse(raw) : null
        } catch (err) {
            console.error('[session] bad saved credentials', err.message)
            localStorage.removeItem(CREDS_KEY)
            return null
        }
    }

    hasSavedCreds() {
        return Boolean(this.loadCreds())
    }

    setCreds(creds, shouldRemember) {
        this.creds = creds
        this.shouldRemember = shouldRemember
        if (shouldRemember) {
            localStorage.setItem(CREDS_KEY, JSON.stringify(creds))
        } else {
            localStorage.removeItem(CREDS_KEY)
        }
    }

    /**
     * Ask the Mac for the sign-in, without connecting yet. It only answers for
     * the owner's Tailscale account, so on their own devices there is nothing
     * to type. Kept in memory only; returns false when the Mac won't hand it over.
     */
    async loadAutoCreds() {
        try {
            const res = await fetch(AUTO_CREDS_URL, { cache: 'no-store' })
            if (!res.ok) {
                return false
            }
            this.setCreds(await res.json(), false)
            return true
        } catch (err) {
            console.error('[session] auto sign-in unavailable', err.message)
            return false
        }
    }

    /**
     * Use creds typed by the user: answer a waiting handshake or start fresh.
     */
    submitCreds(creds, shouldRemember) {
        this.setCreds(creds, shouldRemember)
        this.isWanted = true
        if (this.rfb && this.isAwaitingCreds) {
            this.isAwaitingCreds = false
            this.rfb.sendCredentials(creds)
            return
        }
        this.reconnectNow()
    }

    forgetCreds() {
        localStorage.removeItem(CREDS_KEY)
        this.shouldRemember = false
    }

    isConnected() {
        return Boolean(this.rfb) && this.rfb._rfbConnectionState === 'connected'
    }

    start() {
        this.isWanted = true
        this.open()
    }

    open() {
        clearTimeout(this.retryTimer)
        this.close()
        this.opens += 1
        this.onState('connecting', this.retry ? `Reconnecting… (${this.retry})` : 'Connecting…')

        let rfb
        try {
            rfb = new RFB(this.target, this.url, {
                credentials: this.creds || {},
                shared: true,
            })
        } catch (err) {
            console.error('[session] could not create RFB', err.message)
            this.scheduleRetry()
            return
        }
        // Full-size canvas; ScreenView shrinks it to fit so zoom stays sharp
        rfb.scaleViewport = false
        rfb.clipViewport = false
        rfb.resizeSession = false
        rfb.focusOnClick = false
        rfb.qualityLevel = this.qualityLevel
        rfb.compressionLevel = COMPRESSION_LEVEL
        // We draw our own pointer and handle all touch input ourselves
        rfb.showDotCursor = false

        rfb.addEventListener('connect', () => {
            // A fresh connection always needs its first picture
            isPicturePaused = false
            this.retry = 0
            this.onState('connected', rfb._fbName || DEFAULT_NAME)
            this.onConnect(rfb)
        })
        rfb.addEventListener('disconnect', (e) => this.handleDisconnect(rfb, e.detail.clean))
        rfb.addEventListener('credentialsrequired', (e) => {
            const types = e.detail.types
            const isSatisfied = this.creds && types.every((t) => t === 'target' || this.creds[t])
            if (isSatisfied && !this.didSendCreds) {
                this.didSendCreds = true
                rfb.sendCredentials(this.creds)
                return
            }
            this.isAwaitingCreds = true
            this.onCredentials(types, null)
        })
        rfb.addEventListener('securityfailure', (e) => {
            console.error('[session] security failure', e.detail.reason)
            const types = this.creds && 'username' in this.creds ? ['username', 'password'] : ['password']
            this.forgetCreds()
            this.creds = null
            this.isWanted = false
            this.onCredentials(types, 'Wrong username or password')
        })
        rfb.addEventListener('desktopname', (e) => {
            if (this.isConnected()) {
                this.onState('connected', e.detail.name || DEFAULT_NAME)
            }
        })
        this.didSendCreds = false
        this.isAwaitingCreds = false
        this.rfb = rfb
    }

    handleDisconnect(rfb, isClean) {
        if (rfb !== this.rfb) {
            return
        }
        this.rfb = null
        if (!this.isWanted) {
            this.onState('idle', 'Disconnected')
            return
        }
        if (!isClean) {
            console.error('[session] connection dropped, retrying')
        }
        this.scheduleRetry()
    }

    scheduleRetry() {
        const delay = RETRY_DELAYS_MS[this.retry] || MAX_RETRY_DELAY_MS
        this.retry += 1
        this.onState('connecting', `Reconnecting in ${Math.round(delay / 100) / 10}s`)
        clearTimeout(this.retryTimer)
        this.retryTimer = setTimeout(() => this.open(), delay)
    }

    reconnectNow() {
        this.isWanted = true
        this.retry = 0
        this.open()
    }

    close() {
        if (!this.rfb) {
            return
        }
        const rfb = this.rfb
        this.rfb = null
        try {
            rfb.disconnect()
        } catch (err) {
            console.error('[session] disconnect failed', err.message)
        }
    }

    stop() {
        this.isWanted = false
        clearTimeout(this.retryTimer)
        this.close()
        this.onState('idle', 'Disconnected')
    }

    /**
     * Stop (video is live) or restart (video dropped) the VNC picture. Input
     * keeps flowing either way.
     */
    setPicturePaused(isPaused) {
        if (isPaused === isPicturePaused) {
            return
        }
        isPicturePaused = isPaused
        const fb = this.framebufferSize()
        if (!isPaused && this.isConnected() && fb) {
            // Full, non-incremental refresh restarts noVNC's request loop
            sendUpdateRequest(this.rfb._sock, false, 0, 0, fb.width, fb.height)
        }
    }

    setQuality(level) {
        this.qualityLevel = level
        if (this.rfb) {
            this.rfb.qualityLevel = level
        }
    }

    /**
     * Send one key transition. keysym is an X11 keysym number.
     */
    sendKey(keysym, isDown) {
        if (!this.isConnected()) {
            return
        }
        this.rfb.sendKey(keysym, null, isDown)
    }

    /**
     * Send a pointer event in framebuffer pixels.
     */
    sendPointer(x, y, mask) {
        if (!this.isConnected()) {
            return
        }
        // RFB.sendPointer doesn't exist publicly; _sendMouse expects scaled
        // canvas coords, so we write the protocol message with fb coords
        RFB.messages.pointerEvent(this.rfb._sock, x, y, mask)
    }

    /**
     * Size of the visible part of the Mac's current cursor image, or null.
     */
    cursorSize() {
        const image = this.rfb && this.rfb._cursorImage
        if (!image || !image.w || !image.h) {
            return null
        }
        let minX = image.w
        let maxX = -1
        let minY = image.h
        let maxY = -1
        for (let y = 0; y < image.h; y++) {
            for (let x = 0; x < image.w; x++) {
                if (image.rgbaPixels[(y * image.w + x) * 4 + 3] > CURSOR_ALPHA_MIN) {
                    minX = Math.min(minX, x)
                    maxX = Math.max(maxX, x)
                    minY = Math.min(minY, y)
                    maxY = Math.max(maxY, y)
                }
            }
        }
        return maxX < 0 ? null : { width: maxX - minX + 1, height: maxY - minY + 1 }
    }

    /**
     * True when the Mac is showing its text I-beam (tall and thin), i.e. the
     * pointer is over something you can type in.
     */
    isTextCursor() {
        const size = this.cursorSize()
        return Boolean(size) && size.height >= IBEAM_MIN_HEIGHT && size.height / size.width >= IBEAM_MIN_RATIO
    }

    framebufferSize() {
        const canvas = this.target.querySelector('canvas')
        if (!canvas || !canvas.width) {
            return null
        }
        return { width: canvas.width, height: canvas.height, canvas }
    }
}
