import { bindTap, el, icon, slideThumb } from './dom.js'
import { VIEW_FILES, VIEW_HOME, VIEW_SCREEN, VIEW_SECRETS, VIEW_TERMINAL } from './layout.js'

/**
 * Every tool Lemon has: the views the router can open on top of Home.
 * Each is a tab too; the Screen also opens from the Mac's picture on Home.
 */
export const TOOLS = [VIEW_SCREEN, VIEW_TERMINAL, VIEW_FILES, VIEW_SECRETS]

/**
 * The tab bar, in order. Icons only (each has an aria-label); `countKey`
 * names its number in Inbox.counts(), shown as a badge.
 */
const TABS = [
    { view: VIEW_HOME, label: 'Home', icon: 'i-home' },
    { view: VIEW_SCREEN, label: 'Screen', icon: 'i-desktop' },
    { view: VIEW_TERMINAL, label: 'Terminal', icon: 'i-terminal' },
    { view: VIEW_FILES, label: 'Files', icon: 'i-files', countKey: 'files' },
    { view: VIEW_SECRETS, label: 'Secrets', icon: 'i-key', countKey: 'secrets' },
]

/**
 * The floating glass tab bar: equal round slots, the open view's slot
 * filled with lemon. It only reports taps; the app decides what they do.
 */
export class TabBar {
    constructor({ el: barEl, onPick }) {
        this.barEl = barEl
        this.buttons = new Map()
        this.badges = new Map()
        TABS.forEach((tab) => {
            const badge = el('span', { class: 'badge hidden' })
            const button = el('button', { class: 'bar-btn', 'aria-label': tab.label }, [icon(tab.icon), badge])
            bindTap(button, () => onPick(tab.view))
            this.buttons.set(tab.view, button)
            if (tab.countKey) {
                this.badges.set(tab.countKey, badge)
            }
            barEl.appendChild(button)
        })
    }

    setView(view) {
        this.buttons.forEach((button, tabView) => {
            const isOn = tabView === view
            button.classList.toggle('on', isOn)
            button.setAttribute('aria-current', isOn ? 'page' : 'false')
        })
        slideThumb(this.barEl)
    }

    setCounts(counts) {
        this.badges.forEach((badge, key) => {
            const count = counts[key] || 0
            badge.textContent = String(count)
            badge.classList.toggle('hidden', count === 0)
        })
    }
}
