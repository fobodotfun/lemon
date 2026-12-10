import { el, icon, skeletonRow } from './dom.js'

const NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

/**
 * The Secrets panel: answer what the Mac is asking for (`lemon secret ask`),
 * or send a secret of your own to ~/.config/lemon/secrets on the Mac. Values
 * go straight to the Mac and are cleared from the page as soon as they are sent.
 */
export class SecretsPanel {
    constructor({ listEl, emptyEl, formEl, nameEl, nameHelpEl, valueEl, api, onToast, onSent }) {
        this.listEl = listEl
        this.emptyEl = emptyEl
        this.nameEl = nameEl
        this.valueEl = valueEl
        this.api = api
        this.onToast = onToast
        this.onSent = onSent
        // Cards by request id, so a refresh never wipes a half-typed value
        this.cards = new Map()
        this.nameHelpEl = nameHelpEl
        this.submitEl = formEl.querySelector('[type=submit]')
        nameEl.addEventListener('input', () => this.markName(true))
        // Until the first list arrives: one row's worth of placeholder
        this.skeletonEl = skeletonRow()
        listEl.append(this.skeletonEl)
        formEl.addEventListener('submit', (e) => {
            e.preventDefault()
            this.sendOwn()
        })
    }

    /**
     * Show the pending secret requests from the latest inbox.
     */
    render(requests) {
        this.skeletonEl.remove()
        const wanted = requests.filter((request) => request.kind === 'secret')
        const ids = new Set(wanted.map((request) => request.id))
        this.cards.forEach((card, id) => {
            if (!ids.has(id)) {
                card.remove()
                this.cards.delete(id)
            }
        })
        wanted.forEach((request) => {
            if (!this.cards.has(request.id)) {
                const card = this.buildCard(request)
                this.cards.set(request.id, card)
                this.listEl.appendChild(card)
            }
        })
        this.emptyEl.classList.toggle('hidden', wanted.length > 0)
    }

    /**
     * Put the cursor in one request's field. Call it from the tap that opened
     * the view: iOS only raises its keyboard inside a tap.
     */
    focusRequest(requestId) {
        const card = this.cards.get(requestId)
        if (card) {
            card.querySelector('input').focus()
        }
    }

    buildCard(request) {
        const input = el('input', { type: 'password', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', placeholder: 'Paste or type it' })
        const send = el('button', { class: 'cta small', type: 'submit' }, 'Send')
        const decline = el('button', { class: 'link', type: 'button' }, 'Decline')
        const card = el('form', { class: 'card ask' }, [
            el('div', { class: 'lead-row' }, [
                el('span', { class: 'lead-icon' }, [icon('i-key')]),
                el('span', { class: 'lead-text' }, [
                    el('b', {}, request.note || 'Your Mac needs a key'),
                    el('span', {}, ['Saved to ', el('span', { class: 'mono' }, request.dest)]),
                ]),
            ]),
            el('label', { class: 'field' }, [el('span', { class: 'mono' }, request.name), input]),
            el('div', { class: 'card-actions' }, [decline, send]),
        ])
        card.addEventListener('submit', (e) => {
            e.preventDefault()
            this.answer(request, input, send)
        })
        decline.addEventListener('click', () => this.decline(request))
        return card
    }

    async answer(request, input, button) {
        if (!input.value) {
            this.onToast('Type or paste the value first')
            return
        }
        button.disabled = true
        try {
            await this.api.answer(request.id, input.value)
            this.onToast(`${request.name} sent to your Mac`, 'ok')
        } catch (err) {
            console.error('[secrets]', err.message)
            this.onToast(`Not sent: ${err.message}`, 'bad')
        }
        input.value = ''
        input.blur()
        button.disabled = false
        this.onSent()
    }

    async decline(request) {
        try {
            await this.api.decline(request.id)
        } catch (err) {
            console.error('[secrets]', err.message)
            this.onToast(`Could not decline: ${err.message}`, 'bad')
        }
        this.onSent()
    }

    /**
     * The help line under Name turns into the reason when the name will not do.
     */
    markName(isFine) {
        this.nameHelpEl.classList.toggle('bad', !isFine)
        this.nameHelpEl.textContent = isFine ? 'Letters, digits and underscores.' : 'Use letters, digits and underscores only, starting with a letter.'
    }

    async sendOwn() {
        const name = this.nameEl.value.trim()
        if (!NAME_PATTERN.test(name)) {
            this.markName(false)
            this.nameEl.focus()
            return
        }
        if (!this.valueEl.value) {
            this.onToast('Type or paste the value first')
            return
        }
        this.submitEl.disabled = true
        try {
            await this.api.sendSecret(name, this.valueEl.value)
            this.onToast(`${name} saved on your Mac`, 'ok')
            this.nameEl.value = ''
        } catch (err) {
            console.error('[secrets]', err.message)
            this.onToast(`Not saved: ${err.message}`, 'bad')
        }
        this.submitEl.disabled = false
        this.valueEl.value = ''
        this.valueEl.blur()
    }
}
