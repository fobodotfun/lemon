import { socketUrl } from './api.js'

const VIDEO_PATH = '/api/video'
const RETRY_DELAYS_MS = [2000, 5000, 15000, 30000]
const MAX_RETRY_DELAY_MS = 60000
// No frame for this long means the stream is dead, whatever the socket says
const STALL_MS = 4000
// The Mac has to wake its display and start the encoder before the first frame
const STARTUP_MS = 12000
const WATCHDOG_MS = 1000
// Hidden for less than this, the page was not really away (a fold, a rotation, a glance at the app switcher)
const SHORT_ABSENCE_MS = 3000
// A stream that survived a short absence shows a frame within this long of coming back
const RESUME_PROBE_MS = 700
// Frames waiting to decode beyond this = we're falling behind; skip to the next keyframe
const MAX_DECODE_BACKLOG = 4
// Decoder timestamps only need to grow; 30 fps spacing matches capture.sh
const FRAME_INTERVAL_US = 33333

const NAL_SLICE_IDR = 5
const NAL_SPS = 7
const NAL_AUD = 9

/**
 * The Mac's screen as live H.264, far lighter and smoother than the VNC
 * picture. The Mac sends a raw H.264 stream down a WebSocket on the same
 * HTTPS origin as everything else (so it can only ever travel over
 * Tailscale); we split it into frames, decode with WebCodecs and paint a
 * canvas. Calls onLive(true/false) so the app can fall back to VNC.
 * When the Mac's screen changes size the Mac starts a new stream on the
 * same connection: it shows as a keyframe with other parameters, and gets a
 * new decoder.
 */
export class VideoStream {
    constructor({ canvas, onLive, onFrame = () => {}, path = VIDEO_PATH }) {
        this.path = path
        this.canvas = canvas
        this.ctx = canvas.getContext('2d')
        this.onLive = onLive
        // After every painted frame, for anything that mirrors the picture (Home)
        this.onFrame = onFrame
        this.isSupported = 'VideoDecoder' in window
        this.ws = null
        this.decoder = null
        this.isWanted = false
        this.isLive = false
        this.retry = 0
        this.retryTimer = null
        this.lastFrameAt = 0
        this.hiddenAt = 0
        // How many times a stream was opened, for tests: a rotation must not add one
        this.connects = 0
        this.resetStream()

        setInterval(() => this.checkStall(), WATCHDOG_MS)
        document.addEventListener('visibilitychange', () => this.handleVisibility())
    }

    /**
     * iOS freezes sockets in the background, so a stream is started clean
     * when the app comes back. But a fold or a rotation can hide the page for
     * a moment too, and the stream is fine: after a short absence it is only
     * started again if it stays silent.
     */
    handleVisibility() {
        if (document.visibilityState !== 'visible') {
            this.hiddenAt = performance.now()
            return
        }
        clearTimeout(this.resumeTimer)
        if (!this.isWanted) {
            return
        }
        const backAt = performance.now()
        if (backAt - this.hiddenAt > SHORT_ABSENCE_MS) {
            this.restart()
            return
        }
        this.resumeTimer = setTimeout(() => {
            if (this.isWanted && this.lastFrameAt < backAt) {
                this.restart()
            }
        }, RESUME_PROBE_MS)
    }

    resetStream() {
        this.pending = new Uint8Array(0)
        this.frameCount = 0
        // The parameter set the decoder was made for; null = make one at the next keyframe
        this.sps = null
        this.isWaitingForKey = true
    }

    start() {
        if (!this.isSupported) {
            console.error('[video] this browser has no video decoder; staying on the VNC picture')
            return
        }
        // Already streaming (Home and the Screen share one stream): keep it
        if (this.isWanted && this.ws) {
            return
        }
        this.isWanted = true
        this.restart()
    }

    stop() {
        this.isWanted = false
        clearTimeout(this.retryTimer)
        this.close()
    }

    restart() {
        this.retry = 0
        clearTimeout(this.retryTimer)
        this.connect()
    }

    connect() {
        this.close()
        this.resetStream()
        this.connects += 1
        const ws = new WebSocket(socketUrl(this.path))
        ws.binaryType = 'arraybuffer'
        this.ws = ws
        this.lastFrameAt = performance.now()
        ws.addEventListener('message', (e) => {
            if (ws === this.ws) {
                this.handleBytes(new Uint8Array(e.data))
            }
        })
        ws.addEventListener('close', () => {
            if (ws === this.ws) {
                this.fail('stream closed')
            }
        })
    }

    /**
     * The stream is Annex B: NAL units separated by 00 00 01 start codes,
     * with an access-unit delimiter (AUD) opening every frame. Cut the
     * buffer at each AUD and decode the complete frames.
     */
    handleBytes(bytes) {
        const data = new Uint8Array(this.pending.length + bytes.length)
        data.set(this.pending)
        data.set(bytes, this.pending.length)

        let frameStart = -1
        for (let i = 0; i < data.length - 4; i++) {
            if (data[i] === 0 && data[i + 1] === 0 && data[i + 2] === 1 && (data[i + 3] & 0x1f) === NAL_AUD) {
                // Include the optional leading zero of a 4-byte start code
                const boundary = i > 0 && data[i - 1] === 0 ? i - 1 : i
                if (frameStart >= 0) {
                    this.decodeFrame(data.subarray(frameStart, boundary))
                }
                frameStart = boundary
                i += 3
            }
        }
        // Keep the unfinished frame (from the last AUD on) for the next message
        this.pending = frameStart >= 0 ? data.slice(frameStart) : data
    }

    /**
     * NAL types present in one frame, and the whole SPS (the picture's size
     * and profile, from its header byte on) if it carries one.
     */
    inspect(frame) {
        let isKey = false
        let sps = null
        let spsStart = -1
        for (let i = 0; i < frame.length - 3; i++) {
            if (frame[i] === 0 && frame[i + 1] === 0 && frame[i + 2] === 1) {
                if (spsStart >= 0) {
                    sps = frame.subarray(spsStart, i)
                    spsStart = -1
                }
                const type = frame[i + 3] & 0x1f
                if (type === NAL_SLICE_IDR) {
                    isKey = true
                } else if (type === NAL_SPS) {
                    spsStart = i + 3
                }
                i += 3
            }
        }
        return { isKey, sps }
    }

    decodeFrame(frame) {
        const { isKey, sps } = this.inspect(frame)
        // The first keyframe, or one with other parameters: the Mac's screen changed size
        if (isKey && sps && !this.isSameSps(sps)) {
            this.configure(sps)
        }
        if (!this.decoder) {
            return
        }
        if (this.decoder.decodeQueueSize > MAX_DECODE_BACKLOG) {
            // Behind: drop until the next keyframe rather than show the past
            this.isWaitingForKey = true
        }
        if (this.isWaitingForKey && !isKey) {
            return
        }
        this.isWaitingForKey = false
        try {
            this.decoder.decode(new EncodedVideoChunk({
                type: isKey ? 'key' : 'delta',
                timestamp: this.frameCount * FRAME_INTERVAL_US,
                data: frame,
            }))
            this.frameCount += 1
        } catch (err) {
            this.resync(this.decoder, `decode failed: ${err.message}`)
        }
    }

    isSameSps(sps) {
        return Boolean(this.sps) && this.sps.length === sps.length && this.sps.every((byte, i) => byte === sps[i])
    }

    configure(sps) {
        this.closeDecoder()
        // avc1.PPCCLL from the stream's own profile, constraints and level bytes (after the header byte)
        const codec = `avc1.${[...sps.subarray(1, 4)].map((b) => b.toString(16).padStart(2, '0')).join('')}`
        const decoder = new VideoDecoder({
            output: (frame) => this.paint(frame),
            error: (err) => this.resync(decoder, `decoder error: ${err.message}`),
        })
        decoder.configure({ codec, optimizeForLatency: true })
        this.decoder = decoder
        this.sps = sps.slice()
    }

    /**
     * The decoder choked (where one stream ends and the next begins, the last
     * frame of the old one arrives cut short): drop it and start a fresh one at
     * the next keyframe, a second away at most. The connection stays; a stream
     * that never recovers is the watchdog's to catch.
     */
    resync(decoder, reason) {
        if (decoder !== this.decoder) {
            return
        }
        console.error('[video]', reason)
        this.closeDecoder()
        this.sps = null
    }

    closeDecoder() {
        const decoder = this.decoder
        this.decoder = null
        if (decoder && decoder.state !== 'closed') {
            decoder.close()
        }
    }

    paint(frame) {
        if (this.canvas.width !== frame.displayWidth || this.canvas.height !== frame.displayHeight) {
            this.canvas.width = frame.displayWidth
            this.canvas.height = frame.displayHeight
        }
        this.ctx.drawImage(frame, 0, 0)
        frame.close()
        this.lastFrameAt = performance.now()
        this.setLive(true)
        this.onFrame()
    }

    checkStall() {
        const limit = this.isLive ? STALL_MS : STARTUP_MS
        if (this.ws && performance.now() - this.lastFrameAt > limit) {
            this.fail('no frames')
        }
    }

    fail(reason) {
        console.error('[video]', reason)
        this.close()
        if (!this.isWanted) {
            return
        }
        const delay = RETRY_DELAYS_MS[this.retry] || MAX_RETRY_DELAY_MS
        this.retry += 1
        clearTimeout(this.retryTimer)
        this.retryTimer = setTimeout(() => this.connect(), delay)
    }

    close() {
        this.setLive(false)
        if (this.ws) {
            const ws = this.ws
            this.ws = null
            ws.close()
        }
        this.closeDecoder()
    }

    setLive(isLive) {
        if (isLive === this.isLive) {
            return
        }
        this.isLive = isLive
        if (isLive) {
            this.retry = 0
        }
        this.onLive(isLive)
    }
}
