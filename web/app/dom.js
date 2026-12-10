/**
 * An element of index.html by id.
 */
export const $ = (id) => document.getElementById(id)

/**
 * Build an element: el('button', { class: 'cta' }, 'Send'). Children may be
 * strings (always inserted as text, never as HTML) or other elements.
 */
export function el(tag, attributes = {}, children = []) {
    const node = document.createElement(tag)
    Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value))
    const list = Array.isArray(children) ? children : [children]
    list.forEach((child) => node.append(child))
    return node
}

const BYTE_UNITS = ['bytes', 'KB', 'MB', 'GB']
const BYTE_STEP = 1024

/**
 * A byte count as people read it: 1536 -> '1.5 KB'.
 */
export function formatBytes(size) {
    let value = size
    let unit = 0
    while (value >= BYTE_STEP && unit < BYTE_UNITS.length - 1) {
        value /= BYTE_STEP
        unit += 1
    }
    return `${unit === 0 ? value : value.toFixed(1)} ${BYTE_UNITS[unit]}`
}

export const SVG_NS = 'http://www.w3.org/2000/svg'
// A second tap on a destructive button (Delete, Unpair) within this long confirms it
export const CONFIRM_MS = 4000

/**
 * One of the icons drawn once in index.html: icon('i-key') -> <svg><use href="#i-key"/></svg>.
 */
export function icon(name) {
    const svg = document.createElementNS(SVG_NS, 'svg')
    svg.setAttribute('aria-hidden', 'true')
    const use = document.createElementNS(SVG_NS, 'use')
    use.setAttribute('href', `#${name}`)
    svg.appendChild(use)
    return svg
}

const AGE_STEPS = [
    [86400, 'd'],
    [3600, 'h'],
    [60, 'm'],
]
const AGE_WORDS = { d: 'day', h: 'hour', m: 'minute' }

/**
 * How long ago an epoch-seconds time was, as short as a phone list needs: '40 m', '2 h', '3 d'.
 */
export function formatAge(epochSeconds, now = Date.now() / 1000) {
    const seconds = Math.max(0, now - epochSeconds)
    const step = AGE_STEPS.find(([size]) => seconds >= size)
    return step ? `${Math.floor(seconds / step[0])} ${step[1]}` : 'now'
}

/**
 * The same, in words for a sentence: '2 hours ago', '1 day ago', 'just now'.
 */
export function formatAgo(epochSeconds, now = Date.now() / 1000) {
    const seconds = Math.max(0, now - epochSeconds)
    const step = AGE_STEPS.find(([size]) => seconds >= size)
    if (!step) {
        return 'just now'
    }
    const count = Math.floor(seconds / step[0])
    return `${count} ${AGE_WORDS[step[1]]}${count === 1 ? '' : 's'} ago`
}

/**
 * Draw `source` (a canvas showing the Mac) into a canvas so it covers it,
 * cropped from the top down: the Mac's menu bar always shows. The canvas
 * takes the size it is laid out at, at the screen's own sharpness.
 */
export function paintCover(canvasEl, source) {
    const ratio = window.devicePixelRatio || 1
    const width = Math.round(canvasEl.clientWidth * ratio)
    const height = Math.round(canvasEl.clientHeight * ratio)
    if (!source || !source.width || !width || !height) {
        return
    }
    if (canvasEl.width !== width || canvasEl.height !== height) {
        canvasEl.width = width
        canvasEl.height = height
    }
    const scale = Math.max(width / source.width, height / source.height)
    const cropW = width / scale
    const cropH = height / scale
    canvasEl.getContext('2d').drawImage(source, (source.width - cropW) / 2, 0, cropW, cropH, 0, 0, width, height)
}

/**
 * A button that acts on a finished tap but never takes focus, so a field
 * being typed in keeps the iOS keyboard up.
 */
export function bindTap(el, onTap) {
    el.addEventListener('pointerdown', (e) => e.preventDefault())
    el.addEventListener('click', onTap)
}

/**
 * Play a one-shot CSS animation again, even if it is still running: the
 * reflow between removing and adding the class restarts it.
 */
export function replayClass(el, className) {
    el.classList.remove(className)
    void el.offsetWidth
    el.classList.add(className)
}

/**
 * Slide the highlight of a segmented control or a bar to the child that is
 * `.on` (hidden when none is). The highlight is one element that moves, so
 * the choice glides instead of blinking; it follows the container's size by
 * itself after the first call.
 */
export function slideThumb(containerEl) {
    let thumb = containerEl.querySelector(':scope > .thumb')
    if (!thumb) {
        thumb = el('span', { class: 'thumb', 'aria-hidden': 'true' })
        containerEl.prepend(thumb)
        new ResizeObserver(() => placeThumb(containerEl, thumb)).observe(containerEl)
    }
    placeThumb(containerEl, thumb)
}

function placeThumb(containerEl, thumb) {
    const on = containerEl.querySelector(':scope > .on')
    const isShown = Boolean(on) && on.offsetWidth > 0
    if (isShown) {
        thumb.style.width = `${on.offsetWidth}px`
        thumb.style.height = `${on.offsetHeight}px`
        thumb.style.transform = `translate(${on.offsetLeft}px, ${on.offsetTop}px)`
    }
    // First placement lands without a slide: `.shown` is what turns the transition on
    requestAnimationFrame(() => thumb.classList.toggle('shown', isShown))
}

/**
 * Mark the button of a segmented control whose data-v is `value`, and slide its highlight there.
 */
export function pickSegment(segEl, value) {
    segEl.querySelectorAll('button').forEach((button) => {
        const isOn = button.dataset.v === String(value)
        button.classList.toggle('on', isOn)
        button.setAttribute('aria-pressed', String(isOn))
    })
    slideThumb(segEl)
}

/**
 * A loading placeholder shaped exactly like a list row (icon tile, two lines
 * of text), so nothing moves when the real rows arrive.
 */
export function skeletonRow() {
    return el('div', { class: 'card lead-row skel', 'aria-hidden': 'true' }, [
        el('span', { class: 'lead-icon' }),
        el('span', { class: 'lead-text' }, [el('b', {}, '\u00a0'), el('span', {}, '\u00a0')]),
    ])
}

/**
 * Copy text to the clipboard; false when the browser refuses.
 */
export async function copyText(text) {
    try {
        await navigator.clipboard.writeText(text)
        return true
    } catch (err) {
        console.error('[copy]', err.message)
        return false
    }
}
