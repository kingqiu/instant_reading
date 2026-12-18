// A browser first needs a valid launch link. Only the origin of this reader
// can use its stored CryptoKey. No reusable bearer token goes into localStorage.
const ReaderSession=(()=>{
 'use strict';
 async function stored(value){
  return new Promise((resolve,reject)=>{
   const open=indexedDB.open('qingyue-browser',1);
   open.onupgradeneeded=()=>open.result.createObjectStore('keys');
   open.onerror=open.onblocked=()=>reject(new Error('无法读取浏览器授权'));
   open.onsuccess=()=>{
    const db=open.result;
    const tx=db.transaction('keys',value?'readwrite':'readonly');
    const store=tx.objectStore('keys');
    const request=value?store.put(value,'reader'):store.get('reader');
    tx.oncomplete=()=>{db.close();resolve(request.result)};
    tx.onabort=()=>{db.close();reject(tx.error)}
   }
  })
 }
 async function remember(encoded){
  const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
  const signingKey=await crypto.subtle.importKey('raw',bytes,{name:'HMAC',hash:'SHA-256'},false,['sign']);
  await stored(signingKey)
 }
 async function resume(){
  const signingKey=await stored();
  if(!signingKey)return '';
  const r=await fetch('/challenge',{cache:'no-store',redirect:'error'});
  if(!r.ok)return '';
  const {nonce}=await r.json();
  if(!/^[a-zA-Z0-9_-]{43}$/.test(nonce))return '';
  const signed=await crypto.subtle.sign('HMAC',signingKey,new TextEncoder().encode(nonce));
  return btoa(String.fromCharCode(...new Uint8Array(signed))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'')
 }
 return {remember,resume}
})();
