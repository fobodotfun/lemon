const TOOL_PARAM = 'tool'
const HASH_PREFIX = '#/'

/**
 * Home and the tools as browser history: Home is the bottom entry and an open
 * tool sits on top of it, so the back gesture returns Home instead of leaving
 * the app. A tool can be linked to as `#/secrets` or `?tool=secrets` (what a
 * notification opens).
 */
export class Router {
    constructor({ home, tools, onChange }) {
        this.home = home
        this.tools = tools
        this.onChange = onChange
        this.view = home
        window.addEventListener('popstate', (e) => this.show((e.state && e.state.view) || this.linkedTool() || home))
    }

    /**
     * The tool named in the address, if it is one we have.
     */
    linkedTool() {
        const fromQuery = new URLSearchParams(location.search).get(TOOL_PARAM)
        const fromHash = location.hash.startsWith(HASH_PREFIX) ? location.hash.slice(HASH_PREFIX.length) : ''
        const tool = fromQuery || fromHash
        return this.tools.includes(tool) ? tool : null
    }

    /**
     * Call once at startup: always begins on Home, then opens a linked tool on top.
     */
    start() {
        const linked = this.linkedTool()
        history.replaceState({ view: this.home }, '', location.pathname)
        if (linked) {
            this.open(linked)
        }
    }

    open(view) {
        if (view === this.view || !this.tools.includes(view)) {
            return
        }
        const state = { view }
        if (this.view === this.home) {
            history.pushState(state, '', HASH_PREFIX + view)
        } else {
            // Tool to tool (a notification while another tool is open): still one step from Home
            history.replaceState(state, '', HASH_PREFIX + view)
        }
        this.show(view)
    }

    goHome() {
        if (this.view !== this.home) {
            history.back()
        }
    }

    show(view) {
        if (view === this.view) {
            return
        }
        const previous = this.view
        this.view = view
        this.onChange(view, previous)
    }
}
