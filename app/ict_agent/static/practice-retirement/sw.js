'use strict';
// The old worker used this namespace. Do not touch queues, auth, or unrelated caches.
function removeOldShells() {
  return caches.keys().then(names=>Promise.all(names.filter(name=>name.startsWith('xunzhi-shell-')).map(name=>caches.delete(name))));
}
self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));
self.addEventListener('activate',event=>event.waitUntil(removeOldShells().then(()=>self.clients.claim())));
self.addEventListener('message',event=>{if(event.data==='ict-retire-old-shell-v1')event.waitUntil(removeOldShells());});
// No fetch interception or response cache: do not serve old UI or cache learning/auth data.
