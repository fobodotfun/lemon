import { $, bindTap, copyText, el, pickSegment } from './dom.js'
import { DevicesSheet } from './devices.js'
import { PUSH_STATE } from './push.js'
import { bindSheet } from './sheet.js'
import { TapTest } from './taptest.js'

const SETTINGS_KEY = 'lemon.settings'
const DEFAULT_SETTINGS = { quality: 6, pointerSpeed: 1, isReverseScroll: false }
// The Notifications button, per push state: [label, can be tapped]
const NOTIFY_BUTTON = {
    [PUSH_STATE.unsupported]: ['Add to Home Screen first', false],
    [PUSH_STATE.notInstalled]: ['Not set up on the Mac', false],
    [PUSH_STATE.blocked]: ['Blocked in iOS Settings', false],
    [PUSH_STATE.off]: ['Turn on', true],
    [PUSH_STATE.on]: ['On', true],
}
// The Screen's connection in a word, per state; a busy state shows the Session's own text
const CONNECTION_TEXT = { idle: 'Not connected', connected: 'Connected' }

/**
 * This phone's own settings (picture quality, pointer speed, scroll
 * direction), saved in localStorage; defaults for anything missing.
 */
export function loadSettings() {
    try {
        return { ...DEFAULT_SETTINGS, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') }
    } catch (err) {
        console.error('[settings] bad saved settings, using defaults', err.message)
        return { ...DEFAULT_SETTINGS }
    }
}

/**
 * The Settings sheet: the Screen (connection, picture, pointer, saved
 * sign-in), this phone (notifications, paired devices, a code for
 * another phone), the Mac (whether Lemon is working on it, and whether its
 * screen takes this phone's shape: display.js) and About, where
 * the version always shows and the diagnostics, and the intro once more
 * (intro.js), open on a tap. `settings` is
 * the object loadSettings() returned; it is changed in place, so everything
 * holding it sees the new values. getInfo() returns { statusText, state,
 * build, facts: [[label, value]] }.
 */
export class SettingsSheet {
    constructor({ settings, session, shape, health, push, api, getInfo, onReplayIntro, onToast }) {
        this.settings = settings
        this.session = session
        this.shape = shape
        this.health = health
        this.push = push
        this.api = api
        this.getInfo = getInfo
        this.onReplayIntro = onReplayIntro
        this.onToast = onToast
        this.sheetEl = $('settings')
        this.pushState = PUSH_STATE.unsupported
        this.pushConfig = { isReady: false, publicKey: '' }
        this.devices = new DevicesSheet(this.sheetEl.parentElement, {
            api,
            onToast,
            onCount: (count) => { $('devices-count').textContent = String(count) },
        })
        this.bind()
    }

    bind() {
        const bindSeg = (id, onPick) => {
            $(id).addEventListener('click', (e) => {
                const btn = e.target.closest('button')
                if (btn) {
                    onPick(btn.dataset.v)
                    this.paint()
                }
            })
        }
        bindSeg('seg-quality', (v) => {
            this.settings.quality = Number(v)
            this.session.setQuality(this.settings.quality)
            this.save()
        })
        bindSeg('seg-speed', (v) => {
            this.settings.pointerSpeed = Number(v)
            this.save()
        })
        $('in-reverse').addEventListener('change', (e) => {
            this.settings.isReverseScroll = e.target.checked
            this.save()
        })
        $('in-match').addEventListener('change', (e) => this.setMatch(e.target.checked))
        $('btn-forget').addEventListener('click', () => {
            this.session.forgetCreds()
            $('in-remember').checked = false
            this.onToast('Password forgotten on this phone', 'ok')
        })
        $('btn-reconnect').addEventListener('click', () => {
            this.close()
            this.session.reconnectNow()
        })
        $('btn-pair-code').addEventListener('click', () => this.showPairCode())
        $('btn-notify').addEventListener('click', () => this.toggleNotifications())
        $('row-devices').addEventListener('click', () => this.devices.show())
        $('row-about').addEventListener('click', () => this.toggleAbout())
        $('btn-copy-info').addEventListener('click', () => this.copyInfo())
        $('btn-replay-intro').addEventListener('click', () => {
            this.close()
            this.onReplayIntro()
        })
        $('btn-tap-test').addEventListener('click', () => {
            this.close()
            new TapTest({ onToast: this.onToast }).open()
        })
        bindTap($('home-settings'), () => this.open())
        bindSheet(this.sheetEl, () => this.close())
    }

    open() {
        this.health.refresh()
        this.devices.load()
        this.paintInfo()
        this.setAboutOpen(false)
        $('pair-code-out').classList.add('hidden')
        $('match-error').classList.add('hidden')
        this.sheetEl.querySelector('.sheet-body').scrollTop = 0
        this.sheetEl.classList.add('open')
        // Segments are measured, so they are painted once the sheet is laid out
        this.paint()
    }

    close() {
        this.devices.close()
        this.sheetEl.classList.remove('open')
    }

    paint() {
        pickSegment($('seg-quality'), this.settings.quality)
        pickSegment($('seg-speed'), this.settings.pointerSpeed)
        $('in-reverse').checked = this.settings.isReverseScroll
        $('in-match').checked = this.shape.isOn
    }

    /**
     * "Match my phone's shape" is the Mac's own setting, so the switch only
     * shows what the Mac answered. A Mac that cannot do it says why, in words
     * too long for a toast: they take the place of the line under the switch.
     */
    async setMatch(isOn) {
        $('in-match').disabled = true
        $('match-error').classList.add('hidden')
        try {
            await this.shape.setOn(isOn)
        } catch (err) {
            console.error('[display]', err.message)
            $('match-error').textContent = err.message
            $('match-error').classList.remove('hidden')
        }
        $('in-match').disabled = false
        this.paint()
    }

    /**
     * The connection line, the version, and the diagnostics behind About.
     */
    paintInfo() {
        const { statusText, state, build, facts } = this.getInfo()
        $('settings-status').textContent = CONNECTION_TEXT[state] || statusText
        $('settings-status').dataset.state = state
        // Nothing to reconnect while it is connected or already trying
        $('btn-reconnect').classList.toggle('hidden', state === 'connected' || state === 'connecting')
        $('about-version').textContent = `Version ${build}`
        this.facts = [['Version', build], ...facts]
        $('about-list').replaceChildren(...this.facts.flatMap(([label, value]) => [el('dt', {}, label), el('dd', {}, value)]))
    }

    save() {
        localStorage.setItem(SETTINGS_KEY, JSON.stringify(this.settings))
    }

    setAboutOpen(isOpen) {
        $('row-about').setAttribute('aria-expanded', String(isOpen))
        $('about-details').classList.toggle('hidden', !isOpen)
    }

    toggleAbout() {
        const isOpen = $('row-about').getAttribute('aria-expanded') !== 'true'
        this.setAboutOpen(isOpen)
        if (isOpen) {
            $('about-details').scrollIntoView({ block: 'nearest', behavior: 'smooth' })
        }
    }

    /**
     * The diagnostics as text, for a bug report.
     */
    async copyInfo() {
        const text = this.facts.map(([label, value]) => `${label}: ${value}`).join('\n')
        const isCopied = await copyText(text)
        this.onToast(isCopied ? 'Diagnostics copied' : 'Could not copy', isCopied ? 'ok' : 'bad')
    }

    /**
     * A one-time code for another phone: saves a trip back to the Mac for
     * `lemon pair`.
     */
    async showPairCode() {
        const out = $('pair-code-out')
        $('btn-pair-code').disabled = true
        try {
            const { code } = await this.api.pairCode()
            $('pair-code-text').textContent = code
            $('pair-code-note').textContent = 'Type it on the other phone’s pairing screen. It works once, for 10 minutes.'
        } catch (err) {
            console.error('[pairing]', err.message)
            $('pair-code-text').textContent = ''
            $('pair-code-note').textContent = `Could not get a code: ${err.message}`
        } finally {
            out.classList.remove('hidden')
            out.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
            $('btn-pair-code').disabled = false
        }
    }

    /**
     * Follow the Mac's push setup (from every inbox update) and show what the
     * Notifications button can do.
     */
    async refreshNotifications(config) {
        this.pushConfig = config
        await this.push.init(config)
        this.pushState = await this.push.state()
        const [label, canTap] = NOTIFY_BUTTON[this.pushState]
        $('btn-notify').textContent = label
        $('btn-notify').disabled = !canTap
        $('btn-notify').classList.toggle('on', this.pushState === PUSH_STATE.on)
        $('btn-notify').setAttribute('aria-pressed', String(this.pushState === PUSH_STATE.on))
    }

    /**
     * Runs straight from the tap: iOS only shows its permission prompt then.
     */
    async toggleNotifications() {
        try {
            if (this.pushState === PUSH_STATE.on) {
                await this.push.disable()
                this.onToast('Notifications are off')
            } else {
                await this.push.enable()
                this.onToast('Notifications are on', 'ok')
            }
        } catch (err) {
            console.error('[push]', err.message)
            this.onToast(`Notifications: ${err.message}`, 'bad')
        }
        this.refreshNotifications(this.pushConfig)
    }
}
