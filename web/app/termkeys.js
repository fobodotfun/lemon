import KeyTable from '../core/input/keysym.js'
import { LATIN1_KEYSYM_END, UNICODE_KEYSYM_BASE } from './keys.js'

const ESC = '\x1b'
const CSI = `${ESC}[`
const SS3 = `${ESC}O`
const CTRL_MASK = 0x1f
const DEL = '\x7f'
const KILL_LINE = '\x15'

const MODIFIERS = {
    [KeyTable.XK_Control_L]: 'ctrl',
    [KeyTable.XK_Alt_L]: 'alt',
    [KeyTable.XK_Super_L]: 'cmd',
    [KeyTable.XK_Shift_L]: 'shift',
}

const ARROWS = {
    [KeyTable.XK_Up]: 'A',
    [KeyTable.XK_Down]: 'B',
    [KeyTable.XK_Right]: 'C',
    [KeyTable.XK_Left]: 'D',
}
// What option + arrow means to a shell's line editor: jump a word
const WORD_JUMPS = { [KeyTable.XK_Left]: `${ESC}b`, [KeyTable.XK_Right]: `${ESC}f` }

const SEQUENCES = {
    [KeyTable.XK_Return]: '\r',
    [KeyTable.XK_Tab]: '\t',
    [KeyTable.XK_Escape]: ESC,
    [KeyTable.XK_BackSpace]: DEL,
    [KeyTable.XK_Delete]: `${CSI}3~`,
    [KeyTable.XK_Home]: `${CSI}H`,
    [KeyTable.XK_End]: `${CSI}F`,
    [KeyTable.XK_Page_Up]: `${CSI}5~`,
    [KeyTable.XK_Page_Down]: `${CSI}6~`,
    [KeyTable.XK_F1]: `${SS3}P`,
    [KeyTable.XK_F2]: `${SS3}Q`,
    [KeyTable.XK_F3]: `${SS3}R`,
    [KeyTable.XK_F4]: `${SS3}S`,
    [KeyTable.XK_F5]: `${CSI}15~`,
    [KeyTable.XK_F6]: `${CSI}17~`,
    [KeyTable.XK_F7]: `${CSI}18~`,
    [KeyTable.XK_F8]: `${CSI}19~`,
    [KeyTable.XK_F9]: `${CSI}20~`,
    [KeyTable.XK_F10]: `${CSI}21~`,
    [KeyTable.XK_F11]: `${CSI}23~`,
    [KeyTable.XK_F12]: `${CSI}24~`,
}

/**
 * Turns the key presses Keys produces (X11 keysyms, modifiers held around
 * them, exactly what it sends to the Mac over VNC) into the bytes a terminal
 * expects. It has the same sendKey(keysym, isDown) as Session, so Keys can
 * point at either and the soft keyboard, the wheels and the iOS keyboard all
 * work in the terminal without knowing about it.
 */
export class TerminalKeys {
    constructor({ terminal }) {
        this.terminal = terminal
        this.held = { ctrl: false, alt: false, cmd: false, shift: false }
    }

    sendKey(keysym, isDown) {
        const modifier = MODIFIERS[keysym]
        if (modifier) {
            this.held[modifier] = isDown
            return
        }
        if (!isDown) {
            return
        }
        if (this.held.cmd) {
            this.runCommand(keysym)
            return
        }
        const bytes = this.translate(keysym)
        if (bytes) {
            this.terminal.send(bytes)
        }
    }

    /**
     * A paste, handed over whole: the terminal wraps it the way the program
     * inside asked for, so a shell shows several lines instead of running each.
     */
    pasteText(text) {
        this.terminal.pasteText(text)
    }

    /**
     * The few ⌘ shortcuts that mean something here; the rest belong to the Mac's apps.
     */
    runCommand(keysym) {
        if (keysym === KeyTable.XK_BackSpace) {
            this.terminal.send(KILL_LINE)
        } else if (keysym === 'c'.charCodeAt(0)) {
            this.terminal.copy()
        } else if (keysym === 'v'.charCodeAt(0)) {
            this.terminal.paste()
        }
    }

    translate(keysym) {
        const { ctrl, alt, shift } = this.held
        if (ARROWS[keysym]) {
            if (alt && WORD_JUMPS[keysym]) {
                return WORD_JUMPS[keysym]
            }
            // Full-screen programs (vim, less) switch the arrows to another prefix
            return (this.terminal.usesApplicationCursor() ? SS3 : CSI) + ARROWS[keysym]
        }
        if (keysym === KeyTable.XK_Tab && shift) {
            return `${CSI}Z`
        }
        if (SEQUENCES[keysym]) {
            return (alt ? ESC : '') + SEQUENCES[keysym]
        }
        const char = this.charOf(keysym)
        if (!char) {
            return ''
        }
        if (ctrl) {
            return (alt ? ESC : '') + this.controlCode(char)
        }
        return (alt ? ESC : '') + char
    }

    charOf(keysym) {
        if (keysym >= UNICODE_KEYSYM_BASE) {
            return String.fromCodePoint(keysym - UNICODE_KEYSYM_BASE)
        }
        return keysym < LATIN1_KEYSYM_END ? String.fromCharCode(keysym) : ''
    }

    /**
     * ctrl + a letter (or @ [ \ ] ^ _) is that character's low five bits.
     */
    controlCode(char) {
        if (char === ' ') {
            return '\x00'
        }
        if (char === '?') {
            return DEL
        }
        const code = char.toUpperCase().charCodeAt(0)
        return code >= 0x40 && code <= 0x5f ? String.fromCharCode(code & CTRL_MASK) : char
    }
}
