import { preferredAgent } from './agents.js'
import { COMMAND_GROUPS } from './commands.js'
import { CONFIRM_MS, el, icon, skeletonRow } from './dom.js'
import { VIEW_TERMINAL } from './layout.js'
import { Sheet } from './sheet.js'

// server/usercommands.py MAX_NAME_CHARS, MAX_TEXT_CHARS
const MAX_NAME_CHARS = '40'
const MAX_TEXT_CHARS = '2000'
// The commands last picked here, per view: ids only, kept on this phone
const RECENT_KEY_PREFIX = 'lemon.recentCommands.'
const RECENT_COUNT = 3
const TITLE = 'Commands'

/**
 * A group's commands with those of the agent picked in the intro first:
 * "Start Codex" leads for someone who runs Codex. The rest keep their order.
 */
function agentFirst(commands) {
    const agent = preferredAgent()
    return [...commands].sort((a, b) => Number(b.agent === agent) - Number(a.agent === agent))
}

/**
 * One list of everything that can be sent with a tap: the view's built-in
 * commands (commands.js) with the key each stands for, and in the Terminal
 * the user's own saved commands, which the Mac keeps so every paired phone
 * shows the same ones. A search field narrows it. Picking a command hands it
 * to onRun and closes the sheet; Add and Edit turn the sheet into a small
 * form. Opened from the key strip and from the dock.
 */
export class CommandSheet extends Sheet {
    constructor(hostEl, { api, onRun, onClose, onToast }) {
        super(hostEl, TITLE)
        this.api = api
        this.onRun = onRun
        this.onClose = onClose
        this.onToast = onToast
        this.view = VIEW_TERMINAL
        // null until the Mac has answered once
        this.own = null
        this.isManaging = false
        this.backdropEl.classList.add('commands')

        this.searchEl = el('input', { type: 'search', placeholder: 'Search', 'aria-label': 'Search commands', autocomplete: 'off', autocorrect: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'search' })
        this.searchFieldEl = el('label', { class: 'field' }, [this.searchEl])
        this.listEl = el('div', { class: 'cmd-list' })
        this.formEl = el('div', { class: 'cmd-form hidden' })
        this.bodyEl.append(this.errorEl, this.searchFieldEl, this.listEl, this.formEl)
        this.searchEl.addEventListener('input', () => this.renderList())
    }

    /**
     * Open on a view's commands (VIEW_TERMINAL or VIEW_SCREEN).
     */
    show(view) {
        this.view = view
        this.isManaging = false
        this.searchEl.value = ''
        this.showList()
        this.open()
        if (view === VIEW_TERMINAL) {
            this.load()
        }
    }

    close() {
        if (!this.isOpen()) {
            return
        }
        super.close()
        // At once, inside the tap that closed it: the app may raise the iOS keyboard again
        this.onClose()
    }

    async load() {
        try {
            this.own = await this.api.commands()
            this.showError('')
        } catch (err) {
            console.error('[commands]', err.message)
            this.showError(`Could not load your commands: ${err.message}`)
        }
        if (this.formEl.classList.contains('hidden')) {
            this.renderList()
        }
    }

    showList() {
        this.titleEl.textContent = TITLE
        this.formEl.classList.add('hidden')
        this.formEl.replaceChildren()
        this.searchFieldEl.classList.remove('hidden')
        this.listEl.classList.remove('hidden')
        this.renderList()
    }

    renderList() {
        const query = this.searchEl.value.trim().toLowerCase()
        const isMatch = (command) => !query || [command.name, command.hint || '', command.text || ''].some((text) => text.toLowerCase().includes(query))
        const parts = []
        const builtIn = COMMAND_GROUPS[this.view].flatMap((group) => group.commands)
        const recent = query ? [] : this.recentIds().map((id) => [...builtIn, ...(this.own || [])].find((command) => command.id === id)).filter(Boolean)
        if (recent.length > 0) {
            parts.push(this.buildGroup('Recent', recent))
        }
        if (this.view === VIEW_TERMINAL) {
            parts.push(...this.buildOwn(isMatch, Boolean(query)))
        }
        COMMAND_GROUPS[this.view].forEach((group) => {
            const commands = agentFirst(group.commands.filter(isMatch))
            if (commands.length > 0) {
                parts.push(this.buildGroup(group.title, commands))
            }
        })
        if (parts.length === 0) {
            parts.push(el('p', { class: 'fine' }, 'No command matches that.'))
        }
        this.listEl.replaceChildren(...parts.flat())
    }

    buildGroup(title, commands) {
        return [
            el('h3', { class: 'group-label' }, title),
            el('div', { class: 'group' }, commands.map((command) => this.buildRow(command))),
        ]
    }

    /**
     * "Your commands": the saved ones, or what they are for and a way to add the first.
     */
    buildOwn(isMatch, isSearching) {
        if (this.own === null) {
            return isSearching ? [] : [el('h3', { class: 'group-label' }, 'Your commands'), skeletonRow()]
        }
        const commands = this.own.filter(isMatch)
        if (isSearching) {
            return commands.length > 0 ? this.buildGroup('Your commands', commands) : []
        }
        const add = el('button', { class: 'link', type: 'button' }, 'Add')
        add.addEventListener('click', () => this.showForm(null))
        const manage = el('button', { class: 'link', type: 'button' }, this.isManaging ? 'Done' : 'Edit')
        manage.addEventListener('click', () => {
            this.isManaging = !this.isManaging
            this.renderList()
        })
        const head = el('div', { class: 'section-head cmd-head' }, [
            el('h3', { class: 'group-label' }, 'Your commands'),
            el('span', { class: 'row-end' }, this.own.length > 0 ? [manage, add] : []),
        ])
        if (this.own.length === 0) {
            const first = el('button', { class: 'cta small', type: 'button' }, 'Add')
            first.addEventListener('click', () => this.showForm(null))
            return [head, el('div', { class: 'empty-state lead-row' }, [
                el('span', { class: 'lead-icon' }, [icon('i-commands')]),
                el('span', { class: 'lead-text' }, [
                    el('b', {}, 'Save what you type often'),
                    el('span', {}, 'One tap types it for you, on every phone paired with this Mac.'),
                ]),
                first,
            ])]
        }
        const rows = this.own.map((command, index) => (this.isManaging ? this.buildManageRow(command, index) : this.buildRow(command)))
        return [head, el('div', { class: 'group' }, rows)]
    }

    /**
     * One command: its name, what it types (the user's own), the key it stands for.
     */
    buildRow(command) {
        const isOwn = command.text !== undefined && command.hint === undefined
        const hint = isOwn ? (command.run ? '' : 'types only') : command.hint
        const row = el('button', { class: 'row row-link cmd-row', type: 'button' }, [
            el('span', { class: 'lead-text' }, [
                el('b', {}, command.name),
                ...(isOwn ? [el('span', { class: 'mono' }, command.text.split('\n')[0])] : []),
            ]),
            ...(hint ? [el('kbd', { class: 'keycap' }, hint)] : []),
        ])
        row.addEventListener('click', () => this.pick(command))
        return row
    }

    /**
     * One of the user's commands while the list is being edited: move it up or down, or change it.
     */
    buildManageRow(command, index) {
        const button = (iconName, label, isDisabled, onTap) => {
            const node = el('button', { class: 'round-btn small', type: 'button', 'aria-label': `${label} ${command.name}` }, [icon(iconName)])
            node.disabled = isDisabled
            node.addEventListener('click', onTap)
            return node
        }
        return el('div', { class: 'row cmd-row' }, [
            el('span', { class: 'lead-text' }, [el('b', {}, command.name), el('span', { class: 'mono' }, command.text.split('\n')[0])]),
            el('span', { class: 'row-end' }, [
                button('i-arrow-up', 'Move up', index === 0, () => this.move(index, -1)),
                button('i-arrow-down', 'Move down', index === this.own.length - 1, () => this.move(index, 1)),
                button('i-edit', 'Edit', false, () => this.showForm(command)),
            ]),
        ])
    }

    async pick(command) {
        this.remember(command.id)
        // Closed first: the keyboard is back up and the view is the target again
        const isKept = Boolean(command.isSwitcher)
        if (!isKept) {
            this.close()
        }
        await this.onRun(command)
    }

    recentIds() {
        try {
            const ids = JSON.parse(localStorage.getItem(RECENT_KEY_PREFIX + this.view) || '[]')
            return Array.isArray(ids) ? ids : []
        } catch (err) {
            console.error('[commands] bad recent list', err.message)
            return []
        }
    }

    remember(id) {
        const ids = [id, ...this.recentIds().filter((other) => other !== id)].slice(0, RECENT_COUNT)
        localStorage.setItem(RECENT_KEY_PREFIX + this.view, JSON.stringify(ids))
    }

    /**
     * Send a change to the Mac and redraw from the list it answers with.
     */
    async change(action, buttons = []) {
        buttons.forEach((button) => { button.disabled = true })
        try {
            this.own = (await action()).commands
            this.showError('')
            return true
        } catch (err) {
            console.error('[commands]', err.message)
            this.showError(err.message)
            return false
        } finally {
            buttons.forEach((button) => { button.disabled = false })
        }
    }

    async move(index, step) {
        const ids = this.own.map((command) => command.id)
        ids.splice(index + step, 0, ...ids.splice(index, 1))
        await this.change(() => this.api.orderCommands(ids))
        this.renderList()
    }

    /**
     * The sheet as a form: a new command (null) or one being changed.
     */
    showForm(command) {
        this.showError('')
        this.titleEl.textContent = command ? 'Edit command' : 'New command'
        const nameEl = el('input', { type: 'text', maxlength: MAX_NAME_CHARS, placeholder: 'Deploy', autocomplete: 'off', autocorrect: 'off', spellcheck: 'false' })
        const textEl = el('textarea', { class: 'mono', rows: '3', maxlength: MAX_TEXT_CHARS, placeholder: 'npm run deploy', autocomplete: 'off', autocorrect: 'off', autocapitalize: 'off', spellcheck: 'false' })
        const runEl = el('input', { type: 'checkbox', class: 'switch' })
        nameEl.value = command ? command.name : ''
        textEl.value = command ? command.text : ''
        runEl.checked = command ? command.run : true
        const save = el('button', { class: 'cta', type: 'button' }, 'Save')
        const cancel = el('button', { class: 'ghost', type: 'button' }, 'Cancel')
        const remove = el('button', { class: 'link danger', type: 'button' }, 'Delete')
        save.addEventListener('click', async () => {
            const body = { name: nameEl.value, text: textEl.value, run: runEl.checked }
            if (await this.change(() => (command ? this.api.updateCommand(command.id, body) : this.api.addCommand(body)), [save])) {
                this.showList()
            }
        })
        cancel.addEventListener('click', () => this.showList())
        remove.addEventListener('click', async () => {
            if (remove.dataset.armed !== 'yes') {
                // Ask once more in place
                remove.dataset.armed = 'yes'
                remove.textContent = 'Really delete?'
                setTimeout(() => {
                    remove.dataset.armed = ''
                    remove.textContent = 'Delete'
                }, CONFIRM_MS)
                return
            }
            if (await this.change(() => this.api.deleteCommand(command.id), [remove])) {
                this.showList()
            }
        })
        this.formEl.replaceChildren(
            el('label', { class: 'field' }, [el('span', {}, 'Name'), nameEl]),
            el('label', { class: 'field' }, [el('span', {}, 'What to type'), textEl]),
            el('label', { class: 'switch-row' }, [
                el('span', { class: 'lead-text' }, [el('b', {}, 'Run it'), el('span', {}, 'Off: it is typed and left for you to finish.')]),
                runEl,
            ]),
            save,
            el('div', { class: 'cmd-form-end' }, command ? [remove, cancel] : [cancel]),
        )
        this.searchFieldEl.classList.add('hidden')
        this.listEl.classList.add('hidden')
        this.formEl.classList.remove('hidden')
        this.bodyEl.scrollTop = 0
    }
}
