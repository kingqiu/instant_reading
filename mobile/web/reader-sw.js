'use strict';
// The six public files ship inside the installed worker. A browser may
// evict CacheStorage independently of its worker registration or IndexedDB.
// Installation commits the complete build, or leaves the previous one live.
const files = /*QY_ASSETS*/{};
const headers = /*QY_HEADERS*/{};
const paths = ['/', '/reader.css', '/reader.js', '/offline.js', '/ink.js', '/lake.svg'];
const raw = path => Uint8Array.from(atob(files[path].data),ch=>ch.charCodeAt(0));
async function complete() {
  if (Object.keys(files).length!==paths.length) return false;
  for (const path of paths) {
    const sum = await crypto.subtle.digest('SHA-256',raw(path));
    if (Array.from(new Uint8Array(sum),b=>b.toString(16).padStart(2,'0')).join('')!==files[path].sha) return false;
  }
  return true;
}
self.addEventListener('install',event=>event.waitUntil((async()=>{
  if (!await complete()) throw Error('incomplete reader');
  await self.skipWaiting();
})()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('message',event=>{
  if(event.data==='reader-ready' && event.ports[0]){
    event.waitUntil(complete().then(ok=>event.ports[0].postMessage(ok)).catch(()=>event.ports[0].postMessage(false)));
  }
});
self.addEventListener('fetch',event=>{
  const request=event.request, u=new URL(request.url);
  if(request.method!=='GET'||u.origin!==self.location.origin||u.search||!paths.includes(u.pathname)||
     request.headers.has('range')||(u.pathname==='/')!==(request.mode==='navigate'))return;
  event.respondWith(new Response(raw(u.pathname),{
    headers:{...headers,'Content-Type':files[u.pathname].mime}
  }));
});
