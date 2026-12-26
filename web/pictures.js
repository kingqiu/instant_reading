/* A view owns its DOM references. Never infer a figure from a file name,
   use the image URL as a write capability, or touch a scripted iframe. */
const Pictures=(()=>{
 'use strict';
 const views=new Map(), panel=document.createElement('dialog');
 panel.id='pictureEditor';
 panel.setAttribute('aria-labelledby','figureHeading');
 document.body.append(panel);
 let active=null;
 const base=c=>({path:c.doc.path,sourceRev:c.doc.rev});
 const current=c=>!c.abort.signal.aborted&&c.root.isConnected&&(!c.frame||c.frame.isConnected);
 const pending=()=>!!(active&&(active.busy||$('figureThought')?.value.trim()));
 const src=m=>media('',{snapshot:m.picture.snapshot});
 const css=`
 .qyFigureTarget{cursor:zoom-in!important}
 .qyFigureTarget.qyFigureMarked{outline:2px solid #278563!important;outline-offset:3px!important}
 .qyFigureBadge{all:initial!important;position:absolute!important;pointer-events:none!important;z-index:3!important;
  font:600 12px/18px system-ui,sans-serif!important;color:#125a47!important;background:#def2e9!important;
  padding:1px 9px!important;border:1px solid #b5dbcb!important;border-radius:7px 7px 0 0!important;
  white-space:nowrap!important;box-sizing:border-box!important;transform:translate(-100%,-100%)!important}
 .qyFigureBadge[hidden]{display:none!important}
 `;
 function nodes(c){
  return [...c.root.querySelectorAll(c.frame?'img[data-qy-figure],svg[data-qy-figure]':'img.note-image')]
   .filter(n=>!n.closest('button,[data-rc-ui],.frontmatter,[hidden],svg svg'))
 }
 function associate(c,rows){
  const result=new Map(),all=nodes(c);
  if(c.frame){
   const byCoord=new Map(rows.map(r=>[r.coord,r]));
   for(const n of all){
    const row=byCoord.get(n.dataset.qyFigure);
    if(row)result.set(n,row)
   }
  }else{
   const norm=s=>{try{return decodeURIComponent(s).normalize('NFC')}catch{return s.normalize('NFC')}};
   const targets=new Map();
   for(const n of all){
    const name=norm(new URL(n.src,location.href).searchParams.get('target')||'');
    if(!targets.has(name))targets.set(name,[]);
    targets.get(name).push(n)
   }
   for(const [name,list] of targets){
    const hits=rows.filter(r=>r.target&&norm(r.target)===name);
    if(hits.length===list.length)list.forEach((n,i)=>result.set(n,hits[i]))
   }
  }
  return result
 }
 function schedule(c){
  if(!current(c)||c.badgeFrame)return;
  c.badgeFrame=requestAnimationFrame(()=>{
   c.badgeFrame=0;
   if(!current(c))return;
   for(const {node,badge} of c.labels){
    if(!node.isConnected){badge.hidden=true;continue}
    const rect=node.getBoundingClientRect();
    badge.hidden=!(rect.width&&rect.height);
    if(badge.hidden)continue;
    const parent=badge.offsetParent;
    const box=parent?.getBoundingClientRect();
    const body=!parent||parent===node.ownerDocument.body&&getComputedStyle(parent).position==='static';
    const win=c.root.ownerDocument.defaultView;
    const left=rect.right+(body?win.scrollX:parent.scrollLeft-box.left-parent.clientLeft);
    const top=rect.top+(body?win.scrollY:parent.scrollTop-box.top-parent.clientTop);
    badge.style.setProperty('left',Math.round(left+4)+'px','important');
    badge.style.setProperty('top',Math.round(top-4)+'px','important')
   }
  })
 }
 function clear(c){
  for(const {node,badge} of c.labels){
   node.classList.remove('qyFigureMarked');
   badge.remove()
  }
  c.labels=[]
 }
 function allowsListeners(doc){
  let receivesEvents=false;
  const probe=()=>{receivesEvents=true};
  doc.addEventListener('qy-event-probe',probe);
  doc.dispatchEvent(new Event('qy-event-probe'));
  doc.removeEventListener('qy-event-probe',probe);
  return receivesEvents
 }
 function attach(c){
  if(c.plain||c.doc.path.toLowerCase().startsWith('learning/reading-notes/'))return;
  const {root,abort:{signal}}=c, doc=root.ownerDocument;
  if(!nodes(c).length)return;
  // WebKit suppresses even parent-installed JS listeners in a sandbox
  // without scripts. Let native disclosure handle activation in that case,
  // observe only our own wrapper, and leave the page sandbox intact.
  const receivesEvents=!c.frame||allowsListeners(doc);
  c.labels=[];
  views.set(c.slot,c);
  const style=doc.createElement('style');
  style.textContent=css;doc.head.append(style);
  const update=()=>schedule(c), observer=new ResizeObserver(update);
  observer.observe(root);
  for(const n of nodes(c)){
   n.classList.add('qyFigureTarget');
   if(!n.closest('a[href]')){n.tabIndex=0;n.setAttribute('role','button')}
   if(!n.hasAttribute('aria-label'))n.setAttribute('aria-label',(n.getAttribute('alt')||'配图')+'，查看与标注');
   if(c.frame&&!receivesEvents){
    const wrap=doc.createElement('details'),summary=doc.createElement('summary');
    wrap.style.display=summary.style.display='contents';summary.style.listStyle='none';
    summary.setAttribute('aria-label',n.getAttribute('aria-label'));
    n.removeAttribute('tabindex');n.removeAttribute('role');
    n.before(wrap);wrap.append(summary);summary.append(n);
    const changes=new MutationObserver(()=>{
     if(!wrap.open)return;
     wrap.open=false;
     if(current(c)&&!active&&!n.closest('.pairPicking')&&(n.localName!=='img'||n.complete&&n.naturalWidth))open(c,n)
    });
    changes.observe(wrap,{attributes:true,attributeFilter:['open']});
    signal.addEventListener('abort',()=>changes.disconnect())
   }
   observer.observe(n)
  }
  doc.addEventListener('scroll',update,{signal,capture:true,passive:true});
  doc.defaultView.addEventListener('resize',update,{signal});
  root.addEventListener('load',update,{signal,capture:true});
  signal.addEventListener('abort',()=>{
   observer.disconnect();style.remove();clear(c);
   if(views.get(c.slot)===c)views.delete(c.slot)
  });
  function select(e){
   const n=e.target.closest?.(c.frame?'svg[data-qy-figure],img[data-qy-figure]':'img.note-image');
   if(!n||!current(c)||!root.contains(n)||n.closest('button,.pairPicking,[data-rc-ui]'))return;
   if(e.type==='keydown'&&(!['Enter',' '].includes(e.key)||e.repeat))return;
   if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
   e.preventDefault();e.stopImmediatePropagation();
   if(active||doc.getSelection()?.toString().trim())return;
   if(n.localName==='img'&&(!n.complete||!n.naturalWidth)){Quick.notify('图片还未加载完成');return}
   open(c,n)
  }
  root.addEventListener('click',select,{signal,capture:true});
  root.addEventListener('keydown',select,{signal,capture:true})
 }
 async function paint(c,items,serial){
  if(!c.labels)return;
  const images=items.filter(m=>m.picture&&m.safe);
  if(!images.length){clear(c);return}
  try{
   const data=await api('picture-list',{...base(c),locate:true});
   if(!current(c)||c.generation!==serial)return;
   clear(c);
   for(const [node,r] of associate(c,data.figures)){
    const hits=images.filter(m=>m.picture.picture===r.picture);
    if(hits.length!==1)continue;
    const item=hits[0],badge=c.root.ownerDocument.createElement('span');
    badge.dataset.rcUi='';badge.className='qyFigureBadge';
    badge.textContent=item.idea?'有想法':'已标记';
    node.classList.add('qyFigureMarked');
    c.root.append(badge);c.labels.push({node,badge,item})
   }
   schedule(c)
  }catch{if(current(c)&&c.generation===serial)clear(c)}
 }
 function find(m){
  const view=views.get('main');
  if(!view||view.doc.path!==m.source||!current(view))return;
  return view.labels.find(b=>b.item.id===m.id&&b.item.path===m.path)?.node
 }
 function jump(m){
  const el=find(m);
  if(!el)return false;
  el.scrollIntoView({block:'center',inline:'nearest'});
  el.animate?.([{outlineColor:'#c18717',outlineWidth:'5px'},{outlineColor:'#278563',outlineWidth:'2px'}],1100);
  return true
 }
 function thumb(m){
  return '<img class="qyPictureThumb" alt="标记时的图片" src="'+esc(src(m))+'">'
 }
 function card(m,i){
  const here=find(m),canOpen=!!m.source&&m.source!==note?.path;
  const label=here?'回到原图':canOpen?'查看来源':m.source===note?.path&&htmlText&&note?.kind==='html'?'在网页中定位':'未定位';
  return '<section class="annotation qyPictureCard" data-index="'+i+'"><small>'+esc(m.time.slice(0,16).replace('T',' '))+' · '+esc(file(m.source||m.path))+'</small>'+
   '<button data-image-card="'+i+'" aria-label="'+(here?'回到原图':'查看留存图')+'">'+thumb(m)+'</button>'+
   (m.idea?'<small>我的想法</small><p>'+esc(m.idea)+'</p>':'<small>已标记图片</small>')+
   '<div class="markTools"><button data-image-jump="'+i+'" '+(label==='未定位'?'disabled':'')+'>'+label+'</button>'+
   '<button data-image-view="'+i+'">查看留存图</button>'+
   (m.sourceRev&&m.safe?'<button data-extend="'+i+'">补充想法</button>':'')+'</div></section>'
 }
 async function cardsClick(b,m){
  if(!m)return;
  if(b.hasAttribute('data-image-view')||b.hasAttribute('data-image-card')&&!find(m)){
   open(null,null,m);return
  }
  drawer.close();
  if(m.source!==note?.path){go(m.source,'',m.quote,false,{path:m.path,id:m.id});return}
  if(note.kind==='html'&&htmlText){
   htmlText=false;await renderPage();m=marks.find(x=>x.path===m.path&&x.id===m.id)
  }
  if(!m||!jump(m))toast('原图未定位，留存图仍可查看')
 }
 function close(force=false){
  if(!force&&(active?.busy||pending()&&!confirm('放弃未保存的图片想法？')))return false;
  const s=active;active=null;panel.close();panel.replaceChildren();
  if(s?.node?.isConnected)s.node.focus({preventScroll:true});
  return true
 }
 panel.addEventListener('cancel',e=>{e.preventDefault();close()});
 panel.addEventListener('click',e=>{if(e.target===panel)close()});
 function mount(s){
  active=s;
  panel.innerHTML=`<section class="figureShell">
   <header><h2 id="figureHeading">正文配图</h2><span id="figureState"></span>
   <button type="button" aria-label="关闭大图" id="figureClose" autofocus>×</button></header>
   <div class="figureImage"><img id="figureImage" alt="正文配图"></div>
   <p id="figureOld" hidden></p>
   <textarea id="figureThought" hidden rows="3" maxlength="8000" placeholder="写下这张图给你的启发…" aria-label="图片想法"></textarea>
   <div id="figureFeedback" role="status">正在核对配图…</div>
   <footer id="figureActions"></footer></section>`;
  $('figureClose').onclick=()=>close();
  $('figureImage').onclick=()=>panel.classList.toggle('fullImage');
  panel.classList.remove('fullImage');panel.showModal()
 }
 function actions(s,writing=false){
  const m=s.item, tools=$('figureActions'),input=$('figureThought');
  tools.replaceChildren();
  function add(label,fn,cls=''){
   const b=document.createElement('button');b.type='button';b.textContent=label;b.className='btn '+cls;
   b.onclick=fn;tools.append(b)
  }
  $('figureState').textContent=m?(m.idea?'有想法':'已标记'):'';
  $('figureOld').hidden=!m?.idea;
  $('figureOld').textContent=m?.idea||'';
  input.hidden=!writing;
  $('figureFeedback').textContent='';
  if(writing){
   add('返回',()=>{if(!input.value.trim()||confirm('放弃这次输入？')){input.value='';actions(s)}});
   add('保存想法',()=>save(s,'write'),'primary');input.focus();return
  }
  if(s.link)add('打开链接 ↗',()=>{if(close())s.link.click()},'figureLink');
  if(!m)add('标记图片',()=>save(s,'mark'),'primary');
  else if(m.safe&&!m.idea&&!m.marker&&m.sourceRev)add('取消标记',()=>save(s,'remove'),'figureRemove');
  if(!m||m.safe&&m.sourceRev)add(m?.idea?'补充想法':'写想法',()=>actions(s,true),m?'primary':'secondary')
 }
 async function open(c,node,item=null){
  if(active)return;
  const s={c,node,item,link:node?.closest('a[href]')};
  mount(s);
  try{
   if(item){
    $('figureHeading').textContent='标记时的图片';
    $('figureImage').src=src(item);
    s.args={path:item.source,sourceRev:item.sourceRev,recordRev:item.rev,recordPath:item.path,picture:item.picture.picture}
   }else{
    if(node.localName==='img')$('figureImage').src=node.src;
    const data=await api('picture-list',base(c));
    if(active!==s)return;
    const r=associate(c,data.figures).get(node);
    if(!r)throw Error('暂时无法核对这张图的位置。');
    const [mapped,context]=await Promise.all([api('picture-open',{...base(c),index:r.index}),
                                              api('capture-context',{path:c.doc.path})]);
    if(active!==s)return;
    if(!current(c)||context.sourceRev!==c.doc.rev)throw Error('文章已变化，请重新打开核对。');
    $('figureImage').src='data:image/jpeg;base64,'+mapped.image;
    const matches=context.items.filter(m=>m.picture?.picture===mapped.picture);
    if(matches.length>1)throw Error('同一处有多条图片记录，请在标注里核对。');
    s.item=matches[0];
    s.args={...base(c),index:r.index,picture:mapped.picture,recordPath:context.recordPath,recordRev:context.recordRev}
   }
   await $('figureImage').decode();
   if(active===s)actions(s)
  }catch(e){
   if(active===s){
    $('figureFeedback').textContent=e.message||'配图暂时无法显示';
    if(s.link){const b=document.createElement('button');b.textContent='打开链接 ↗';b.onclick=()=>{if(close())s.link.click()};$('figureActions').append(b)}
   }
  }
 }
 async function save(s,what){
  if(s.busy||active!==s)return;
  const idea=$('figureThought').value.trim(), m=s.item;
  if(what==='write'&&!idea){$('figureFeedback').textContent='请先写下想法';return}
  if(what==='remove'&&!confirm('在电脑和手机上取消这条标记？原图和留存图都会保留。'))return;
  s.busy=true;
  $('figureThought').readOnly=true;
  const buttons=[...panel.querySelectorAll('button')];buttons.forEach(b=>b.disabled=true);
  try{
   let result;
   if(what==='remove')result=await api('picture-remove',{...s.args,id:m.id});
   else if(m){
    const args={path:m.path,id:m.id,source:m.source,sourceRev:m.sourceRev,rev:m.rev,value:idea};
    const plan=await api('addition-preview',args);
    result=await api('addition-save',{...args,stamp:plan.stamp,proof:plan.proof})
   }else result=await api('picture-save',{...s.args,idea});
   if(result.duplicate&&idea){
    s.item=result.item;
    $('figureOld').hidden=false;$('figureOld').textContent=result.item.idea||'这张图已标记';
    $('figureFeedback').textContent='另一端刚标了这张图，再点一次保存可补到同一条。';
    return
   }
   close(true);
   await Quick.refresh(s.args.path);
   Quick.notify(what==='remove'?'已取消图片标记':idea?'已保存图片想法':result.duplicate?'这张图已标记':'已标记图片',result)
  }catch(e){if(active===s)$('figureFeedback').textContent=e.message}
  finally{
   s.busy=false;
   if(active===s){$('figureThought').readOnly=false;buttons.forEach(b=>b.disabled=false)}
  }
 }
 return {attach,paint,pending,card,thumb,cardsClick,jump,allowsListeners}
})();
