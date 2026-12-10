const WORKER_URL = 'sw.js'

export const PUSH_STATE = {
    unsupported: 'unsupported',
    notInstalled: 'not-installed',
    blocked: 'blocked',
    off: 'off',
    on: 'on',
}

function decodeKey(base64Url) {
    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/')
    return Uint8Array.from(atob(base64), (ch) => ch.charCodeAt(0))
}

/**
 * Web Push for the home-screen app: registers the service worker, asks for
 * permission (only ever from a tap) and hands the subscription to the Mac,
 * which then sends "a request is waiting" when a CLI asks for something.
 */
export class PushSetup {
    constructor({ api, onOpenTool }) {
        this.api = api
        // A tapped notification names the tool it is about
        if (this.isSupported()) {
            navigator.serviceWorker.addEventListener('message', (e) => onOpenTool(e.data && e.data.tool))
        }
        this.publicKey = ''
        this.isServerReady = false
        this.registration = null
    }

    isSupported() {
        return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
    }

    /**
     * Register the worker and, if this phone already subscribed, remind the
     * Mac of it (the Mac forgets subscriptions when it is reinstalled).
     */
    async init({ isReady, publicKey }) {
        this.isServerReady = isReady
        this.publicKey = publicKey
        if (!this.isSupported() || this.registration) {
            return
        }
        try {
            this.registration = await navigator.serviceWorker.register(WORKER_URL)
            const subscription = await this.registration.pushManager.getSubscription()
            if (subscription && isReady) {
                await this.api.subscribePush(subscription.toJSON())
            }
        } catch (err) {
            console.error('[push] setup failed', err.message)
        }
    }

    async state() {
        if (!this.isSupported() || !this.registration) {
            return PUSH_STATE.unsupported
        }
        if (!this.isServerReady) {
            return PUSH_STATE.notInstalled
        }
        if (Notification.permission === 'denied') {
            return PUSH_STATE.blocked
        }
        const subscription = await this.registration.pushManager.getSubscription()
        return subscription ? PUSH_STATE.on : PUSH_STATE.off
    }

    /**
     * Must be called straight from a tap: iOS only shows the permission
     * prompt inside a user gesture.
     */
    async enable() {
        const permission = await Notification.requestPermission()
        if (permission !== 'granted') {
            throw new Error('Notifications were not allowed')
        }
        const subscription = await this.registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: decodeKey(this.publicKey),
        })
        try {
            await this.api.subscribePush(subscription.toJSON())
        } catch (err) {
            // A subscription the Mac does not know about would look "on" and never ring
            await subscription.unsubscribe()
            throw err
        }
    }

    async disable() {
        const subscription = await this.registration.pushManager.getSubscription()
        if (subscription) {
            await this.api.unsubscribePush(subscription.endpoint)
            await subscription.unsubscribe()
        }
    }
}
