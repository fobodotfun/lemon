import { copyText, el, icon } from './dom.js'
import { Sheet } from './sheet.js'

// Health is a handful of quick checks on the Mac; once a minute is plenty for a glance
const HEALTH_EVERY_MS = 60 * 1000
// With the checks sheet open the person is usually fixing something on the Mac: look again this often
const OPEN_RECHECK_MS = 4000

/**
 * What needs attention, as a short human title.
 */
function attentionTitle(count) {
    return count === 1 ? '1 thing needs attention' : `${count} things need attention`
}

/**
 * Every check the Mac ran, in plain words: what is wrong first (with the fix
 * to run on the Mac, ready to copy), then everything that is fine.
 */
class HealthSheet extends Sheet {
    constructor(hostEl, { onToast }) {
        super(hostEl, 'Lemon on your Mac')
        this.onToast = onToast
        this.listEl = el('div', { class: 'stack' })
        this.bodyEl.append(this.listEl)
    }

    show(health, extraWarnings) {
        const failing = health.checks.filter((check) => check.ok === false)
        const rest = health.checks.filter((check) => check.ok !== false)
        const parts = [
            ...failing.map((check) => this.buildProblem(check.title, check.problem || check.detail, check.fix)),
            ...extraWarnings.map((warning) => this.buildProblem(warning, '', '')),
        ]
        if (rest.length > 0) {
            parts.push(el('div', { class: 'group' }, rest.map((check) => this.buildRow(check))))
        }
        this.listEl.replaceChildren(...parts)
        this.open()
    }

    buildProblem(title, problem, fix) {
        const parts = [
            el('div', { class: 'lead-row' }, [
                el('span', { class: 'lead-icon' }, [icon('i-alert')]),
                el('span', { class: 'lead-text' }, [el('b', {}, title), ...(problem ? [el('span', {}, problem)] : [])]),
            ]),
        ]
        if (fix) {
            const copy = el('button', { class: 'link', type: 'button' }, 'Copy')
            copy.addEventListener('click', async () => {
                const isCopied = await copyText(fix)
                this.onToast(isCopied ? 'Copied the fix' : 'Could not copy', isCopied ? 'ok' : 'bad')
            })
            parts.push(el('div', { class: 'fix' }, [
                el('div', { class: 'fix-head' }, [el('span', {}, 'To fix it, on your Mac'), copy]),
                el('code', { class: 'mono' }, fix),
            ]))
        }
        return el('div', { class: 'card notice' }, parts)
    }

    buildRow(check) {
        // ok is null for a check that is only information (nothing to pass or fail)
        return el('div', { class: 'row check-row' }, [
            el('span', { class: `check-mark${check.ok ? '' : ' info'}` }, check.ok ? [icon('i-check')] : []),
            el('span', { class: 'lead-text' }, [el('b', {}, check.title), el('span', {}, check.detail)]),
        ])
    }
}

/**
 * Is Lemon working on the Mac? Asked once a minute at most. When something
 * needs attention a card appears on Home; when all is well Home says nothing,
 * and the quiet row in Settings ("Everything is working") is the way to the
 * checks. Both open the same sheet, with the fix for each check that fails.
 */
export class Health {
    constructor({ beforeEl, hostEl, rowEl, statusEl, api, onToast }) {
        this.api = api
        this.statusEl = statusEl
        this.checkedAt = 0
        this.health = null
        this.sheet = new HealthSheet(hostEl, { onToast })
        this.titleEl = el('b', {}, '')
        this.detailEl = el('span', {}, '')
        const cardEl = el('button', { id: 'health-card', class: 'card health', type: 'button' }, [
            el('span', { class: 'lead-row' }, [
                el('span', { class: 'lead-icon health-mark' }, [icon('i-alert')]),
                el('span', { class: 'lead-text' }, [this.titleEl, this.detailEl]),
                el('span', { class: 'chevron' }, [icon('i-chevron')]),
            ]),
        ])
        this.sectionEl = el('section', { class: 'section hidden' }, [el('h2', { class: 'section-title' }, 'Your Mac'), cardEl])
        beforeEl.before(this.sectionEl)
        cardEl.addEventListener('click', () => this.open())
        rowEl.addEventListener('click', () => this.open())
        this.rowEl = rowEl
        this.rowEl.disabled = true
    }

    /**
     * Fetch again if the last look is older than a minute (called whenever
     * Home updates and when Settings opens).
     */
    async refresh(isForced = false) {
        if (!isForced && Date.now() - this.checkedAt < HEALTH_EVERY_MS) {
            return
        }
        this.checkedAt = Date.now()
        try {
            this.render(await this.api.health())
        } catch (err) {
            // A blip: what was shown stays. The reach notice on Home covers a Mac that is gone
            console.error('[health]', err.message)
        }
    }

    /**
     * Show the checks, then keep them current while the sheet is open: a fix run on the Mac
     * must turn its line green here without closing and reopening anything.
     */
    open() {
        this.sheet.show(this.health, this.extraWarnings())
        clearInterval(this.recheckTimer)
        this.recheckTimer = setInterval(() => this.recheck(), OPEN_RECHECK_MS)
        this.recheck()
    }

    async recheck() {
        if (!this.sheet.isOpen()) {
            clearInterval(this.recheckTimer)
            return
        }
        const before = JSON.stringify(this.health.checks)
        await this.refresh(true)
        // redrawn only when something changed, so a list being read or copied from stays put
        if (this.sheet.isOpen() && JSON.stringify(this.health.checks) !== before) {
            this.sheet.show(this.health, this.extraWarnings())
        }
    }

    /**
     * Warnings that are not one of the checks (sessions stopped by a restart).
     */
    extraWarnings() {
        const problems = new Set(this.health.checks.map((check) => check.problem))
        return this.health.warnings.filter((warning) => !problems.has(warning))
    }

    render(health) {
        this.health = health
        const failing = health.checks.filter((check) => check.ok === false)
        const extra = this.extraWarnings()
        const count = failing.length + extra.length
        this.titleEl.textContent = attentionTitle(count)
        this.detailEl.textContent = [...failing.map((check) => check.title), ...extra].join(', ')
        this.sectionEl.classList.toggle('hidden', count === 0)
        this.statusEl.textContent = count > 0 ? attentionTitle(count) : 'Everything is working'
        this.statusEl.dataset.state = count > 0 ? 'warn' : 'ok'
        this.rowEl.disabled = false
    }
}
