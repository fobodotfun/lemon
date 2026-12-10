import { AGENT_CLAUDE, AGENT_CODEX, AGENT_COMMAND, AGENTS, SESSION_NAME_MAX_CHARS, agentMark, preferredAgent, setPreferredAgent } from './agents.js'
import { el, icon, paintCover } from './dom.js'
import { REACH_TEXT } from './home.js'
import { desktopArt, shapeArt } from './introart.js'
import { PUSH_STATE } from './push.js'

// The intro this phone has been through. Raise the version when a later intro
// asks something new, and every phone sees it once more
const INTRO_VERSION = 1
const SEEN_KEY = 'lemon.intro'
// The notification question was answered here once, either way
const NOTIFY_ANSWERED_KEY = 'lemon.intro.notify'
// Left by versions before the intro: Home's notification card kept its answer
// in the first, the typing hint (which the tour replaced) in the second
const OLD_NOTIFY_KEY = 'lemon.notifyAsked'
const OLD_HINT_KEY = 'lemon.hint.typing'
// Each step is an entry in the browser's history, so the back gesture steps back
const HISTORY_STEP = 'intro'
const HISTORY_DEPTH = 'introDepth'
const SWIPE_MIN_PX = 56
const CLOSE_MS = 450
// Three beats in ten seconds
const BEAT_MS = 3300
// The Mac answers but no picture has come: stop promising one
const PICTURE_LATE_MS = 8000
const HOME_FOLDER = '~'
// server/sessions.py create(): its words for an agent the Mac does not have
const NOT_INSTALLED = /is not installed/
// The Mac's picture before anything is known of its shape
const DEFAULT_MAC_SHAPE = 1.6
const MIN_MAC_SHAPE = 1.25
const MAX_MAC_SHAPE = 2.2
const LATER = 'You can change this later in Settings.'
const IDLE_TEXT = {
    waking: 'Waking up your Mac…',
    late: 'Your Mac is connected. Its picture will show on Home.',
    down: 'Can’t reach your Mac right now. You can still set things up.',
}
const SHAPE_CHOICES = [
    { value: true, title: 'Match my phone’s shape', text: 'Your Mac reshapes to fit while you’re connected. A monitor plugged into it shows that shape too.' },
    { value: false, title: 'Leave my Mac alone', text: 'Your Mac keeps its own shape. You zoom and pan.' },
]
const AGENT_CHOICES = [
    { value: AGENT_CLAUDE, title: AGENTS[AGENT_CLAUDE].label, text: 'Anthropic’s agent' },
    { value: AGENT_CODEX, title: AGENTS[AGENT_CODEX].label, text: 'OpenAI’s agent' },
    { value: AGENT_COMMAND, title: 'Just a terminal', text: 'No agent, only a shell' },
]
// The tour's beats: what the picture shows, and the line beside it
const BEATS = [
    { id: 'keyboard', icon: 'i-keyboard', title: 'Keyboard', touch: 'Bottom left. Tap it to type on your Mac.', keys: 'Just type. Your keyboard goes to your Mac.' },
    { id: 'more', icon: 'i-more', title: 'More', touch: 'Bottom right. Commands, zoom and Home.', keys: 'Bottom right. Commands, zoom and Home.' },
    { id: 'waiting', icon: 'i-key', title: 'Waiting for you', touch: 'On Home. What your Mac asks for, ready to answer.', keys: 'On Home. What your Mac asks for, ready to answer.' },
]

/**
 * What the Mac said no to, as a line for the person holding the phone. The
 * Mac's refusals are written for them; anything else is the network.
 */
function reason(err) {
    if (!err.status) {
        return 'Can’t reach your Mac right now.'
    }
    const text = err.message.replace(/\.$/, '')
    return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`
}

function logo(cls = 'logo') {
    return el('img', { class: cls, src: 'icons/icon-180.png', alt: '' })
}

/**
 * One question's answers as large cards, one picked at a time (a radio
 * group). choices: [{ value, title, text }]; buildPicture(choice) draws each
 * card's picture; onPick(value) hears a tap. pick(value) marks one without a tap.
 */
function choiceGroup({ label, cls, choices, buildPicture, onPick }) {
    const cards = new Map()
    const pick = (value) => cards.forEach((card, other) => card.setAttribute('aria-checked', String(other === value)))
    const groupEl = el('div', { class: `intro-choices ${cls}`, role: 'radiogroup', 'aria-label': label }, choices.map((choice) => {
        const card = el('button', { class: 'intro-choice', type: 'button', role: 'radio', 'aria-checked': 'false' }, [
            buildPicture(choice),
            el('span', { class: 'intro-choice-text' }, [el('b', {}, choice.title), el('span', {}, choice.text)]),
            el('span', { class: 'intro-check', 'aria-hidden': 'true' }, [icon('i-check')]),
        ])
        card.addEventListener('click', () => {
            pick(choice.value)
            onPick(choice.value)
        })
        cards.set(choice.value, card)
        return card
    }))
    return { el: groupEl, pick }
}

/**
 * The walkthrough a phone gets the first time the installed app is let in:
 * a welcome with the Mac live, then one choice per step (how the Mac's
 * screen should look here, notifications, what runs on the Mac) and a short
 * tour of the three things worth knowing. Every choice is one the app has
 * anyway (Settings, New session), so skipping loses nothing, and a Mac that
 * cannot be reached or says no only costs a line of text: no step can trap
 * anyone. Seen once per phone (isDue), and again from Settings › About.
 *
 * getPhoneSize() and getMacSize() return { width, height } (the Mac's may be
 * null); getSessions() the sessions the Mac lists; onPushChange() and
 * onSessionStarted() tell the app what the intro changed.
 */
export class Intro {
    constructor({ hostEl, api, push, shape, isTouch, getPhoneSize, getMacSize, getSessions, onPushChange, onSessionStarted }) {
        this.hostEl = hostEl
        this.api = api
        this.push = push
        this.shape = shape
        this.isTouch = isTouch
        this.getPhoneSize = getPhoneSize
        this.getMacSize = getMacSize
        this.getSessions = getSessions
        this.onPushChange = onPushChange
        this.onSessionStarted = onSessionStarted
        this.rootEl = null
        this.mac = { name: '', reach: 'checking' }
        this.isLive = false
        this.isReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
        if (localStorage.getItem(OLD_NOTIFY_KEY)) {
            // Someone who answered Home's card is not asked again
            localStorage.setItem(NOTIFY_ANSWERED_KEY, '1')
        }
        localStorage.removeItem(OLD_NOTIFY_KEY)
        localStorage.removeItem(OLD_HINT_KEY)
        window.addEventListener('popstate', (e) => this.handleHistory(e.state))
    }

    /**
     * Has this phone still to see the intro (this version of it)?
     */
    isDue() {
        return Number(localStorage.getItem(SEEN_KEY) || 0) < INTRO_VERSION
    }

    isOpen() {
        return Boolean(this.rootEl)
    }

    /**
     * isReplay: asked for from Settings, so nothing is held back for having been answered before.
     */
    open({ isReplay = false } = {}) {
        if (this.isOpen()) {
            return
        }
        this.isReplay = isReplay
        this.isBusy = false
        this.current = null
        this.steps = [this.buildWelcome(), this.buildShape(), this.buildNotify(), this.buildAgent(), this.buildTour()]
        this.backEl = el('button', { class: 'round-btn glass intro-back', type: 'button', 'aria-label': 'Back' }, [icon('i-chevron')])
        this.backEl.addEventListener('click', () => this.back())
        this.dotsEl = el('div', { class: 'intro-dots', role: 'img' })
        this.skipEl = el('button', { class: 'link intro-skip', type: 'button' }, 'Skip')
        this.skipEl.addEventListener('click', () => this.finish())
        const pagesEl = el('div', { class: 'intro-pages' }, this.steps.map((step) => step.pageEl))
        this.bindSwipe(pagesEl)
        this.rootEl = el('div', { class: 'intro', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Welcome to Lemon' }, [
            el('header', { class: 'intro-bar' }, [this.backEl, this.dotsEl, this.skipEl]),
            pagesEl,
        ])
        // Nothing of the app behind can be reached, by finger, keyboard or screen reader
        this.others = [...this.hostEl.children]
        this.others.forEach((other) => { other.inert = true })
        this.hostEl.append(this.rootEl)
        this.paintMac()
        this.show(this.steps[0])
        if (isReplay) {
            // Over Home it fades in: once laid out, so the first paint is the start of the fade
            requestAnimationFrame(() => this.rootEl && this.rootEl.classList.add('open'))
        } else {
            // The first thing a new phone sees: there at once, Home never flashes by
            this.rootEl.classList.add('open')
        }
    }

    /**
     * Done or skipped: this phone has seen it. Every step taken leaves the
     * history, so the back gesture is Home's again.
     */
    finish() {
        if (!this.isOpen()) {
            return
        }
        localStorage.setItem(SEEN_KEY, String(INTRO_VERSION))
        const depth = (history.state && history.state[HISTORY_DEPTH]) || 0
        const rootEl = this.rootEl
        this.current.leave()
        this.rootEl = null
        this.others.forEach((other) => { other.inert = false })
        clearTimeout(this.lateTimer)
        rootEl.classList.remove('open')
        rootEl.classList.add('closing')
        setTimeout(() => rootEl.remove(), CLOSE_MS)
        if (depth > 0) {
            history.go(-depth)
        }
    }

    /**
     * The Mac's name and whether the phone reaches it ('checking', 'ok' or 'down'), as the app learns them.
     */
    setMac({ name, reach }) {
        this.mac = { name: name || this.mac.name, reach: reach || this.mac.reach }
        if (this.isOpen()) {
            this.paintMac()
        }
    }

    /**
     * The Mac's picture (the live video) went live or stopped.
     */
    setLive(isLive) {
        this.isLive = isLive
        if (this.isOpen()) {
            this.paintMac()
        }
    }

    /**
     * Every decoded frame of the Mac: into the step showing, if it has a picture of it.
     */
    paint(source) {
        if (this.isOpen() && this.current.liveEl) {
            paintCover(this.current.liveEl, source)
        }
    }

    paintMac() {
        const { name, reach } = this.mac
        this.rootEl.classList.toggle('live', this.isLive)
        this.nameEl.textContent = name || 'Your Mac'
        this.reachEl.dataset.state = reach
        this.reachEl.setAttribute('aria-label', REACH_TEXT[reach])
        const idle = reach === 'down' ? 'down' : this.isPictureLate && reach === 'ok' ? 'late' : 'waking'
        this.idleTextEl.textContent = IDLE_TEXT[idle]
        this.idleEl.classList.toggle('settled', idle !== 'waking')
    }

    /**
     * One step's page: a title, what it shows, and its actions pinned below
     * with one calm line (`note`) for when something did not work.
     */
    buildPage({ id, title, sub, content, actions }) {
        const titleEl = el('h1', { class: 'intro-title', tabindex: '-1' }, title)
        const noteEl = el('p', { class: 'intro-note hidden', role: 'status' })
        const pageEl = el('section', { class: `intro-page intro-${id}`, 'aria-label': title }, [
            el('div', { class: 'intro-scroll scroll' }, [
                el('div', { class: 'intro-content' }, [titleEl, ...(sub ? [el('p', { class: 'intro-sub' }, sub)] : []), ...content]),
            ]),
            el('footer', { class: 'intro-foot' }, [noteEl, ...actions]),
        ])
        const note = (text) => {
            noteEl.textContent = text
            noteEl.classList.toggle('hidden', !text)
        }
        return { id, pageEl, titleEl, note, isOffered: async () => true, commit: async () => true, enter: () => {}, leave: () => {} }
    }

    button(cls, label, onTap) {
        const button = el('button', { class: cls, type: 'button' }, label)
        button.addEventListener('click', onTap)
        return button
    }

    buildWelcome() {
        this.nameEl = el('span', { class: 'mac-name' })
        this.reachEl = el('span', { class: 'reach', role: 'img' })
        this.idleTextEl = el('span', {})
        this.idleEl = el('span', { class: 'intro-idle' }, [logo(), this.idleTextEl])
        const liveEl = el('canvas', { class: 'intro-live', 'aria-hidden': 'true' })
        const size = this.getMacSize()
        const shape = size ? Math.max(MIN_MAC_SHAPE, Math.min(MAX_MAC_SHAPE, size.width / size.height)) : DEFAULT_MAC_SHAPE
        const macEl = el('div', { class: 'intro-mac', style: `--mac-shape: ${shape}` }, [
            liveEl,
            this.idleEl,
            el('span', { class: 'mac-pill glass' }, [logo(), this.reachEl, this.nameEl]),
        ])
        const step = this.buildPage({
            id: 'welcome',
            title: 'Your Mac, from your phone.',
            sub: 'A few quick choices and you’re in. You can change them all later in Settings.',
            content: [macEl],
            actions: [this.button('cta', 'Get started', () => this.forward())],
        })
        step.liveEl = liveEl
        step.enter = () => {
            clearTimeout(this.lateTimer)
            this.isPictureLate = false
            this.lateTimer = setTimeout(() => {
                this.isPictureLate = true
                if (this.isOpen()) {
                    this.paintMac()
                }
            }, PICTURE_LATE_MS)
        }
        return step
    }

    /**
     * "Match my phone's shape" or not: the Mac's own setting (display.js),
     * shown as it stands and changed on the way to the next step.
     */
    buildShape() {
        let picked = false
        const group = choiceGroup({
            label: 'Your Mac’s screen on this phone',
            cls: 'pictures',
            choices: SHAPE_CHOICES,
            buildPicture: (choice) => shapeArt({ phone: this.getPhoneSize(), mac: this.getMacSize(), isMatched: choice.value }),
            onPick: (value) => { picked = value },
        })
        const step = this.buildPage({
            id: 'shape',
            title: 'How should your Mac’s screen look on this phone?',
            content: [group.el],
            actions: [this.button('cta', 'Continue', () => this.forward())],
        })
        const pick = (value) => {
            picked = value
            group.pick(value)
        }
        step.enter = () => pick(this.shape.isOn)
        step.commit = async () => {
            step.note('')
            if (picked === this.shape.isOn) {
                return true
            }
            try {
                await this.shape.setOn(picked)
                return true
            } catch (err) {
                console.error('[intro] display', err.message)
                // Back to what the Mac really does, so going on from here changes nothing
                pick(this.shape.isOn)
                step.note(`${reason(err)} ${LATER}`)
                return false
            }
        }
        return step
    }

    /**
     * Asked only where the answer is still open: push works here, the Mac
     * is set up for it, and iOS has not been answered either way.
     */
    buildNotify() {
        const banner = el('div', { class: 'intro-banner', 'aria-hidden': 'true' }, [
            logo('logo intro-banner-icon'),
            el('span', { class: 'lead-text' }, [
                // What the Mac really sends (server/push.py NOTIFICATION)
                el('b', {}, ['Lemon', el('small', {}, 'now')]),
                el('span', {}, 'A request is waiting on your Mac'),
            ]),
        ])
        const later = this.button('link', 'Not now', () => this.forward())
        const turnOn = this.button('cta', 'Turn on', async () => {
            turnOn.disabled = true
            try {
                // First thing in the tap: iOS only shows its prompt from a user gesture
                await this.push.enable()
                this.onPushChange()
                this.forward()
            } catch (err) {
                console.error('[intro] push', err.message)
                step.note('Notifications are off for now. You can turn them on in Settings.')
                turnOn.classList.add('hidden')
                later.className = 'cta'
                later.textContent = 'Continue'
            }
        })
        const step = this.buildPage({
            id: 'notify',
            title: 'Get a ping when your Mac needs you.',
            sub: 'A key or a file your agent is waiting for.',
            content: [banner],
            actions: [turnOn, later],
        })
        step.isOffered = async () => {
            if (!this.push.isSupported() || Notification.permission !== 'default') {
                return false
            }
            const isAnswered = !this.isReplay && localStorage.getItem(NOTIFY_ANSWERED_KEY)
            return !isAnswered && (await this.push.state()) === PUSH_STATE.off
        }
        step.commit = async () => {
            localStorage.setItem(NOTIFY_ANSWERED_KEY, '1')
            return true
        }
        return step
    }

    /**
     * What runs on the Mac: remembered on this phone (agents.js), and for an
     * agent the offer to start its first session, so Home has one to show.
     */
    buildAgent() {
        let picked = ''
        // Started, or the Mac has no such agent: nothing left to offer
        let isSettled = false
        const nameEl = el('input', { type: 'text', maxlength: SESSION_NAME_MAX_CHARS, autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false', autocomplete: 'off', 'aria-label': 'Session name' })
        const offerEl = el('label', { class: 'field intro-offer hidden' }, [
            el('span', {}, 'Start a session now'),
            nameEl,
            el('small', { class: 'field-help' }, 'In your home folder. It keeps running when you close Lemon.'),
        ])
        const later = this.button('link', 'Not now', () => this.forward())
        const primary = this.button('cta', 'Continue', () => (isOffering() ? start() : this.forward()))
        const isOffering = () => picked !== '' && picked !== AGENT_COMMAND && !isSettled
        const paint = () => {
            offerEl.classList.toggle('hidden', !isOffering())
            later.classList.toggle('hidden', !isOffering())
            primary.textContent = isOffering() ? 'Start session' : 'Continue'
        }
        const start = async () => {
            primary.disabled = true
            step.note('')
            try {
                await this.api.startSession({ name: nameEl.value.trim(), kind: picked, cwd: HOME_FOLDER, command: '' })
                isSettled = true
                this.onSessionStarted()
                this.forward()
            } catch (err) {
                console.error('[intro] session', err.message)
                if (NOT_INSTALLED.test(err.message)) {
                    isSettled = true
                    step.note(`${AGENTS[picked].label} isn’t installed on your Mac. Once it is, start a session from Home.`)
                } else {
                    step.note(reason(err))
                }
            }
            primary.disabled = false
            paint()
        }
        const group = choiceGroup({
            label: 'What you run on your Mac',
            cls: 'rows',
            choices: AGENT_CHOICES,
            buildPicture: (choice) => agentMark(choice.value),
            onPick: (value) => {
                picked = value
                isSettled = false
                setPreferredAgent(value)
                nameEl.value = this.freeName(value)
                step.note('')
                paint()
            },
        })
        const step = this.buildPage({
            id: 'agent',
            title: 'What do you run on your Mac?',
            content: [group.el, offerEl],
            actions: [primary, later],
        })
        step.enter = () => {
            picked = preferredAgent()
            group.pick(picked)
            nameEl.value = picked ? this.freeName(picked) : ''
            paint()
        }
        return step
    }

    /**
     * A session name the Mac does not have yet: the agent's own, then -2, -3…
     */
    freeName(kind) {
        const taken = new Set(this.getSessions().map((session) => session.name))
        let name = kind
        for (let count = 2; taken.has(name); count += 1) {
            name = `${kind}-${count}`
        }
        return name
    }

    /**
     * Three beats, drawn with the app's own parts: the two floating buttons
     * on the Mac's picture (and the menu behind the second), then Home's
     * sheet with a request on it. It plays by itself and a tap on a line
     * shows that beat; with reduced motion nothing moves until tapped.
     */
    buildTour() {
        const liveEl = el('canvas', { class: 'intro-live', 'aria-hidden': 'true' })
        const fab = (cls, iconName) => el('span', { class: `fab ${cls}` }, [icon(iconName)])
        const dock = el('span', { class: 'bar dock' }, ['i-commands', 'i-expand', 'i-home'].map((name) => el('span', { class: 'bar-btn' }, [icon(name)])))
        const waiting = el('div', { class: 'intro-stage-home' }, [
            el('span', { class: 'grab' }),
            el('b', { class: 'section-title' }, 'Waiting for you'),
            el('div', { class: 'card ask lead-row' }, [
                el('span', { class: 'lead-icon' }, [icon('i-key')]),
                el('span', { class: 'lead-text' }, [el('b', {}, 'Your Mac needs a key'), el('span', { class: 'mono' }, 'OPENAI_API_KEY')]),
                el('span', { class: 'cta small' }, 'Send'),
            ]),
        ])
        const stageEl = el('div', { class: 'intro-stage', 'aria-hidden': 'true' }, [desktopArt(), liveEl, fab('fab-kb', 'i-keyboard'), fab('fab-more', 'i-more'), dock, waiting])
        const rows = BEATS.map((beat) => {
            const row = el('button', { class: 'intro-beat lead-row', type: 'button' }, [
                el('span', { class: 'lead-icon' }, [icon(beat.icon)]),
                el('span', { class: 'lead-text' }, [el('b', {}, beat.title), el('span', {}, this.isTouch ? beat.touch : beat.keys)]),
            ])
            row.addEventListener('click', () => play(beat))
            return row
        })
        let timer = null
        const show = (beat) => {
            stageEl.dataset.beat = beat.id
            rows.forEach((row, index) => row.classList.toggle('on', BEATS[index] === beat))
        }
        const play = (beat) => {
            clearInterval(timer)
            show(beat)
            if (!this.isReducedMotion) {
                timer = setInterval(() => show(BEATS[(BEATS.findIndex((other) => other.id === stageEl.dataset.beat) + 1) % BEATS.length]), BEAT_MS)
            }
        }
        const step = this.buildPage({
            id: 'tour',
            title: 'You’re set.',
            content: [stageEl, el('div', { class: 'intro-beats' }, rows)],
            actions: [this.button('cta', 'Open Lemon', () => this.finish())],
        })
        step.liveEl = liveEl
        step.enter = () => play(BEATS[0])
        step.leave = () => clearInterval(timer)
        return step
    }

    /**
     * On to the next step that has something to ask, once this one's choice
     * is with the Mac. A step that could not save says so and stays.
     */
    async forward() {
        if (this.isBusy || !this.isOpen()) {
            return
        }
        this.isBusy = true
        try {
            const index = this.steps.indexOf(this.current)
            if (index === this.steps.length - 1 || !(await this.current.commit())) {
                return
            }
            while (!(await this.steps[index + 1].isOffered())) {
                this.steps.splice(index + 1, 1)[0].pageEl.remove()
            }
            // The intro was closed while the Mac was answering
            if (!this.isOpen()) {
                return
            }
            const next = this.steps[index + 1]
            const depth = ((history.state && history.state[HISTORY_DEPTH]) || 0) + 1
            history.pushState({ ...history.state, [HISTORY_STEP]: next.id, [HISTORY_DEPTH]: depth }, '')
            this.show(next)
        } finally {
            this.isBusy = false
        }
    }

    back() {
        if (this.steps.indexOf(this.current) > 0) {
            history.back()
        }
    }

    /**
     * The back gesture or button (and ours, which goes through it): show the step that entry was.
     */
    handleHistory(state) {
        if (!this.isOpen()) {
            return
        }
        const id = state && state[HISTORY_STEP]
        this.show(this.steps.find((step) => step.id === id) || this.steps[0])
    }

    show(step) {
        if (step === this.current) {
            return
        }
        if (this.current) {
            this.current.leave()
        }
        this.current = step
        const index = this.steps.indexOf(step)
        const isLast = index === this.steps.length - 1
        this.steps.forEach((other, at) => {
            other.pageEl.dataset.at = at < index ? 'before' : at > index ? 'after' : 'on'
            other.pageEl.inert = at !== index
        })
        this.backEl.classList.toggle('gone', index === 0)
        // The last step's own button is the way out
        this.skipEl.classList.toggle('gone', isLast)
        this.dotsEl.setAttribute('aria-label', `Step ${index + 1} of ${this.steps.length}`)
        if (this.dotsEl.children.length !== this.steps.length) {
            this.dotsEl.replaceChildren(...this.steps.map(() => el('i')))
        }
        // The same dots every time, so the long one glides to its new place
        Array.from(this.dotsEl.children).forEach((dot, at) => dot.classList.toggle('on', at === index))
        step.enter()
        step.titleEl.focus({ preventScroll: true })
    }

    /**
     * A sideways swipe steps on or back, like the pages of the phone's own setup.
     */
    bindSwipe(pagesEl) {
        let start = null
        pagesEl.addEventListener('pointerdown', (e) => {
            start = e.isPrimary && !e.target.closest('input') ? { x: e.clientX, y: e.clientY } : null
        })
        pagesEl.addEventListener('pointerup', (e) => {
            if (!start) {
                return
            }
            const dx = e.clientX - start.x
            const dy = e.clientY - start.y
            start = null
            if (Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) < 2 * Math.abs(dy)) {
                return
            }
            if (dx > 0) {
                this.back()
            } else {
                this.forward()
            }
        })
        pagesEl.addEventListener('pointercancel', () => { start = null })
    }
}
