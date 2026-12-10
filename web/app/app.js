import { Session } from './session.js'
import { Pointer, PointerCheck } from './pointer.js'
import { Trackpad } from './trackpad.js'
import { Keys } from './keys.js'
import { KeyStrip } from './keystrip.js'
import { LaptopKeys } from './laptopkeys.js'
import { AppSwitcher, KEY_HIDE, KEY_PHONE_KEYBOARD, runCommand, sendSwipe } from './commands.js'
import { CommandSheet } from './commandsheet.js'
import { ScreenView, TAP_MAX_MS, TAP_SLOP_PX } from './screen.js'
import { FILL, FIT, Layout, VIEW_HOME, VIEW_SCREEN, VIEW_SECRETS, VIEW_TERMINAL } from './layout.js'
import { GestureRouter } from './gestures.js'
import { VideoStream } from './video.js'
import { Backdrop } from './backdrop.js'
import { MacApi, socketUrl } from './api.js'
import { Inbox } from './inbox.js'
import { SecretsPanel } from './secrets.js'
import { FilesPanel } from './files.js'
import { PushSetup } from './push.js'
import { TerminalView } from './terminal.js'
import { TerminalKeys } from './termkeys.js'
import { Health } from './health.js'
import { HomeView } from './home.js'
import { TabBar, TOOLS } from './tabs.js'
import { Router } from './router.js'
import { Intro } from './intro.js'
import { Pairing, handleDenied } from './pairing.js'
import { InstallGate, isHandheld } from './gate.js'
import { SettingsSheet, loadSettings } from './settings.js'
import { ConnectSheet } from './connect.js'
import { Viewport } from './viewport.js'
import { Veil } from './veil.js'
import { UpdateCheck } from './update.js'
import { MacScreen, ShapeMatch } from './display.js'
import { $, bindTap, el, icon } from './dom.js'

// Bump with the ?v= in index.html; shown in Settings to confirm what's running
const BUILD = '1.0.0'
// The Mac's last known screen size, so Home lays out right before the picture arrives
const MAC_SIZE_KEY = 'lemon.macSize'
const VNC_PATH = '/websockify'
const TERMINAL_PATH = '/api/terminal'
const TYPING_SETTLE_MS = 350
// After leaving the Screen the video stops at once; the (silent) VNC session
// stays this long so coming straight back is instant, then it is dropped too
const SCREEN_GRACE_MS = 30000
// "Match my phone's shape": the Mac takes four or five seconds to change its screen. Past
// this long the veil lifts anyway, and Fit / Fill shows whatever screen the Mac has
const RESHAPE_TIMEOUT_MS = 12000
// The Mac's new picture, the new session for it and the fit follow each other closely: the veil lifts once they have stopped
const RESHAPE_REST_MS = 250
// The Mac's screen has the shape it was asked for when the two differ by less than this (it rounds to whole blocks of pixels)
const RESHAPE_TOLERANCE = 0.02
const TOAST_MS = 2200
const TOAST_ICONS = { ok: 'i-check', bad: 'i-alert' }
// The browser's own chrome (Safari's bars, Android's status bar) follows the view: night behind the shell, sky elsewhere
const THEME_TOKENS = { [VIEW_TERMINAL]: '--night-solid', [VIEW_SCREEN]: '--night-solid' }
const THEME_DEFAULT_TOKEN = '--sky-2'
// On an upright phone the Mac's area is the Mac's own shape at full width, but
// never a sliver (a very wide Mac) and never more than the upper half (a tall one)
const MIN_MAC_HEIGHT_PX = 96
const MAX_MAC_SHARE = 0.5
// Home's preview of the Mac is cropped to its area, so it can keep room for the
// header on a very wide Mac: at least this share of the height when upright
const HOME_MIN_HEIGHT_SHARE = 0.24
// Home sideways: the Mac's side is as wide as the Mac's shape asks, within these shares of the width
const HOME_MIN_WIDTH_SHARE = 0.42
const HOME_MAX_WIDTH_SHARE = 0.56
// The video shows one display. When its shape is this far off the screen's (all
// the Mac's displays side by side), it is another picture and must not be laid over it
const VIDEO_SHAPE_TOLERANCE = 0.02
const FIT_BUTTON = {
    [FIT]: { icon: '#i-fit', label: 'Fit the whole Mac' },
    [FILL]: { icon: '#i-expand', label: 'Fill the screen' },
}
const FIT_TOAST = { [FIT]: 'Fit: the whole Mac', [FILL]: 'Fill: edge to edge' }
// The keyboard button shows what a tap does next
const KEYBOARD_BUTTON = {
    false: { icon: '#i-keyboard', label: 'Show the keyboard' },
    true: { icon: '#i-keyboard-down', label: 'Hide the keyboard' },
}
// The two floating buttons dim after this long untouched, so they sit lightly on the Mac's picture
const FAB_IDLE_MS = 3500

/**
 * The app once the phone is let in: builds every part, wires them together
 * and decides what each view shows and streams. The parts themselves know
 * nothing of each other.
 */
class LemonApp {
    constructor() {
        this.appEl = $('app')
        this.settings = loadSettings()
        // A finger for a pointer: typing raises the on-screen keyboard, which takes its share of the window
        this.isTouch = isHandheld()
        this.statusText = 'Not connected'
        // How often the app laid itself out again, for tests and Settings: once per real change
        this.layoutPasses = 0
        // The Mac was asked for another screen and it has not come yet: { area, from, timer, restTimer }
        this.reshape = null
        this.veil = new Veil({ el: $('veil'), frameEl: $('veil-frame') })
        this.viewport = new Viewport({
            appEl: this.appEl,
            build: BUILD,
            onSettling: (change) => this.handleSettling(change),
            onSettled: (result) => this.handleSettled(result),
        })

        this.session = new Session({
            target: $('rfb'),
            url: socketUrl(VNC_PATH),
            onState: (state, text) => this.showState(state, text),
            onCredentials: (types, error) => this.connectSheet.ask(types, error),
            onConnect: () => this.handleConnected(),
        })
        this.session.setQuality(this.settings.quality)
        this.connectSheet = new ConnectSheet({ session: this.session })

        this.pointer = new Pointer({
            session: this.session,
            cursorEl: $('cursor'),
            screenEl: $('screen'),
            onMove: (pos) => this.screenView.follow(pos),
            onSend: () => this.pointerCheck.note(),
        })
        this.screenView = new ScreenView({
            touchEl: $('touch'),
            stageEl: $('stage'),
            videoEl: $('mac-video'),
            pointer: this.pointer,
            onZoomChange: (isManual) => this.paintFit(isManual),
            isFill: () => Boolean(this.layout) && this.layout.isFilling(),
            getScaleBox: () => this.restBox(),
            onTap: () => this.markTap(),
            onMacResize: () => this.handleMacShape(),
        })
        this.trackpad = new Trackpad({
            el: $('trackpad'),
            pointer: this.pointer,
            session: this.session,
            rippleEl: $('pad-ripple'),
            getSettings: () => this.settings,
            zoom: this.screenView,
            onTap: () => this.markTap(),
            onSwipe: (direction) => sendSwipe(this.keys, direction),
        })
        this.video = new VideoStream({
            canvas: $('mac-video'),
            onLive: (isLive) => this.handleVideoLive(isLive),
            onFrame: () => this.handleFrame(),
        })
        this.backdrop = new Backdrop({ canvas: $('backdrop'), getSource: () => this.macPicture() })
        this.gestures = new GestureRouter({
            bindings: [
                { el: $('touch'), surface: this.screenView },
                { el: $('trackpad'), surface: this.trackpad },
                // The gaps around the dock count as trackpad, so a pinch can start there
                { el: $('deck'), surface: this.trackpad, isSelfOnly: true },
            ],
            onTouchEnd: () => this.handleTouchEnd(),
        })
        this.keys = new Keys({
            inputEl: $('ios-input'),
            session: this.session,
            onKeyboardToggle: (isOpen) => this.handleKeyboardToggle(isOpen),
            onModsChange: (mods) => this.paintMods(mods),
        })
        this.keyStrip = new KeyStrip({
            el: $('keystrip'),
            keys: this.keys,
            onCommands: () => this.openCommands(),
            onKeyboard: () => this.toggleKeyboard(),
        })
        this.laptopKeys = new LaptopKeys({
            el: $('laptop-keys'),
            keys: this.keys,
            onCommand: (command) => this.runCommand(command),
            onAction: (action) => this.handleKeyAction(action),
        })
        this.switcher = new AppSwitcher({ session: this.session })
        this.layout = new Layout({
            appEl: this.appEl,
            views: [VIEW_HOME, ...TOOLS],
            isTouch: this.isTouch,
            getPose: () => this.viewport.pose,
            onChange: () => this.handleLayoutChange(),
        })
        this.router = new Router({
            home: VIEW_HOME,
            tools: TOOLS,
            onChange: (view, previous) => this.handleView(view, previous),
        })

        const toast = (text, kind) => this.toast(text, kind)
        this.api = new MacApi()
        this.terminal = new TerminalView({
            hostEl: $('term-host'),
            noteEl: $('term-note'),
            noteTextEl: $('term-note-text'),
            startEl: $('term-start'),
            url: socketUrl(TERMINAL_PATH),
            onToast: toast,
        })
        this.terminalKeys = new TerminalKeys({ terminal: this.terminal })
        this.commandSheet = new CommandSheet(this.appEl, {
            api: this.api,
            onRun: (command) => this.runCommand(command),
            onClose: () => this.handleCommandsClosed(),
            onToast: toast,
        })
        this.health = new Health({
            beforeEl: $('home-sessions').closest('.section'),
            hostEl: this.appEl,
            rowEl: $('row-health'),
            statusEl: $('health-status'),
            api: this.api,
            onToast: toast,
        })
        this.home = new HomeView({
            api: this.api,
            health: this.health,
            viewEl: $('home'),
            liveEl: $('home-live'),
            idleTextEl: $('home-idle-text'),
            macEl: $('home-mac'),
            nameEl: $('home-name'),
            statusEl: $('home-status'),
            downEl: $('home-down'),
            waitingEl: $('home-waiting'),
            cardsEl: $('home-cards'),
            sessionsEl: $('home-sessions'),
            sessionsEmptyEl: $('sessions-empty'),
            onOpen: (tool) => this.router.open(tool),
            onAct: (request) => this.actOn(request),
            onAttach: (session) => {
                // The id, not the name: an agent Lemon found can share a name with another
                this.terminal.attach(session.id, session.name)
                this.router.open(VIEW_TERMINAL)
            },
        })
        this.tabs = new TabBar({
            el: $('tabs'),
            onPick: (view) => (view === VIEW_HOME ? this.router.goHome() : this.router.open(view)),
        })
        this.inbox = new Inbox({
            api: this.api,
            onChange: (data) => this.handleInbox(data),
            onReach: (isReachable) => this.handleReach(isReachable),
            onDenied: handleDenied,
        })
        this.secrets = new SecretsPanel({
            listEl: $('secret-asks'),
            emptyEl: $('secrets-empty'),
            formEl: $('secret-form'),
            nameEl: $('secret-name'),
            nameHelpEl: $('secret-name-help'),
            valueEl: $('secret-value'),
            api: this.api,
            onToast: toast,
            onSent: () => this.inbox.refresh(),
        })
        this.files = new FilesPanel({
            listEl: $('file-list'),
            askListEl: $('file-asks'),
            sendingEl: $('file-sending'),
            receivedEl: $('file-received'),
            receivedLabelEl: $('file-received-label'),
            emptyEl: $('files-empty'),
            pickerEl: $('file-picker'),
            api: this.api,
            onToast: toast,
            onChanged: () => this.inbox.refresh(),
        })
        this.shape = new ShapeMatch({
            api: this.api,
            getArea: () => this.macArea(),
            onNote: (note) => this.toast(note),
            onReshape: (area) => this.handleReshape(area),
        })
        this.macScreen = new MacScreen({
            api: this.api,
            getFramebuffer: () => (this.session.isConnected() ? this.session.framebufferSize() : null),
            onStale: () => this.session.reconnectNow(),
            onMap: () => {
                this.paintPicture()
                this.checkReshape()
            },
        })
        this.pointerCheck = new PointerCheck({ api: this.api, getReport: () => this.pointerReport() })
        this.push = new PushSetup({ api: this.api, onOpenTool: (tool) => this.router.open(tool) })
        this.intro = new Intro({
            hostEl: this.appEl,
            api: this.api,
            push: this.push,
            shape: this.shape,
            isTouch: this.isTouch,
            getPhoneSize: () => this.viewport.fullSize(),
            getMacSize: () => this.macSize(),
            getSessions: () => this.inbox.state.sessions || [],
            onPushChange: () => this.settingsSheet.refreshNotifications(this.inbox.state.push),
            onSessionStarted: () => this.inbox.refresh(),
        })
        this.settingsSheet = new SettingsSheet({
            settings: this.settings,
            session: this.session,
            shape: this.shape,
            health: this.health,
            push: this.push,
            api: this.api,
            getInfo: () => this.settingsInfo(),
            onReplayIntro: () => this.intro.open({ isReplay: true }),
            onToast: toast,
        })

        this.appEl.classList.toggle('no-touch', !this.isTouch)
        this.bindDock()
        this.bindTools()

        // Fetch the saved sign-in now so the Screen opens without a pause later;
        // nothing connects to the Mac's screen until that tool is opened
        this.credsReady = this.session.hasSavedCreds() ? Promise.resolve(true) : this.session.loadAutoCreds()
        // What tests read, and what tells a phone's story from the Mac's console: every count should move once per real change
        window.lemonDebug = () => ({
            poseChanges: this.viewport.poseChanges,
            layoutPasses: this.layoutPasses,
            veilShown: this.veil.shown,
            veilHidden: this.veil.hidden,
            vncOpens: this.session.opens,
            videoConnects: this.video.connects,
            terminalReflows: this.terminal.reflows,
            pointer: [this.pointer.x, this.pointer.y],
        })
        this.inbox.start()
        this.handleView(VIEW_HOME, null)
        this.router.start()
        if (this.intro.isDue()) {
            this.intro.open()
        }
    }

    /**
     * Home or a tool was opened (a tap, the back gesture, or a link).
     */
    handleView(view, previous) {
        this.commandSheet.close()
        this.setMenuOpen(false)
        this.keys.closeKeyboard()
        this.keys.releaseMods()
        this.laptopKeys.reset()
        this.settingsSheet.close()
        this.connectSheet.close()
        if (previous === VIEW_SCREEN) {
            this.leaveScreen()
        }
        this.layout.setView(view)
        this.tabs.setView(view)
        this.home.setActive(view === VIEW_HOME)
        this.keys.setTarget(view === VIEW_TERMINAL ? this.terminalKeys : null)
        this.keyStrip.setView(view)
        this.laptopKeys.setView(view)
        this.paintTheme(view)
        // Home shows the Mac live too, so the video runs on Home and the Screen only
        if (view === VIEW_HOME) {
            this.video.start()
        } else if (view !== VIEW_SCREEN) {
            this.video.stop()
        }
        if (view === VIEW_SCREEN) {
            this.enterScreen()
        } else if (view === VIEW_TERMINAL) {
            this.terminal.show()
        }
    }

    paintTheme(view) {
        const colour = getComputedStyle(document.documentElement).getPropertyValue(THEME_TOKENS[view] || THEME_DEFAULT_TOKEN).trim()
        document.querySelector('meta[name="theme-color"]').setAttribute('content', colour)
    }

    /**
     * The inbox reached the Mac, or could not. Home shows it all the time; in
     * a tool the change is said once, so a lost Mac is never a silent failure.
     */
    handleReach(isReachable) {
        const wasDown = this.home.reach === 'down'
        this.home.setReach(isReachable ? 'ok' : 'down')
        this.intro.setMac({ reach: this.home.reach })
        if (this.layout.view === VIEW_HOME) {
            return
        }
        if (!isReachable && !wasDown) {
            this.toast('Can’t reach your Mac. Trying again…', 'bad')
        } else if (isReachable && wasDown) {
            this.toast('Back in touch with your Mac', 'ok')
        }
    }

    /**
     * The only place the Mac's screen is connected: VNC for input, video for
     * the picture. Nothing streams while any other view is showing.
     */
    async enterScreen() {
        clearTimeout(this.graceTimer)
        this.session.setPicturePaused(false)
        this.askForShape()
        if (this.session.isWanted) {
            // Still warm from a moment ago; only the video has to come back
            if (this.session.isConnected()) {
                this.video.start()
            }
            return
        }
        await this.credsReady
        if (this.layout.view !== VIEW_SCREEN) {
            return
        }
        if (this.session.creds) {
            this.session.start()
        } else {
            // Apple's server offers Mac-account (ARD) auth first, so ask for both up front
            this.connectSheet.ask(['username', 'password'], null)
        }
    }

    /**
     * Silence the VNC picture and drop VNC itself after the grace period.
     * The video is handleView's call: Home keeps it, every other view stops it
     * (the Mac stops capturing and can sleep its display).
     */
    leaveScreen() {
        this.session.setPicturePaused(true)
        this.pointer.releaseAll()
        clearTimeout(this.graceTimer)
        this.graceTimer = setTimeout(() => this.session.stop(), SCREEN_GRACE_MS)
    }

    /**
     * A waiting card on Home was tapped: go straight to answering it.
     */
    actOn(request) {
        if (request.kind === 'secret') {
            this.router.open(VIEW_SECRETS)
            // Same tap, so iOS raises its keyboard on the field
            this.secrets.focusRequest(request.id)
        } else {
            this.files.openPicker(request.id)
        }
    }

    /**
     * Lay the app out for the Mac's shape. Screen, upright: the Mac's area is
     * the Mac at full width (Fit) or the upper half, which the Mac then covers
     * (Fill); everything below is trackpad. With Lemon's keyboard up it is
     * always the upper half, so the keys start at an unfolded phone's fold.
     * (Sideways and in the Terminal the stylesheet sizes the area.) Home: the
     * preview takes the Mac's shape within limits and crops what is left over;
     * on a screen big enough for Lemon's keyboard it is the upper half.
     */
    updateMacShape() {
        const size = this.macSize()
        const full = this.viewport.mainSize()
        const clamp = (value, min, max) => Math.max(min, Math.min(max, value))
        const half = full.height * MAX_MAC_SHARE
        const macHeight = size ? (full.width * size.height) / size.width : half
        const topHeight = this.layout.isLaptop() || this.layout.wantsFill() ? half : clamp(macHeight, MIN_MAC_HEIGHT_PX, half)
        const homeWidth = size ? (full.height * size.width) / size.height : full.width * MAX_MAC_SHARE
        const style = this.appEl.style
        this.topHeight = Math.ceil(topHeight)
        style.setProperty('--top-h', `${this.topHeight}px`)
        // On a screen that takes Lemon's keyboard (an unfolded phone) the preview is the upper half whatever the
        // Mac's shape, cropped to cover it: the sheet then starts at the fold, where the Mac ends with the keyboard up
        const homeHeight = this.layout.canLaptop() ? half : clamp(macHeight, full.height * HOME_MIN_HEIGHT_SHARE, half)
        style.setProperty('--home-h', `${Math.ceil(homeHeight)}px`)
        style.setProperty('--home-w', `${Math.ceil(clamp(homeWidth, full.width * HOME_MIN_WIDTH_SHARE, full.width * HOME_MAX_WIDTH_SHARE))}px`)
    }

    /**
     * The Mac's area for "Match my phone's shape" (display.js), from the
     * phone's pose alone: the whole window, or on a screen big enough for
     * Lemon's keyboard held upright, its upper half (the lower one is the
     * keys or the trackpad). No keyboard coming or going changes it, so the
     * Mac changes its screen for a turn or a fold and for nothing else.
     * Null away from the Screen.
     */
    macArea() {
        if (this.layout.view !== VIEW_SCREEN) {
            return null
        }
        const { width, height } = this.viewport.mainSize()
        const isHalf = !this.layout.isLandscape && this.layout.canLaptop()
        return { width: Math.round(width), height: isHalf ? Math.ceil(height * MAX_MAC_SHARE) : Math.round(height) }
    }

    /**
     * A new look at the Mac (the Screen opened, or it connected again): by
     * now the Mac may be back on its own screen, so say the shape again.
     */
    askForShape() {
        this.shape.forget()
        this.shape.request()
    }

    /**
     * The Mac's resolution is known, or changed.
     */
    handleMacShape() {
        this.updateMacShape()
        this.paintPicture()
        // A new size on either picture means the Mac's screen changed: is the session still of that screen?
        this.macScreen.refresh()
        this.checkReshape()
    }

    /**
     * The Mac's area as it is with no keyboard up, while one is and the
     * picture must not change size for it (layout.js keepsRestScale): as
     * wide as it is now, as tall as the window. Null the rest of the time.
     */
    restBox() {
        if (!this.layout || !this.layout.keepsRestScale()) {
            return null
        }
        // Upright on a screen that takes Lemon's keyboard the Mac has the top of the window at rest (updateMacShape)
        const isSplit = !this.layout.isLandscape && this.layout.canLaptop()
        return { width: this.screenView.stageEl.offsetWidth, height: isSplit ? this.topHeight : this.viewport.fullSize().height }
    }

    /**
     * The phone's window is changing shape (viewport.js says so for every
     * step, the app is still laid out for the old one). A rotation or a fold
     * is covered at once; a bar coming or going is not worth a veil.
     */
    handleSettling({ size, isBig }) {
        if (isBig && this.isTouch) {
            this.cover(size)
        } else if (this.veil.isShown) {
            this.veil.place(size)
        }
    }

    /**
     * The window has stopped moving. If it is another shape, this is the one
     * place the app is laid out for it: once, with the Mac's picture, the
     * shell and the Mac's own screen (display.js) all fitted before the veil lifts.
     */
    handleSettled({ hasChanged }) {
        if (hasChanged) {
            this.layout.apply()
        }
        if (this.veil.isShown) {
            this.veil.place(this.viewport.fullSize())
            if (hasChanged) {
                this.screenView.refit()
                if (this.layout.isTerminal()) {
                    this.terminal.fit()
                }
                // Nothing slides under the veil, so the Mac's area is final already
                this.shape.consider()
            }
        }
        this.uncover()
    }

    /**
     * Put the veil up, over the window as it is now, and let the app under it change in one step.
     */
    cover(size, isSharp = false) {
        this.appEl.classList.add('settling')
        this.veil.show({ source: this.macPicture(), size, isNight: this.layout.isTool(), isSharp })
    }

    /**
     * Lift the veil once the new layout has been painted under it, unless
     * the window is moving again or the Mac is still changing its screen.
     */
    uncover() {
        requestAnimationFrame(() => requestAnimationFrame(() => {
            if (this.viewport.isSettling || this.reshape) {
                return
            }
            this.appEl.classList.remove('settling')
            this.veil.hide()
        }))
    }

    /**
     * "Match my phone's shape" just asked the Mac for another screen (or,
     * with no area, learned it will not come). The Mac takes seconds, its
     * picture arrives in the new size and the session is opened again for
     * it: all of that happens behind the veil. Nothing to hide while the Mac
     * is not showing, or has that shape already.
     */
    handleReshape(area) {
        this.endReshape()
        if (!area || !this.session.isConnected() || this.isMacShaped(area)) {
            return
        }
        const size = this.macSize()
        this.reshape = {
            area,
            from: `${size.width}x${size.height}`,
            startedAt: performance.now(),
            timer: setTimeout(() => this.endReshape(true), RESHAPE_TIMEOUT_MS),
            restTimer: null,
        }
        if (this.isTouch) {
            this.cover(this.viewport.fullSize(), true)
        }
    }

    isMacShaped(area) {
        const size = this.macSize()
        return Boolean(size) && Math.abs((size.width / size.height) / (area.width / area.height) - 1) < RESHAPE_TOLERANCE
    }

    /**
     * Something about the Mac's picture or the session changed: has the screen that was asked for arrived, and come to rest?
     */
    checkReshape() {
        if (!this.reshape) {
            return
        }
        clearTimeout(this.reshape.restTimer)
        this.reshape.restTimer = setTimeout(() => {
            if (this.isReshapeDone()) {
                this.endReshape()
            }
        }, RESHAPE_REST_MS)
    }

    isReshapeDone() {
        const size = this.macSize()
        const isNewScreen = `${size.width}x${size.height}` !== this.reshape.from || this.isMacShaped(this.reshape.area)
        const isPictureBack = this.video.isLive || !this.video.isSupported
        return isNewScreen && isPictureBack && this.session.isConnected() && this.macScreen.isCurrent()
    }

    endReshape(isTimeout = false) {
        if (!this.reshape) {
            return
        }
        // For the report: how long the Mac, the session and the picture took, and whether the wait gave up
        this.lastReshape = [Math.round(performance.now() - this.reshape.startedAt), isTimeout]
        clearTimeout(this.reshape.timer)
        clearTimeout(this.reshape.restTimer)
        this.reshape = null
        this.uncover()
    }

    /**
     * The Mac's screen size: from VNC, else from the video, else the last one seen.
     */
    macSize() {
        const fb = this.session.framebufferSize()
        const video = $('mac-video')
        // A canvas nobody has drawn on yet claims 300 × 150: only trust it once a frame has come
        const size = fb ? { width: fb.width, height: fb.height } : this.lastFrameSize ? { width: video.width, height: video.height } : null
        if (size) {
            localStorage.setItem(MAC_SIZE_KEY, `${size.width}x${size.height}`)
            return size
        }
        const [width, height] = (localStorage.getItem(MAC_SIZE_KEY) || '').split('x').map(Number)
        return width && height ? { width, height } : null
    }

    /**
     * Every new video frame: follow a change of the Mac's resolution, and
     * mirror the picture on Home.
     */
    handleFrame() {
        const video = $('mac-video')
        const size = `${video.width}x${video.height}`
        if (size !== this.lastFrameSize) {
            this.lastFrameSize = size
            this.handleMacShape()
        }
        this.home.paint(video)
        this.intro.paint(video)
    }

    /**
     * The element currently showing the Mac: the video when it's live, else
     * the VNC canvas once connected.
     */
    macPicture() {
        if (this.video.isLive) {
            return $('mac-video')
        }
        const fb = this.session.isConnected() ? this.session.framebufferSize() : null
        return fb ? fb.canvas : null
    }

    handleVideoLive(isLive) {
        this.home.setLive(isLive)
        this.intro.setLive(isLive)
        this.paintPicture()
        this.checkReshape()
    }

    /**
     * Where the pointer is on the Mac, in points on its desktop, with what
     * was sent for it: what `lemon doctor --pointer` puts beside the Mac's
     * real cursor (pointer.js). Null while there is no exact answer.
     */
    pointerReport() {
        const fb = this.session.isConnected() ? this.session.framebufferSize() : null
        const spot = fb ? this.macScreen.pointOf(this.pointer.x / fb.width, this.pointer.y / fb.height) : null
        return spot ? { ...spot, sent: [Math.round(this.pointer.x), Math.round(this.pointer.y)], framebuffer: [fb.width, fb.height] } : null
    }

    /**
     * Is the live video a picture of the same screen the taps go to? With
     * several displays the Mac's screen is all of them and the video only
     * one, so it would be stretched over the wrong shape. The Mac says
     * which it is (display.js); until it has answered, the two shapes do.
     */
    isVideoOfScreen() {
        const isOneScreen = this.macScreen.isOneScreen()
        if (isOneScreen !== null) {
            return isOneScreen
        }
        const fb = this.session.framebufferSize()
        const video = $('mac-video')
        if (!fb || !this.lastFrameSize) {
            return true
        }
        const shape = (video.width / video.height) / (fb.width / fb.height)
        return Math.abs(shape - 1) < VIDEO_SHAPE_TOLERANCE
    }

    /**
     * Which picture the Screen shows: the video when it is live and of the
     * same screen, else the VNC one.
     */
    paintPicture() {
        const isVideoShown = this.video.isLive && this.isVideoOfScreen()
        this.appEl.classList.toggle('video-live', isVideoShown)
        // Video replaces the heavy VNC picture; VNC keeps carrying taps and typing.
        // Away from the Screen nobody is looking, so the picture stays off too
        this.session.setPicturePaused(isVideoShown || this.layout.view !== VIEW_SCREEN)
    }

    /**
     * The Fit / Fill button was tapped: back to the chosen mode after a
     * pinch, else over to the other one.
     */
    toggleFit() {
        const isZoomed = this.screenView.isZoomed()
        const mode = isZoomed ? this.layout.fitMode() : this.otherFitMode()
        this.screenView.resetZoom()
        if (!isZoomed) {
            this.layout.setFitMode(mode)
            this.screenView.refit()
        }
        this.toast(FIT_TOAST[mode])
    }

    otherFitMode() {
        return this.layout.fitMode() === FILL ? FIT : FILL
    }

    /**
     * The button shows where it goes: the other mode, or after a pinch the chosen one again.
     */
    paintFit(isZoomed) {
        const { icon: href, label } = FIT_BUTTON[isZoomed ? this.layout.fitMode() : this.otherFitMode()]
        $('dock-fit-icon').setAttribute('href', href)
        $('dock-fit').setAttribute('aria-label', label)
    }

    markTap() {
        this.isTapPending = true
    }

    /**
     * After a tap that clicked on the Mac: if the Mac shows its text cursor,
     * you tapped something you can type in, so bring up the iOS keyboard.
     * Has to happen inside touchend or iOS refuses to show it.
     */
    handleTouchEnd() {
        if (!this.isTapPending) {
            return
        }
        this.isTapPending = false
        if (!this.keys.isKeyboardOpen && this.session.isTextCursor()) {
            this.raiseKeyboard()
        }
        this.reportDiagnostics()
    }

    reportDiagnostics() {
        this.viewport.report({ kb: this.keys.isKeyboardOpen, cursor: this.session.cursorSize(), reshape: this.lastReshape || null })
    }

    /**
     * The two floating buttons, and the menu behind the second: the Screen's
     * controls or the Terminal's toolbar, Home on both. Every button keeps
     * focus where it is, or the iOS keyboard would close.
     */
    bindDock() {
        bindTap($('fab-kb'), () => {
            this.setMenuOpen(false)
            this.toggleKeyboard()
        })
        bindTap($('fab-more'), () => this.setMenuOpen(!this.appEl.classList.contains('menu-open')))
        // Picking from the menu closes it. So does a tap anywhere else: the stylesheet lays
        // a sheet over the app while the menu is open, so that tap lands on the app itself
        // and not on the Mac or the shell under it
        $('dock').addEventListener('click', () => this.setMenuOpen(false))
        this.appEl.addEventListener('click', (e) => {
            if (e.target === this.appEl) {
                this.setMenuOpen(false)
            }
        })
        this.appEl.addEventListener('pointerdown', () => this.wakeFabs(), true)
        this.wakeFabs()
        bindTap($('dock-cmd'), () => this.openCommands())
        bindTap($('term-cmd'), () => this.openCommands())
        bindTap($('dock-home'), () => this.router.goHome())
        bindTap($('dock-fit'), () => this.toggleFit())

        // Pinch-zoom of the page itself is never wanted
        document.addEventListener('gesturestart', (e) => e.preventDefault())
        document.addEventListener('dblclick', (e) => e.preventDefault())
        window.addEventListener('blur', () => this.pointer.releaseAll())
    }

    /**
     * Home and the tools: the ways into the Screen, the Terminal's toolbar, and
     * ending a view at the top of the iOS keyboard while one of its fields is typed in.
     */
    bindTools() {
        bindTap($('term-copy'), () => this.terminal.copy())
        bindTap($('term-paste'), () => this.terminal.paste())
        bindTap($('term-smaller'), () => this.terminal.changeFontSize(-1))
        bindTap($('term-bigger'), () => this.terminal.changeFontSize(1))
        this.bindShellTap($('terminal'))
        this.terminal.bindScrollPad($('term-pad'))
        $('home-mac').addEventListener('click', () => this.router.open(VIEW_SCREEN))
        $('btn-upload').addEventListener('click', () => this.files.openPicker())
        this.appEl.addEventListener('focusin', (e) => {
            if (e.target.matches('.tool-view input, .sheet input:not([type=checkbox]), .sheet textarea, .intro input')) {
                clearTimeout(this.typingTimer)
                this.appEl.classList.add('view-typing')
                // The keyboard now covers the bottom of the page: bring the field clear of it,
                // and leave a field that already is where it is (going from one field to the next)
                setTimeout(() => e.target.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), TYPING_SETTLE_MS)
            }
        })
        // Not at once: the tap that takes focus away is often on Send, and the
        // button must still be under the finger when that tap lands
        this.appEl.addEventListener('focusout', () => {
            this.typingTimer = setTimeout(() => this.appEl.classList.remove('view-typing'), TYPING_SETTLE_MS)
        })
        document.addEventListener('keydown', (e) => this.catchHardwareKey(e), true)
    }

    /**
     * A tap on the shell is how typing starts. Taken at the finger's own
     * touchend, the one moment iOS always lets a page raise its keyboard
     * (and one xterm cannot swallow); a finger that scrolled is not a tap.
     * A mouse click does the same for a hardware keyboard.
     */
    bindShellTap(shellEl) {
        let start = null
        const open = (e) => {
            if (!e.target.closest('button')) {
                this.raiseKeyboard()
            }
        }
        shellEl.addEventListener('touchstart', (e) => {
            const [touch] = e.touches
            start = e.touches.length === 1 ? { x: touch.clientX, y: touch.clientY, time: e.timeStamp } : null
        }, { passive: true })
        shellEl.addEventListener('touchend', (e) => {
            const [touch] = e.changedTouches
            const isTap = start && e.timeStamp - start.time < TAP_MAX_MS && Math.hypot(touch.clientX - start.x, touch.clientY - start.y) < TAP_SLOP_PX
            start = null
            if (isTap) {
                open(e)
            }
        })
        shellEl.addEventListener('click', open)
    }

    /**
     * A hardware keyboard on the Screen or in the Terminal is always meant
     * for the Mac. A key pressed while nothing is taking text (the view just
     * opened, a button was clicked, a sheet closed) moves the focus to the
     * hidden field and is handled there, so typing never has to be "started".
     */
    catchHardwareKey(e) {
        const isTool = this.layout.view === VIEW_SCREEN || this.layout.view === VIEW_TERMINAL
        const isTakingText = e.target.closest('input, textarea, [contenteditable]')
        // Return and space on a focused button are that button's
        const isForButton = e.target.closest('button') && (e.key === 'Enter' || e.key === ' ')
        if (!isTool || isTakingText || isForButton || document.querySelector('.sheet-backdrop.open')) {
            return
        }
        // Straight to the hidden field, never Lemon's keyboard: a hardware one is being typed on
        this.keys.openKeyboard()
        this.keys.handleKeyDown(e)
    }

    handleInbox(data) {
        this.home.render(data)
        this.intro.setMac({ name: data.macName })
        this.tabs.setCounts(this.inbox.counts())
        this.secrets.render(data.requests)
        this.files.render(data)
        const count = this.inbox.waitingCount()
        $('badge-inbox').textContent = String(count)
        $('badge-inbox').classList.toggle('hidden', count === 0)
        this.settingsSheet.refreshNotifications(data.push)
        this.shape.update(data.display)
        this.macScreen.follow(data.display.screen)
        this.pointerCheck.setSecondsLeft(data.pointerCheck)
    }

    /**
     * What Settings shows: the Screen's connection, and the diagnostics behind About.
     */
    settingsInfo() {
        const size = this.macSize()
        return {
            statusText: this.statusText,
            state: $('status').dataset.state,
            build: BUILD,
            facts: [
                ['Mac screen', size ? `${size.width} × ${size.height}` : 'Not seen yet'],
                ['Shown', this.layout.fitMode() === FILL ? 'Fill' : 'Fit'],
                ['Phone’s shape', this.shape.isOn ? 'On' : 'Off'],
                ['Picture', this.appEl.classList.contains('video-live') ? 'Video' : 'Classic'],
                ...this.viewport.describe(),
                ['Layouts', String(this.layoutPasses)],
            ],
        }
    }

    /**
     * The keyboard button (floating, on the key strip, on Lemon's keyboard):
     * put away whichever keyboard is up, else bring one up.
     */
    toggleKeyboard() {
        if (this.keys.isKeyboardOpen) {
            this.keys.closeKeyboard()
        } else if (this.layout.isLaptop()) {
            this.setLaptopOpen(false)
        } else {
            this.raiseKeyboard()
        }
    }

    /**
     * Bring the keyboard up: Lemon's own where the screen has room for real
     * keys, the phone's anywhere else. Must run inside a tap, or iOS refuses
     * to show its keyboard.
     */
    raiseKeyboard() {
        if (this.layout.canLaptop()) {
            this.setLaptopOpen(true)
        } else {
            this.keys.openKeyboard()
        }
    }

    setLaptopOpen(isOpen) {
        if (isOpen === this.layout.isLaptop()) {
            return
        }
        // Nothing stays pressed or armed on a keyboard that is not there
        this.keys.releaseMods()
        this.laptopKeys.reset()
        this.layout.setLaptopOpen(isOpen)
    }

    /**
     * The two keys of Lemon's keyboard that are the app's own: put it away,
     * or go over to the phone's keyboard for what only it can do (dictation,
     * emoji, another language). Lemon's comes back when that one closes.
     */
    handleKeyAction(action) {
        if (action === KEY_HIDE) {
            this.toggleKeyboard()
        } else if (action === KEY_PHONE_KEYBOARD) {
            this.keys.releaseMods()
            this.keys.openKeyboard()
        }
    }

    paintKeyboardButton() {
        const isUp = this.layout.isLaptop() || this.layout.isKeyboardOpen
        const { icon: href, label } = KEYBOARD_BUTTON[isUp]
        $('fab-kb-icon').setAttribute('href', href)
        $('fab-kb').setAttribute('aria-label', label)
        $('fab-kb').setAttribute('aria-pressed', String(isUp))
    }

    /**
     * The menu behind the second floating button.
     */
    setMenuOpen(isOpen) {
        this.appEl.classList.toggle('menu-open', isOpen)
        $('fab-more').setAttribute('aria-expanded', String(isOpen))
    }

    /**
     * The floating buttons at full strength; they dim again once left alone.
     */
    wakeFabs() {
        this.appEl.classList.remove('fabs-idle')
        clearTimeout(this.fabTimer)
        this.fabTimer = setTimeout(() => this.appEl.classList.add('fabs-idle'), FAB_IDLE_MS)
    }

    /**
     * Carry out a command, from the Commands sheet or a key of the function row.
     */
    async runCommand(command) {
        try {
            await runCommand(command, { keys: this.keys, switcher: this.switcher })
        } catch (err) {
            console.error('[commands]', err.message)
            this.toast('This phone would not share what it copied', 'bad')
        }
    }

    /**
     * The Commands sheet for the view showing. Typing pauses behind it; it
     * picks up again, keyboard and all, the moment the sheet closes.
     */
    openCommands() {
        this.wasTypingBeforeCommands = this.keys.isKeyboardOpen
        this.commandSheet.show(this.layout.view)
    }

    /**
     * Runs inside the tap that closed the sheet, the one moment iOS lets the keyboard be raised again.
     */
    handleCommandsClosed() {
        this.switcher.release()
        if (this.wasTypingBeforeCommands) {
            this.keys.openKeyboard()
        }
        this.handleKeyboardToggle(this.keys.isKeyboardOpen)
    }

    paintMods(mods) {
        this.keyStrip.paintMods(mods)
        this.laptopKeys.paint(mods)
    }

    /**
     * The hidden field gained or lost focus. On a phone that is its keyboard
     * coming up or going away; with a hardware keyboard nothing moves.
     */
    handleKeyboardToggle(isOpen) {
        // The sheet's own search field borrows the keyboard: nothing behind it should jump
        if (this.commandSheet.isOpen()) {
            return
        }
        const isShown = isOpen && this.isTouch
        this.layout.setKeyboardOpen(isShown)
        this.viewport.watchKeyboard()
    }

    showState(state, text) {
        this.statusText = text
        $('status').dataset.state = state
        $('empty-text').textContent = state === 'idle' ? 'Sign in to connect' : text
        this.appEl.classList.toggle('connected', state === 'connected')
        if (state !== 'connected') {
            this.pointer.releaseAll()
        }
    }

    handleConnected() {
        // Canvas size arrives with the server's first message
        requestAnimationFrame(() => {
            this.handleMacShape()
            this.pointer.reset()
            this.screenView.refit()
            if (this.reshape) {
                // This is the session for the screen the Mac was just asked for
                this.checkReshape()
            } else {
                this.askForShape()
            }
            if (this.layout.view === VIEW_SCREEN) {
                this.video.start()
            } else {
                // Reconnected while warm in the background: stay silent
                this.session.setPicturePaused(true)
            }
        })
    }

    /**
     * The layout was applied: a view opened, a keyboard came or went, Fit or
     * Fill was picked, or the phone settled into another shape. Never for a
     * size iOS reports along the way (viewport.js).
     */
    handleLayoutChange() {
        this.layoutPasses += 1
        this.updateMacShape()
        this.paintFit(this.screenView.isZoomed())
        this.paintKeyboardButton()
        this.shape.request()
        // Once the new layout is in place: Fit / Fill may have changed with the Mac's area the same size
        requestAnimationFrame(() => {
            this.screenView.refit()
            this.reportDiagnostics()
        })
    }

    /**
     * One line at the top, the same everywhere. kind: 'ok' (it worked), 'bad'
     * (it did not), or nothing for plain news.
     */
    toast(text, kind = '') {
        if (!this.toastEl) {
            this.toastEl = el('div', { class: 'toast', role: 'status' })
            this.appEl.appendChild(this.toastEl)
        }
        const mark = TOAST_ICONS[kind] ? [el('span', { class: `toast-mark ${kind}` }, [icon(TOAST_ICONS[kind])])] : []
        this.toastEl.replaceChildren(...mark, el('span', {}, text))
        this.toastEl.classList.add('show')
        clearTimeout(this.toastTimer)
        this.toastTimer = setTimeout(() => this.toastEl.classList.remove('show'), TOAST_MS)
    }
}

/**
 * A phone gets Lemon from its Home Screen icon only: in a browser tab it sees
 * how to add the icon and nothing else (gate.js). Past that, only a paired
 * phone (or the owner's Tailscale login) gets the app; any other sees the
 * pairing sheet. Both stand over the brand sky instead of a black screen.
 */
async function start() {
    // Before the gates, so a phone stopped at one still picks up a newer build
    new UpdateCheck({ build: BUILD }).start()
    const gate = new InstallGate({
        appEl: $('app'),
        sheetEl: $('gate'),
        pageEl: $('gate-page'),
        noteEl: $('gate-note'),
        shareWhereEl: $('gate-share-where'),
        installEl: $('gate-install'),
        copyEl: $('gate-copy'),
        linkEl: $('gate-link'),
    })
    if (gate.isNeeded()) {
        new Backdrop({ canvas: $('backdrop'), getSource: () => null })
        await gate.open()
        return
    }
    const pairing = new Pairing({
        appEl: $('app'),
        sheetEl: $('pair'),
        formEl: $('pair-form'),
        codeEl: $('pair-code'),
        errorEl: $('pair-error'),
        hintEl: $('pair-hint'),
        buttonEl: $('pair-submit'),
    })
    if (await pairing.isAllowed()) {
        new LemonApp()
    } else {
        new Backdrop({ canvas: $('backdrop'), getSource: () => null })
    }
}

start()
