// The page's service worker, for its notifications alone (notices.js): a telephone's browser
// shows a notification only through a worker, and a tap on one comes here. The tap opens the
// session it names: in a page of Qoqpit that is open already, brought to the front, else in a
// new one. It keeps nothing and answers no request; the page's files come from the kernel as
// always.

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const session = event.notification.data?.session;
  if (typeof session !== 'string') return;
  event.waitUntil((async () => {
    const pages = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const page = pages.find((each) => each.focused) ?? pages.find((each) => each.visibilityState === 'visible') ?? pages[0];
    if (page === undefined) {
      await self.clients.openWindow(`./?session=${encodeURIComponent(session)}`);
      return;
    }
    await page.focus();
    page.postMessage({ open: session });
  })());
});
