import KeyTable from '../core/input/keysym.js'
import { FN_ROW_KEYS, findCommand } from './commands.js'
import { bindTap, el, icon } from './dom.js'
import { MOD, REPEAT_DELAY_MS, SHIFT_PAIRS } from './keys.js'

const REPEAT_RATE_MS = 60
// Every row is this many keys wide: thirteen plain keys and a delete of one and a half
const ROW_UNITS = 14.5
const ESC_UNITS = 1.5

const char = (c) => ({ char: c })
const chars = (row) => [...row].map(char)
// The number row doubles as F1–F12 while fn is on (` stays `)
const NUMBER_ROW = [...'1234567890-='].map((c, index) => ({ char: c, fn: { keysym: KeyTable.XK_F1 + index, label: `F${index + 1}` } }))
const mod = (name, units, align = '') => ({ mod: name, label: MOD[name].glyph, units, align })
// fn + an arrow is what a MacBook makes of it: the ends of a line, a page up or down
const arrow = (label, name, keysym, fn, half = '') => ({ label, name, keysym, fn, half, repeats: true, isArrow: true })

/**
 * A MacBook's keyboard (US), row by row under the function row. A key is one of:
 * { char } a character, with its shifted one printed above it where it has one;
 * { label, keysym } a key press; { mod } a modifier; { isCaps } caps lock;
 * { stack } two half-height keys, one above the other.
 * `units` is its width in plain keys (1 when left out), `fn` what it turns
 * into while fn is on, `repeats` that it repeats while held, `align` the
 * corner its legend sits in, as on the real keycaps.
 */
const ROWS = [
    [
        char('`'),
        ...NUMBER_ROW,
        { label: '⌫', name: 'Delete', keysym: KeyTable.XK_BackSpace, units: 1.5, align: 'end', repeats: true, fn: { keysym: KeyTable.XK_Delete, label: '⌦' } },
    ],
    [
        { label: '⇥', name: 'Tab', keysym: KeyTable.XK_Tab, units: 1.5, align: 'start', repeats: true },
        ...chars('qwertyuiop[]\\'),
    ],
    [
        { isCaps: true, label: '⇪', name: 'Caps lock', units: 1.75, align: 'start' },
        ...chars("asdfghjkl;'"),
        // U+FE0E: as text. Left alone, iOS draws this arrow as a blue emoji
        { label: '↩\uFE0E', name: 'Return', keysym: KeyTable.XK_Return, units: 1.75, align: 'end', repeats: true },
    ],
    [
        mod('shift', 2.25, 'start'),
        ...chars('zxcvbnm,./'),
        mod('shift', 2.25, 'end'),
    ],
    [
        mod('fn', 1),
        mod('ctrl', 1),
        mod('opt', 1),
        mod('cmd', 1.25),
        { char: ' ', name: 'Space', units: 5 },
        mod('cmd', 1.25),
        mod('opt', 1),
        arrow('◂', 'Left', KeyTable.XK_Left, { keysym: KeyTable.XK_Home, label: '⇤' }, 'low'),
        {
            stack: [
                arrow('▴', 'Up', KeyTable.XK_Up, { keysym: KeyTable.XK_Page_Up, label: '⇞' }),
                arrow('▾', 'Down', KeyTable.XK_Down, { keysym: KeyTable.XK_Page_Down, label: '⇟' }),
            ],
        },
        arrow('▸', 'Right', KeyTable.XK_Right, { keysym: KeyTable.XK_End, label: '⇥' }, 'low'),
    ],
]

/**
 * Lemon's own keyboard, for screens big enough for real keys (an unfolded
 * phone, a tablet): a MacBook's, with a function row of things worth one tap
 * on a Mac across the room. It comes up from the keyboard button and types
 * through Keys like everything else, so it works the Mac's screen and the
 * shell alike.
 *
 * Keys act the moment a finger lands and repeat while it stays. ⌘ ⌥ ⌃ ⇧ and
 * fn are sticky when tapped (next key only; twice to lock) and plain held
 * keys while a finger stays on them, so two thumbs can chord as on hardware.
 * The function row's commands wait for the finger to lift instead: a touch
 * that only landed there must not lock the Mac, and a phone hands over its
 * clipboard or raises its own keyboard only for a finished tap.
 */
export class LaptopKeys {
    constructor({ el: keyboardEl, keys, onCommand, onAction }) {
        this.el = keyboardEl
        this.keys = keys
        this.onCommand = onCommand
        this.onAction = onAction
        this.view = ''
        this.isCapsOn = false
        this.repeatTimer = null
        this.repeatOwner = null
        // Every key whose legend or light follows the modifiers: { def, keyEl, mainEl }
        this.faces = []
        this.fnRowEl = el('div', { class: 'lk-row lk-fn' })
        const rows = ROWS.map((row) => el('div', { class: 'lk-row' }, row.map((def) => this.renderKey(def))))
        keyboardEl.replaceChildren(this.fnRowEl, ...rows)
        // A finger sliding off a key must not scroll or zoom the page under the keyboard
        keyboardEl.addEventListener('touchmove', (e) => e.preventDefault(), { passive: false })
        keyboardEl.addEventListener('contextmenu', (e) => e.preventDefault())
        this.paint(keys.modStates())
    }

    /**
     * The function row follows the view: Mac shortcuts on the Screen, shell ones in the Terminal.
     */
    setView(view) {
        if (view === this.view || !FN_ROW_KEYS[view]) {
            return
        }
        this.view = view
        const defs = FN_ROW_KEYS[view]
        const units = (ROW_UNITS - ESC_UNITS) / defs.length
        const escEl = this.renderKey({ label: 'esc', name: 'Escape', keysym: KeyTable.XK_Escape, units: ESC_UNITS, align: 'start' })
        this.fnRowEl.replaceChildren(escEl, ...defs.map((def) => this.renderRowKey(def, units)))
    }

    /**
     * One key: the slot is what a finger hits (slots touch, so there is no
     * dead gap between keys), the cap inside it is what is drawn.
     */
    makeKey(classes, units, name, face) {
        const capEl = el('span', { class: 'lk-cap' }, face)
        const keyEl = el('button', { class: ['lk-key', ...classes].filter(Boolean).join(' '), type: 'button', 'aria-label': name }, [capEl])
        keyEl.style.setProperty('--u', String(units || 1))
        return keyEl
    }

    renderKey(def) {
        if (def.stack) {
            return el('span', { class: 'lk-stack' }, def.stack.map((half) => this.renderKey(half)))
        }
        const shifted = def.char ? SHIFT_PAIRS[def.char] : ''
        const mainEl = el('span', { class: 'lk-main' }, def.char || def.label)
        const face = shifted ? [el('span', { class: 'lk-alt' }, shifted), mainEl] : [mainEl]
        if (def.isCaps) {
            face.unshift(el('span', { class: 'lk-light', 'aria-hidden': 'true' }))
        }
        const classes = [def.char ? 'char' : 'named', shifted ? 'dual' : '', def.mod ? 'mod' : '', def.align || '', def.half || '', def.isArrow ? 'arrow' : '', def.char === ' ' ? 'space' : '']
        const keyEl = this.makeKey(classes, def.units, def.name || (def.mod ? MOD[def.mod].word : def.char), face)
        if (def.mod || def.isCaps) {
            keyEl.setAttribute('aria-pressed', 'false')
        }
        this.faces.push({ def, keyEl, mainEl })
        this.bindPress(keyEl, def)
        return keyEl
    }

    /**
     * A key of the function row: a built-in command, or one of the app's own two.
     */
    renderRowKey(def, units) {
        const command = def.command ? findCommand(this.view, def.command) : null
        const face = def.icon ? icon(def.icon) : el('span', { class: 'lk-main' }, def.label)
        const keyEl = this.makeKey(['named', 'tap'], units, command ? command.name : def.name, [face])
        bindTap(keyEl, () => (command ? this.onCommand(command) : this.onAction(def.action)))
        return keyEl
    }

    /**
     * Act when the finger lands, show the key down until it lifts. Each
     * finger holds its own key, so a second one never ends the first.
     */
    bindPress(keyEl, def) {
        keyEl.addEventListener('pointerdown', (e) => {
            e.preventDefault()
            keyEl.setPointerCapture(e.pointerId)
            keyEl.classList.add('down')
            this.press(def, keyEl)
        })
        const release = () => {
            if (!keyEl.classList.contains('down')) {
                return
            }
            keyEl.classList.remove('down')
            if (def.mod) {
                this.keys.dropModifier(def.mod, performance.now())
            }
            if (this.repeatOwner === keyEl) {
                this.stopRepeat()
            }
        }
        keyEl.addEventListener('pointerup', release)
        keyEl.addEventListener('pointercancel', release)
    }

    press(def, keyEl) {
        if (def.mod) {
            this.keys.holdModifier(def.mod)
            return
        }
        if (def.isCaps) {
            this.isCapsOn = !this.isCapsOn
            this.paint(this.keys.modStates())
            return
        }
        const fn = this.keys.isModOn('fn') ? def.fn : null
        let again
        if (def.char && !fn) {
            const text = this.typed(def.char)
            this.keys.typeText(text)
            again = () => this.keys.typeText(text)
        } else {
            const keysym = fn ? fn.keysym : def.keysym
            // A sticky modifier is spent by the first press; a held key keeps it, as on a real keyboard
            const mods = this.keys.activeModKeysyms()
            this.keys.press(keysym)
            again = () => this.keys.sendCombo(mods, keysym)
        }
        if (def.char || def.repeats) {
            this.startRepeat(keyEl, again)
        }
    }

    /**
     * What a character key types right now. Caps lock only capitalises
     * letters, and never inside a shortcut: ⌘C stays ⌘C.
     */
    typed(c) {
        const { keys } = this
        if (keys.isModOn('shift')) {
            return SHIFT_PAIRS[c] || c.toUpperCase()
        }
        const isShortcut = keys.isModOn('cmd') || keys.isModOn('ctrl') || keys.isModOn('opt')
        return this.isCapsOn && !isShortcut ? c.toUpperCase() : c
    }

    /**
     * The newest key held is the one that repeats, as on a real keyboard.
     */
    startRepeat(keyEl, again) {
        this.stopRepeat()
        this.repeatOwner = keyEl
        this.repeatTimer = setTimeout(() => {
            this.repeatTimer = setInterval(again, REPEAT_RATE_MS)
        }, REPEAT_DELAY_MS)
    }

    stopRepeat() {
        clearTimeout(this.repeatTimer)
        clearInterval(this.repeatTimer)
        this.repeatTimer = null
        this.repeatOwner = null
    }

    /**
     * Put every key back up: the keyboard is going away under the fingers.
     */
    reset() {
        this.stopRepeat()
        this.el.querySelectorAll('.lk-key.down').forEach((keyEl) => keyEl.classList.remove('down'))
    }

    /**
     * Light the modifiers that are on, and print on every key what it sends
     * now: capitals under shift or caps lock, F1–F12 and friends under fn.
     * A key with two legends keeps both; shift only swaps which one is lit.
     */
    paint(mods) {
        const isShifted = mods.shift !== 'off'
        const isFn = mods.fn !== 'off'
        this.el.classList.toggle('shifted', isShifted)
        this.el.classList.toggle('fn-on', isFn)
        this.faces.forEach(({ def, keyEl, mainEl }) => {
            if (def.mod) {
                const state = mods[def.mod]
                keyEl.classList.toggle('lit', state !== 'off')
                keyEl.classList.toggle('locked', state === 'locked')
                keyEl.setAttribute('aria-pressed', String(state !== 'off'))
            } else if (def.isCaps) {
                keyEl.classList.toggle('lit', this.isCapsOn)
                keyEl.setAttribute('aria-pressed', String(this.isCapsOn))
            } else if (def.fn) {
                mainEl.textContent = isFn ? def.fn.label : def.char || def.label
                keyEl.classList.toggle('as-fn', isFn)
            } else if (def.char && !SHIFT_PAIRS[def.char]) {
                mainEl.textContent = isShifted || this.isCapsOn ? def.char.toUpperCase() : def.char
            }
        })
    }
}
