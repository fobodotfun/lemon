import { el, formatAgo, formatBytes, icon, skeletonRow } from './dom.js'

// A file that could not be sent keeps its row this long, saying why
const FAILED_SHOWN_MS = 6000

// A file the phone sent, kept apart from the ids of files the Mac sent
function receivedKey(file) {
    return `received:${file.name}`
}

/**
 * The Files panel. Down: files the Mac sent with `lemon file send`, and the
 * ones the phone sent to the Mac's inbox: a tap on Open fetches one and hands
 * it to the iOS share sheet (Save to Files, AirDrop, open in an app). iOS may
 * refuse the sheet once a download has taken a while (it only allows it
 * straight from a tap): the button then says Share, and the next tap opens it. Up: "Send to Mac" uploads to
 * ~/Lemon/Inbox, or answers a waiting `lemon file ask`: each file has a row
 * with a bar while it goes, and what the inbox holds is listed below
 * (`received` in the inbox reply: { name, size, at }).
 */
export class FilesPanel {
    constructor({ listEl, askListEl, sendingEl, receivedEl, receivedLabelEl, emptyEl, pickerEl, api, onToast, onChanged }) {
        this.listEl = listEl
        this.sendingEl = sendingEl
        this.receivedEl = receivedEl
        this.receivedLabelEl = receivedLabelEl
        // Files on their way up, in the order picked
        this.sending = []
        this.shown = 0
        this.askListEl = askListEl
        this.emptyEl = emptyEl
        this.pickerEl = pickerEl
        this.api = api
        this.onToast = onToast
        this.onChanged = onChanged
        // Files already fetched, by id, waiting for the tap that shares them
        this.fetched = new Map()
        // The `lemon file ask` the picker was opened for, if any
        this.answeringId = null
        pickerEl.addEventListener('change', () => this.uploadPicked())
        // Until the first list arrives: one row's worth of placeholder
        listEl.replaceChildren(skeletonRow())
    }

    render({ requests, files, received = [] }) {
        const asks = requests.filter((request) => request.kind === 'file')
        this.askListEl.replaceChildren(...asks.map((request) => this.buildAsk(request)))
        this.listEl.replaceChildren(...files.map((file) => this.buildRow(file)))
        this.receivedEl.replaceChildren(...received.map((file) => this.buildReceived(file)))
        this.receivedLabelEl.classList.toggle('hidden', received.length === 0)
        this.shown = asks.length + files.length + received.length
        this.paintEmpty()
        const ids = new Set([...files.map((file) => file.id), ...received.map((file) => receivedKey(file))])
        this.fetched.forEach((_, id) => {
            if (!ids.has(id)) {
                this.fetched.delete(id)
            }
        })
    }

    paintEmpty() {
        this.emptyEl.classList.toggle('hidden', this.shown + this.sending.length > 0)
    }

    buildReceived(file) {
        const entry = { id: receivedKey(file), name: file.name, isReceived: true }
        return el('div', { class: 'card lead-row file-row' }, [
            el('span', { class: 'lead-icon' }, [icon('i-file-up')]),
            el('div', { class: 'lead-text' }, [
                el('b', {}, file.name),
                el('span', {}, `${formatBytes(file.size)} · ${formatAgo(file.at)}`),
            ]),
            this.buildOpen(entry),
        ])
    }

    /**
     * The row's one action: Open (fetch, then the share sheet), or Share once fetched.
     */
    buildOpen(entry) {
        const isFetched = this.fetched.has(entry.id)
        const button = el('button', { class: isFetched ? 'cta small' : 'ghost small', type: 'button' }, isFetched ? 'Share' : 'Open')
        button.addEventListener('click', () => (this.fetched.has(entry.id) ? this.share(entry) : this.fetch(entry, button)))
        return button
    }

    /**
     * A row for a file on its way to the Mac: its name, how far it is, a bar.
     */
    buildSending(file) {
        // Files go one at a time: until its turn, a file waits
        const textEl = el('span', {}, `Waiting · ${formatBytes(file.size)}`)
        const barEl = el('i')
        const rowEl = el('div', { class: 'card file-row sending' }, [
            el('div', { class: 'lead-row' }, [
                el('span', { class: 'lead-icon' }, [icon('i-file-up')]),
                el('div', { class: 'lead-text' }, [el('b', {}, file.name), textEl]),
            ]),
            el('span', { class: 'progress', role: 'progressbar', 'aria-label': `Sending ${file.name}` }, [barEl]),
        ])
        return { rowEl, textEl, barEl, size: file.size }
    }

    endSending(entry) {
        this.sending = this.sending.filter((other) => other !== entry)
        entry.rowEl.remove()
        this.paintEmpty()
    }

    buildAsk(request) {
        const choose = el('button', { class: 'cta small', type: 'button' }, 'Choose file')
        const decline = el('button', { class: 'link', type: 'button' }, 'Decline')
        // Opening the picker has to happen inside the tap itself
        choose.addEventListener('click', () => this.openPicker(request.id))
        decline.addEventListener('click', () => this.decline(request))
        return el('div', { class: 'card ask' }, [
            el('div', { class: 'lead-row' }, [
                el('span', { class: 'lead-icon' }, [icon('i-file-up')]),
                el('span', { class: 'lead-text' }, [
                    el('b', {}, request.note || 'Your Mac wants a file'),
                    el('span', {}, ['Saved to ', el('span', { class: 'mono' }, request.dest)]),
                ]),
            ]),
            el('div', { class: 'card-actions' }, [decline, choose]),
        ])
    }

    buildRow(file) {
        const open = this.buildOpen(file)
        const dismiss = el('button', { class: 'round-btn small', type: 'button', 'aria-label': 'Remove' }, [icon('i-close')])
        dismiss.addEventListener('click', () => this.dismiss(file))
        return el('div', { class: `card lead-row file-row${file.picked_up ? '' : ' fresh'}` }, [
            el('span', { class: 'lead-icon' }, [icon('i-file-down')]),
            el('div', { class: 'lead-text' }, [
                el('b', {}, file.name),
                el('span', {}, [formatBytes(file.size), file.note ? ` · ${file.note}` : ''].join('')),
            ]),
            open,
            dismiss,
        ])
    }

    async fetch(entry, button) {
        button.disabled = true
        button.textContent = 'Getting…'
        try {
            this.fetched.set(entry.id, await (entry.isReceived ? this.api.downloadReceived(entry.name) : this.api.download(entry)))
        } catch (err) {
            console.error('[files]', err.message)
            this.onToast(`Could not get it: ${err.message}`, 'bad')
            this.onChanged()
            return
        }
        // Straight on to the share sheet: iOS allows it if the tap was recent enough, else the row says Share
        await this.share(entry, true)
        this.onChanged()
    }

    async share(entry, isAfterFetch = false) {
        const file = this.fetched.get(entry.id)
        if (navigator.canShare && navigator.canShare({ files: [file] })) {
            try {
                await navigator.share({ files: [file] })
            } catch (err) {
                // Closing the share sheet without choosing is not a failure, nor iOS wanting a fresh tap for it
                const isRefusedAfterFetch = isAfterFetch && err.name === 'NotAllowedError'
                if (err.name !== 'AbortError' && !isRefusedAfterFetch) {
                    console.error('[files] share failed', err.message)
                    this.onToast('Could not open the share sheet', 'bad')
                }
            }
            return
        }
        // Browsers without file sharing (desktop): a normal download
        const url = URL.createObjectURL(file)
        const link = el('a', { href: url, download: file.name })
        link.click()
        URL.revokeObjectURL(url)
    }

    async dismiss(file) {
        try {
            await this.api.dismiss(file.id)
        } catch (err) {
            console.error('[files]', err.message)
            this.onToast(`Could not remove it: ${err.message}`, 'bad')
        }
        this.onChanged()
    }

    async decline(request) {
        try {
            await this.api.decline(request.id)
        } catch (err) {
            console.error('[files]', err.message)
            this.onToast(`Could not decline: ${err.message}`, 'bad')
        }
        this.onChanged()
    }

    /**
     * Open the iOS file/photo picker; requestId ties the pick to a `lemon file ask`.
     */
    openPicker(requestId = null) {
        this.answeringId = requestId
        this.pickerEl.click()
    }

    async uploadPicked() {
        const picked = [...this.pickerEl.files]
        let requestId = this.answeringId
        this.answeringId = null
        this.pickerEl.value = ''
        // Every picked file shows at once, waiting its turn
        const queue = picked.map((file) => ({ file, entry: this.buildSending(file) }))
        queue.forEach(({ entry }) => {
            this.sending.push(entry)
            this.sendingEl.append(entry.rowEl)
        })
        this.paintEmpty()
        for (const { file, entry } of queue) {
            try {
                await this.api.upload(file, requestId, (share) => {
                    entry.barEl.style.width = `${Math.round(share * 100)}%`
                    entry.textEl.textContent = `Sending · ${formatBytes(Math.round(share * entry.size))} of ${formatBytes(entry.size)}`
                })
                this.onToast(`${file.name} is on your Mac`, 'ok')
                this.endSending(entry)
            } catch (err) {
                console.error('[files]', err.message)
                this.onToast(`${file.name} not sent: ${err.message}`, 'bad')
                entry.rowEl.classList.add('failed')
                entry.textEl.textContent = `Not sent: ${err.message}`
                setTimeout(() => this.endSending(entry), FAILED_SHOWN_MS)
            }
            // One file answers the ask; any others just go to the inbox
            requestId = null
            // The list below now has it
            await this.onChanged()
        }
    }
}
