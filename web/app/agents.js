import { el, icon } from './dom.js'

// What this phone's owner runs on the Mac, as picked in the intro (intro.js): one of the kinds below
const AGENT_KEY = 'lemon.agent'

// server/sessions.py NAME_PATTERN allows a session's name this many characters
export const SESSION_NAME_MAX_CHARS = '40'

export const AGENT_CLAUDE = 'claude'
export const AGENT_CODEX = 'codex'
export const AGENT_COMMAND = 'command'

/**
 * Every kind of session the Mac can run (server/sessions.py), with the mark
 * and colour class it wears in a list and the name people know it by.
 */
export const AGENTS = {
    [AGENT_CLAUDE]: { icon: 'i-claude', cls: 'claude', label: 'Claude Code' },
    [AGENT_CODEX]: { icon: 'i-openai', cls: 'codex', label: 'Codex' },
    [AGENT_COMMAND]: { icon: 'i-terminal', cls: 'shell', label: 'Command' },
}

/**
 * The tile a kind of session leads its row with: the agent's own mark on its
 * colour. An unknown kind is drawn as a plain command.
 */
export function agentMark(kind) {
    const agent = AGENTS[kind] || AGENTS[AGENT_COMMAND]
    return el('span', { class: `lead-icon agent ${agent.cls}`, 'aria-hidden': 'true' }, icon(agent.icon))
}

/**
 * The kind picked in the intro, or '' when nothing was: it leads the
 * Commands sheet's agent commands and is what a new session starts as.
 */
export function preferredAgent() {
    const kind = localStorage.getItem(AGENT_KEY)
    return AGENTS[kind] ? kind : ''
}

export function setPreferredAgent(kind) {
    localStorage.setItem(AGENT_KEY, kind)
}
