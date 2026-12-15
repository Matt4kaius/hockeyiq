const CACHE='hockeyiq-shell-v5';
const ASSETS=['/','/app.js','/access.js','/print.js','/vendor/jspdf.js','/style.css','/manifest.webmanifest','/icon-192.png','/icon-512.png'];
self.addEventListener('install',event=>{
  event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(ASSETS)).then(()=>self.skipWaiting()));
});
self.addEventListener('activate',event=>{
  event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('hockeyiq-shell-')&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()));
});
self.addEventListener('fetch',event=>{
  const url=new URL(event.request.url);
  if(event.request.method!=='GET'||url.origin!==self.location.origin||!ASSETS.includes(url.pathname)) return;
  event.respondWith(caches.open(CACHE).then(async cache=>{
    try {
      const result=await fetch(event.request);
      if(result.ok) await cache.put(url.pathname,result.clone());
      return result;
    } catch(error) {
      const saved=await cache.match(url.pathname);
      if(saved) return saved;
      throw error;
    }
  }));
});
