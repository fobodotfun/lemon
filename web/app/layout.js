const FIT_KEY_PREFIX = 'lemon.fit.'
// How the Mac's picture sits in its area: all of it showing, or zoomed until it covers the area
export const FIT = 'fit'
export const FILL = 'fill'
// Lemon's own keyboard up, upright, on a screen big enough for it
const POSE_LAPTOP = 'laptop'
// The Mac is the whole screen, upright or sideways, and covers it: a wide Mac shown whole
// on an upright phone is a thin band too small to read, so by default it is zoomed to the
// screen's height and follows the pointer (Fit, one tap away, shows all of it).
// With Lemon's keyboard up, upright, the Mac covers the upper half: on an
// unfolded phone it then ends at the fold, like a laptop's lid. Any other keyboard changes
// nothing about the picture: it keeps its size and lies under the keys (keepsRestScale)
const DEFAULT_FIT = { portrait: FILL, landscape: FILL, [POSE_LAPTOP]: FILL }
const KEYS_KEY_PREFIX = 'lemon.keys.'
const KEYS_OPEN = 'open'
const KEYS_CLOSED = 'closed'
// The intro breathes on a tall, wide screen (an unfolded phone, a tablet, a desktop) and
// draws together on a short one (a phone on its side, a folded cover): CSS px of height
const TALL_MIN_HEIGHT_PX = 800
const SHORT_MAX_HEIGHT_PX = 700
// How long the keyboard takes to slide: --slide in lemon.css
const SLIDE_MS = 340
// Every view: Home and one per tool. Screen and Terminal sit on the Mac's
// screen area and its deck (key strip, dock, trackpad); the rest cover the app
export const VIEW_HOME = 'home'
export const VIEW_SCREEN = 'screen'
export const VIEW_TERMINAL = 'terminal'
export const VIEW_FILES = 'files'
export const VIEW_SECRETS = 'secrets'

/**
 * Which view is showing, and how the Screen and Terminal tools split the phone.
 * Views: Home, and one per tool. Home, Files and Secrets cover the whole app.
 * Screen, at rest: the Mac and nothing else but two floating buttons. Upright
 * the Mac is on top and what is left under it is trackpad; sideways the Mac
 * takes the whole window and the whole window is the trackpad.
 * Terminal, at rest: the shell, and the same two buttons.
 * The keyboard comes up when asked for. On a screen big enough for real keys
 * (an unfolded phone, a tablet) it is Lemon's own: upright the Mac or the
 * shell takes the upper half and the keys and a trackpad the lower one, like
 * a laptop; sideways the keys run along the bottom. There it starts up: a
 * screen that size is held like a laptop, and the button to raise it is easy
 * to miss. Once put away it stays away, remembered per orientation. Anywhere
 * else it is the phone's own keyboard:
 * the app then ends at its top edge (viewport.js), with the key strip right
 * above it.
 * The Mac can be any shape, so its picture either fits (all of it shows) or
 * fills (it covers its area, the overflow cropped); the choice is kept per
 * pose. The upper half of an unfolded phone held upright ends exactly at the
 * fold. The fold itself cannot be detected in Safari (tested on a real iPhone
 * Duo, 2026-12-09: device-posture and viewport-segment media queries, the
 * env() fold and segment values, navigator.devicePosture and
 * visualViewport.segments all stayed the same while it was bent, and so did
 * every size and inset). That is why the keyboard button, not the hinge,
 * switches to the laptop split.
 */
export class Layout {
    constructor({ appEl, views, isTouch, getPose, onChange }) {
        this.appEl = appEl
        this.views = views
        // A finger for a pointer: only then is there an on-screen keyboard to speak of
        this.isTouch = isTouch
        // The phone's shape as last settled (viewport.js). Nothing here listens to the
        // window itself: the app applies the layout once per settled change
        this.getPose = getPose
        this.onChange = onChange
        this.view = VIEW_HOME
        this.fit = Object.fromEntries(Object.entries(DEFAULT_FIT).map(([pose, mode]) => {
            const saved = localStorage.getItem(FIT_KEY_PREFIX + pose)
            return [pose, saved === FIT || saved === FILL ? saved : mode]
        }))
        // Lemon's keyboard is up, per orientation: until it has been put away once. Only
        // read where the screen can take it (isLaptop), so phones never see this default
        this.hasKeys = Object.fromEntries(['portrait', 'landscape'].map((orientation) => [orientation, localStorage.getItem(KEYS_KEY_PREFIX + orientation) !== KEYS_CLOSED]))
        this.isFillHeld = false
        // The phone's on-screen keyboard is up (app.js: the hidden field has focus on a touch device)
        this.isKeyboardOpen = false
        this.isLandscape = false
    }

    setView(view) {
        this.view = view
        this.apply()
    }

    /**
     * FIT or FILL, as chosen for the pose the phone is in right now.
     */
    fitMode() {
        return this.fit[this.pose()]
    }

    setFitMode(mode) {
        this.fit[this.pose()] = mode
        localStorage.setItem(FIT_KEY_PREFIX + this.pose(), mode)
        this.apply()
    }

    /**
     * Should the Mac cover its area? A keyboard coming up changes nothing about it.
     */
    wantsFill() {
        return this.fitMode() === FILL
    }

    /**
     * A keyboard lying over the Mac must not resize its picture: the phone's
     * own, always, and Lemon's sideways (where the area at rest is the whole
     * window, keys or not, also while they slide). The picture keeps the size and the
     * place it has with the whole window to itself, the keys cover its lower
     * part, and it moves only as far as it takes to show what is being
     * worked on. (Lemon's keyboard upright is another layout: the Mac gets
     * the upper half to itself, like a laptop's lid.)
     */
    keepsRestScale() {
        return this.view === VIEW_SCREEN && (this.isKeyboardOpen || this.isLandscape)
    }

    /**
     * Lemon's keyboard is up, or would be if the phone's own had not been
     * asked for over it: upright, the Mac's area at rest is then the upper half.
     */
    hasLaptopKeys() {
        return this.isTool() && this.canLaptop() && this.hasKeys[this.orientation()]
    }

    /**
     * Does the Mac's picture cover its area right now? While Lemon's keyboard
     * slides away the picture keeps filling the shrinking area, and only
     * then settles into how the pose at rest shows it: no bars flash by.
     */
    isFilling() {
        return this.wantsFill() || this.isFillHeld
    }

    orientation() {
        return this.isLandscape ? 'landscape' : 'portrait'
    }

    /**
     * What Fit / Fill is remembered for: the orientation, or Lemon's keyboard being up, upright.
     */
    pose() {
        return this.hasLaptopKeys() && !this.isLandscape ? POSE_LAPTOP : this.orientation()
    }

    /**
     * Is this screen big enough for Lemon's own keyboard?
     */
    canLaptop() {
        return this.isTouch && this.getPose().isRoomy
    }

    /**
     * Lemon's keyboard is up: the Screen or the Terminal is laid out like a laptop.
     */
    isLaptop() {
        return this.hasLaptopKeys() && !this.isKeyboardOpen
    }

    /**
     * Bring Lemon's keyboard up or put it away, and remember it for this orientation.
     */
    setLaptopOpen(isOpen) {
        if (!isOpen && this.isLaptop() && this.wantsFill()) {
            this.isFillHeld = true
            clearTimeout(this.fillTimer)
            this.fillTimer = setTimeout(() => {
                this.isFillHeld = false
                this.apply()
            }, SLIDE_MS)
        }
        this.hasKeys[this.orientation()] = isOpen
        localStorage.setItem(KEYS_KEY_PREFIX + this.orientation(), isOpen ? KEYS_OPEN : KEYS_CLOSED)
        this.apply()
    }

    isTool() {
        return this.view === VIEW_SCREEN || this.view === VIEW_TERMINAL
    }

    setKeyboardOpen(isOpen) {
        this.isKeyboardOpen = isOpen
        this.apply()
    }

    isTerminal() {
        return this.view === VIEW_TERMINAL
    }

    /**
     * The Mac has the whole window and you drive it like a trackpad wherever you touch: sideways,
     * and upright on a phone. Not while the phone's keyboard is up, and not upright on a screen
     * that takes Lemon's keyboard: there the Mac keeps the top and the keys or the trackpad the
     * rest, whether the keys are up or not, so raising them never changes the Mac's area.
     */
    isImmersive() {
        return this.view === VIEW_SCREEN && !this.isKeyboardOpen && (this.isLandscape || !this.canLaptop())
    }

    apply() {
        const pose = this.getPose()
        this.isLandscape = pose.isLandscape
        this.views.forEach((view) => this.appEl.classList.toggle(`view-${view}`, this.view === view))
        this.appEl.classList.toggle('is-landscape', this.isLandscape)
        this.appEl.classList.toggle('is-tall', pose.isRoomy && pose.height >= TALL_MIN_HEIGHT_PX)
        this.appEl.classList.toggle('is-short', pose.height <= SHORT_MAX_HEIGHT_PX)
        this.appEl.classList.toggle('term-on', this.isTerminal())
        this.appEl.classList.toggle('kb-open', this.isKeyboardOpen)
        this.appEl.classList.toggle('immersive', this.isImmersive())
        this.appEl.classList.toggle('can-laptop', this.canLaptop())
        this.appEl.classList.toggle('laptop', this.isLaptop())
        this.appEl.classList.toggle('fill-on', this.isFilling())
        this.onChange()
    }
}
