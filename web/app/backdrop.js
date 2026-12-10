const WIDTH = 96
const HEIGHT = 60
const REFRESH_MS = 500
// The brand sky: lemon.css's --sky-1..4 at these stops, a teal haze low on the left and one lemon glow
const SKY_STOP_AT = [0, 0.4, 0.7, 1]
const HAZE = 'rgba(120, 200, 215, 0.75)'
// Creamy rather than pure lemon: pure yellow over the blue reads green
const LEMON_GLOW = 'rgba(255, 236, 150, 0.55)'
// How much of the Mac's own colour tints the sky: enough to feel connected, never muddy
const MAC_TINT = 0.14

/**
 * The airy sky painted behind the whole app, so every glass panel has
 * something to frost. While the Mac's picture is showing, a heavily blurred
 * copy of it tints the sky a little.
 */
export class Backdrop {
    constructor({ canvas, getSource }) {
        this.canvas = canvas
        // Returns the element showing the Mac right now (video or VNC canvas), or null
        this.getSource = getSource
        this.ctx = canvas.getContext('2d')
        const tokens = getComputedStyle(document.documentElement)
        this.skyStops = SKY_STOP_AT.map((at, i) => [at, tokens.getPropertyValue(`--sky-${i + 1}`).trim()])
        canvas.width = WIDTH
        canvas.height = HEIGHT
        this.paint()
        this.timer = setInterval(() => this.paint(), REFRESH_MS)
    }

    paintSky() {
        const sky = this.ctx.createLinearGradient(0, 0, 0, HEIGHT)
        this.skyStops.forEach(([at, colour]) => sky.addColorStop(at, colour))
        this.ctx.fillStyle = sky
        this.ctx.fillRect(0, 0, WIDTH, HEIGHT)
        this.paintGlow(WIDTH * 0.15, HEIGHT * 0.7, WIDTH * 0.5, HAZE, 'rgba(120, 200, 215, 0)')
    }

    paintGlow(x, y, radius, colour, clear) {
        const glow = this.ctx.createRadialGradient(x, y, 0, x, y, radius)
        glow.addColorStop(0, colour)
        glow.addColorStop(1, clear)
        this.ctx.fillStyle = glow
        this.ctx.fillRect(0, 0, WIDTH, HEIGHT)
    }

    paint() {
        if (document.hidden) {
            return
        }
        const source = this.getSource()
        const hasSource = Boolean(source && source.width)
        // The plain sky never changes: paint it once, not every tick
        if (!hasSource && this.isPainted && !this.isTinted) {
            return
        }
        this.isPainted = true
        this.isTinted = hasSource
        this.paintSky()
        if (hasSource) {
            this.ctx.globalAlpha = MAC_TINT
            this.ctx.drawImage(source, 0, 0, WIDTH, HEIGHT)
            this.ctx.globalAlpha = 1
        }
        this.paintGlow(WIDTH * 0.95, HEIGHT * 0.62, WIDTH * 0.42, LEMON_GLOW, 'rgba(255, 236, 150, 0)')
    }
}
