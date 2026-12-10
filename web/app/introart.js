import { SVG_NS } from './dom.js'
// The picture's own units: the phone is drawn as large as fits this box
const BOX = { width: 140, height: 118 }
const PHONE_MAX = { width: 112, height: 106 }
// A phone is never drawn thinner or flatter than this, whatever the window says
const MIN_PHONE_SHAPE = 0.42
const MAX_PHONE_SHAPE = 2.2
const BEZEL = 2.5
const PHONE_RADIUS = 9
// A Mac whose size is not known yet is drawn as an ordinary one
const DEFAULT_MAC = { width: 160, height: 100 }
// The tour's picture is about this shape; what does not fit is cropped at the sides
const STAGE = { width: 200, height: 100 }
// The round chips beside the phone that say "there is more Mac this way"
const PAN_CHIP_RADIUS = 7
const PAN_CHIP_GAP = 4
const PAN_MIN_OVERFLOW = 2 * (PAN_CHIP_RADIUS + PAN_CHIP_GAP)

// Each picture clips its Mac to its own phone's screen, under an id of its own
let artCount = 0

function svg(tag, attributes = {}, children = []) {
    const node = document.createElementNS(SVG_NS, tag)
    Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value))
    children.forEach((child) => node.append(child))
    return node
}

const rect = (cls, x, y, width, height, radius) => svg('rect', { class: cls, x, y, width, height, rx: radius })

/**
 * A Mac desktop in a box: wallpaper, menu bar, two windows and a Dock, all
 * placed by share of the box, so a desktop the shape of a phone is drawn as
 * the Mac really lays itself out there.
 */
function desktop({ x, y, width, height }) {
    const unit = Math.min(width, height)
    const barHeight = Math.max(2.4, unit * 0.07)
    const dockHeight = Math.max(3.2, unit * 0.11)
    const dockWidth = Math.min(width * 0.72, dockHeight * 5.2)
    const windowRadius = Math.max(1.4, unit * 0.045)
    return svg('g', {}, [
        rect('art-wall', x, y, width, height, 0),
        rect('art-menu', x, y, width, barHeight, 0),
        rect('art-window back', x + width * 0.3, y + height * 0.4, width * 0.6, height * 0.34, windowRadius),
        rect('art-window', x + width * 0.1, y + height * 0.16, width * 0.58, height * 0.4, windowRadius),
        rect('art-dock', x + (width - dockWidth) / 2, y + height - dockHeight - unit * 0.05, dockWidth, dockHeight, dockHeight / 2.4),
    ])
}

/**
 * The picture on each card of "How should your Mac's screen look on this
 * phone?": this phone, drawn in its real shape, with the Mac on it. Matched,
 * the Mac's desktop is the phone's shape and fits edge to edge. Left alone,
 * the Mac keeps its own shape (`mac`, { width, height }, or null when not
 * seen yet), zoomed to cover the phone: what is beyond the edges is drawn
 * faintly, with an arrow each way for the pan that reaches it.
 */
export function shapeArt({ phone, mac, isMatched }) {
    const shape = Math.max(MIN_PHONE_SHAPE, Math.min(MAX_PHONE_SHAPE, phone.width / phone.height))
    const height = Math.min(PHONE_MAX.height, PHONE_MAX.width / shape)
    const width = height * shape
    const body = { x: (BOX.width - width) / 2, y: (BOX.height - height) / 2, width, height }
    const screen = { x: body.x + BEZEL, y: body.y + BEZEL, width: width - 2 * BEZEL, height: height - 2 * BEZEL }
    const phoneBody = rect('art-phone', body.x, body.y, body.width, body.height, PHONE_RADIUS)
    artCount += 1
    const clipId = `intro-art-clip-${artCount}`
    const root = svg('svg', { class: 'intro-art', viewBox: `0 0 ${BOX.width} ${BOX.height}`, 'aria-hidden': 'true' }, [
        svg('defs', {}, [svg('clipPath', { id: clipId }, [rect('', screen.x, screen.y, screen.width, screen.height, PHONE_RADIUS - BEZEL)])]),
    ])
    const onScreen = (mac) => svg('g', { 'clip-path': `url(#${clipId})` }, [desktop(mac)])
    if (isMatched) {
        root.append(phoneBody, onScreen(screen))
        return root
    }
    const macSize = mac || DEFAULT_MAC
    const scale = Math.max(screen.width / macSize.width, screen.height / macSize.height)
    const whole = { width: macSize.width * scale, height: macSize.height * scale }
    whole.x = screen.x + (screen.width - whole.width) / 2
    whole.y = screen.y + (screen.height - whole.height) / 2
    root.append(svg('g', { class: 'art-beyond' }, [desktop(whole)]), phoneBody, onScreen(whole))
    // Only where there is more Mac to reach, and room beside the phone to say so
    if ((whole.width - screen.width) / 2 > PAN_MIN_OVERFLOW) {
        const midY = body.y + body.height / 2
        const chip = (centreX, direction) => svg('g', {}, [
            svg('circle', { class: 'art-chip', cx: centreX, cy: midY, r: PAN_CHIP_RADIUS }),
            svg('path', { class: 'art-arrow', d: `M${centreX - 1.5 * direction} ${midY - 3}l${3 * direction} 3l${-3 * direction} 3` }),
        ])
        const reach = PAN_CHIP_GAP + PAN_CHIP_RADIUS
        root.append(chip(body.x - reach, -1), chip(body.x + body.width + reach, 1))
    }
    return root
}

/**
 * A Mac's desktop filling the box it is put in: what the tour stands on
 * while the Mac's own picture is not there.
 */
export function desktopArt() {
    const root = svg('svg', { class: 'intro-art', viewBox: `0 0 ${STAGE.width} ${STAGE.height}`, preserveAspectRatio: 'xMidYMid slice', 'aria-hidden': 'true' })
    root.append(desktop({ x: 0, y: 0, ...STAGE }))
    return root
}
