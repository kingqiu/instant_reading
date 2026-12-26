/* A selection always belongs to one rendered version. Neither selecting nor
   opening the composer writes anything. The server decides the record path. */
const Quick=(()=>{
 'use strict';
 const panes=new Map(),reselect=new WeakMap(),pair=$('parallel');
 const bar=document.createElement('div'),saved=document.createElement('div'),editor=document.createElement('dialog');
 bar.id='quickBar';bar.hidden=true;bar.setAttribute('role','toolbar');bar.setAttribute('aria-label','选中文字');
 saved.id='quickSaved';saved.hidden=true;saved.setAttribute('role','status');
 editor.id='quickEditor';editor.setAttribute('aria-labelledby','quickHeading');
 document.body.append(bar,saved,editor);
 let selected=null,serial=0,busy=false,draft=null,expiry,undoing=false;
 const pending=()=>Pictures.pending()||busy||undoing||!!(editor.open&&$('quickIdea')?.value.trim());
 const host=()=>pair.open?pair:document.body;
 const current=c=>panes.get(c.slot)===c&&c.root?.isConnected&&(!c.frame||c.frame.isConnected);
 function dismiss(){
  ++serial;bar.hidden=true;selected=null
 }
 function detach(slot){
  const c=panes.get(slot);
  if(!c)return;
  if(selected?.c===c)dismiss();
  c.abort.abort();panes.delete(slot)
 }
 function detachPair(i){
  if(i===undefined){detach(0);detach(1);if(!saved.hidden)document.body.append(saved)}
  else detach(i)
 }
 function notify(text,result=null){
  clearTimeout(expiry);host().append(saved);
  saved.textContent=text;saved.hidden=false;
  if(result?.undo){
   const b=document.createElement('button');b.textContent='撤销';
   b.onclick=async()=>{
    if(undoing||busy)return;
    undoing=true;b.disabled=true;clearTimeout(expiry);
    try{
     await api('capture-undo',{undo:result.undo});
     notify('已撤销这条标注');await refresh(result.item.source)
    }catch(e){notify(e.message)}finally{undoing=false}
   };
   saved.append(b)
  }
  expiry=setTimeout(()=>{saved.hidden=true},result?.undo?10000:4300)
 }
 // Only adjust the reader's own fallback rule. Author styles stay in the body.
 function fitPagePadding(doc,signal){
  const rules=doc.head.querySelector('style')?.sheet?.cssRules;
  const style=Array.from(rules||[]).find(r=>r.selectorText==='body')?.style;
  if(!style?.padding)return;
  const original=style.padding,root=doc.documentElement;
  function fit(){
   if(!root.clientWidth)return;
   if(style.padding!==original)style.padding=original;
   if(root.scrollWidth<=root.clientWidth)return;
   style.paddingLeft=style.paddingRight='0px';
   // Keep the normal gutter when the source itself needs horizontal scrolling.
   if(root.scrollWidth>root.clientWidth)style.padding=original
  }
  fit();
  doc.defaultView.addEventListener('resize',fit,{signal})
 }
 // These controls belong to the reader. No author script runs in the preview.
 function bindSlides(root,signal){
  const pages=Array.from(root.querySelectorAll(':scope > article'));
  if(!pages.length)return;
  const owner=root.ownerDocument;
  function go(index){
   const page=pages[index];
   if(!page)return;
   owner.scrollingElement.scrollTop+=page.getBoundingClientRect().top;
   page.focus({preventScroll:true})
  }
  root.addEventListener('click',e=>{
   const link=e.target.closest('nav a');
   const match=link?.getAttribute('href')?.match(/^#slide-(\d+)$/);
   if(!match)return;
   e.preventDefault();go(Number(match[1])-1)
  },{signal});
  owner.addEventListener('keydown',e=>{
   if(e.defaultPrevented||e.ctrlKey||e.altKey||e.metaKey||e.shiftKey)return;
   if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight')return;
   const index=pages.findLastIndex(page=>page.getBoundingClientRect().top<=owner.documentElement.clientHeight/3);
   e.preventDefault();go(index+(e.key==='ArrowRight'?1:-1))
  },{signal})
 }
 // Keep short measurements together without substituting any characters.
 // This runs after search/ink so text offsets, copying and stored quotes stay exact.
 function prepareTables(root,frame){
  const numeric=/^[+−-]?[¥$€£]?\s*\d[\d,.，\u202f ]*(?:%|％|‰|℃|°C|[A-Za-z]{1,4}|[万亿元次人毫秒分钟小时千克米张个件笔]{1,3})?$/;
  for(const t of root.querySelectorAll('table')){
   // Preserve the original cells and all text nodes for selection mapping.
   const rows=Array.from(t.rows);
   if(!t.querySelector('[rowspan],[colspan]') && rows.length>1){
    const cols=Array.from(t.rows[0].cells,()=>({seen:false,valid:true}));
    for(const row of rows){
     if(row.cells.length!==cols.length){cols.length=0;break}
     for(const td of row.cells){
      const col=cols[td.cellIndex],value=td.textContent.trim();
      if(td.hasAttribute('align'))col.valid=false;
      if(td.tagName==='TH'||!value||/^[-—–]$/.test(value))continue;
      col.seen=true;
      if(value.length>48||!numeric.test(value))col.valid=false;
     }
    }
    for(const row of rows)for(const td of row.cells){
     const col=cols[td.cellIndex];
     if(col?.valid&&col.seen)td.classList.add('reading-number')
    }
   }
   if(frame&&!t.parentElement.classList.contains('reading-table')){
    const scroller=root.ownerDocument.createElement('div');
    scroller.className='reading-table';
    t.replaceWith(scroller);scroller.append(t)
   }
  }
 }
 function keepMeasures(root) {
   const doc=root.ownerDocument, walker=doc.createTreeWalker(root,NodeFilter.SHOW_TEXT);
   const measure=/\d{1,6}(?:[.,]\d{1,3})?[ \u00a0\u202f]?(?:[KMGT]i?B(?:\/s)?|[kMG]?Hz|ms|kg|km|mm|cm|mL|[km]?W|[km]?g|[km]?m|s|h|毫秒|秒|分钟|小时|公里|厘米|毫米|千米|米|千克|公斤|[%℃]|°C)(?![a-zA-Z0-9_])/g;
   const nodes=[];
   for(let n; (n=walker.nextNode());) if(/\d/.test(n.data) && !n.parentElement.closest('.reading-unit,svg,code,kbd,script,style,a,details,textarea,button,pre:not(.plainMarks > pre)')) nodes.push(n);
   for(const n of nodes) {
     const frag=doc.createDocumentFragment();
     let start=0;
     for(const m of n.data.matchAll(measure)) {
       if(m.index && /[a-zA-Z0-9_./]/.test(n.data[m.index-1]))continue;
       const span=doc.createElement('span');
       span.className='reading-unit'; span.textContent=m[0];
       frag.append(n.data.slice(start,m.index),span);
       start=m.index+m[0].length;
     }
     if(start) {frag.append(n.data.slice(start)); n.replaceWith(frag)}
   }
 }
 function attach(root,doc,plain=false,slot='main',frame=null,originalView=null){
  detach(slot);
  if(!doc.rev||!['md','html'].includes(doc.kind))return;
  const c={root,doc,slot,frame,plain,originalView,abort:new AbortController(),generation:0};
  if(plain)root.classList.add('plainMarks');
  if(!frame || plain || root.ownerDocument.defaultView.getComputedStyle(root).getPropertyValue('--qy-article').trim()==='1'){
   if(!plain)prepareTables(root,frame);
   keepMeasures(root)
  }
  panes.set(slot,c);
  const owner=root.ownerDocument,signal=c.abort.signal;
  if(frame){
   if(!plain)fitPagePadding(owner,signal);
   if(!plain&&!doc.minutes&&root.hasAttribute('data-qy-deck'))bindSlides(root,signal);
   const css=owner.createElement('style');
   css.textContent=Array.from(document.styleSheets).flatMap(sheet=>Array.from(sheet.cssRules))
    .filter(r=>r.selectorText?.startsWith('#body .mine')||r.selectorText==='#body mark .mineQuote')
    .map(r=>r.cssText.replaceAll('#body','body').replaceAll('var(--acc)','#17614e')).join('\n');
   owner.head.append(css)
  }
  if(!doc.path.toLowerCase().startsWith('learning/reading-notes/')){
   let timer;
   const schedule=delay=>{
    clearTimeout(timer);
    timer=setTimeout(()=>{if(current(c))inspect(c)},delay)
   };
   owner.addEventListener('selectionchange',()=>schedule(160),{signal});
   root.addEventListener('mouseup',()=>schedule(10),{signal});
   root.addEventListener('keyup',e=>{if(e.shiftKey)schedule(10)},{signal});
   if(frame){
    // In WebKit script-disabled HTML frames can expose a live selection
    // to the parent while suppressing selectionchange and mouseup. Check
    // endpoints only, in the focused preview. Never enable page scripts.
    if(!Pictures.allowsListeners(owner)){
     let last=[];
     const monitor=setInterval(()=>{
      if(document.hidden || document.activeElement!==frame || !current(c))return;
      const sel=owner.getSelection();
      const now=sel&&!sel.isCollapsed?[sel.anchorNode,sel.anchorOffset,sel.focusNode,sel.focusOffset]:[];
      if(now.length===last.length && now.every((v,i)=>v===last[i]))return;
      last=now;
      schedule(150)
     },180);
     signal.addEventListener('abort',()=>clearInterval(monitor),{once:true})
    }
    owner.addEventListener('keydown',e=>{if(e.key==='Escape')dismiss()},{signal});
    owner.addEventListener('scroll',()=>{if(selected?.c===c&&!movingHeader)dismiss()},{capture:true,signal});
    owner.addEventListener('pointerdown',dismiss,{signal})
   }
   signal.addEventListener('abort',()=>clearTimeout(timer));
  }
  Pictures.attach(c);
  if(slot!=='main')loadSide(c);
  else if(frame&&doc===note)return paint(c,marks).catch(()=>notify('标注暂时无法定位，请重新打开。'))
 }
 // The plain preview is a single pre. Keep its line breaks and search marker,
 // but give each line a host so the thought appears next to the quotation.
 function splitLines(pre){
  if(!pre)return;
  const doc=pre.ownerDocument,fragment=doc.createDocumentFragment();
  function line(){
   const span=doc.createElement('span');
   span.dataset.quickLine='';fragment.append(span);return span
  }
  let row=line();
  for(const node of pre.childNodes){
   const parts=node.textContent.split('\n');
   parts.forEach((part,i)=>{
    if(i){fragment.append('\n');row=line()}
    if(node.nodeType===3)row.append(part);
    else{
     const mark=node.cloneNode(false);
     if(i)mark.removeAttribute('id');
     mark.textContent=part;row.append(mark)
    }
   })
  }
  pre.replaceChildren(fragment)
 }
 function frame(box,doc,plain,hit,slot='main',editMinutes=false){
  const el=document.createElement('iframe');
  el.title=slot==='main'?'HTML 阅读':'HTML 原版';el.referrerPolicy='no-referrer';
  el.setAttribute('sandbox','allow-same-origin');
  let mounted;
  const ready=new Promise(resolve=>{mounted=resolve});
  el.onload=()=>{
   if(!el.isConnected||slot==='main'&&doc!==note)return mounted();
   const body=el.contentDocument?.body;
   if(!body||el.contentDocument.contentType!=='text/html'){
    box.textContent='网页读取失败或版本已变化，请重新打开。';return mounted()
   }
   if(doc.minutes&&!plain)MinutesView.setup(el.contentDocument,slot==='main'&&!editMinutes?doc:null);
   if(editMinutes)return mounted(el.contentDocument);
   if(plain)splitLines(body.querySelector(':scope > pre'));
   mounted(attach(body,doc,plain,slot,el))
  };
  el.src=media(doc.path,{select:'1',rev:doc.rev,text:plain?'1':'0',hit})+(hit?'#match':'');
  box.replaceChildren(el);return ready
 }
 async function canonical(c){
  if(!c.plain)return null;
  if(!c.original)c.original=fetch(media(c.doc.path,{rev:c.doc.rev,text:'0'}),{cache:'no-store'})
   .then(async r=>{
    if(!r.ok)throw Error('网页已变化，请重新打开后核对。');
    return new DOMParser().parseFromString(await r.text(),'text/html').body
   });
  return c.original
 }
 async function paint(c,items){
  const id=++c.generation;
  const matching=items.filter(m=>m.source===c.doc.path&&m.sourceRev===c.doc.rev);
  const own=matching.filter(m=>!m.picture);
  if(own.length)await SelectionMap.prepare(c.root,await canonical(c));
  if(!current(c)||id!==c.generation)return;
  c.items=own;
  SelectionMap.paint(c.root,own,m=>{
   if(c.root.closest('.pairPicking'))return;
   dismiss();
   if(c.slot==='main')openMarks(m);
   else existing(m,c)
  });
  await Pictures.paint(c,matching,id)
 }
 async function paintMain(doc,items){
  const c=panes.get('main');
  if(c?.doc===doc)await paint(c,items)
 }
 async function loadSide(c){
  const generation=++c.generation;
  try{
   const result=await api('annotations',{path:c.doc.path});
   if(current(c)&&generation===c.generation)await paint(c,result.items)
  }catch(e){if(current(c))notify('标注暂时无法读取')}
 }
 async function refresh(path){
  const tasks=[];
  if(note&&['md','html'].includes(note.kind))tasks.push(fetchMarks(note));
  for(const c of panes.values())if(c.slot!=='main'&&c.doc.path===path)tasks.push(loadSide(c));
  await Promise.all(tasks);
  check(true)
 }
 function place(el,rect){
  const left=Math.max(8,Math.min(innerWidth-el.offsetWidth-8,rect.left+(rect.width-el.offsetWidth)/2));
  const top=rect.top>el.offsetHeight+16?rect.top-el.offsetHeight-9:rect.bottom+9;
  el.style.left=left+'px';el.style.top=Math.max(8,Math.min(innerHeight-el.offsetHeight-8,top))+'px'
 }
 function selectionRect(c,range){
  const offset=c.frame?.getBoundingClientRect()||{top:0,left:0};
  const rect=range.getClientRects()[0]||range.getBoundingClientRect();
  return {top:rect.top+offset.top,left:rect.left+offset.left,bottom:rect.bottom+offset.top,width:rect.width}
 }
 async function inspect(c){
  if(editing||busy||editor.open||drawer.open||c.root.closest('.pairPicking')||pair.open!==(c.slot!=='main'))return;
  const selection=c.root.ownerDocument.getSelection();
  if(!selection?.rangeCount||selection.isCollapsed||!c.root.contains(selection.anchorNode)||!c.root.contains(selection.focusNode)){
   if(selected?.c===c&&!bar.contains(document.activeElement))dismiss();
   return
  }
  const id=++serial;
  try{
   const original=await canonical(c);
   if(id!==serial||!current(c))return;
   const data=await SelectionMap.read(c.root,selection,c.doc.kind,original);
   if(id!==serial||!current(c)||!data)return;
   pin();
   const rect=selectionRect(c,data.range);
   const dupe=c.items?.find(m=>SelectionMap.same(c.root,m,data.range));
   const s={...data,c,rect,dupe,requestId:crypto.randomUUID()};
   const retry=!c.plain&&reselect.get(c.doc);
   selected=s;host().append(bar);
   bar.innerHTML=dupe?'<button type="button">查看已有标注</button>':
    retry?'<button type="button">带入草稿</button><button type="button">放弃草稿</button>':
    '<button type="button">'+ico('pen')+'划线</button><button type="button">写想法</button>';
   bar.hidden=false;place(bar,rect);
   bar.onmousedown=e=>e.preventDefault();
   bar.onclick=e=>{
    const button=e.target.closest('button');if(!button||selected!==s)return;
    dismiss();selection.removeAllRanges();
    if(dupe)return existing(dupe,c);
    if(retry){
     if(button===bar.lastElementChild){
      if(confirm('放弃原来的摘录草稿？'))reselect.delete(c.doc);
      return
     }
     reselect.delete(c.doc);
     composeQuick(s,retry.idea,'已换为原版选区，请核对引文和想法后再保存。');return
    }
    if(button===bar.lastElementChild||s.unlocated)composeQuick(s);
    else commit(s,'')
   };
   // Bind the file revisions to this selection, before a user spends time writing.
   if(!dupe)s.context=api('capture-context',{path:c.doc.path}).catch(error=>({error}))
  }catch(e){if(id===serial)notify(e.message)}
 }
 function existing(m,c){
  if(c.slot==='main'&&marks.some(x=>x.id===m.id&&x.path===m.path)){
   openMarks(marks.find(x=>x.id===m.id&&x.path===m.path));return
  }
  // A second modal keeps the comparison and both scroll positions intact.
  showSideMark(m)
 }
 function composeQuick(s,value='',warning='',ambiguous=null){
  draft=s;
  const c=s.c;
  const side=c.slot==='main'?'':c.slot===0?'原文 · ':'译文 · ';
  editor.innerHTML='<h2 id="quickHeading">写想法</h2><small></small><blockquote></blockquote>'+
   '<textarea id="quickIdea" aria-label="我的想法" rows="4" maxlength="8000" placeholder="写下想法，留空只划线"></textarea>'+
   '<p role="status"></p><div class="quickFoot"><button id="quickCancel">取消</button><button id="quickCopy">复制</button>'+
   (ambiguous?'<button id="quickReview">核对原标注</button>':s.unlocated?'<button id="quickOriginal">复制并回原版</button>':'')+
   '<button id="quickCommit" class="btn primary"></button></div>';
  editor.querySelector('small').textContent=side+c.doc.path;
  editor.querySelector('blockquote').textContent=s.quote;
  const input=$('quickIdea'),message=editor.querySelector('p');
  input.value=value;
  message.textContent=warning||(s.unlocated?'无法确定原网页位置。可复制引文和想法，回原版重选后带入草稿。也可仅存摘录，标为未定位。':'⌘ Enter 保存到阅读记录');
  const send=$('quickCommit');
  send.textContent=ambiguous?'另存一条':s.unlocated?'仅存摘录':'保存';
  if(ambiguous){
   message.textContent='旧标注无法确认位置。请核对，或明确另存一条。';
   const old=document.createElement('blockquote');
   old.textContent=ambiguous.time+'　'+ambiguous.quote+'\n'+(ambiguous.idea||'纯划线');
   old.hidden=true;message.after(old);
   $('quickReview').onclick=()=>{old.hidden=!old.hidden;place(editor,s.rect)}
  }
  if($('quickOriginal'))$('quickOriginal').onclick=async()=>{
   try{
    if(!current(c))throw Error();
    await navigator.clipboard.writeText([s.quote,input.value].filter(Boolean).join('\n\n'))
   }catch{message.textContent='无法复制，请先手动复制引文和想法。';return}
   if(!editor.open||draft!==s||!current(c))return;
   reselect.set(c.doc,{idea:input.value});
   editor.close();
   if(c.slot==='main'){htmlText=false;renderPage()}else c.originalView();
   notify('引文和想法已复制。重新选中原句后点「带入草稿」。')
  };
  $('quickCopy').onclick=async()=>{
   try{await navigator.clipboard.writeText([s.quote,input.value].filter(Boolean).join('\n\n'));message.textContent='已复制引文和想法'}
   catch{input.select();message.textContent='请按 ⌘ C 复制'}
  };
  $('quickCancel').onclick=()=>editor.requestClose?editor.requestClose():editor.dispatchEvent(new Event('cancel',{cancelable:true}))&&editor.close();
  send.onclick=()=>commit(s,input.value,!!ambiguous);
  input.onkeydown=e=>{
   if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)&&!e.isComposing&&!ambiguous&&!s.unlocated){e.preventDefault();send.click()}
  };
  if(!editor.open)editor.showModal();
  place(editor,s.rect);input.focus({preventScroll:true})
 }
 editor.oncancel=e=>{if(busy||$('quickIdea')?.value.trim()&&!confirm('放弃未保存的想法？'))e.preventDefault()};
 editor.onclose=()=>{if(!editor.open){draft=null;editor.replaceChildren()}};
 new ResizeObserver(()=>{if(editor.open&&draft)place(editor,draft.rect)}).observe(editor);
 async function commit(s,idea,force=false){
  if(busy||undoing)return;
  busy=true;
  if(editor.open)editor.querySelectorAll('button,textarea').forEach(b=>b.disabled=true);
  try{
   const ctx=await s.context;
   if(ctx.error)throw ctx.error;
   const {doc}=s.c;
   if(!current(s.c)||ctx.sourceRev!==doc.rev)throw Error('来源已变化，请复制草稿，重新打开后核对。');
   const result=await api('capture-save',{path:doc.path,recordPath:ctx.recordPath,recordRev:ctx.recordRev,sourceRev:doc.rev,
    quote:s.quote,idea,anchor:s.anchor,unlocated:s.unlocated,requestId:s.requestId,force});
   if(result.ambiguous){composeQuick(s,idea,'',result.item);return}
   if(result.duplicate){
    if(idea.trim()){composeQuick(s,idea,'同一处已有标注，未新增。请复制想法，再从原标注补充。');return}
    if(editor.open)editor.close();
    existing(result.item,s.c);return
   }
   if(editor.open)editor.close();
   const repeat=doc.kind==='md'&&s.anchor?.occurrences>1;
   notify((s.unlocated?'已存摘录 · 未定位':idea.trim()?'已保存划线和想法':'已划线')+(repeat?' · 重复原句，知见录可能定位到第一处':''),result);
   await refresh(doc.path).catch(()=>toast('保存成功。重新打开文章可查看最新标注。'))
  }catch(e){
   composeQuick(s,idea,e.message+' 已保留选区和草稿。')
  }finally{
   busy=false;
   editor.querySelectorAll('button,textarea').forEach(b=>b.disabled=false)
  }
 }
 // Changing header height may scroll the page without changing the selected passage.
 let movingHeader=false;
 function reposition(){
  if(!selected||selected.c.slot!=='main')return;
  movingHeader=true;
  requestAnimationFrame(()=>{
   movingHeader=false;
   if(!selected||!current(selected.c))return;
   selected.rect=selectionRect(selected.c,selected.range);
   place(bar,selected.rect)
  })
 }
 document.addEventListener('pointerdown',e=>{if(!bar.contains(e.target)&&!$('headerToggle').contains(e.target))dismiss()},true);
 document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!bar.hidden){e.preventDefault();e.stopPropagation();dismiss();return}
  if(editor.open&&e.key==='Escape')return
 },true);
 window.addEventListener('resize',dismiss);
 document.addEventListener('scroll',()=>{if(!bar.hidden&&!movingHeader)dismiss()},true);
 return {attach,frame,refresh,paintMain,notify,detachMain:()=>detach('main'),detachPair,pending,reposition}
})();
