import { STATUS_DENIED } from './api.js'

const RETRY_MS = 3000

/**
 * Keeps the phone's copy of what the Mac is waiting for (requests, files) up
 * to date with one long-poll at a time, paused while the app is in the
 * background, and calls onChange with every new state. One small request
 * every 25 seconds, so it is also how the app knows the Mac is reachable
 * (onReach) without the screen connection, and how it learns this phone
 * was unpaired (onDenied).
 */
export class Inbox {
    constructor({ api, onChange, onReach, onDenied }) {
        this.api = api
        this.onChange = onChange
        this.onReach = onReach
        this.onDenied = onDenied
        this.state = { requests: [], files: [], macName: '', push: { isReady: false, publicKey: '' } }
        this.stamp = ''
        this.abort = null
        document.addEventListener('visibilitychange', () => this.handleVisibility())
    }

    start() {
        this.run()
    }

    /**
     * What is waiting, per panel: secret requests, and file requests plus
     * files not fetched yet.
     */
    counts() {
        const secrets = this.state.requests.filter((request) => request.kind === 'secret').length
        const unopened = this.state.files.filter((file) => !file.picked_up).length
        return { secrets, files: this.state.requests.length - secrets + unopened }
    }

    /**
     * The number on the dock badge.
     */
    waitingCount() {
        const { secrets, files } = this.counts()
        return secrets + files
    }

    handleVisibility() {
        if (document.hidden && this.abort) {
            // iOS freezes background pages mid-request; start clean when we come back
            this.abort.abort()
        } else if (!document.hidden && !this.isRunning) {
            this.stamp = ''
            this.run()
        }
    }

    async run() {
        this.isRunning = true
        while (!document.hidden) {
            this.abort = new AbortController()
            try {
                const data = await this.api.inbox(this.stamp, this.abort.signal)
                this.stamp = data.stamp
                this.state = data
                this.onReach(true)
                this.onChange(data)
            } catch (err) {
                // An abort is us asking for a fresh poll (or going to the background)
                if (err.status === STATUS_DENIED) {
                    this.onDenied()
                    break
                }
                if (err.name !== 'AbortError') {
                    console.error('[inbox]', err.message)
                    this.onReach(false)
                    await new Promise((resolve) => setTimeout(resolve, RETRY_MS))
                }
            }
        }
        this.isRunning = false
    }

    /**
     * Ask again right now, after the phone itself changed something.
     */
    refresh() {
        this.stamp = ''
        if (this.abort) {
            this.abort.abort()
        }
    }
}
