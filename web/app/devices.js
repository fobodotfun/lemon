import { CONFIRM_MS, el, formatAgo, icon } from './dom.js'
import { Sheet } from './sheet.js'

// auth.py MAX_DEVICE_NAME_CHARS
const MAX_NAME_CHARS = '40'

/**
 * The phones and apps paired with this Mac: rename one so you can tell them
 * apart, or unpair one you no longer use (it is asked to pair again at once).
 */
export class DevicesSheet extends Sheet {
    constructor(hostEl, { api, onToast, onCount }) {
        super(hostEl, 'Paired devices')
        this.api = api
        this.onToast = onToast
        this.onCount = onCount
        this.listEl = el('div', { class: 'group' })
        this.bodyEl.append(
            this.errorEl,
            this.listEl,
            el('p', { class: 'fine' }, 'Safari and the Home Screen app on the same phone are two devices. Unpairing one signs it out straight away.'),
        )
    }

    show() {
        this.open()
        this.load()
    }

    /**
     * Fetch the list (also used alone, to show the count on the Settings row).
     */
    async load() {
        try {
            const devices = await this.api.devices()
            this.onCount(devices.length)
            this.listEl.replaceChildren(...(devices.length > 0 ? devices.map((device) => this.buildRow(device)) : [this.buildEmpty()]))
        } catch (err) {
            console.error('[devices]', err.message)
            if (this.isOpen()) {
                this.showError(`Could not load the devices: ${err.message}`)
            }
        }
    }

    buildEmpty() {
        return el('div', { class: 'row' }, [el('span', { class: 'row-value' }, 'No device is paired. This one came in through Tailscale.')])
    }

    buildRow(device) {
        const nameEl = el('b', {}, device.name)
        const seen = `${device.isThis ? 'This device · ' : ''}Last used ${formatAgo(device.lastSeen)}`
        const rename = el('button', { class: 'round-btn small', type: 'button', 'aria-label': `Rename ${device.name}` }, [icon('i-edit')])
        const unpair = el('button', { class: 'link danger', type: 'button' }, 'Unpair')
        const row = el('div', { class: 'row device-row' }, [
            el('span', { class: 'lead-text' }, [nameEl, el('span', {}, seen)]),
            rename,
            unpair,
        ])
        rename.addEventListener('click', () => row.replaceWith(this.buildEditor(device)))
        unpair.addEventListener('click', () => this.unpair(device, unpair))
        return row
    }

    /**
     * The row while its name is being typed.
     */
    buildEditor(device) {
        const input = el('input', { type: 'text', maxlength: MAX_NAME_CHARS, 'aria-label': 'Device name', autocomplete: 'off', autocorrect: 'off' })
        input.value = device.name
        const save = el('button', { class: 'cta small', type: 'button' }, 'Save')
        const row = el('div', { class: 'row device-row' }, [el('label', { class: 'field' }, [input]), save])
        const submit = () => this.rename(device, input.value.trim(), save)
        save.addEventListener('click', submit)
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault()
                submit()
            }
        })
        // In the same tap that opened it, so iOS raises its keyboard
        setTimeout(() => {
            input.focus()
            input.select()
        })
        return row
    }

    async rename(device, name, button) {
        if (name && name !== device.name) {
            button.disabled = true
            try {
                await this.api.renameDevice(device.id, name)
                this.onToast('Renamed', 'ok')
            } catch (err) {
                console.error('[devices]', err.message)
                this.onToast(`Not renamed: ${err.message}`, 'bad')
            }
        }
        this.load()
    }

    async unpair(device, button) {
        if (button.dataset.armed !== 'yes') {
            // Ask once more in place: unpairing cannot be undone from the phone
            button.dataset.armed = 'yes'
            button.textContent = device.isThis ? 'Unpair this phone?' : 'Really unpair?'
            setTimeout(() => {
                button.dataset.armed = ''
                button.textContent = 'Unpair'
            }, CONFIRM_MS)
            return
        }
        button.disabled = true
        try {
            await this.api.unpairDevice(device.id)
            this.onToast(`${device.name} unpaired`, 'ok')
        } catch (err) {
            console.error('[devices]', err.message)
            this.onToast(`Not unpaired: ${err.message}`, 'bad')
        }
        this.load()
    }
}
