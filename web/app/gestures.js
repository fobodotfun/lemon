/**
 * Routes touches to the trackpad or the Mac view. A gesture belongs to the
 * surface the first finger landed on; extra fingers join that gesture no
 * matter where they land, so a pinch can span the Mac, the dock gap and the
 * trackpad. Also turns a finished tap into a real touchend callback, the one
 * moment iOS lets a page open its keyboard.
 */
export class GestureRouter {
    constructor({ bindings, onTouchEnd }) {
        this.owners = new Map()
        bindings.forEach((binding) => this.bind(binding))
        this.onTouchEnd = onTouchEnd
    }

    /**
     * binding: { el, surface, isSelfOnly } where surface has
     * handleDown/handleMove/handleUp and a `touches` Map.
     */
    bind({ el, surface, isSelfOnly = false }) {
        el.addEventListener('pointerdown', (e) => {
            if (isSelfOnly && e.target !== el) {
                return
            }
            e.preventDefault()
            el.setPointerCapture(e.pointerId)
            const owner = this.activeSurface() || surface
            this.owners.set(e.pointerId, owner)
            owner.handleDown(e)
        })
        el.addEventListener('pointermove', (e) => {
            const owner = this.owners.get(e.pointerId)
            if (owner) {
                owner.handleMove(e)
            }
        })
        const finish = (e, isCancel) => {
            const owner = this.owners.get(e.pointerId)
            if (!owner) {
                return
            }
            this.owners.delete(e.pointerId)
            owner.handleUp(e, isCancel)
        }
        el.addEventListener('pointerup', (e) => finish(e, false))
        el.addEventListener('pointercancel', (e) => finish(e, true))
        el.addEventListener('touchend', () => this.onTouchEnd())
    }

    activeSurface() {
        for (const surface of this.owners.values()) {
            if (surface.touches.size > 0) {
                return surface
            }
        }
        return null
    }
}
