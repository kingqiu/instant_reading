'use strict';

// Only sanitized, encrypted reader projections go to IndexedDB. The browser
// profile and its screen lock are the trust boundary, not the encryption key.
function createOffline() {
  const DB = 'qy-reader-v1', SLOT = 'head', lock = 'qy-reader-write';
  const encoder = new TextEncoder(), decoder = new TextDecoder();
  const hex = a => Array.from(new Uint8Array(a), b => b.toString(16).padStart(2,'0')).join('');
  const token = () => hex(crypto.getRandomValues(new Uint8Array(16)));
  const hash = async bytes => hex(await crypto.subtle.digest('SHA-256',bytes));
  const textKind = item => item && ['html','md'].includes(item.kind);
  const sourceOf = item => item?.offline?.source || item?.source;
  const full = item => item.media.every(p => p.ref);
  const readable = item => !!item?.ref && !item.heldForCheck && (!item.manual || full(item));
  const waiting = item => item.pending.length || item.nextPoint;
  const sameEvent = (a,b) => a && b && a.movement.page===b.movement.page && a.movement.seq===b.movement.seq;
  // Keep opaque positions and the presence dot only. No ideas, writing seals,
  // archive IDs, picture URLs or media paths in the offline mark records.
  const cleanLines = list => (list||[]).filter(m=>!m.pending).map(({mark,start,end,hasIdea,picture})=>
    picture?{mark,picture,hasIdea}:{mark,start,end,hasIdea});
  const slots = (row,data) => data?.pictures?.length===row.media.length?
    data.pictures.map(s=>typeof s==='string'&&/^[0-9a-f]{32}$/.test(s)?s:''):[];
  const pins = row => (row.pending||[]).map(p=>p.pin).filter(Boolean);
  function releasePin(row,p,remove){
    if(p?.pin && !refs(row).includes(p.pin.ref))remove.add(p.pin.ref);
  }
  function forgetMarks(row,remove){
    const lines=row.pending;
    row.lines=[];row.pending=[];row.pictures=[];
    if(row.stage){row.stage.lines=[];row.stage.pictures=[]}
    for(const p of lines)releasePin(row,p,remove);
  }
  const plainText = blocks => blocks.map(b=>b.text).join('\n');
  const bytes = item => item.size+[...new Map([...item.media,...pins(item)].map(m=>[m.ref,m.size||0])).values()].reduce((a,b)=>a+b,0);
  const formatSize = n => n>=1048576?(n/1048576).toFixed(1)+' MB':Math.ceil(n/1024)+' KB';
  const errorFull = () => new DOMException('space','QuotaExceededError');
  const outdated = () => new DOMException('discard stale work','AbortError');
  const isCurrent = ticket => ticket===generation && !suspended && !document.hidden;
  const entryFor = (item, state=index) => {
    const row = state?.entries[sourceOf(item)];
    return same(row,item) ? row : Object.values(state?.entries||{}).find(e=>same(e,item));
  };
  const statusOf = e => !readable(e) ? '' : !shell ? '离线入口未就绪' :
    full(e) ? '可离线读' : e.media.some(p=>p.ref) ? '配图未齐' : '仅正文';
  const blank = (scope,enabled) => ({scope,enabled,entries:{},epoch:'',counter:0,last:0,confirmed:0,revision:''});
  let db, channel, head, index, shell=false, shellJob, generation=0, verifying=false;
  let local=false, online=false, unavailable='', paused='', retried=0, lastStatus=null;
  let releaseActive, held='', checkAt=0, syncing=null;
  const jobs = new Map(), loaded = new WeakMap();
  const accepted = () => !!(db && head?.state==='open' && index?.enabled && !unavailable);
  const durable = () => accepted() && shell;
  const live = () => accepted() && online && !suspended && !document.hidden && !verifying;
  const countPending = (state=index) => Object.values(state?.entries||{}).reduce((n,e)=>n+e.pending.length,0);

  function database() {
    return new Promise((resolve,reject)=>{
      const req=indexedDB.open(DB,1);
      req.onupgradeneeded=()=>req.result.createObjectStore('data');
      req.onerror=req.onblocked=()=>reject(req.error||Error('storage'));
      req.onsuccess=()=>resolve(req.result);
    });
  }
  const read = name => new Promise((resolve,reject)=>{
    const r=db.transaction('data').objectStore('data').get(name);
    r.onerror=()=>reject(r.error);
    r.onsuccess=()=>resolve(r.result);
  });
  // Compare inside the same write transaction, including when a tab/device
  // wakes with an out-of-date view. No async crypto inside an IDB transaction.
  function commit(previous,next,writes=[],removed=[],reset=false) {
    return new Promise((resolve,reject)=>{
      const tx=db.transaction('data','readwrite'), table=tx.objectStore('data');
      const r=table.get(SLOT);
      tx.oncomplete=()=>resolve();
      let failure;
      tx.onabort=()=>reject(failure||tx.error||outdated());
      r.onsuccess=()=>{
        if (r.result?.serial!==previous?.serial) {tx.abort();return}
        try{
          if(reset)table.clear();
          for(const ref of removed)table.delete(ref);
          for(const [ref,value] of writes)table.put(value,ref);
          table.put(next,SLOT);
        }catch(e){failure=e;tx.abort()}
      };
    });
  }
  async function pack(key,ref,raw) {
    const iv=crypto.getRandomValues(new Uint8Array(12));
    const value=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:encoder.encode(ref)},key,raw);
    return {value,iv};
  }
  async function unpack(key,ref,data) {
    return crypto.subtle.decrypt({name:'AES-GCM',iv:data.iv,additionalData:encoder.encode(ref)},key,data.value);
  }
  async function decode(h) {
    return JSON.parse(decoder.decode(await unpack(h.key,SLOT,h.data)));
  }
  const mutex = fn => navigator.locks.request(lock,fn);
  const collect = e => [e.ref,...e.media.map(m=>m.ref),...pins(e).map(m=>m.ref)].filter(Boolean);

  async function replaceState(expected,state,info,reset=false) {
    const before=await read(SLOT);
    if(before?.serial!==expected?.serial)throw outdated();
    const next={state,serial:token(),fence:token()};
    if(info){
      next.key=!reset&&before?.key || await crypto.subtle.generateKey({name:'AES-GCM',length:256},false,['encrypt','decrypt']);
      next.data=await pack(next.key,SLOT,encoder.encode(JSON.stringify(info)));
    }
    await commit(before,next,[],[],reset);
    head=next;index=info;
  }

  // Each tab re-reads the encrypted index under the same origin-wide lock.
  // A fence changes on revocation, logout or any change in publication.
  async function change(fn,{fence=head?.fence,rotate=false,grow=0,protect='',signal=false}={}) {
    if(!accepted())throw outdated();
    return mutex(async()=>{
      const before=await read(SLOT);
      if(before?.state!=='open'||before.fence!==fence)throw outdated();
      const next=await decode(before), writes=[],remove=new Set();
      const erase = source => {
        const old=next.entries[source];
        if(old)for(const ref of refs(old))remove.add(ref);
        delete next.entries[source];
      };
      const result=await fn(next,{writes,remove,erase});
      if(result===false){index=await decode(before);head=before;return false}
      if(grow){
        const active=new Set([protect,held]);
        if(navigator.locks.query){
          const all=await navigator.locks.query();
          for(const l of all.held)if(l.name.startsWith('qy-open-'))active.add(l.name.slice(8));
        }
        const estimate=await navigator.storage?.estimate?.().catch(()=>null);
        if(Number.isFinite(estimate?.quota)&&Number.isFinite(estimate?.usage)){
          const reserve=Math.min(64*1024*1024,Math.ceil(estimate.quota*.08));
          let need=estimate.usage+grow+reserve-estimate.quota;
          for(const row of Object.values(next.entries).sort((a,b)=>a.touched-b.touched)){
            if(need<=0)break;
            if(active.has(row.source)||row.manual||waiting(row))continue;
            need-=bytes(row);erase(row.source);
          }
          if(need>0)throw errorFull();
        }
      }
      const data=await pack(before.key,SLOT,encoder.encode(JSON.stringify(next)));
      const h={...before,data,serial:token(),fence:rotate?token():before.fence};
      await commit(before,h,writes,remove);
      head=h;index=next;
      if(rotate||signal)channel?.postMessage('verify');
      return true;
    });
  }
  async function readBlocks(e) {
    const key=head.key, data=await read(e.ref);
    if(!data)throw Error('missing');
    const blocks=JSON.parse(decoder.decode(await unpack(key,e.ref,data)));
    if(!Array.isArray(blocks)||(textKind(e)&&blocks.length!==e.count))throw Error('content');
    return blocks;
  }
  function hold(source) {
    if(held===source)return;
    releaseActive?.();held=source||'';
    if(!source||!db)return;
    const wait=new Promise(resolve=>{releaseActive=resolve});
    navigator.locks.request('qy-open-'+source,{mode:'shared'},()=>wait).catch(()=>{});
  }
  function report(e) {
    if(e?.name==='AbortError')return;
    paused=e?.name==='QuotaExceededError'?'空间不足，已暂停新增离线内容':'本机保存未完成';
    renderStatus();
  }
  function renderStatus() {
    offlineBadges();
    const button=$('localStatus'), e=entryFor(book);
    button.hidden=!book||!index?.enabled||!head?.key;
    if(button.hidden)return;
    const next=index.entries[sourceOf(book)];
    button.textContent=paused || statusOf(e) || (!e&&readable(next)?'新版已保存':
      textKind(book)?'保存中':jobs.has(sourceOf(book))?'正在保存':'存到本机');
    button.title=paused||'管理本机阅读副本';
  }
  async function ensureShell() {
    if(shellJob)return shellJob;
    shellJob=(async()=>{
      if(!navigator.serviceWorker.controller){
        await navigator.serviceWorker.register('/reader-sw.js',{scope:'/',updateViaCache:'none'});
        await navigator.serviceWorker.ready;
      }
      const worker=navigator.serviceWorker.controller;
      if(!worker)return false;
      return new Promise(resolve=>{
        const pair=new MessageChannel();
        const finish=ok=>{clearTimeout(timer);pair.port1.close();resolve(ok)};
        const timer=setTimeout(()=>finish(false),4000);
        pair.port1.onmessage=event=>finish(event.data===true);
        worker.postMessage('reader-ready',[pair.port2]);
      });
    })().catch(()=>false).then(ok=>{
      shell=ok;shellJob=null;renderStatus();return ok;
    });
    return shellJob;
  }
  function invalidate() {
    ++generation;online=false;verifying=false;syncing=null;
    for(const job of jobs.values())job.abort();
    jobs.clear();
  }
  async function init() {
    try {
      if(!window.isSecureContext||!crypto.subtle||!navigator.locks||!navigator.serviceWorker||!window.indexedDB||!window.BroadcastChannel)
        throw Error('unsupported');
      db=await database();
      db.onversionchange=()=>{db.close();location.reload()};
      channel=new BroadcastChannel('qy-reader-guard');
      channel.onmessage=async()=>{
        const h=await read(SLOT);
        if(h?.fence!==head?.fence){
          invalidate();seal('checking');index=null;head=h;
          if(!suspended)wake();
        } else if(h?.state==='open'){
          const next=await decode(h);
          if((await read(SLOT))?.serial!==h.serial)return;
          head=h;index=next;
          if(local)list($('search').value.trim());
          if($('localSheet').open)manage();
          if(book&&local)ink.repaint();
          renderStatus();
        }
      };
      navigator.serviceWorker.addEventListener('controllerchange',()=>{shell=false;ensureShell()});
      head=await read(SLOT);
      if(head?.state==='open')index=await decode(head);
      if(index?.enabled)ensureShell();
    } catch { unavailable='此浏览器暂不支持安全离线保存，仍可在线阅读。';index=null }
  }
  const started=init();

  const refs = e => !e?[]:[...collect(e),...(e.stage?collect(e.stage):[])];
  function label(e) {
    return {id:e.id,version:e.version,title:e.title,label:e.label,kind:e.kind,count:e.count,
            summary:e.summary,localLabel:statusOf(e)};
  }
  async function library(q) {
    const words=q.normalize('NFKC').toLowerCase().trim().split(/\s+/);
    // A cold start should not read/decrypt every article. IDB keys are
    // random labels. The actual body is read only for search or an open.
    const present=await new Promise((ok,fail)=>{
      const req=db.transaction('data').objectStore('data').getAllKeys();
      req.onsuccess=()=>ok(new Set(req.result));
      req.onerror=()=>fail(req.error);
    });
    const books=[];
    for(const entry of Object.values(index?.entries||{}).sort((a,b)=>b.touched-a.touched)){
      if(!readable(entry)||!present.has(entry.ref))continue;
      const projected=entry.media.every(m=>!m.ref||present.has(m.ref))?entry:
        {...entry,media:entry.media.map(m=>present.has(m.ref)?m:{...m,ref:null})};
      if(!readable(projected))continue;
      if(!q){books.push(label(projected));continue}
      try {
        const text=(entry.title+' '+plainText(await readBlocks(entry))).normalize('NFKC').toLowerCase();
        if(words.every(word=>text.includes(word)))books.push(label(projected));
      } catch { continue; }
    }
    return {books,progress};
  }
  function localPoint() {
    const e=Object.values(index?.entries||{}).filter(r=>readable(r)&&r.moved).sort((a,b)=>b.moved-a.moved)[0];
    return e?{id:e.id,version:e.version,position:e.position,rev:e.lastRev||0}:null;
  }
  async function fromDisk(e) {
    const blocks=await readBlocks(e);
    const media=e.media.map(({page,after,caption,ref,hash})=>({page,after,caption,ref,hash}));
    const item={...label(e),starred:e.starred,blocks,layout:e.layout,formats:e.formats,media,marks:[],missingFigures:e.missingFigures,start:e.position||0,
      offline:{body:e.body,source:e.source,images:e.media.map(m=>m.hash)}};
    const alternate=e.alternate;
    if(alternate && (!local||readable(entryFor(alternate))))item.alternate=alternate;
    change(s=>{
      const now=s.entries[e.source];
      if(!same(now,e))return false;
      now.touched=Date.now();
    }).catch(report);
    return {book:item,progress,underlines:cachedLines(e),fromDisk:true};
  }
  function cachedLines(e) {
    if(!index?.epoch||!e)return null;
    return {rev:'local-'+token(),lines:e.lines,pictures:e.pictures||[]};
  }
  function connectMedia(item) {
    const meta=item.offline;
    if(!meta)return;
    const saved=index?.entries[meta.source];
    item.media.forEach((m,i)=>{
      m.hash=meta.images[i];
      m.ref=saved?.media.find(p=>p.ref && p.hash===m.hash)?.ref ||
            saved?.stage?.media.find(p=>p.ref && p.hash===m.hash)?.ref;
    });
  }
  async function onlineBook(args, ticket=generation) {
    const known=new Map();
    const matches=e=>e.source===args.source||e.id===args.id||args.editions?.some(a=>a.id===e.id)||
      e.routes?.some(a=>a.id===args.id);
    // An authorized folder and a star can refer to one exact edition with
    // different route ids. Send only opaque, edition-scoped body fingerprints.
    const ordered=Object.values(index?.entries||{}).filter(e=>!e.heldForCheck).sort(
      (a,b)=>Number(!!matches(b))-Number(!!matches(a))||b.touched-a.touched);
    for(const e of ordered){
      if(known.size>=8)break;
      for(const part of [e,e.stage]){
        if(part?.ref&&known.size<8)known.set(part.body,part);
      }
    }
    if(!isCurrent(ticket)||!online)return null;
    const body={id:args.id,version:args.version,knownBlocks:[...known.keys()].slice(0,8)};
    if(args.inkEpoch)body.inkEpoch=args.inkEpoch;
    if(args.inkEntry)body.inkEntry=args.inkEntry;
    let data=await post('book',body);
    if(!isCurrent(ticket)||!data?.book?.offline)return data;
    if(!data.book.blocks){
      try{data.book.blocks=await readBlocks(known.get(data.book.offline.body))}
      catch{
        if(!isCurrent(ticket)||!online)return null;
        data=await post('book',{...body,knownBlocks:[]});
        if(!isCurrent(ticket)||!data?.book?.offline)return data;
      }
    }
    if(!isCurrent(ticket))return null;
    const b=data.book;
    if(!Array.isArray(b.blocks)||b.media.length!==b.offline.images.length||
       (textKind(b)&&b.blocks.length!==b.count))throw Error('incomplete');
    connectMedia(b);
    return data;
  }
  async function open(args,item) {
    if(!accepted())return post('book',args);
    const ticket=generation;
    const row=entryFor(item);
    // A starred link can select an older Chinese translation based on its
    // annotations. Let the host select it before reusing any blocks.
    if(readable(row)&&(local||!args.inkEntry&&(!textKind(row)||row.pictureFormat))){
      try{
        const answer=await fromDisk(row);
        if(isCurrent(ticket)&&same(entryFor(item),row))return answer;
        return null;
      } catch { if(local)return {error:'missing'} }
    }
    if(local)return {error:'offline'};
    try{return await onlineBook({...args,editions:item.editions},ticket)}
    catch(e){report(e);return null}
  }
  function asUrl(raw) {
    return new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result);
      reader.onerror=()=>reject(reader.error);
      reader.readAsDataURL(new Blob([raw],{type:'image/jpeg'}));
    });
  }
  async function picture(m,signal) {
    let raw;
    if(m.ref&&accepted()){
      try {
        const value=await read(m.ref);
        raw=await unpack(head.key,m.ref,value);
        if(await hash(raw)!==m.hash)throw Error('image');
      } catch { raw=null; }
    }
    if(!raw){
      if(!online||!m.url||!/^\/media\/[0-9a-f]{32}$/.test(m.url))throw Error('missing');
      const abort=new AbortController(), stop=()=>abort.abort();
      const timeout=setTimeout(stop,18000);
      signal?.addEventListener('abort',stop,{once:true});
      try{
        const res=await fetch(m.url,{cache:'no-store',credentials:'same-origin',redirect:'error',signal:abort.signal});
        if(!res.ok||res.headers.get('content-type')!=='image/jpeg')throw Error('media');
        raw=await res.arrayBuffer();
        if(!raw.byteLength||raw.byteLength>6*1024*1024||await hash(raw)!==m.hash)throw Error('image');
      }finally{clearTimeout(timeout);signal?.removeEventListener('abort',stop)}
    }
    const src=await asUrl(raw);
    const image=new Image();
    image.src=src;
    await image.decode();
    if(!image.naturalWidth)throw Error('image');
    return {src,raw};
  }
  function loadMedia(m,signal) {
    if(!loaded.has(m)){
      const p=picture(m,signal);
      p.catch(()=>loaded.delete(m));
      loaded.set(m,p);
    }
    return loaded.get(m);
  }
  function draw(frame,m) {
    const item=book, pos=item.media.indexOf(m);
    const placeholder=el('span','localMissing',m.ref||m.url?'正在读取图片…':'配图未齐，连回书架后自动补齐');
    placeholder.dataset.picture=pos;
    frame.append(placeholder);
    loadMedia(m,session.signal).then(({src})=>{
      if(book!==item||!placeholder.isConnected)return;
      placeholder.replaceWith(image(src,m.caption||'配图'));
      if(!textKind(item)&&m.ref)loaded.delete(m);
    }).catch(()=>{placeholder.textContent='配图未齐，连回书架后自动补齐'});
  }
  function confirmPicture(row,pos,src) {
    if(!same(book,row))return;
    const placeholder=$('content').querySelector('[data-picture="'+pos+'"]');
    if(placeholder)placeholder.replaceWith(image(src,row.media[pos].caption||'配图'));
  }
  function remap(pending,blocks,next,unchanged) {
    const text=plainText(blocks);
    return pending.map(line=>{
      if(line.picture){
        // A text hash alone cannot confirm that a picture is unchanged.
        // Keep the encrypted local frame for review, never attach it by slot.
        const hits=next.pictures.filter(t=>t===line.picture);
        if(line.review||hits.length!==1||line.sent&&!unchanged)return {...line,review:true};
        return line;
      }
      if(unchanged)return line;
      const start=text.indexOf(line.quote);
      // A sent event is bound to its original body and may already have a
      // receipt. Never send it as a new action on a different version.
      if(line.sent||line.review||!line.unique||start<0||text.indexOf(line.quote,start+1)>=0)
        return {...line,review:true};
      return {...line,start,end:start+line.quote.length};
    });
  }
  function install(state,e,prior,blocks,remove) {
    if(prior){
      const unchanged=prior.body===e.body;
      e.pending=remap(prior.pending,blocks,e,unchanged);
      if(unchanged){
        e.lines=e.lines??prior.lines.filter(m=>!m.picture||e.pictures.includes(m.picture));
        for(const prop of ['position','moved','lastRev','nextPoint'])
          if(prop in prior)e[prop]=prior[prop];
      }
      if(e.nextPoint&&e.nextPoint.position>=e.count)delete e.nextPoint;
      if(e.position>=e.count)e.position=0;
    }
    const retained=new Set(collect(e));
    for(const ref of refs(prior))if(!retained.has(ref))remove.add(ref);
    e.lines=e.lines||[];
    state.entries[e.source]=e;
  }
  async function saveBook(b,underlines,manual=false,userOpen=true) {
    const source=sourceOf(b);
    if(!source||!accepted()||!online||(!textKind(b)&&!manual))return;
    if(jobs.has(source))return jobs.get(source).done;
    const control=new AbortController(), ticket=generation, fence=head.fence;
    let bodyStored;
    control.body=new Promise(resolve=>{bodyStored=resolve});
    jobs.set(source,control);renderStatus();
    const ready=()=>isCurrent(ticket)&&!control.signal.aborted&&online&&head?.fence===fence;
    const run=async()=>{
      const prev=index.entries[source];
      const blocks=b.blocks.map(({type,text})=>({type,text}));
      let existing=[prev,prev?.stage].find(r=>r?.body===b.offline.body);
      if(existing){
        try{await readBlocks(existing)}catch{existing=null}
      }
      const ref=existing?.ref||token();
      const raw=existing?null:encoder.encode(JSON.stringify(blocks));
      const value=raw&&await pack(head.key,ref,raw);
      const media=b.media.map((m,i)=>{
        const hash=b.offline.images[i];
        const saved=[...(prev?.media||[]),...(prev?.stage?.media||[])].find(p=>p.hash===hash&&p.ref);
        return {hash,ref:saved?.ref,size:saved?.size,after:m.after,page:m.page,caption:m.caption};
      });
      const next={id:b.id,source,version:b.version,kind:b.kind,title:b.title,count:b.count,
        label:b.label,summary:b.summary,starred:!!b.starred,body:b.offline.body,media,ref,
        pictureFormat:1,layout:readingLayout(b),formats:b.formats,pictures:index.epoch?slots(b,underlines):[],missingFigures:b.missingFigures,
        size:raw?.length||existing.size,manual,position:b.start||0,lines:index.epoch&&underlines?
          cleanLines(underlines.lines):null,pending:[],touched:userOpen?Date.now():prev?.touched||Date.now()};
      if(b.alternate)next.alternate={id:b.alternate.id,version:b.alternate.version,label:b.alternate.label};
      const staging=readable(prev)&&!same(prev,b)&&!full(next);
      if(!ready())throw outdated();
      await change((s,io)=>{
        const old=s.entries[source];
        if(!ready()||old?.version!==prev?.version)throw outdated();
        if(value)io.writes.push([ref,value]);
        if(staging){
          const used=new Set([...collect(old),...collect(next)]);
          for(const p of refs(old.stage))if(!used.has(p))io.remove.add(p);
          old.stage=next;
        }else install(s,next,old,blocks,io.remove);
      },{grow:raw?raw.byteLength+2048:0,protect:source,fence,signal:true});
      bodyStored();
      if(!ready())throw outdated();
      paused='';renderStatus();
      // Store full text before any pictures. Stream each decoded page into an
      // encrypted staging record, retaining the last complete edition until swap.
      let partial=false;
      for(let i=0;i<media.length;i++){
        if(!ready())throw outdated();
        if(media[i].ref)continue;
        let picture;
        try{picture=await loadMedia(b.media[i],control.signal)}
        catch{partial=true;if(manual)break;continue}
        if(!ready())throw outdated();
        const part=token(), encrypted=await pack(head.key,part,picture.raw);
        await change((s,io)=>{
          const old=s.entries[source], row=staging?old?.stage:old;
          if(!same(row,next)||!ready())throw outdated();
          if(row.media[i].ref)return false;
          Object.assign(row.media[i],{ref:part,size:picture.raw.byteLength});
          io.writes.push([part,encrypted]);
          if(staging&&full(row))install(s,row,old,blocks,io.remove);
        },{grow:encrypted.value.byteLength+512,protect:source,fence,signal:i===media.length-1});
        b.media[i].ref=part;
        confirmPicture(next,i,picture.src);
        loaded.delete(b.media[i]);
        renderStatus();
      }
      if(partial&&manual&&same(b,book))toast('保存未完成，连接恢复后继续');
      if(!partial&&manual&&userOpen)toast('已存到本机');
    };
    control.done=run().catch(report).finally(()=>{
      bodyStored();
      if(jobs.get(source)===control)jobs.delete(source);
      renderStatus();
    });
    return control.done;
  }
  function opened(data) {
    hold(sourceOf(data.book));
    if(!data.fromDisk && textKind(data.book))saveBook(data.book,data.underlines);
    renderStatus();
  }

  async function remember(item,event) {
    if(!event||!accepted()||!sourceOf(item))return;
    const captured=Date.now(), fence=head.fence;
    try{
      await change(s=>{
        const e=entryFor(item,s);
        if(!e)return false;
        e.position=event.position;e.nextPoint=event;
        e.moved=s.last=Math.max(captured,(s.last||0)+1);
        e.touched=captured;
      },{fence});
      if(local){progress=localPoint();showResume()}
    }catch(e){report(e)}
  }
  async function acknowledge(item,event,data) {
    if(!event||!data||data.error||!accepted()||!sourceOf(item))return;
    try{
      await change(s=>{
        const e=entryFor(item,s);
        if(!sameEvent(e?.nextPoint,event))return false;
        delete e.nextPoint;
        if(same(e,data.progress)){
          e.position=data.progress.position;e.lastRev=data.progress.rev;
        }
        s.counter=Math.max(s.counter,data.readingRev||0);
      });
      if(data.accepted===false)checkAt=0;
    }catch(e){report(e)}
  }
  function pending(item) {
    const e=entryFor(item);
    if(!accepted()||!e||!index.epoch||index.epoch!==ink.epoch)return [];
    return e.pending.filter(m=>!m.review).map(({start,end,event,sent,picture})=>
      ({start,end,mark:event,sent,picture,pending:true,saved:true}));
  }
  async function lines(item,result) {
    const row=entryFor(item);
    if(!accepted()||!online||!row||!result?.lines||!ink.epoch||index.epoch!==ink.epoch)return;
    const list=cleanLines(result.lines), epoch=ink.epoch;
    const pictures=slots(row,result);
    if(JSON.stringify(row.lines)===JSON.stringify(list)&&JSON.stringify(row.pictures||[])===JSON.stringify(pictures))return;
    try{
      await change(s=>{
        const e=entryFor(item,s);
        if(!e||s.epoch!==epoch)return false;
        e.lines=list;e.pictures=pictures;
      });
    }catch(e){report(e)}
  }
  async function addLine(item,action) {
    const epoch=ink.epoch, ticket=generation;
    if(!entryFor(item)&&jobs.has(sourceOf(item)))await jobs.get(sourceOf(item)).body;
    if(!isCurrent(ticket)||!epoch||!accepted())return;
    const {start,end,event,picture}=action, text=picture?'':plainText(item.blocks), quote=text.slice(start,end);
    try{
      const added=await change(s=>{
        const e=entryFor(item,s);
        if(!e||s.epoch!==epoch||!readable(e))throw Error('not committed');
        if(picture){
          if(e.pending.some(p=>!p.review&&p.picture===picture))return false;
          const i=e.pictures?.indexOf(picture), m=e.media[i];
          if(!m?.ref||item.media[i]?.hash!==m.hash)throw Error('missing');
          e.pending.push({event,picture,pin:{hash:m.hash,ref:m.ref,size:m.size}});
          return;
        }
        if(e.pending.some(p=>!p.review&&p.start===start&&p.end===end))return false;
        e.pending.push({event,start,end,quote,unique:text.indexOf(quote)===text.lastIndexOf(quote)});
      },{signal:true});
      if(!isCurrent(ticket)||!added)return;
      ink.repaint();
      if(live())sync();
    }catch(e){
      if(live()&&isCurrent(ticket)&&book===item&&epoch===ink.epoch&&e?.name!=='AbortError')return 'online';
      if(book===item){
        ink.failed(event);
        toast(picture?'图片标记未能存到本机，请连回书架后再试。':'划线未能存到本机，请保持页面打开，恢复连接后重试。');
      }
    }
  }
  async function unsend(item,event) {
    const p=entryFor(item)?.pending.find(i=>i.event===event);
    if(!p)return false;
    if(p.sent){toast(p.picture?'等待主机确认后，可点图取消':'等待主机确认后，可点线取消');return true}
    try{
      const ok=await change((s,{remove})=>{
        const row=entryFor(item,s);
        const line=row?.pending.find(i=>i.event===event);
        if(!line||line.sent)return false;
        row.pending=row.pending.filter(i=>i!==line);releasePin(row,line,remove);
      },{signal:true});
      ink.repaint();
      toast(ok?(p.picture?'已撤销图片标记':'已撤销本机划线'):'等待主机确认后可取消');
    }catch(e){report(e)}
    return true;
  }
  async function deliver(row,p,ticket) {
    if(!live()||!index.epoch||!isCurrent(ticket))return;
    const epoch=index.epoch;
    const args={id:row.id,version:row.version,epoch,continuity};
    if(p.sent){
      const receipt=await post('ink',{...args,op:'receipt',event:p.event});
      if(!receipt||receipt.error||!isCurrent(ticket))return;
      if(receipt.received){
        await settled(row,p,receipt,epoch);
        return;
      }
    }
    if(p.review||!live()||!isCurrent(ticket))return;
    const ready=await change(s=>{
      const current=entryFor(row,s)?.pending.find(i=>i.event===p.event);
      if(!current||current.review||s.epoch!==epoch)return false;
      current.sent=true;
    });
    if(!ready||!live()||!isCurrent(ticket))return;
    const operation=p.picture?{op:'picture',picture:p.picture}:{op:'create',start:p.start,end:p.end};
    const result=await post('ink',{...args,...operation,event:p.event});
    if(!result||!isCurrent(ticket))return;
    if(!result.error)await settled(row,p,result,epoch);
    else if(['selection','already','changed'].includes(result.error)){
      await change(s=>{
        const current=entryFor(row,s)?.pending.find(i=>i.event===p.event);
        if(!current||s.epoch!==epoch)return false;
        current.review=true;current.sent=false;
      });
      ink.repaint();
    }else if(result.error==='ink-denied'||result.error==='missing'){
      checkAt=0;schedule(0);
    }
  }
  async function settled(row,p,result,epoch) {
    const ok=await change((s,{remove})=>{
      const current=entryFor(row,s);
      if(!current||s.epoch!==epoch)return false;
      current.pending=current.pending.filter(i=>i.event!==p.event);
      current.lines=cleanLines(result.lines);
      current.pictures=slots(current,result);
      releasePin(current,p,remove);
    },{signal:true});
    if(ok&&same(book,row))ink.received(p.event,result);
  }
  async function disableInk() {
    if(!accepted()||!index.epoch)return;
    ink.ready('');
    const epoch=index.epoch;
    await change((s,{remove})=>{
      if(s.epoch!==epoch)return false;
      for(const e of Object.values(s.entries))forgetMarks(e,remove);
      s.epoch='';
    },{rotate:true});
    checkAt=0;
    if($('localSheet').open)manage();
  }
  async function reconcile(status,ticket) {
    const ids=Object.keys(index.entries), allowed={};
    for(let n=0;n<ids.length;n+=64){
      const reply=await post('offline',{continuity:status.continuity,sources:ids.slice(n,n+64)});
      if(!isCurrent(ticket)||!reply?.allowed||reply.revision!==status.revision)return false;
      Object.assign(allowed,reply.allowed);
    }
    if(!isCurrent(ticket))return false;
    const revoked=ids.filter(k=>!allowed[k]);
    if(revoked.includes(sourceOf(book)))closeBook();
    if(book?.offline){
      const routes=allowed[sourceOf(book)]||[];
      const route=routes.find(r=>r.id===book.id)||routes[0];
      book.onlineReplacement=route&&!same(route,book)?route:null;
    }
    const partial=!!status.offline.pending;
    const rotate=index.revision!==status.revision||index.epoch!==(status.ink||'')||
      ids.some(k=>!!index.entries[k]?.heldForCheck!==revoked.includes(k));
    const plans=[];
    await change((s,{erase,remove})=>{
      if(!isCurrent(ticket))throw outdated();
      if(s.epoch!==(status.ink||'')){
        for(const item of Object.values(s.entries))forgetMarks(item,remove);
        s.epoch=status.ink||'';
      }
      s.counter=Math.max(s.counter,status.readingRev||0);
      s.revision=status.revision;s.partial=partial;
      for(const source of ids){
        const item=s.entries[source];
        if(!item)continue;
        const choices=allowed[source];
        if(!choices?.length){
          // A still-restoring publication cannot certify a deletion. Hide
          // unconfirmed data until a complete permission snapshot arrives.
          if(partial)item.heldForCheck=true;else erase(source);
          continue;
        }
        delete item.heldForCheck;
        item.routes=choices.map(({id,version})=>({id,version}));
        const route=choices.find(a=>same(a,item))||choices.find(a=>a.id===item.id)||choices[0];
        if(!same(route,item)){
          plans.push({...route,source});
          continue;
        }
        if(!item.nextPoint&&route.rev&&route.rev>=(item.lastRev||0)){
          item.position=route.position;item.lastRev=route.rev;
          if(same(item,status.progress)&&item.lastRev===status.progress.rev&&item.lastRev>s.confirmed){
            item.moved=s.last=Math.max(s.last+1,Date.now());
            s.confirmed=item.lastRev;
          }
        }
        // Refresh presentation separately from the encrypted text. The body
        // fingerprint, scroll point, pending ink and media references survive.
        if(!full(item)||textKind(item)&&(!item.pictureFormat||route.typeset&&!item.layout||route.formatted&&!item.formats))
          plans.push({...route,source});
      }
    },{rotate});
    if(!isCurrent(ticket))return false;
    if($('localSheet').open)manage();
    checkAt=Date.now()+60000;
    return plans;
  }
  async function background(plans,ticket) {
    for(const route of plans){
      if(!isCurrent(ticket)||!live())return;
      const e=index.entries[route.source];
      if(!e||jobs.has(route.source))continue;
      try{
        const data=await onlineBook({...route,inkEpoch:index.epoch},ticket);
        if(data?.book&&sourceOf(data.book)===route.source&&live()&&isCurrent(ticket))
          await saveBook(data.book,data.underlines,e.manual,false);
      }catch(e){report(e)}
    }
    if(isCurrent(ticket))sync();
  }
  function sync() {
    if(!live()||syncing)return;
    const ticket=generation;
    const run=async()=>{
      const items=Object.values(index.entries).filter(waiting).sort((a,b)=>a.moved-b.moved);
      for(const row of items){
        if(!isCurrent(ticket)||!live())return;
        if(!findBook(row)||row.stage||row.heldForCheck)continue;
        const point=row.nextPoint;
        if(point&&!sameEvent(gesture,point)&&!sameEvent(writing?.event,point)){
          const data=await post('progress',{id:row.id,version:row.version,...point});
          if(!isCurrent(ticket)||!live())return;
          await acknowledge(row,point,data);
          if(data&&!data.error)updateProgress(data.progress);
        }
        for(const line of row.pending){
          if(!isCurrent(ticket)||!live())return;
          if(!line.review||line.sent)await deliver(row,line,ticket);
        }
      }
    };
    const job=run().catch(report).finally(()=>{
      if(syncing===job)syncing=null;
    });
    syncing=job;
  }

  function conceal() {
    $('localSheet').close();
    $('localList').replaceChildren();
    $('localInfo').textContent=$('localUsage').textContent='';
    $('localStatus').hidden=true;
    $('forgetNote').textContent='退出配对后，需在 Mac 上重新批准。';
    $('pairOptions').textContent='已配对';
    hold(null);
  }
  async function localView(restoreBook) {
    if(!accepted()||suspended||document.hidden)return;
    const ticket=generation;
    local=true;online=false;lastStatus=null;
    sharedReading=true;readingRev=Math.max(readingRev,index.counter);
    revision=index.revision||'offline';
    continuity='offline';
    progress=localPoint();starShelf=false;directoryTab=false;
    $('bookTabs').hidden=true;
    $('device').textContent='本机书架';
    $('pairOptions').textContent='离线阅读';
    $('pairOptions').hidden=false;
    $('registerKey').hidden=$('addKey').hidden=true;
    $('lockNow').hidden=!index.passkey;
    $('keyNote').textContent='本机可继续阅读、划线和标图。想法和跨设备同步需要连回书架。';
    $('gate').hidden=$('pairedTip').hidden=$('pending').hidden=true;
    $('library').hidden=false;
    if(restoreBook)$('search').value='';
    await list($('search').value.trim());
    if(!isCurrent(ticket)||!local)return;
    ink.authorize(index.epoch);
    if(restoreBook&&restore&&findBook(restore)){
      await openBook(restore,{start:restore.position});
    }else if(book&&entryFor(book)){
      ink.open(cachedLines(entryFor(book)));
    }
    renderStatus();
  }
  async function boot() {
    await started;
    if(suspended||document.hidden||!db||unavailable)return;
    const h=await read(SLOT);
    head=h;index=h?.state==='open'?await decode(h):null;
    if(head?.state==='logout'||head?.state==='lock'||head?.state==='locked'){
      waitingGate(head.state);
      return;
    }
    if(accepted()){
      ensureShell();
      await localView(true);
    }
  }
  function waitingGate(state) {
    gate(state==='logout'?'offline':'locked');
    if(state==='logout'){
      $('gateTitle').textContent='已清空本机副本';
      $('hint').textContent='主机尚未确认退出。连回书架后会自动完成。';
    }else $('hint').textContent='本机已锁定。请连接书架后验证身份。';
  }
  // Count and erase under one lock. A second tab can have queued a line
  // since the dialog opened, even when its broadcast has not arrived yet.
  async function leave() {
    const fence=head?.fence;
    try{
      return await mutex(async()=>{
        const h=await read(SLOT);
        if(h?.state!=='open'||h.fence!==fence)throw outdated();
        const count=countPending(await decode(h));
        if(!accepted()||head.fence!==fence||suspended)return false;
        if(count&&!confirm('退出会清空本机副本和 '+count+' 条尚未送达或待核对的标注。确认退出？'))return false;
        invalidate();local=false;seal('checking');
        await replaceState(h,'logout',null,true);
        channel.postMessage('verify');
        return true;
      });
    }catch(e){
      report(e);
      if(!suspended)schedule(1000);
      return false;
    }
  }
  async function stop(state,fence) {
    await started;
    invalidate();local=false;
    if(!db)return;
    const preserve=state==='locked'||state==='lock';
    await mutex(async()=>{
      const h=await read(SLOT);
      if(h?.state===state||fence&&h?.fence!==fence)return;
      if((h?.state==='logout'||h?.state==='lock'&&!fence)&&state==='locked')return;
      const old=preserve&&h?.key?await decode(h):null;
      await replaceState(h,state,old,!old);
      index=null;
      channel.postMessage('verify');
    });
  }
  async function beforeStatus() {
    await started;
    if(!db||unavailable)return true;
    const h=await read(SLOT);
    if(h?.state!=='lock'&&h?.state!=='logout')return true;
    if(h.state==='lock'){
      // A cold launch has no transient session cookie yet. Resume only to
      // deliver the lock command, with no access to the reader in between.
      const status=await post('status');
      if(!status?.state){waitingGate('lock');schedule(4500);return false}
      if(status.state==='locked'){await stop('locked',h.fence);return true}
      const saved=h.key?await decode(h):null;
      if(status.state!=='ready'||status.offline?.scope!==saved?.scope){
        await stop('revoked',h.fence);return true;
      }
    }
    const result=await post(h.state);
    if(!result?.ok){waitingGate(h.state);schedule(4500);return false}
    await stop(h.state==='lock'?'locked':'revoked',h.fence);
    return true;
  }
  async function reject(state) {
    if(!db)return;
    if(['locked','paused','checking'].includes(state))return stop('locked');
    if(!head?.key)return;
    return stop('revoked');
  }
  async function checkWithdrawal() {
    // If the phone itself has been removed the reader socket closes before
    // HTTP. A separate, signed negative receipt can only tell this profile to
    // erase data. An offline host or expired network lease never implies this.
    const h=head, ticket=generation;
    if(!h?.key||!navigator.onLine||!isCurrent(ticket))return;
    const info=await decode(h);
    if(!info?.notice||!isCurrent(ticket))return;
    const request=new AbortController(), timeout=setTimeout(()=>request.abort(),3500);
    try{
      const res=await fetch('/offline-withdrawal',{method:'POST',mode:'same-origin',
        credentials:'omit',redirect:'error',cache:'no-store',referrerPolicy:'no-referrer',
        headers:{'X-QY-Notice':info.scope+info.notice},signal:request.signal});
      if(res.status!==410||res.headers.get('X-QY-Withdrawn')!=='1'||!isCurrent(ticket)||
         (await read(SLOT))?.fence!==h.fence)return;
      seal('revoked');await stop('revoked',h.fence);
    }catch{}finally{clearTimeout(timeout)}
  }
  async function lost(statusFailed=false) {
    if(suspended||document.hidden)return;
    if(statusFailed)checkWithdrawal().catch(()=>{});
    if(head?.state==='lock'||head?.state==='logout'||head?.state==='locked'){
      waitingGate(head.state);schedule(5000);return;
    }
    const delay=Math.min(60000,3500*2**Math.min(retried++,5));
    if(!accepted()){
      seal('offline',true);schedule(delay);return;
    }
    if(!local||$('library').hidden){
      invalidate();
      if(book&&!entryFor(book))closeBook();
      ink.seal(true);
      session.abort();
      session=new AbortController();
      await localView(false);
    }
    schedule(delay);
  }
  let queuedPlans=[];
  async function authorize(data) {
    // Some browsers can open IDB but cannot clone a CryptoKey, or reject
    // even the first write. Leave ordinary reading and online ink usable.
    try{return await acceptStatus(data)}
    catch(e){
      verifying=false;
      if(e?.name==='AbortError'||head?.key||suspended)throw e;
      unavailable='本机无法保存离线副本，仍可在线阅读。';
      index=null;local=false;online=true;
      return true;
    }
  }
  async function acceptStatus(data) {
    await started;
    if(!db||unavailable)return true;
    const identity=data.offline;
    if(!identity){
      if(head?.key){seal('checking');await stop('revoked')}
      return true;
    }
    const previous=local;
    const ticket=generation;
    // The controller deliberately publishes a temporary empty header during
    // source checks at startup. This is not a successful reconciliation.
    if(identity.pending&&!identity.published){
      if(accepted()&&index.epoch&&identity.writer!==index.epoch)await disableInk();
      if(index?.scope&&index.scope!==identity.scope){seal('checking');await stop('revoked')}
      if(accepted()&&!local)await localView(false);
      else if(!accepted())$('hint').textContent='主机正在核对书架，稍后自动恢复。';
      return false;
    }
    if(!index||index.scope!==identity.scope||head?.state!=='open'){
      await mutex(async()=>{
        const h=await read(SLOT);
        if(h?.state==='logout'||h?.state==='lock')throw outdated();
        const prior=h?.key?await decode(h):null;
        if(!isCurrent(ticket))throw outdated();
        if(h?.state==='open'&&prior?.scope===identity.scope){head=h;index=prior;return}
        const reset=!prior||prior.scope!==identity.scope;
        if(reset&&prior)seal('checking');
        const info=reset?blank(identity.scope,identity.default===true):prior;
        info.notice=identity.notice;
        await replaceState(h,'open',info,reset);
        channel.postMessage('verify');
      });
    }
    retried=0;lastStatus=data;
    if(!accepted()){local=false;online=true;return true}
    if(!shell)ensureShell();
    const changed=index.revision!==data.revision||index.epoch!==(data.ink||'')||
      !!index.partial!==!!identity.pending;
    if(index.epoch&&index.epoch!==(data.ink||''))await disableInk();
    if(changed||!online||checkAt<=Date.now()||index.counter<data.readingRev){
      verifying=true;
      const plans=await reconcile(data,ticket);
      if(!plans||!isCurrent(ticket)){verifying=false;return false}
      queuedPlans=plans;
    }
    if(index.passkey!==!!data.passkey)await change(s=>{s.passkey=!!data.passkey});
    if(!isCurrent(ticket))return false;
    online=true;local=false;verifying=false;
    $('pairOptions').textContent='已配对';
    if(previous){
      // Preserve the active DOM and scroll while returning to the online shelf.
      continuity=data.continuity;progress=data.progress;
      starShelf=!!data.stars;
      directoryTab=!!(book&&!book.starred&&starShelf);
      $('bookTabs').hidden=!starShelf;
      $('device').textContent=data.device||'';
      revision=data.revision;
      const query=$('search').value.trim();
      const snapshot=await post('library',{q:''});
      if(!snapshot?.books||!isCurrent(ticket))return false;
      shelf=snapshot.books;
      await list(query,snapshot);
      if(!isCurrent(ticket)||!online)return false;
      if(book&&!findBook(book)){
        ink.close(true);
        $('save').disabled=true;
        if(book.onlineReplacement&&findBook(book.onlineReplacement)){
          book.alternate={...book.onlineReplacement,label:'阅读新版'};
          showAlternate();
        }
      }
      if(book&&findBook(book))ink.open(cachedLines(entryFor(book)));
    }
    return true;
  }
  function checked() {
    if(!live())return;
    const plans=queuedPlans;queuedPlans=[];
    if(plans.length)background(plans,generation).catch(report);
    else sync();
    if(Object.values(index.entries).some(e=>!full(e)||e.stage))checkAt=Math.min(checkAt,Date.now()+4500);
  }
  function protectedRow(e) {
    return !!(waiting(e)||held===e.source);
  }
  function manage() {
    const all=Object.values(index?.entries||{});
    const entries=all.filter(e=>!e.heldForCheck).sort((a,b)=>b.touched-a.touched);
    const total=all.reduce((sum,e)=>sum+bytes(e)+(e.stage?bytes(e.stage):0),0);
    const count=countPending();
    const images=all.reduce((n,e)=>n+e.pending.filter(p=>p.picture).length,0);
    const labels=[count>images?(count-images)+' 条划线':'',images?images+' 条图片标记':''].filter(Boolean);
    $('localUsage').textContent=formatSize(total)+' · '+entries.filter(readable).length+' 份'+(count?' · '+labels.join('和')+'待送达或核对':'');
    $('localInfo').textContent=paused||unavailable||(!accepted()?'开启后，打开的文章和配图将保留在这台浏览器。':
      (!shell?'正在确认离线入口，请保持连接。':'打开文章即存全文和配图，PDF 和图集可单独保存。'));
    $('localEnable').hidden=!!unavailable||accepted()||!lastStatus?.offline;
    $('localClear').hidden=!entries.some(e=>!protectedRow(e)&&!e.manual);
    const parent=$('localList');
    parent.replaceChildren();
    for(const e of entries){
      const row=el('div','localRow');
      const copy=el('div');
      const status=statusOf(e)||'保存未完成';
      copy.append(el('strong','',e.title),el('small','',status+' · '+formatSize(bytes(e))+(e.manual?' · 手动保存':'')));
      const button=el('button','',waiting(e)?'待同步':e.source===held?'在读':'清理');
      button.disabled=protectedRow(e);
      button.onclick=()=>clean(e.source);
      row.append(copy,button);
      for(const line of e.pending.filter(p=>p.review)){
        if(line.picture){
          row.append(el('p','review','配图已变化，原标记留在本机待核对，未自动提交。'));
          if(line.pin){
            const preview=el('img','reviewImage'), ticket=generation, grant=index.epoch;
            preview.alt='本机待核对的配图';
            row.append(preview);
            picture(line.pin).then(({src})=>{
              if(preview.isConnected&&isCurrent(ticket)&&index?.epoch===grant&&grant)preview.src=src;
            }).catch(()=>preview.remove());
          }
        }else row.append(el('p','review','原句位置待核对，未自动提交。\n'+line.quote));
        const discard=el('button','',line.picture?'不再保留这条本机图片标记':'不再保留这条待核对划线');
        discard.onclick=async()=>{
          if(!confirm('仅移除这条本机待核对记录？'))return;
          await change((s,{remove})=>{
            const row=s.entries[e.source];
            if(row){
              row.pending=row.pending.filter(p=>!p.review||p.event!==line.event);
              releasePin(row,line,remove);
            }
          },{signal:true});
          manage();
        };
        row.append(discard);
      }
      parent.append(row);
    }
    if(!$('localSheet').open)$('localSheet').showModal();
  }
  async function clean(source) {
    await change(async(s,io)=>{
      const active = navigator.locks.query ? (await navigator.locks.query()).held : [];
      for(const e of Object.values(s.entries)){
        if(protectedRow(e)||active.some(l=>l.name==='qy-open-'+e.source)||(source?e.source!==source:e.manual))continue;
        jobs.get(e.source)?.abort();io.erase(e.source);
      }
    },{signal:true});
    paused='';renderStatus();manage();
    if(local)list($('search').value.trim());
  }
  $('localClear').onclick=()=>clean().catch(report);
  $('localManage').onclick=manage;
  $('localDone').onclick=()=>$('localSheet').close();
  $('localSheet').onclose=()=>{
    if($('localSheet').open)return;
    $('localList').replaceChildren();
    $('localUsage').textContent=$('localInfo').textContent='';
  };
  $('localStatus').onclick=async()=>{
    if(!book)return;
    if(!textKind(book)&&!readable(entryFor(book))&&online){
      if(!jobs.has(sourceOf(book)))await saveBook(book,null,true);
    }else manage();
  };
  $('localEnable').onclick=async()=>{
    if(!lastStatus||!db||!online)return;
    try{
      await mutex(async()=>{
        const h=await read(SLOT);
        if(h?.state!=='open'||head.fence!==h.fence)throw outdated();
        const data=await decode(h);
        data.enabled=true;
        await replaceState(h,'open',data);
        channel.postMessage('verify');
      });
      await ensureShell();checkAt=0;
      await check();
      if(book&&!sourceOf(book))await openBook(book,{start:position});
      manage();
    }catch(e){report(e)}
  };
  return {boot,open,opened,draw,library,remember,acknowledge,pending,lines,addLine,unsend,leave,stop,lost,reject,
    beforeStatus,authorize,checked,conceal,entryFor,invalidate,renderStatus,disableInk,
    labelFor:item=>accepted()?statusOf(entryFor(item)):'',
    close:()=>hold(null), get active(){return accepted()}, get local(){return local},
    get online(){return online}, get ready(){return durable()}, get count(){return countPending()},
    get sending(){return !!syncing}};
}
