/*
 * Lemon's service worker exists for one thing: showing a notification when
 * the Mac is waiting for you. It deliberately has no fetch handler and no
 * cache, so the app always loads straight from the Mac and can never be
 * served a stale copy.
 */
const FALLBACK = { title: 'Lemon', body: 'A request is waiting on your Mac' }
const NOTIFICATION_TAG = 'lemon-request'
const ICON_URL = 'icons/icon-192.png'

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

function readMessage(event) {
    try {
        return { ...FALLBACK, ...event.data.json() }
    } catch (err) {
        console.error('[sw] unreadable push, showing the default text', err.message)
        return FALLBACK
    }
}

self.addEventListener('push', (event) => {
    const message = readMessage(event)
    // iOS revokes the subscription if a push ever arrives without a visible notification
    event.waitUntil(self.registration.showNotification(message.title, {
        body: message.body,
        tag: NOTIFICATION_TAG,
        icon: ICON_URL,
        data: { tool: message.tool || '' },
    }))
})

/**
 * Bring the app to the front on the tool the notification is about: tell an
 * open app to switch, or start it on a link to that tool.
 */
async function openApp(tool) {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    if (windows.length > 0) {
        windows[0].postMessage({ tool })
        return windows[0].focus()
    }
    return self.clients.openWindow(tool ? `./?tool=${encodeURIComponent(tool)}` : './')
}

self.addEventListener('notificationclick', (event) => {
    event.notification.close()
    event.waitUntil(openApp(event.notification.data && event.notification.data.tool))
})
