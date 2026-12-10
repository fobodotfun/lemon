import KeyTable from '../core/input/keysym.js'

const DOUBLE_TAP_MS = 320
// X11 keysyms: Latin-1 characters are their own code point, everything else
// sits in the Unicode range at this offset
export const LATIN1_KEYSYM_END = 0x100
export const UNICODE_KEYSYM_BASE = 0x01000000
// Value kept in the hidden field so iOS always has something to "delete":
// with an empty field its backspace key sends nothing at all
const SENTINEL = '  '
// Text iOS put in the field itself (dictation, a composition) is cleared once
// typing has paused this long; clearing it mid-phrase would cut dictation off
const TIDY_IDLE_MS = 4000
const TIDY_MAX_CHARS = 400
// What a keydown reports while an input method is composing
const IME_KEYCODE = 229

// A held key starts repeating after this long, on Lemon's keyboard and on the key strip alike
export const REPEAT_DELAY_MS = 420

export const MOD = {
    ctrl: { keysym: KeyTable.XK_Control_L, glyph: '⌃', word: 'ctrl' },
    opt: { keysym: KeyTable.XK_Alt_L, glyph: '⌥', word: 'opt' },
    // Apple's VNC server maps Super to Command, same as noVNC's Meta key
    cmd: { keysym: KeyTable.XK_Super_L, glyph: '⌘', word: 'cmd' },
    shift: { keysym: KeyTable.XK_Shift_L, glyph: '⇧', word: 'shift' },
    // Not a key the Mac ever hears of: it only changes what other keys of Lemon's keyboard send
    fn: { keysym: 0, glyph: 'fn', word: 'fn' },
}
// A hardware keyboard's held modifiers, as a KeyboardEvent reports them
const EVENT_MODS = [['ctrlKey', 'ctrl'], ['altKey', 'opt'], ['metaKey', 'cmd'], ['shiftKey', 'shift']]

// What shift turns each key of a US keyboard into
export const SHIFT_PAIRS = {
    '`': '~', 1: '!', 2: '@', 3: '#', 4: '$', 5: '%', 6: '^', 7: '&', 8: '*', 9: '(', 0: ')',
    '-': '_', '=': '+', '[': '{', ']': '}', '\\': '|', ';': ':', "'": '"', ',': '<', '.': '>', '/': '?',
}
const SHIFTED = Object.values(SHIFT_PAIRS).join('')
// iOS smart punctuation can't be turned off from a web page; an editable
// element may also hand back a typed space as a no-break space
const PLAIN_TEXT = { '‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-', '…': '...', ' ': ' ' }

// Keys of a hardware keyboard that are not text, by KeyboardEvent.key
const NAMED_KEYS = {
    Enter: KeyTable.XK_Return,
    Backspace: KeyTable.XK_BackSpace,
    Delete: KeyTable.XK_Delete,
    Escape: KeyTable.XK_Escape,
    Tab: KeyTable.XK_Tab,
    ArrowUp: KeyTable.XK_Up,
    ArrowDown: KeyTable.XK_Down,
    ArrowLeft: KeyTable.XK_Left,
    ArrowRight: KeyTable.XK_Right,
    Home: KeyTable.XK_Home,
    End: KeyTable.XK_End,
    PageUp: KeyTable.XK_Page_Up,
    PageDown: KeyTable.XK_Page_Down,
    F1: KeyTable.XK_F1,
    F2: KeyTable.XK_F2,
    F3: KeyTable.XK_F3,
    F4: KeyTable.XK_F4,
    F5: KeyTable.XK_F5,
    F6: KeyTable.XK_F6,
    F7: KeyTable.XK_F7,
    F8: KeyTable.XK_F8,
    F9: KeyTable.XK_F9,
    F10: KeyTable.XK_F10,
    F11: KeyTable.XK_F11,
    F12: KeyTable.XK_F12,
}
// These reach the field as edits too (the iOS keyboard sends them only that
// way, with its held-backspace repeat), so alone they are left to beforeinput
const EDIT_KEYS = ['Enter', 'Backspace', 'Delete']
const PHYSICAL_KEY = /^(?:Key([A-Z])|Digit(\d))$/

/**
 * The X11 keysym of one character.
 */
function charKeysym(ch) {
    const cp = ch.codePointAt(0)
    // Latin-1 keysyms equal their code points; the rest use the Unicode keysym range
    return cp < LATIN1_KEYSYM_END ? cp : UNICODE_KEYSYM_BASE + cp
}

/**
 * The one way keys and text get from the phone to what is being driven: the
 * Mac's screen (the VNC session) or, after setTarget(), anything else with
 * the same sendKey(keysym, isDown), such as the terminal. The key strip, the
 * Commands sheet, the user's saved commands and typing itself all end here.
 *
 * Typing comes from a hidden editable field: focusing it raises the iOS
 * keyboard, and what iOS does to it (text, return, backspace, paste,
 * dictation, emoji) is turned into key presses. A hardware keyboard types
 * into the same field; its shortcuts and arrow keys arrive as key events.
 *
 * Sticky modifiers (⌃⌥⌘⇧ on the strip and on Lemon's keyboard): tap = next
 * key only, double-tap = lock, tap again = off. On Lemon's keyboard one can
 * also be held down with one finger while others press keys, like on a real
 * one: the Mac then sees it held for exactly that long, clicks included.
 */
export class Keys {
    constructor({ inputEl, session, onKeyboardToggle, onModsChange }) {
        this.inputEl = inputEl
        this.session = session
        this.target = session
        this.onKeyboardToggle = onKeyboardToggle
        this.onModsChange = onModsChange
        this.mods = { ctrl: 'off', opt: 'off', cmd: 'off', shift: 'off', fn: 'off' }
        this.modTaps = {}
        // Modifiers a finger is holding down right now: name -> { state before, was a key pressed meanwhile }
        this.heldMods = new Map()
        this.isKeyboardOpen = false
        this.isComposing = false
        // The field's text as last seen: what iOS changes in it is typed as the difference
        this.mirror = SENTINEL
        this.bindInput()
    }

    bindInput() {
        const input = this.inputEl
        this.resetInput()
        input.addEventListener('keydown', (e) => this.handleKeyDown(e))
        input.addEventListener('beforeinput', (e) => this.handleBeforeInput(e))
        input.addEventListener('input', () => this.syncField())
        input.addEventListener('compositionstart', () => {
            this.isComposing = true
        })
        input.addEventListener('compositionend', () => {
            this.isComposing = false
            this.syncField()
        })
        input.addEventListener('focus', () => {
            this.resetInput()
            this.setKeyboardOpen(true)
        })
        input.addEventListener('blur', () => this.setKeyboardOpen(false))
    }

    /**
     * A hardware keyboard's shortcuts and non-text keys. Plain typing is left
     * alone: it arrives as beforeinput, the same way the iOS keyboard's does.
     */
    handleKeyDown(e) {
        if (e.isComposing || e.keyCode === IME_KEYCODE) {
            return
        }
        const hasChord = e.ctrlKey || e.metaKey || e.altKey
        const named = NAMED_KEYS[e.key]
        const isForField = named ? EDIT_KEYS.includes(e.key) && !hasChord : !hasChord
        if (isForField) {
            return
        }
        // The browser's own paste carries this device's clipboard: let it land in the field
        const isPaste = e.key.toLowerCase() === 'v' && (e.metaKey || (e.ctrlKey && e.shiftKey))
        if (isPaste && this.target.pasteText) {
            return
        }
        const keysym = named || this.shortcutKeysym(e)
        if (!keysym) {
            return
        }
        e.preventDefault()
        const held = EVENT_MODS.filter(([flag]) => e[flag]).map(([, name]) => MOD[name].keysym)
        this.sendCombo([...new Set([...held, ...this.activeModKeysyms()])], keysym)
        this.clearLatches()
    }

    /**
     * The key a shortcut is made with. With ⌥ held macOS reports the accented
     * character the key would type, so the physical key is used instead.
     */
    shortcutKeysym(e) {
        const physical = PHYSICAL_KEY.exec(e.code)
        if (e.altKey && physical) {
            return charKeysym((physical[1] || physical[2]).toLowerCase())
        }
        // Shift is sent as a modifier, so the letter goes without it
        return [...e.key].length === 1 ? charKeysym(e.key.toLowerCase()) : 0
    }

    handleBeforeInput(e) {
        // Not ours to stop (a composition, dictation): it lands in the field and syncField types it
        if (!e.cancelable || this.isComposing || e.isComposing || e.inputType.includes('Composition') || e.inputType === 'insertReplacementText') {
            return
        }
        e.preventDefault()
        const text = e.data ?? (e.dataTransfer ? e.dataTransfer.getData('text/plain') : '')
        switch (e.inputType) {
            case 'insertText':
                this.typeText(text || '')
                break
            case 'insertFromPaste':
            case 'insertFromDrop':
                this.paste(text || '')
                break
            case 'insertLineBreak':
            case 'insertParagraph':
                this.press(KeyTable.XK_Return)
                break
            case 'deleteContentBackward':
                this.press(KeyTable.XK_BackSpace)
                break
            case 'deleteContentForward':
                this.press(KeyTable.XK_Delete)
                break
            case 'deleteWordBackward':
                this.sendCombo([MOD.opt.keysym], KeyTable.XK_BackSpace)
                break
            case 'deleteSoftLineBackward':
            case 'deleteHardLineBackward':
                this.sendCombo([MOD.cmd.keysym], KeyTable.XK_BackSpace)
                break
            default:
                console.error('[keys] unhandled input type', e.inputType)
        }
    }

    fieldText() {
        return this.inputEl.textContent.replace(/ /g, ' ')
    }

    /**
     * iOS changed the field itself: type the difference from what it held
     * before (backspaces for what went, then what came), so a correction of
     * earlier words reaches the target as the same correction.
     */
    syncField() {
        if (this.isComposing) {
            return
        }
        const text = this.fieldText()
        const before = this.mirror
        if (text === before) {
            return
        }
        let same = 0
        while (same < text.length && same < before.length && text[same] === before[same]) {
            same += 1
        }
        // Never split an emoji's two halves
        if (same > 0 && /[\ud800-\udbff]/.test(text[same - 1])) {
            same -= 1
        }
        const removed = [...before.slice(same)].length
        for (let i = 0; i < removed; i += 1) {
            this.press(KeyTable.XK_BackSpace)
        }
        this.typeText(text.slice(same))
        this.mirror = text
        clearTimeout(this.tidyTimer)
        if (text.length > TIDY_MAX_CHARS) {
            this.resetInput()
        } else {
            this.tidyTimer = setTimeout(() => this.resetInput(), TIDY_IDLE_MS)
        }
    }

    resetInput() {
        if (this.isComposing) {
            return
        }
        const input = this.inputEl
        if (input.textContent !== SENTINEL) {
            input.textContent = SENTINEL
        }
        this.mirror = SENTINEL
        // Caret at the end so backspace always has something to delete
        if (document.activeElement === input) {
            const range = document.createRange()
            range.selectNodeContents(input)
            range.collapse(false)
            const sel = window.getSelection()
            sel.removeAllRanges()
            sel.addRange(range)
        }
    }

    /**
     * Where key presses go: pass nothing to return to the Mac's screen.
     */
    setTarget(target) {
        this.target = target || this.session
    }

    /**
     * Type text as key presses; a new line is Return.
     */
    typeText(text) {
        for (const raw of text) {
            const c = PLAIN_TEXT[raw] || raw
            if (c === '\n') {
                this.press(KeyTable.XK_Return)
                continue
            }
            for (const ch of c) {
                this.typeChar(ch)
            }
        }
    }

    /**
     * Text from a clipboard: a target that knows how to take a paste (the
     * terminal, which tells the program inside it is one) gets it whole.
     */
    paste(text) {
        if (this.target.pasteText) {
            this.target.pasteText(text)
        } else {
            this.typeText(text)
        }
    }

    typeChar(ch) {
        const needsShift = /[A-Z]/.test(ch) || SHIFTED.includes(ch)
        const mods = this.activeModKeysyms()
        if (needsShift && !this.isModOn('shift')) {
            mods.push(MOD.shift.keysym)
        }
        this.sendCombo(mods, charKeysym(ch))
        this.clearLatches()
    }

    /**
     * Must be called inside the tap handler, or iOS won't show the keyboard.
     */
    openKeyboard() {
        this.inputEl.focus({ preventScroll: true })
    }

    closeKeyboard() {
        this.inputEl.blur()
    }

    setKeyboardOpen(isOpen) {
        if (isOpen === this.isKeyboardOpen) {
            return
        }
        this.isKeyboardOpen = isOpen
        this.onKeyboardToggle(isOpen)
    }

    tapModifier(name, now) {
        this.cycleModifier(name, this.mods[name], now)
        this.onModsChange(this.modStates())
    }

    /**
     * One tap on a modifier that was in state `before`.
     */
    cycleModifier(name, before, now) {
        const lastTap = this.modTaps[name] || 0
        this.modTaps[name] = now
        if (before === 'latched' && now - lastTap < DOUBLE_TAP_MS) {
            this.mods[name] = 'locked'
        } else if (before === 'off') {
            this.mods[name] = 'latched'
        } else {
            this.mods[name] = 'off'
        }
    }

    /**
     * A finger went down on a modifier of Lemon's keyboard. It is held on
     * the target from this moment, so it is in force for whatever comes next:
     * another key, or a click.
     */
    holdModifier(name) {
        if (this.heldMods.has(name)) {
            return
        }
        this.heldMods.set(name, { before: this.mods[name], isChorded: false })
        this.sendModifier(name, true)
        this.onModsChange(this.modStates())
    }

    /**
     * That finger lifted. If a key was pressed meanwhile the modifier did its
     * job as a held key; if not, this was a tap and it turns sticky.
     */
    dropModifier(name, now) {
        const hold = this.heldMods.get(name)
        if (!hold) {
            return
        }
        this.heldMods.delete(name)
        this.sendModifier(name, false)
        if (!hold.isChorded) {
            this.cycleModifier(name, hold.before, now)
        }
        this.onModsChange(this.modStates())
    }

    sendModifier(name, isDown) {
        if (MOD[name].keysym) {
            this.target.sendKey(MOD[name].keysym, isDown)
        }
    }

    isModOn(name) {
        return this.mods[name] !== 'off' || this.heldMods.has(name)
    }

    /**
     * Every modifier as its keys should show it: 'off', 'latched' (on for the
     * next key, or held down right now) or 'locked'.
     */
    modStates() {
        return Object.fromEntries(Object.entries(this.mods).map(([name, state]) => [name, state === 'off' && this.heldMods.has(name) ? 'latched' : state]))
    }

    /**
     * The sticky modifiers to press around the next key. One a finger holds
     * is down on the target already.
     */
    activeModKeysyms() {
        return Object.entries(this.mods)
            .filter(([name, state]) => state !== 'off' && MOD[name].keysym && !this.heldMods.has(name))
            .map(([name]) => MOD[name].keysym)
    }

    /**
     * Let go of every modifier, sticky or under a finger: the view is changing.
     */
    releaseMods() {
        const hasChanged = this.heldMods.size > 0 || Object.values(this.mods).some((state) => state !== 'off')
        this.heldMods.forEach((hold, name) => this.sendModifier(name, false))
        this.heldMods.clear()
        Object.keys(this.mods).forEach((name) => {
            this.mods[name] = 'off'
        })
        if (hasChanged) {
            this.onModsChange(this.modStates())
        }
    }

    /**
     * A key was just pressed: the modifiers set for one key are spent, and
     * the ones under a finger have been used as held keys.
     */
    clearLatches() {
        let hasChanged = false
        this.heldMods.forEach((hold) => {
            hold.isChorded = true
        })
        Object.keys(this.mods).forEach((name) => {
            if (this.mods[name] === 'latched') {
                this.mods[name] = 'off'
                hasChanged = true
            }
        })
        if (hasChanged) {
            this.onModsChange(this.modStates())
        }
    }

    /**
     * Press a key with whatever modifiers are latched/locked, then drop latches.
     */
    press(keysym) {
        this.sendCombo(this.activeModKeysyms(), keysym)
        this.clearLatches()
    }

    /**
     * Hold modifiers, tap the key, release in reverse order.
     */
    sendCombo(modKeysyms, keysym) {
        modKeysyms.forEach((m) => this.target.sendKey(m, true))
        this.target.sendKey(keysym, true)
        this.target.sendKey(keysym, false)
        modKeysyms.slice().reverse().forEach((m) => this.target.sendKey(m, false))
    }
}
