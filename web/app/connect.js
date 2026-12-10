import { $ } from './dom.js'

/**
 * The sign-in sheet for the Mac's Screen Sharing: a password, plus the Mac
 * account name when the Mac asks for one, and whether to remember them on
 * this phone. Hands what was typed to the Session.
 */
export class ConnectSheet {
    constructor({ session }) {
        this.session = session
        this.sheetEl = $('connect')
        $('in-remember').checked = session.shouldRemember
        $('connect-form').addEventListener('submit', (e) => {
            e.preventDefault()
            this.submit()
        })
    }

    submit() {
        const creds = { password: $('in-pass').value }
        if (!$('field-user').classList.contains('hidden')) {
            creds.username = $('in-user').value.trim()
        }
        if (!creds.password) {
            this.showError('Enter your password')
            return
        }
        $('in-pass').blur()
        $('in-user').blur()
        this.close()
        this.session.submitCreds(creds, $('in-remember').checked)
    }

    /**
     * Open the sheet for these credential types ('username', 'password'),
     * with the reason the last try failed, if any.
     */
    ask(types, error) {
        const hasUser = types.includes('username')
        $('field-user').classList.toggle('hidden', !hasUser)
        $('connect-sub').textContent = hasUser ? 'Sign in with your Mac account' : 'Screen Sharing on your Mac'
        if (error) {
            this.showError(error)
        } else {
            $('connect-error').classList.add('hidden')
        }
        $('in-pass').value = ''
        this.sheetEl.classList.add('open')
    }

    close() {
        this.sheetEl.classList.remove('open')
    }

    showError(text) {
        const el = $('connect-error')
        el.textContent = text
        el.classList.remove('hidden')
    }
}
