import { el, formatBytes, icon, paintCover } from './dom.js'
import { HomeSheet } from './homesheet.js'
import { VIEW_FILES } from './layout.js'
import { SessionsList } from './sessions.js'

export const REACH_TEXT = { checking: 'Checking…', ok: 'Connected', down: 'Can’t reach your Mac' }
const IDLE_TEXT = { checking: 'Waking up your Mac…', ok: 'Waking up your Mac…', down: 'Can’t reach your Mac' }
/**
 * Home, the app's front door: the Mac live on top (a tap opens the Screen),
 * and a glass sheet below with what is waiting for you, anything on the Mac
 * that needs attention (health) and the sessions running on it
 * (onAttach(session) opens one in the Terminal). It only shows state and reports taps; the app decides what a
 * tap does.
 */
export class HomeView {
    constructor({ api, health, viewEl, liveEl, idleTextEl, macEl, nameEl, statusEl, downEl, waitingEl, cardsEl, sessionsEl, sessionsEmptyEl, onOpen, onAct, onAttach }) {
        this.liveEl = liveEl
        this.idleTextEl = idleTextEl
        this.macEl = macEl
        this.nameEl = nameEl
        this.statusEl = statusEl
        this.downEl = downEl
        this.waitingEl = waitingEl
        this.cardsEl = cardsEl
        this.onOpen = onOpen
        this.onAct = onAct
        this.viewEl = viewEl
        this.sessions = new SessionsList({ api, hostEl: viewEl.closest('.app'), listEl: sessionsEl, emptyEl: sessionsEmptyEl, onAttach })
        this.health = health
        this.sheet = new HomeSheet({ viewEl })
        this.isActive = false
        this.reach = 'checking'
    }

    /**
     * Home is showing (or not): only then is the Mac painted into it.
     */
    setActive(isActive) {
        this.isActive = isActive
    }

    /**
     * state: 'checking', 'ok' or 'down': can the phone reach the Mac's API.
     */
    setReach(state) {
        this.reach = state
        this.statusEl.dataset.state = state
        this.statusEl.setAttribute('aria-label', REACH_TEXT[state])
        this.idleTextEl.textContent = IDLE_TEXT[state]
        this.downEl.classList.toggle('hidden', state !== 'down')
        // Nothing loaded yet and no Mac to ask: the notice alone, not skeletons that never fill
        this.viewEl.classList.toggle('is-down', state === 'down')
    }

    /**
     * The Mac's picture (the live video) went live or stopped.
     */
    setLive(isLive) {
        this.macEl.classList.toggle('live', isLive)
    }

    /**
     * Copy the latest frame of the Mac into the top of Home, cropped to fill
     * it. Called for every decoded frame; does nothing while Home is hidden.
     */
    paint(source) {
        if (this.isActive) {
            paintCover(this.liveEl, source)
        }
    }

    /**
     * Show the latest inbox: the waiting cards, the sessions and the Mac's name.
     */
    render({ requests, files, macName, sessions }) {
        this.viewEl.classList.add('is-loaded')
        if (macName) {
            this.nameEl.textContent = macName
        }
        const cards = [
            ...requests.map((request) => this.buildRequestCard(request)),
            ...files.filter((file) => !file.picked_up).map((file) => this.buildFileCard(file)),
        ]
        this.cardsEl.replaceChildren(...cards)
        this.waitingEl.classList.toggle('hidden', cards.length === 0)
        this.sessions.render(sessions || [])
        this.health.refresh()
    }

    buildCard({ iconName, title, detail, action, onTap }) {
        // The whole card is the button: one big target, one clear action
        const card = el('button', { class: 'card ask lead-row', type: 'button' }, [
            el('span', { class: 'lead-icon' }, [icon(iconName)]),
            el('span', { class: 'lead-text' }, [el('b', {}, title), el('span', { class: 'mono' }, detail)]),
            el('span', { class: 'cta small' }, action),
        ])
        card.addEventListener('click', onTap)
        return card
    }

    buildRequestCard(request) {
        if (request.kind === 'secret') {
            return this.buildCard({
                iconName: 'i-key',
                title: request.note || 'Your Mac needs a key',
                detail: request.name,
                action: 'Send',
                onTap: () => this.onAct(request),
            })
        }
        return this.buildCard({
            iconName: 'i-file-up',
            title: request.note || 'Your Mac wants a file',
            detail: request.dest,
            action: 'Choose',
            onTap: () => this.onAct(request),
        })
    }

    buildFileCard(file) {
        return this.buildCard({
            iconName: 'i-file-down',
            title: file.note || 'Your Mac sent a file',
            detail: `${file.name} · ${formatBytes(file.size)}`,
            action: 'Open',
            onTap: () => this.onOpen(VIEW_FILES),
        })
    }
}
