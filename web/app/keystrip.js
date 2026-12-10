import { STRIP_KEYS } from './commands.js'
import { bindTap, el, icon, replayClass } from './dom.js'
import { MOD, REPEAT_DELAY_MS } from './keys.js'

const REPEAT_RATE_MS = 70

/**
 * The row of keys the iOS keyboard lacks, right above it while it is up:
 * Commands at one end, the button that puts the keyboard away at the other,
 * and between them the view's keys, which scroll sideways when they do not
 * fit. Everything is sent through Keys; nothing here takes focus, so the
 * keyboard stays up while the row is used.
 */
export class KeyStrip {
    constructor({ el: stripEl, keys, onCommands, onKeyboard }) {
        this.el = stripEl
        this.keys = keys
        this.view = ''
        this.modEls = {}
        this.rowEl = el('div', { class: 'ks-row' })
        const keyboardEl = el('button', { class: 'ks-end', type: 'button', 'aria-label': 'Hide the keyboard' }, [icon('i-keyboard-down')])
        const commandsEl = el('button', { class: 'ks-end ks-commands', type: 'button', 'aria-label': 'Commands' }, [icon('i-commands')])
        bindTap(commandsEl, onCommands)
        bindTap(keyboardEl, onKeyboard)
        stripEl.replaceChildren(commandsEl, this.rowEl, keyboardEl)
        this.keepKeyboard(commandsEl)
        this.keepKeyboard(this.rowEl)
    }

    /**
     * A tap here must never close the keyboard. bindTap already keeps focus
     * where it is; should a browser move it anyway, the same tap brings the
     * keyboard straight back (the only moment iOS allows that).
     */
    keepKeyboard(target) {
        let wasOpen = false
        target.addEventListener('pointerdown', () => {
            wasOpen = this.keys.isKeyboardOpen
        }, { capture: true })
        target.addEventListener('click', () => {
            if (wasOpen && !this.keys.isKeyboardOpen) {
                this.keys.openKeyboard()
            }
        })
    }

    /**
     * Show the keys of a view (STRIP_KEYS); only rebuilt when the view changes.
     */
    setView(view) {
        if (view === this.view || !STRIP_KEYS[view]) {
            return
        }
        this.view = view
        this.modEls = {}
        this.rowEl.replaceChildren(...STRIP_KEYS[view].map((def) => this.renderKey(def)))
        this.rowEl.scrollLeft = 0
        this.paintMods(this.keys.modStates())
    }

    renderKey(def) {
        const label = def.label || def.char
        const classes = ['ks-key', def.mod ? 'mod' : '', def.char ? 'char' : '', label.length === 1 ? 'glyph' : '']
        const keyEl = el('button', { class: classes.filter(Boolean).join(' '), type: 'button', 'aria-label': def.name || def.mod || label }, label)
        if (def.mod) {
            keyEl.setAttribute('aria-pressed', 'false')
            this.modEls[def.mod] = keyEl
        }
        const act = () => {
            if (def.mod) {
                this.keys.tapModifier(def.mod, performance.now())
            } else if (def.char) {
                this.keys.typeText(def.char)
            } else {
                this.keys.press(def.keysym)
            }
            replayClass(keyEl, 'flash')
        }
        if (def.repeats) {
            this.bindRepeat(keyEl, act)
        } else {
            bindTap(keyEl, act)
        }
        return keyEl
    }

    /**
     * A key that repeats while it is held, like an arrow on a real keyboard.
     * A short tap acts once, on release, so a sideways scroll that starts on
     * the key presses nothing.
     */
    bindRepeat(keyEl, act) {
        let timer = null
        let hasRepeated = false
        const stop = () => {
            clearTimeout(timer)
            clearInterval(timer)
            timer = null
        }
        keyEl.addEventListener('pointerdown', (e) => {
            e.preventDefault()
            hasRepeated = false
            stop()
            timer = setTimeout(() => {
                hasRepeated = true
                act()
                timer = setInterval(act, REPEAT_RATE_MS)
            }, REPEAT_DELAY_MS)
        })
        const events = ['pointerup', 'pointercancel', 'pointerleave']
        events.forEach((name) => keyEl.addEventListener(name, stop))
        keyEl.addEventListener('click', () => {
            stop()
            if (!hasRepeated) {
                act()
            }
        })
    }

    /**
     * Armed for the next key (lemon), or locked on (lemon with a bar under it).
     */
    paintMods(mods) {
        Object.entries(this.modEls).forEach(([name, keyEl]) => {
            const state = mods[name]
            keyEl.classList.toggle('armed', state !== 'off')
            keyEl.classList.toggle('locked', state === 'locked')
            keyEl.setAttribute('aria-pressed', String(state !== 'off'))
            keyEl.setAttribute('aria-label', `${MOD[name].word}${state === 'off' ? '' : state === 'locked' ? ', locked on' : ', on for the next key'}`)
        })
    }
}
