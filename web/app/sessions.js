import { AGENT_CLAUDE, AGENT_COMMAND, AGENTS, SESSION_NAME_MAX_CHARS, agentMark, preferredAgent } from './agents.js'
import { el, formatAge, pickSegment, skeletonRow } from './dom.js'
import { Sheet } from './sheet.js'

const STATE_STOPPED = 'stopped'
const REASON_TEXT = {
    restart: 'Stopped by a restart',
    exited: 'Exited',
    stopped: 'Stopped',
}
const FOUND_NOTE = 'Started outside Lemon, so Lemon only shows it.'
const FOUND_NO_WAY_IN = 'Open the Screen to get to it.'
// What a new session runs, unless the intro was told otherwise (agents.js)
const DEFAULT_KIND = AGENT_CLAUDE
const DEFAULT_FOLDER = '~'
// Names, folders and commands: iOS must not capitalise or "correct" them
// autocomplete off: iOS offers "AutoFill Contact" on any field it takes for a person's name
const PLAIN_INPUT = { type: 'text', autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false', autocomplete: 'off' }
// Placeholders while the first list is on its way
const SKELETON_ROWS = 2
// Home is not a list of sessions: it shows this many, the rest behind one tap
const HOME_ROWS = 4

/**
 * Why a stopped session is not running, as one short line.
 */
function stoppedText(session) {
    const text = REASON_TEXT[session.reason] || REASON_TEXT.stopped
    return session.reason === 'exited' && session.exitStatus !== null ? `${text} (status ${session.exitStatus})` : text
}

/**
 * What can be done with one session: open it in the Terminal, open its
 * Claude chat, stop, reopen or forget it. An agent Lemon only found on the
 * Mac (session.isFound) is not Lemon's to stop: it can only be opened.
 */
class SessionSheet extends Sheet {
    constructor(hostEl, { api, onAttach }) {
        super(hostEl, '')
        this.api = api
        this.onAttach = onAttach
        this.lineEl = el('p', { class: 'sheet-sub' })
        this.actionsEl = el('div', { class: 'stack' })
        this.bodyEl.append(this.lineEl, this.errorEl, this.actionsEl)
    }

    show(session) {
        const agent = AGENTS[session.agent] || AGENTS[AGENT_COMMAND]
        const isStopped = session.state === STATE_STOPPED
        this.titleEl.textContent = session.name
        this.lineEl.replaceChildren(
            `${agent.label}${isStopped ? ` · ${stoppedText(session)}` : ''}${session.isFound ? ` · ${session.line}` : ''} · `,
            el('span', { class: 'mono' }, session.folder),
        )
        const buttons = []
        const add = (label, cls, onTap) => {
            const button = el('button', { class: cls, type: 'button' }, label)
            button.addEventListener('click', onTap)
            buttons.push(button)
        }
        const act = (action) => () => this.run(buttons, () => this.api.sessionAction(session.name, action))
        if (isStopped) {
            add('Reopen', 'cta', act('reopen'))
        } else {
            if (this.onAttach && session.hasTerminal) {
                add('Open in Terminal', 'cta', () => {
                    this.close()
                    this.onAttach(session)
                })
            }
            if (session.link) {
                // A real link, so iOS hands it to the Claude app when it is installed
                const chat = el('a', { class: session.hasTerminal ? 'ghost' : 'cta', href: session.link, target: '_blank', rel: 'noopener' }, 'Open the chat')
                buttons.push(chat)
            }
            if (!session.isFound) {
                add('Stop', 'ghost', act('stop'))
            }
        }
        if (session.isFound) {
            buttons.push(el('p', { class: 'fine' }, buttons.length > 0 ? FOUND_NOTE : `${FOUND_NOTE} ${FOUND_NO_WAY_IN}`))
        } else {
            // An adopted session is only forgotten; one Lemon started is also ended
            add(session.isAdopted || isStopped ? 'Remove from Lemon' : 'Stop and remove', 'link danger', act('remove'))
        }
        this.actionsEl.replaceChildren(...buttons)
        this.open()
    }
}

/**
 * Start a session: a name, what runs (Claude Code, Codex or any command) and
 * the folder on the Mac it runs in.
 */
class NewSessionSheet extends Sheet {
    constructor(hostEl, { api }) {
        super(hostEl, 'New session')
        this.api = api
        this.nameEl = el('input', { ...PLAIN_INPUT, maxlength: SESSION_NAME_MAX_CHARS, placeholder: 'api-refactor' })
        this.folderEl = el('input', { ...PLAIN_INPUT, placeholder: '~/code/api', class: 'mono' })
        this.commandEl = el('input', { ...PLAIN_INPUT, placeholder: 'npm run dev', class: 'mono' })
        this.commandFieldEl = el('label', { class: 'field hidden' }, [el('span', {}, 'Command'), this.commandEl])
        this.kindEl = el('div', { class: 'seg wide' }, Object.entries(AGENTS).map(([kind, agent]) => {
            const button = el('button', { type: 'button', 'data-v': kind }, agent.label)
            button.addEventListener('click', () => this.setKind(kind))
            return button
        }))
        this.submitEl = el('button', { class: 'cta', type: 'submit' }, 'Start')
        this.bodyEl.append(
            el('label', { class: 'field' }, [el('span', {}, 'Name'), this.nameEl]),
            el('div', { class: 'field' }, [el('span', {}, 'What it runs'), this.kindEl]),
            el('label', { class: 'field' }, [
                el('span', {}, 'Folder on your Mac'),
                this.folderEl,
                el('small', { class: 'field-help' }, 'Leave empty for your home folder.'),
            ]),
            this.commandFieldEl,
            this.errorEl,
            this.submitEl,
            el('p', { class: 'fine' }, 'It keeps running when you close Lemon.'),
        )
        this.bodyEl.addEventListener('submit', () => this.start())
    }

    setKind(kind) {
        this.kind = kind
        pickSegment(this.kindEl, kind)
        this.commandFieldEl.classList.toggle('hidden', kind !== AGENT_COMMAND)
    }

    show() {
        this.nameEl.value = ''
        this.folderEl.value = ''
        this.commandEl.value = ''
        this.open()
        // Once the sheet is laid out: the segment's highlight is measured
        this.setKind(preferredAgent() || DEFAULT_KIND)
    }

    start() {
        const body = {
            name: this.nameEl.value.trim(),
            kind: this.kind,
            cwd: this.folderEl.value.trim() || DEFAULT_FOLDER,
            command: this.kind === AGENT_COMMAND ? this.commandEl.value.trim() : '',
        }
        this.run([this.submitEl], () => this.api.startSession(body))
    }
}

/**
 * The Sessions list on Home: each long-running agent or command on the Mac
 * with what it is doing right now, in the shape the Mac's inbox reports
 * ({ id, name, agent, state: 'running' | 'stopped', reason, line, started, link,
 * isFound, isBusy, hasTerminal, ... }): Lemon's own sessions, then every other
 * agent the Mac found running (server/found.py). Home shows the first few
 * and the rest behind "Show all". Until the first list arrives it shows
 * placeholder rows; with no sessions, a small invitation to start one. A tap
 * on a session opens its actions (Reopen first on a stopped one).
 */
export class SessionsList {
    constructor({ api, hostEl, listEl, emptyEl, onAttach }) {
        this.listEl = listEl
        this.emptyEl = emptyEl
        this.sectionEl = listEl.closest('.section')
        this.sessionSheet = new SessionSheet(hostEl, { api, onAttach })
        this.newSheet = new NewSessionSheet(hostEl, { api })
        this.sectionEl.querySelectorAll('[data-new-session]').forEach((button) => {
            button.addEventListener('click', () => this.newSheet.show())
        })
        this.listEl.replaceChildren(...Array.from({ length: SKELETON_ROWS }, skeletonRow))
        this.sessions = []
        this.isExpanded = false
    }

    render(sessions) {
        this.sessions = sessions
        const shown = this.isExpanded ? sessions : sessions.slice(0, HOME_ROWS)
        const rows = shown.map((session) => this.buildCard(session))
        if (sessions.length > HOME_ROWS) {
            rows.push(this.buildToggle(sessions.length))
        }
        this.listEl.replaceChildren(...rows)
        const isEmpty = sessions.length === 0
        this.emptyEl.classList.toggle('hidden', !isEmpty)
        // With nothing listed, the invitation's own button is the one way in
        this.sectionEl.classList.toggle('is-empty', isEmpty)
    }

    buildToggle(total) {
        const toggle = el('button', { class: 'link show-all', type: 'button' }, this.isExpanded ? 'Show fewer' : `Show all ${total}`)
        toggle.addEventListener('click', () => {
            this.isExpanded = !this.isExpanded
            this.render(this.sessions)
        })
        return toggle
    }

    buildCard(session) {
        const agent = AGENTS[session.agent] || AGENTS[AGENT_COMMAND]
        const isStopped = session.state === STATE_STOPPED
        const side = isStopped
            ? el('span', { class: 'cta small' }, 'Reopen')
            : el('span', { class: 'session-age' }, session.started ? formatAge(session.started) : '')
        // A found agent that is waiting is quiet, like a stopped one; one that is working is lit
        const isQuiet = isStopped || (session.isFound && !session.isBusy)
        const card = el('button', { class: `card lead-row session${isStopped ? ' stopped' : ''}${isQuiet ? ' quiet' : ''}`, type: 'button' }, [
            agentMark(session.agent),
            el('span', { class: 'lead-text' }, [
                el('b', {}, [
                    el('i', { class: 'state-dot', role: 'img', 'aria-label': isStopped ? 'Stopped' : isQuiet ? 'Idle' : 'Running' }),
                    el('span', {}, session.name),
                ]),
                el('span', { class: 'mono' }, session.line || (isStopped ? stoppedText(session) : agent.label)),
            ]),
            side,
        ])
        card.addEventListener('click', () => this.sessionSheet.show(session))
        return card
    }
}
