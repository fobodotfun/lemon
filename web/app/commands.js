import KeyTable from '../core/input/keysym.js'
import { AGENT_CLAUDE, AGENT_CODEX } from './agents.js'
import { MOD } from './keys.js'
import { VIEW_SCREEN, VIEW_TERMINAL } from './layout.js'

const SWITCHER_HOLD_MS = 1100
const key = (c) => c.charCodeAt(0)

/**
 * ⌘⇥ that keeps ⌘ held between taps, so repeated taps walk through apps.
 */
export class AppSwitcher {
    constructor({ session }) {
        this.session = session
        this.timer = null
        this.isHeld = false
    }

    tap() {
        if (!this.isHeld) {
            this.session.sendKey(MOD.cmd.keysym, true)
            this.isHeld = true
        }
        this.session.sendKey(KeyTable.XK_Tab, true)
        this.session.sendKey(KeyTable.XK_Tab, false)
        clearTimeout(this.timer)
        this.timer = setTimeout(() => this.release(), SWITCHER_HOLD_MS)
    }

    release() {
        clearTimeout(this.timer)
        if (this.isHeld) {
            this.session.sendKey(MOD.cmd.keysym, false)
            this.isHeld = false
        }
    }
}

// What the Mac's own three-finger swipes do, as their keyboard shortcuts.
// Swiping left moves you to the desktop on the right, like on a real trackpad.
const SWIPE_ARROWS = {
    up: KeyTable.XK_Up,
    down: KeyTable.XK_Down,
    left: KeyTable.XK_Right,
    right: KeyTable.XK_Left,
}

/**
 * Three/four-finger swipe: up = Mission Control, down = App Exposé,
 * left/right = switch desktop or full-screen app.
 */
export function sendSwipe(keys, direction) {
    keys.sendCombo([MOD.ctrl.keysym], SWIPE_ARROWS[direction])
}

const ARROWS = [
    { label: '↑', name: 'Up', keysym: KeyTable.XK_Up, repeats: true },
    { label: '↓', name: 'Down', keysym: KeyTable.XK_Down, repeats: true },
    { label: '←', name: 'Left', keysym: KeyTable.XK_Left, repeats: true },
    { label: '→', name: 'Right', keysym: KeyTable.XK_Right, repeats: true },
]

/**
 * The row of keys above the iOS keyboard, per view. A key is one of:
 * { label, keysym } a key press, { mod } a sticky modifier, { char } a
 * character the iOS keyboard hides two layers deep. `repeats` keys repeat
 * while held.
 */
export const STRIP_KEYS = {
    [VIEW_TERMINAL]: [
        { label: 'esc', keysym: KeyTable.XK_Escape },
        { label: 'tab', keysym: KeyTable.XK_Tab },
        { mod: 'ctrl', label: 'ctrl' },
        ...ARROWS,
        ...[...'|~/-_$`*'].map((char) => ({ char })),
    ],
    [VIEW_SCREEN]: [
        { label: 'esc', keysym: KeyTable.XK_Escape },
        { label: 'tab', keysym: KeyTable.XK_Tab },
        // The Mac's symbols with their names beside them: not everyone reads ⌥
        ...['cmd', 'opt', 'ctrl', 'shift'].map((mod) => ({ mod, label: `${MOD[mod].glyph} ${MOD[mod].word}` })),
        ...ARROWS,
    ],
}

// How a command acts. All of them end in Keys, the one way anything is sent
const combo = (mods, keysym) => ({ mods, keysym })
const typed = (text) => ({ text, run: true })
// Types what is on this phone's clipboard
const PASTE_FROM_PHONE = { isPhonePaste: true }

/**
 * The Commands sheet's built-in commands, per view, in groups:
 * [{ title, commands: [{ id, name, hint, ...action }] }]. `hint` is the key
 * it stands for, shown beside the name; `agent` marks a command as one
 * agent's own (agents.js), so the sheet can lead with the one in use. An action is a key combination
 * ({ mods, keysym }), text to type ({ text, run }), the app switcher
 * ({ isSwitcher }) or the phone's clipboard ({ isPhonePaste }). The user's
 * own commands (the Mac keeps them) have the same { id, name, text, run }.
 */
export const COMMAND_GROUPS = {
    [VIEW_TERMINAL]: [
        {
            title: 'Shell',
            commands: [
                { id: 'stop', name: 'Stop', hint: 'Ctrl C', ...combo(['ctrl'], key('c')) },
                { id: 'end-input', name: 'End input', hint: 'Ctrl D', ...combo(['ctrl'], key('d')) },
                { id: 'clear', name: 'Clear screen', hint: 'Ctrl L', ...combo(['ctrl'], key('l')) },
                { id: 'history-search', name: 'Search history', hint: 'Ctrl R', ...combo(['ctrl'], key('r')) },
                { id: 'suspend', name: 'Suspend', hint: 'Ctrl Z', ...combo(['ctrl'], key('z')) },
                { id: 'previous', name: 'Previous command', hint: '↑', ...combo([], KeyTable.XK_Up) },
                { id: 'next', name: 'Next command', hint: '↓', ...combo([], KeyTable.XK_Down) },
                { id: 'line-start', name: 'Start of line', hint: 'Ctrl A', ...combo(['ctrl'], key('a')) },
                { id: 'line-end', name: 'End of line', hint: 'Ctrl E', ...combo(['ctrl'], key('e')) },
                { id: 'delete-word', name: 'Delete word', hint: 'Ctrl W', ...combo(['ctrl'], key('w')) },
                { id: 'delete-line', name: 'Delete line', hint: 'Ctrl U', ...combo(['ctrl'], key('u')) },
                { id: 'paste-phone', name: 'Paste from this phone', hint: '', ...PASTE_FROM_PHONE },
            ],
        },
        {
            title: 'Agents',
            commands: [
                { id: 'claude', agent: AGENT_CLAUDE, name: 'Start Claude Code', hint: 'claude', ...typed('claude') },
                { id: 'claude-continue', agent: AGENT_CLAUDE, name: 'Continue the last Claude chat', hint: 'claude -c', ...typed('claude --continue') },
                { id: 'codex', agent: AGENT_CODEX, name: 'Start Codex', hint: 'codex', ...typed('codex') },
                { id: 'agent-mode', name: 'Switch the agent’s mode', hint: 'Shift Tab', ...combo(['shift'], KeyTable.XK_Tab) },
                { id: 'agent-newline', name: 'New line in a prompt', hint: 'Ctrl J', ...combo(['ctrl'], key('j')) },
                { id: 'agent-interrupt', name: 'Interrupt the agent', hint: 'Esc', ...combo([], KeyTable.XK_Escape) },
            ],
        },
    ],
    [VIEW_SCREEN]: [
        {
            title: 'Edit',
            commands: [
                { id: 'copy', name: 'Copy', hint: '⌘C', ...combo(['cmd'], key('c')) },
                { id: 'paste', name: 'Paste', hint: '⌘V', ...combo(['cmd'], key('v')) },
                { id: 'cut', name: 'Cut', hint: '⌘X', ...combo(['cmd'], key('x')) },
                { id: 'undo', name: 'Undo', hint: '⌘Z', ...combo(['cmd'], key('z')) },
                { id: 'redo', name: 'Redo', hint: '⇧⌘Z', ...combo(['shift', 'cmd'], key('z')) },
                { id: 'select-all', name: 'Select all', hint: '⌘A', ...combo(['cmd'], key('a')) },
                { id: 'find', name: 'Find', hint: '⌘F', ...combo(['cmd'], key('f')) },
                { id: 'save', name: 'Save', hint: '⌘S', ...combo(['cmd'], key('s')) },
                { id: 'paste-phone', name: 'Type what this phone copied', hint: '', ...PASTE_FROM_PHONE },
            ],
        },
        {
            title: 'Windows and apps',
            commands: [
                { id: 'switch-apps', name: 'Switch apps', hint: '⌘⇥', isSwitcher: true },
                { id: 'spotlight', name: 'Spotlight', hint: '⌘Space', ...combo(['cmd'], key(' ')) },
                { id: 'mission-control', name: 'Mission Control', hint: '⌃↑', ...combo(['ctrl'], KeyTable.XK_Up) },
                { id: 'app-windows', name: 'This app’s windows', hint: '⌃↓', ...combo(['ctrl'], KeyTable.XK_Down) },
                { id: 'show-desktop', name: 'Show desktop', hint: 'F11', ...combo([], KeyTable.XK_F11) },
                { id: 'new-window', name: 'New window', hint: '⌘N', ...combo(['cmd'], key('n')) },
                { id: 'new-tab', name: 'New tab', hint: '⌘T', ...combo(['cmd'], key('t')) },
                { id: 'close-window', name: 'Close window', hint: '⌘W', ...combo(['cmd'], key('w')) },
                { id: 'minimise', name: 'Minimise window', hint: '⌘M', ...combo(['cmd'], key('m')) },
                { id: 'quit', name: 'Quit app', hint: '⌘Q', ...combo(['cmd'], key('q')) },
                { id: 'force-quit', name: 'Force quit', hint: '⌥⌘Esc', ...combo(['opt', 'cmd'], KeyTable.XK_Escape) },
            ],
        },
        {
            title: 'System',
            commands: [
                { id: 'screenshot', name: 'Screenshot', hint: '⇧⌘3', ...combo(['shift', 'cmd'], key('3')) },
                { id: 'screenshot-area', name: 'Screenshot an area', hint: '⇧⌘4', ...combo(['shift', 'cmd'], key('4')) },
                { id: 'lock', name: 'Lock screen', hint: '⌃⌘Q', ...combo(['ctrl', 'cmd'], key('q')) },
            ],
        },
    ],
}

// The two keys every function row ends with: over to the phone's own keyboard
// (dictation, emoji, other languages), and Lemon's keyboard away again
export const KEY_PHONE_KEYBOARD = 'phone-keyboard'
export const KEY_HIDE = 'hide'
const FN_ROW_END = [
    { action: KEY_PHONE_KEYBOARD, icon: 'i-globe', name: 'Phone keyboard: dictation and emoji' },
    { action: KEY_HIDE, icon: 'i-keyboard-down', name: 'Hide the keyboard' },
]

/**
 * The function row of Lemon's keyboard (laptopkeys.js), per view, after its
 * esc key: where a MacBook has brightness and volume, the things worth one
 * tap on a Mac across the room. { command } is the id of a built-in command
 * above, so the key and the Commands sheet can never do different things;
 * { action } is one of the two keys the app itself answers. Each shows an
 * icon of index.html, or a short label.
 */
export const FN_ROW_KEYS = {
    [VIEW_SCREEN]: [
        { command: 'mission-control', icon: 'i-mission' },
        { command: 'app-windows', icon: 'i-windows' },
        { command: 'show-desktop', icon: 'i-desktop' },
        { command: 'spotlight', icon: 'i-search' },
        { command: 'switch-apps', icon: 'i-switch' },
        { command: 'screenshot', icon: 'i-capture' },
        { command: 'paste-phone', icon: 'i-paste' },
        { command: 'lock', icon: 'i-lock' },
        ...FN_ROW_END,
    ],
    [VIEW_TERMINAL]: [
        { command: 'stop', label: '⌃C' },
        { command: 'end-input', label: '⌃D' },
        { command: 'clear', label: '⌃L' },
        { command: 'history-search', label: '⌃R' },
        { command: 'agent-mode', label: '⇧⇥' },
        { command: 'paste-phone', icon: 'i-paste' },
        ...FN_ROW_END,
    ],
}

/**
 * A built-in command of a view, by id.
 */
export function findCommand(view, id) {
    return COMMAND_GROUPS[view].flatMap((group) => group.commands).find((command) => command.id === id)
}

/**
 * Carry out a command (built in or the user's own) through Keys. Sticky
 * modifiers from the strip never leak into it. Throws when the phone will
 * not hand over its clipboard.
 */
export async function runCommand(command, { keys, switcher }) {
    keys.releaseMods()
    if (command.isSwitcher) {
        switcher.tap()
    } else if (command.isPhonePaste) {
        keys.paste(await navigator.clipboard.readText())
    } else if (command.text !== undefined) {
        keys.typeText(command.text)
        if (command.run) {
            keys.press(KeyTable.XK_Return)
        }
    } else {
        keys.sendCombo(command.mods.map((name) => MOD[name].keysym), command.keysym)
    }
}
