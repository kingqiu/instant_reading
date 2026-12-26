'use strict';
const $=id=>document.getElementById(id);
const glyph={
 more:'M5 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2M12 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2M19 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2',
 down:'m6 9 6 6 6-6',options:'M4 7h3M11 7h9M4 17h9M17 17h3M11 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0M17 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
 outline:'M8 6h13M8 12h13M8 18h13M3 6h.8M3 12h.8M3 18h.8',focus:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',split:'M3 4h18v16H3zM10 4v16',
 image:'M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M17 8a1 1 0 1 0 .1 0',pdf:'M5 2h9l5 5v15H5zM14 2v6h5M8 12h8M8 16h5',html:'M8 6l-6 6 6 6M16 6l6 6-6 6M14 3l-4 18',md:'M4 3h16v18H4zM8 8h8M8 12h8M8 16h4',rotate:'M21 11a9 9 0 1 0-1 6M21 4v7h-7',back:'M20 12H4m7-7-7 7 7 7',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l4 2',out:'M6 18 18 6M7 6h11v11',search:'M20 20l-4-4M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0',bulb:'M9 18h6M10 21h4M9 15C8 12 5 12 5 8a7 7 0 1 1 14 0c0 4-3 4-4 7Z',book:'M12 6C9 3 5 4 2 4v15c4-1 8 0 10 2 3-2 6-3 10-2V4c-4-1-7 0-10 2v15',pen:'M4 16 17 3a2 2 0 0 1 3 3L7 19l-4 1 1-4ZM14 6l3 3M12 21h9',card:'M3 4h18v16H3zM7 8h5M7 12h10M7 16h7',research:'M8 3h8M10 3v6L3 19q-1 2 2 2h14q3 0 2-2L14 9V3M7 14h10',sound:'M3 11v3m4-8v12m5-15v18m5-15v12m4-8v4',video:'M3 5h18v14H3zM10 9l5 3-5 3Z',star:'m12 2 3 6.6 7 .9-5 5 1.3 7L12 18l-6.3 3.5 1.3-7-5-5 7-.9Z',close:'M5 5l14 14M19 5 5 19',bag:'M3 7h18v14H3zM8 7V4h8v3M3 12q9 4 18 0M12 12v4',folder:'M2 5h8l2 3h10v12H2z',right:'M4 12h16m-6-6 6 6-6 6',paper:'M6 2h8l5 5v15H6zM14 2v6h5M9 12h7M9 16h5',lang:'M2 6h12M8 3v3M4 10l7 7M12 6Q11 14 3 18M13 21l4-11 5 11m-7-4h5'};
const ico=k=>'<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="'+glyph[k]+'"/></svg>';
document.querySelectorAll('[data-i]').forEach(e=>e.replaceWith(document.createRange().createContextualFragment(ico(e.dataset.i))));
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const fmt=n=>Number(n).toLocaleString('zh-CN'),file=p=>p.split('/').pop(),folder=p=>p.split('/').slice(0,-1).join('/'),date=t=>new Date(t).toLocaleDateString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit'}),sz=n=>n<1048576?Math.ceil(n/1024)+' KB':(n/1048576).toFixed(1)+' MB';
const types={md:'Markdown',html:'HTML',pdf:'PDF',image:'图片'};
const zones={'阅读笔记':'pen','网页收藏':'book','研究与课程':'research','播客与视频':'sound','工作与创作':'bag','生活与随记':'bulb','其他资料':'folder'};
const $all=q=>Array.from(document.querySelectorAll(q));
const readLocal=k=>{try{return JSON.parse(localStorage.getItem('qingyue.'+k)||'[]')}catch{return []}};
const writeLocal=(k,v)=>{try{localStorage.setItem('qingyue.'+k,JSON.stringify(v));return true}catch{toast('当前浏览器不允许保存本地记录')}};
let key=new URLSearchParams(location.hash.slice(1)).get('key');
let fromLauncher=!!key,resident=false;
if(!key)try{key=sessionStorage.getItem('session')}catch{}
// Reload only this tab's article. A new launch and the manual bookmark are independent.
const reloadKey='qingyue.reload';
function openingState(){
 const current=history.state||{path:'',scroll:0};
 try{
  const saved=sessionStorage.getItem(reloadKey);
  sessionStorage.removeItem(reloadKey);
  if(saved&&!location.hash&&performance.getEntriesByType('navigation')[0]?.type==='reload'){
   const page=JSON.parse(saved);
   if(page?.path)return page
  }
 }catch{}
 return current
}
history.replaceState(openingState(),'','/');
history.scrollRestoration='manual';
let matchIndex=0;
let mediaKey,tab='home',kind='',area='',limit=30,items=[],status={},recent=readLocal('recent'),stars=new Set(readLocal('stars')),note=null;
let editing=false,dirty=false,saving=false,preview=false,htmlText=false,zoom=1,scale=0,stopped=false,readId=0,listId=0,toastTimer,typing,checking=false;
function toast(t){$('toast').textContent=t;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,3100)}
function modal(t,h,light=false){$('dialog').classList.toggle('light',light);$('dTitle').textContent=t;$('detail').innerHTML=h;if(!$('dialog').open)$('dialog').showModal()}
function button(act,label,icon='',cls=''){return '<button class="btn '+cls+'" data-act="'+act+'">'+(icon?ico(icon):'')+label+'</button>'}
function errorFrame(e){return '<div class="empty"><h3>暂时无法打开</h3><p>'+esc(e.message)+'</p></div>'}
async function api(op,params={}){
 let res;
 try{res=await fetch('/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Reader':key||''},body:JSON.stringify(params),cache:'no-store',redirect:'error'})}
 catch{throw new Error('本地服务未连接。请双击「打开轻阅」，再回到这个页面。')}
 const data=await res.json();if(!res.ok)throw Object.assign(new Error(data.error||'请求失败'),{code:res.status});return data
}
function media(path,o={}){return '/media?'+new URLSearchParams({key:mediaKey,path,...o})}
function version(f){
 const n=file(f.path).toLowerCase();
 if(n==='article.md')return '原文';
 if(n.includes('enriched'))return '增强稿';
 if(n.includes('edited'))return '修订稿';
 if(n.includes('zh')||n.includes('translation'))return '中文稿';
 return types[f.kind]
}
function starBtn(path){let ok=stars.has(path);return '<button data-star="'+esc(path)+'" class="star" aria-pressed="'+ok+'" title="'+(ok?'移除星标':'加星标')+'" aria-label="'+(ok?'移除星标':'加星标')+'">'+ico('star')+'</button>'}
const mobile=window.matchMedia('(max-width: 760px)');
function setupSplitter(){
 const divider=$('splitter'),workspace=$('workspace'),list=$('home');
 const min=252,stored=readLocal('listWidth');
 let preferred=Number.isFinite(stored)?stored:null,drag=null;
 function maxWidth(){
  const w=workspace.clientWidth;
  return Math.max(min,Math.min(680,Math.round(w*.55),w-420))
 }
 function resize(width){
  const max=maxWidth();
  if(width===null)workspace.style.removeProperty('--list-width');
  else{
   width=Math.max(min,Math.min(max,Math.round(width)));
   workspace.style.setProperty('--list-width',width+'px')
  }
  const current=width??list.offsetWidth;
  divider.setAttribute('aria-valuemin',min);
  divider.setAttribute('aria-valuemax',max);
  divider.setAttribute('aria-valuenow',current);
  divider.setAttribute('aria-valuetext',current+' 像素');
  return width
 }
 function remember(value){
  preferred=value;
  writeLocal('listWidth',value)
 }
 function end(commit){
  if(!drag)return;
  const {id,width}=drag;
  drag=null;workspace.classList.remove('resizing');
  if(divider.hasPointerCapture(id))divider.releasePointerCapture(id);
  if(commit&&width!==null)remember(width);
  else resize(preferred)
 }
 divider.addEventListener('pointerdown',e=>{
  if(e.button!==0||!e.isPrimary||drag)return;
  divider.setPointerCapture(e.pointerId);
  drag={id:e.pointerId,x:e.clientX,start:list.offsetWidth,width:null};
  workspace.classList.add('resizing')
 });
 divider.addEventListener('pointermove',e=>{
  if(e.pointerId!==drag?.id)return;
  drag.width=resize(drag.start+e.clientX-drag.x)
 });
 divider.addEventListener('pointerup',e=>{if(e.pointerId===drag?.id)end(true)});
 divider.addEventListener('lostpointercapture',e=>{if(e.pointerId===drag?.id)end(false)});
 divider.addEventListener('pointercancel',e=>{if(e.pointerId===drag?.id)end(false)});
 divider.addEventListener('dblclick',()=>remember(resize(null)));
 divider.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&drag){end(false);return}
  if(drag||e.metaKey||e.ctrlKey||e.altKey)return;
  const step=e.shiftKey?40:12;
  const keys={ArrowLeft:list.offsetWidth-step,ArrowRight:list.offsetWidth+step,Home:min,End:maxWidth(),Enter:null};
  if(!Object.hasOwn(keys,e.key))return;
  e.preventDefault();remember(resize(keys[e.key]))
 });
 window.addEventListener('blur',()=>end(false));
 window.addEventListener('resize',()=>{
  end(false);
  if(!mobile.matches)resize(preferred)
 });
 if(!mobile.matches)resize(preferred)
}
setupSplitter();
let onlyHidden=false,browseZones=null,visibilityRevision;
let active='',manual=false,pendingInitial=false;
let gallery=null;
const scroller=$('scrollPage');
const bread=document.querySelector('.bread');
const closePanels=()=>$all('dialog[open]').forEach(p=>p.close());
function openPanel(id){
 closePanels();const el=$(id);el.showModal();el.scrollTop=0
}
function updateHeaderLabel(){
 $('headerLabel').textContent=$('reader').classList.contains('compact')?$('title').textContent:$('crumb').dataset.location||''
}
function setPageTitle(title,location,path){
 $('title').textContent=title;
 $('crumb').dataset.location=location;
 updateHeaderLabel();
 $('crumb').title=path
}
function setupReaderHeader(){
 const reader=$('reader'),toggle=$('headerToggle'),more=$('headerMore'),menu=$('headerMenu');
 let compact=readLocal('compactHeader')===true;
 // Preserve the original controls and handlers, including the current star and comparison target.
 function fit(){
  if(stopped)return;
  if(menu.open)menu.close();
  for(const b of bread.querySelectorAll('.inMore'))b.classList.remove('inMore');
  more.hidden=true;
  if(bread.hidden||toggle.hidden||editing)return;
  const minTitle=Math.min(160,Math.max(84,bread.clientWidth*.23));
  const optional=[$('actions').querySelector('.star'),$('actions').querySelector('[data-act=focus]'),$('compare'),
   ...$('actions').querySelectorAll('[data-act=minus],[data-act=plus],[data-act=fit],[data-act=html],[data-act=interactive],[data-act=edit]')];
  for(const b of optional){
   if(!b||b.hidden)continue;
   if($('crumb').clientWidth>=minTitle&&bread.scrollWidth<=bread.clientWidth)break;
   b.classList.add('inMore');more.hidden=false
  }
 }
 more.onclick=()=>{
  const md=note?.kind==='md';
  const labels={minus:md?'减小字号':'缩小图片',plus:md?'增大字号':'放大图片',fit:'适应窗口'};
  menu.replaceChildren();
  for(const original of bread.querySelectorAll('.inMore')){
   const entry=document.createElement('button');
   entry.textContent=labels[original.dataset.act]||original.getAttribute('aria-label')||original.textContent;
   entry.onclick=()=>{menu.close();original.click()};
   menu.append(entry)
  }
  const rect=more.getBoundingClientRect();
  menu.style.top=(rect.bottom+4)+'px';
  menu.style.maxHeight='calc(100dvh - '+(rect.bottom+12)+'px)';
  menu.style.right=Math.max(8,innerWidth-rect.right)+'px';
  openPanel('headerMenu')
 };
 function apply(){
  if(stopped)return;
  const split=!mobile.matches&&!document.body.classList.contains('focus');
  const folded=split&&compact;
  toggle.hidden=!split;
  toggle.setAttribute('aria-expanded',String(!folded));
  toggle.lastElementChild.textContent=folded?'展开':'收起';
  toggle.title=toggle.lastElementChild.textContent+'阅读页头';
  reader.classList.toggle('compact',folded);
  updateHeaderLabel();
  const source=$('recordSource');
  if(source){
   if(folded)$('actions').after(source);
   else $('meta').firstElementChild.append(source)
  }
  fit()
 }
 toggle.onmousedown=e=>e.preventDefault();
 toggle.onclick=()=>{
  // Markdown scrolls with its title. Other formats own their scrollable viewport.
  const anchor=editing?$('editor'):$('body');
  const top=anchor.getBoundingClientRect().top;
  const follow=note?.kind==='md'&&scroller.scrollTop>0;
  compact=!compact;
  apply();
  if(follow)scroller.scrollTop+=anchor.getBoundingClientRect().top-top;
  Quick.reposition();
  writeLocal('compactHeader',compact)
 };
 apply();
 mobile.addEventListener('change',apply);
 new MutationObserver(()=>{
  if(toggle.hidden!==(mobile.matches||document.body.classList.contains('focus')))apply()
 }).observe(document.body,{attributes:true,attributeFilter:['class']});
 new ResizeObserver(fit).observe(bread);
 // Toolbar actions, hit counts and annotation counts can change without a resize.
 new MutationObserver(fit).observe(bread,{childList:true,subtree:true})
}
setupReaderHeader();
let pinned=false,prior=null,chosen=-1,ready=false,queryComposing=false;
function snapshot(){
 const box=$('rows'),top=box.getBoundingClientRect().top;
 const row=Array.from(box.children).find(x=>x.dataset.path&&x.getBoundingClientRect().bottom>top);
 return {tab,kind,area,limit,onlyHidden,q:$('query').value,sort:$('sort').value,scope:$('scope').value,channel:$('channel').value,view:$('viewMode').value,
 y:box.scrollTop,first:row?.dataset.path,dy:row?row.getBoundingClientRect().top-top:0}
}
function restoreList(c,reveal=''){
 if(!c)return;
 ({tab,kind,area,limit}=c);onlyHidden=!!c.onlyHidden;
 for(const [id,v] of Object.entries({query:c.q,sort:c.sort,scope:c.scope,channel:c.channel,viewMode:c.view}))$(id).value=v;
 clearTimeout(typing);typing=null;return loadList(false,c,reveal)
}
function align(c){
 const list=$('rows'),row=Array.from(list.children).find(x=>x.dataset.path===c.first);
 if(row)list.scrollTop+=row.getBoundingClientRect().top-list.getBoundingClientRect().top-c.dy;
 else list.scrollTop=c.y
}
function syncResumeButton(){
 const saved=readLocal('continue'),button=$('continue');
 const phone=window.StarDesk?.phone();
 button.hidden=!saved?.path&&!phone;
 button.title=phone?'接着手机读或回到本机位置':button.hidden?'':'返回手动记下的阅读位置 · '+saved.path;
 if(phone)button.setAttribute('aria-haspopup','dialog');else button.removeAttribute('aria-haspopup')
}
syncResumeButton();
window.addEventListener('storage',e=>{
 if(e.key==='qingyue.continue'||e.key===null)syncResumeButton()
});
function bookmark(){
 if(!note||editing||!writeLocal('continue',{path:active,...loc()}))return;
 syncResumeButton();
 toast('已记下位置，点顶栏「续读」可返回')
}
function pin(){
 if(!note||pinned)return;
 pinned=true;prior=snapshot()
}
for(const event of ['wheel','pointerdown','touchstart','keydown'])scroller.addEventListener(event,pin,{passive:true});
function candidate(p){return items.flatMap(x=>[x,...(x.versions||[])]).find(x=>x.path===p)}
function fingerprint(el){
 let h=0;for(const c of (el?.textContent||'').slice(0,160))h=(31*h+c.charCodeAt(0))|0;
 return h
}
function loc(){
 if(note?.kind==='html'){
  const body=$('body'),inlinePlain=body.classList.contains('plainMarks');
  const viewport=inlinePlain?body:body.querySelector('iframe')?.contentDocument?.scrollingElement;
  return {htmlText,inlinePlain,frameTop:viewport?.scrollTop||0,scroll:scroller.scrollTop}
 }
 const top=scroller.getBoundingClientRect().top;
 const e=Array.from($('body').children).find(x=>x.getBoundingClientRect().bottom>top);
 return {scroll:scroller.scrollTop,block:e?Array.from($('body').children).indexOf(e):-1,offset:e?e.getBoundingClientRect().top-top:0,signature:fingerprint(e)}
}
function rememberPage(){
 try{
  sessionStorage.removeItem(reloadKey);
  if(stopped||!note||active!==note.path||!['md','html'].includes(note.kind))return;
  const page={path:active,auto:!manual,back:!!history.state?.back,ctx:snapshot(),restore:true,...loc()};
  sessionStorage.setItem(reloadKey,JSON.stringify(page))
 }catch{}
}
function resume(st){
 if(note.kind==='html'){
  const body=$('body');
  const viewport=st.inlinePlain?body:body.querySelector('iframe')?.contentDocument?.scrollingElement;
  if(viewport)viewport.scrollTop=st.frameTop||0;
  scroller.scrollTop=st.scroll||0;
  return
 }
 let e=$('body').children[st.block];
 if(!e||fingerprint(e)!==st.signature){
  const matches=Array.from($('body').children).filter(x=>fingerprint(x)===st.signature);
  e=matches.length===1?matches[0]:null;
  if(!e&&st.block>=0)toast('原段已变化，已回到近似位置')
 }
 if(e)scroller.scrollTop+=e.getBoundingClientRect().top-scroller.getBoundingClientRect().top-st.offset;
 else scroller.scrollTop=st.scroll||0
}
function labelOf(x,showVisibility=false){
 const role=x.anchor||x.origin?'阅读记录':version(x);
 return [role,x.other?'其他版本':x.reason,showVisibility&&x.hidden?'平时不显示':''].filter(Boolean).join(' · ')
}
function rowActions(x,i){
 const label=x.album?'选择图片，设置平时是否显示':x.versions?.length?'选择文件，设置平时是否显示':'设置平时是否显示';
 return '<div class="rowTools">'+(x.album?'':starBtn(x.path))+'<button class="square" data-visibility="'+i+'" aria-label="更多 · '+label+'" title="'+label+'" aria-haspopup="dialog">'+ico('more')+'</button></div>'
}
function row(x,i){
 const hidden=x.hidden?'<span class="v-tag">平时不显示</span>':'';
 const group=x.versions?.length;
 if(x.album){
  const dir=folder(x.path),cover=x.album[0];
  return '<article class="row" data-path="'+esc(x.path)+'"><img loading="lazy" decoding="async" src="'+esc(media(cover.path))+'" alt=""><div class="info"><button class="title" title="'+esc(dir)+'">'+esc(pictureTopic(x.path).title)+'</button><p class="subhit">'+esc(x.reason?file(x.path):dir||'根目录')+'</p><div class="meta"><span class="kind">图集 · '+x.album.length+' 张</span><time>'+date(x.time)+'</time>'+hidden+'</div></div>'+rowActions(x,i)+'</article>'
 }
 const thumb=x.kind==='image'?'<img loading="lazy" decoding="async" src="'+esc(media(x.path))+'" alt="">':'';
 const trail=folder(x.path).split('/').filter(Boolean);
 const generic=/^(article([._-].*)?|translation|index|summary|readme|reading-guide|transcript|enriched|解读)\.[^.]+$/i.test(file(x.path));
 if(generic)trail.pop();
 const secondary=x.snippet||[...trail.slice(-2),generic||group?file(x.path):''].filter(Boolean).join(' / ')||file(x.path);
 const context=(x.reason?'<b class="why">'+esc(labelOf(x))+'　</b>':'')+(x.snippet?'… '+esc(secondary)+' …':esc(secondary))+(x.quote&&x.reason==='我的想法'?'<br>原句　'+esc(x.quote):'');
 const ver=group?'<button class="tag" data-versions="'+i+'">'+(group+1)+(x.versions.some(v=>v.anchor||v.origin)||x.anchor||x.origin?' 份资料':' 个版本')+ico('down')+'</button>':'';
 return '<article class="row" data-path="'+esc(x.path)+'">'+thumb+
 '<div class="info"><button class="title" title="'+esc(x.path)+'">'+esc(x.title)+'</button><p class="subhit'+(x.snippet?' match':'')+'" title="'+esc(x.path)+'">'+context+'</p>'+
 '<div class="meta"><span class="zoneName">'+esc(x.zone)+'</span><span class="kind">'+types[x.kind]+'</span><time>'+date(x.time)+'</time>'+ver+hidden+'</div></div>'+rowActions(x,i)+'</article>'
}
function selectRow(){
 $all('#rows .row').forEach((el,i)=>{
  const current=el.dataset.path===active||!!items[i]?.album?.some(x=>x.path===active)||!!items[i]?.versions?.some(x=>x.path===active);
  el.classList.toggle('selected',current);
  el.querySelector('.title').setAttribute('aria-current',String(current))
 })
}
function revealSelection(){
 const list=$('rows'),selected=list.querySelector('.row.selected');
 if(!selected||!list.clientHeight)return;
 const row=selected.getBoundingClientRect(),box=list.getBoundingClientRect();
 if(row.top<box.top-1||row.bottom>box.bottom+1)list.scrollTop+=row.top-box.top-Math.max(0,(box.height-row.height)/2)
}
function updateStatus(state){
 status=state;
 $('live').textContent=state.busy?'更新中':'已连接';
 $('refresh').classList.toggle('busy',state.busy);
 const colors=['#216b5a','#9eb6ab','#677f74','#c9d4cf'];
 $('summary').innerHTML='<div class="sidehead"><h2>本机索引</h2><span class="sub">'+(state.last?new Date(state.last*1000).toLocaleTimeString('zh-CN'):'首次扫描')+'</span></div><div class="summaryline"><span class="big">'+fmt(state.total)+'</span><small>个文件</small></div><div class="stack">'+Object.keys(types).map((k,i)=>'<span style="background:'+colors[i]+';flex:'+(state.counts[k]||0)+'"></span>').join('')+'</div>'+
 Object.keys(types).map((k,i)=>'<div class="key"><i class="dot" style="background:'+colors[i]+'"></i>'+types[k]+'<strong>'+fmt(state.counts[k]||0)+'</strong></div>').join('')+
 '<p class="note">'+fmt(state.indexed)+' 份正文可搜索。PDF 和图片按名称与路径检索。'+(state.failures?'另有 '+state.failures+' 项未能索引正文或读取。':'')+'</p>';
 const zoneCounts=tab==='home'&&!$('query').value.trim()&&browseZones||state.zones;
 $('zones').innerHTML=Object.entries(zones).map(([n,icon])=>'<button class="zone '+(area===n?'on':'')+'" data-area="'+n+'">'+ico(icon)+n+'<small>'+fmt(zoneCounts[n]||0)+'</small></button>').join('');
}
function listUI(){
 if($('starBar'))$('starBar').hidden=tab!=='star';
 $all('nav button').forEach(b=>b.classList.toggle('on',b.dataset.tab===tab));
 $('listName').textContent=$('query').value.trim()?'搜索结果':({home:'最近更新',recent:'最近打开',star:'我的星标'}[tab]);
 $('categoryLabel').textContent=area||'分类';
 $('category').classList.toggle('active',!!area);
 $('options').classList.toggle('active',$('sort').value!=='time'||$('scope').value!=='all');
 $('filters').innerHTML=Object.entries({'':'全部',...types}).map(([k,v])=>'<button data-kind="'+k+'" aria-pressed="'+(k===kind)+'" class="'+(k===kind?'on':'')+'">'+v+'</button>').join('')
}
function emptyReader(message){
 Interactive.stop();
 Quick.detachMain();
 if(minutesDraft){releaseMinutes();editing=dirty=false}
 else if(editing)endEdit();
 gallery=null;++readId;active='';note=null;manual=false;
 $('body').replaceChildren();$('side').replaceChildren();$('idle').querySelector('p').textContent=message;
 $('idle').hidden=false;scroller.hidden=true;bread.hidden=true;$('notice').hidden=true;
 document.body.classList.remove('show-reader','focus');document.title='轻阅 · 笔记工作台';
 history.replaceState({path:''},'','/')
}
// Background refresh and pagination never replace the article or a pending draft.
async function loadList(selectFirst=false,restore=null,reveal=''){
 if(stopped)return;
 const id=++listId,readingAtStart=readId;
 listUI();
 ready=false;chosen=-1;
 if(!$('query').value.trim())onlyHidden=false;
 const params={phase:1,onlyHidden,reveal,channel:$('channel').value,files:$('viewMode').value==='file',kind,area,limit,q:$('query').value,names:$('scope').value==='names',order:$('sort').value,saved:tab==='recent'?recent:tab==='star'?[...stars].reverse():null};
 try{
  const result=await albumSearch(params);if(stopped||id!==listId||params.q!==$('query').value)return;
  const list=$('rows'),previous=restore||snapshot();ready=true;
  items=result.items;
  browseZones=result.browseZones;
  visibilityRevision=result.state.visibilityRevision;
  if(!result.hiddenCount)onlyHidden=false;
  $('onlyHidden').hidden=!result.hiddenCount;
  $('onlyHidden').textContent='平时不显示 · '+fmt(result.hiddenCount||0);
  $('onlyHidden').setAttribute('aria-pressed',String(onlyHidden));
  $('onlyHidden').title=onlyHidden?'恢复全部搜索结果':'只看平时不显示的命中';
  $('visibilityWarning').textContent=result.visibilityWarning||'';
  $('visibilityWarning').hidden=!result.visibilityWarning;
  if(reveal)limit=Math.max(limit,items.length);
  updateStatus(result.state);$('total').textContent=fmt(result.total);
  const message=result.state.busy?'正在读取本机目录…':tab==='star'&&!stars.size?'还没有星标':tab==='recent'&&!recent.length?'还没有阅读记录':'当前范围内没有匹配';
  list.innerHTML=items.map(row).join('')||'<div class="empty"><h3>'+message+'</h3><p>试试其他关键词或放宽筛选。PDF 和图片按名称与路径搜索。'+(result.state.failures?'有 '+result.state.failures+' 项读取异常，详见本机索引。':'')+'</p>'+button('reset','回到笔记库')+'</div>';
  if(items.length<result.total)list.insertAdjacentHTML('beforeend','<button id="more" class="more" data-act="more">再看 '+Math.min(30,result.total-items.length)+' 条 ↓</button>');
  if(selectFirst)list.scrollTop=0;else align(previous);
  selectRow();
  if(reveal&&active===reveal)revealSelection();
  if(gallery)gallery.refresh(items);
  if(!drawer.open&&!restore&&!pinned&&(selectFirst||pendingInitial)&&!mobile.matches&&!editing&&!saving&&readingAtStart===readId){
   pendingInitial=!!result.pendingPreview||!items.length&&result.state.busy;
   if(result.pendingPreview)return;
   if(items.length)return previewFirst();
   emptyReader(message)
  }
 }catch(e){if(id===listId)$('rows').innerHTML=errorFrame(e)}
}
function previewFirst(){
 if(!items.length||editing||saving)return;
 const st={path:items[0].path,scroll:0,auto:true,album:!!items[0].album};
 history.replaceState(st,'','/');return route(st)
}
function canLeave(){return !saving&&(!dirty||confirm('有尚未保存的修改。确定放弃这份草稿吗？'))}
function resetHome(dest='home'){
 closePanels();
 $('channel').value='all';tab=dest;kind=area='';$('query').value='';$('sort').value='time';$('scope').value='all';limit=30;
 if(!editing)document.body.classList.remove('show-reader','focus');
 loadList(true)
}
function go(p,anchor='',quote='',album=false,markRef=null){
 if(!p)return;
 if(p===active&&note&&editing){toast('正在编辑这份笔记');return}
 if(!canLeave())return;
 if(typing){clearTimeout(typing);typing=null;loadList()}
 closePanels();
 const fromList=mobile.matches&&!document.body.classList.contains('show-reader');
 const st={path:p,album,anchor,quote,markRef,scroll:0,ctx:snapshot(),back:fromList||!!active&&active!==p};
 if(st.back){
  history.replaceState(fromList?{path:'',ctx:snapshot()}:{...history.state,...loc(),restore:true,ctx:prior||snapshot()},'','/');
  history.pushState(st,'','/')
 }else history.replaceState({...st,back:history.state?.back||false},'','/');
 return route(st)
}
function backToList(){
 if(!canLeave())return;
 document.body.classList.remove('focus','show-reader');
 if(editing)endEdit();
 if(history.state?.back)history.back();
 else if(mobile.matches)emptyReader('从左侧选择资料');
 else $('rows').focus()
}
function searchHere(){
 if(mobile.matches&&document.body.classList.contains('show-reader')){
  if(editing){toast('请先保存或取消编辑');return}
  emptyReader('从左侧选择资料')
 }
 if(document.body.classList.contains('focus')){document.body.classList.remove('focus');if(gallery)gallery.show(gallery.index);else if(note)toolbar()}
 $('query').focus();$('query').select()
}
async function link(target){
 if(editing&&dirty){toast('请先保存或退出编辑');return}
 if(target.startsWith('#')){toast('未找到这个段落');return}
 const origin=note?.path;
 try{
  let {items:hits}=await api('resolve',{path:origin,target});
  if(note?.path!==origin)return;
  const anchor=target.includes('#')?target.slice(target.indexOf('#')+1):'';
  if(!hits.length)toast('库内未找到可打开的目标');
  else if(hits.length===1)go(hits[0],anchor);
  else modal('找到同名文件，请选择',hits.map(p=>'<button data-path="'+esc(p)+'" class="pick">'+esc(p)+'</button>').join(''))
 }catch(e){toast(e.message)}
}
function markdown(el,text){
 const path=note.path;
 window.renderNote(el,text,path,{openLink:link,assetUrl:target=>media(path,{target})})
}
function panel(title,inside){return '<section class="box"><div class="sidehead"><h2>'+esc(title)+'</h2></div>'+inside+'</section>'}
function fileButton(x){return '<button class="filelink" data-path="'+esc(x.path)+'" title="'+esc(x.path)+'">'+ico(x.kind||'paper')+esc(x.kind?file(x.path):x.title)+'</button>'}
function markMatches(){
 const q=($('query').value.trim().match(/"[^"]+"|[^\s"]+/g)||[]).map(x=>x.replaceAll('"','')).slice(0,10);
 if(!q.length||$('scope').value==='names'||note.kind!=='md')return;
 const reg=new RegExp(q.map(x=>x.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|'),'giu');
 const walker=document.createTreeWalker($('body'),NodeFilter.SHOW_TEXT);
 const nodes=[];let cur;
 while(cur=walker.nextNode())if(!cur.parentElement.closest('details,.repeat-title'))nodes.push(cur);
 let count=0;
 for(const node of nodes){
  reg.lastIndex=0;let match,start=0;const f=document.createDocumentFragment();
  while((match=reg.exec(node.data))&&count<800){
   const m=document.createElement('mark');m.className='found';m.textContent=match[0];
   f.append(node.data.slice(start,match.index),m);start=reg.lastIndex;count++
  }
  if(start){f.append(node.data.slice(start));node.replaceWith(f)}
  if(count>=800)break
 }
 const id=candidate(note.path)?.anchor;
 const heading=id&&$all('#body [data-note-anchor]').find(e=>e.dataset.noteAnchor===id);
 const hits=$all('#body mark.found');
 const near=heading?hits.findIndex(e=>heading.compareDocumentPosition(e)&4):hits.findIndex(e=>q.every(w=>e.parentElement.textContent.toLowerCase().includes(w.toLowerCase())));
 matchIndex=Math.max(0,near)
}
function jumpHit(delta,scroll=true){
 const hits=$all('#body mark.found');if(!hits.length)return;
 hits[matchIndex]?.classList.remove('current');matchIndex=(matchIndex+delta+hits.length)%hits.length;
 hits[matchIndex].classList.add('current');
 if($('countHits'))$('countHits').textContent=(matchIndex+1)+' / '+hits.length+(hits.length===800?'＋':'');
 if(scroll)hits[matchIndex].scrollIntoView({block:'center'})
}
// Existing annotations are displayed per source file; additions stay in their record.
const drawer=$('annotations'),cards=$('annotationList');
let marks=[],sideMark=null,draftMark=null,markBusy=false,markGeneration=0;
drawer.addEventListener('close',()=>{if(!drawer.open)sideMark=null});
function showSideMark(m){
 sideMark=m;
 if(!drawer.open)drawer.showModal();
 showMarks(m)
}
function unsent(){return !!(markBusy||draftMark&&$('addition')?.value.trim())}
function discardMark(){
 if(markBusy||unsent()&&!confirm('放弃未保存的补充想法？'))return false;
 draftMark=null;return true
}
function closeMarks(){if(discardMark())drawer.close()}
drawer.oncancel=e=>{e.preventDefault();if(draftMark){if(discardMark())showMarks()}else drawer.close()};
$('markClose').onclick=closeMarks;
function locateMark(m){
 if(!m.quote?.trim()||m.source!==note?.path||!['md','html'].includes(note.kind)||note.rev!==m.sourceRev)return null;
 const range=SelectionMap.locate($('body'),m);
 if(!range)return null;
 const start=range.startContainer;
 return start.nodeType===1?start:start.parentElement
}
async function locateHtml(quote,mark=null){
 const doc=note;
 try{
  const data=await api('annotation-text',{path:doc.path});
  if(note!==doc)return;
  htmlText=true;doc.rev=data.rev;toolbar();
  $('body').className='plainMarks prose';
  const fragment=document.createDocumentFragment();
  for(const line of data.text.split('\n')){
   const el=document.createElement('p');el.textContent=line;fragment.append(el)
  }
  $('body').replaceChildren(fragment);Quick.attach($('body'),doc,true);await flagMarks();
  if(!quote)return;
  const node=locateMark(mark||{quote,source:doc.path,sourceRev:data.rev});
  if(node)node.scrollIntoView({block:'center'});else toast('未定位到唯一原句，保留标注供核对')
 }catch(e){toast(e.message)}
}
async function flagMarks(){
 if(note&&['md','html'].includes(note.kind))await Quick.paintMain(note,marks)
}
async function fetchMarks(doc){
 const generation=++markGeneration;
 marks=[];$('marks').textContent='标注';
 try{
  const data=await api('annotations',{path:doc.path});
  if(generation!==markGeneration||note!==doc)return;
  marks=data.items;
  for(const m of marks){
   if((m.path===doc.path&&m.rev!==doc.rev)||(m.source===doc.path&&doc.rev&&m.sourceRev!==doc.rev))m.safe=false
  }
  const n=marks.filter(x=>x.current).length;
  $('marks').textContent='标注'+(n?' '+n:'');
  await flagMarks();
  if(drawer.open&&!draftMark&&!sideMark)showMarks(null,data.errors?'部分记录暂不可读':'')
 }catch(e){if(generation===markGeneration&&drawer.open&&!draftMark&&!sideMark)cards.textContent=e.message}
}
function markCard(m,i){
 if(m.picture)return Pictures.card(m,i);
 const plain=!m.unlocated&&m.source===note?.path&&note.kind==='html'&&m.quote&&!$('body').classList.contains('plainMarks');
 const label=m.unlocated?'未定位':plain?'在纯文字中定位':!m.source?'来源缺失':locateMark(m)?'回到原段':m.source!==note.path?'查看来源':'未定位';
 const preview=!m.unlocated&&(plain||m.source&&m.source!==note?.path||locateMark(m));
 return '<section class="annotation" data-index="'+i+'"><small>'+esc(m.time.slice(0,16).replace('T',' '))+' · '+esc(file(m.source||m.path))+'</small>'+
 (m.quote?'<small>原文摘录</small><blockquote>'+esc(m.quote)+'</blockquote>':'')+
 (m.idea?'<small>我的想法</small><p>'+esc(m.idea)+'</p>':'<small>我的划线 · 纯高亮</small>')+
 '<div class="markTools">'+(sideMark?'':'<button data-jumpmark="'+i+'" '+(preview?'':'disabled')+'>'+label+'</button>')+
 (m.sourceRev&&m.safe?'<button data-extend="'+i+'">补充想法</button>':'<small>只读</small>')+'</div></section>'
}
function showMarks(selected=null,status=''){
 $('markHeading').textContent='阅读标注';
 const current=[],others=[],visible=sideMark?[sideMark]:marks;
 visible.forEach((m,i)=>(m.current?current:others).push(markCard(m,i)));
 cards.innerHTML='<div role="status">'+esc(status)+'</div>'+ (current.join('')||'<p class="empty">当前版本暂无可显示的标注</p>')+
 (others.length?'<details><summary>同组其他版本 · '+others.length+'</summary>'+others.join('')+'</details>':'');
 if(selected){
  const el=cards.querySelector('[data-index="'+visible.indexOf(selected)+'"]');
  if(el){el.classList.add('highlightCard');el.scrollIntoView({block:'center'})}
 }else drawer.scrollTop=0
}
function openMarks(m){
 sideMark=null;pin();openPanel('annotations');showMarks(m);
 if(!m)fetchMarks(note)
}
$('marks').onclick=()=>openMarks(marks.find(x=>x.path===note.path&&x.id===candidate(note.path)?.anchor));
cards.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;
 const cardIndex=b.dataset.imageCard??b.dataset.imageJump??b.dataset.imageView;
 if(cardIndex!==undefined)return Pictures.cardsClick(b,sideMark||marks[cardIndex]);
 const i=b.dataset.jumpmark;
 if(i!==undefined){
  const m=marks[i],node=locateMark(m);
  drawer.close();
  if(node){node.scrollIntoView({block:'center'});node.animate([{background:'#d8ede5'},{background:'transparent'}],1100)}
  else if(m.source===note.path&&note.kind==='html')locateHtml(m.quote,m);
  else if(m.source&&m.source!==note.path)go(m.source,'',m.quote,false,{path:m.path,id:m.id})
 }
 if(b.dataset.extend!==undefined)compose(sideMark||marks[b.dataset.extend])
});
function compose(m){
 draftMark=m;
 $('markHeading').textContent='补充想法';
 cards.innerHTML='<h3>'+esc(m.title)+'</h3><small>'+esc(m.source)+'</small>'+(m.picture?Pictures.thumb(m):'<small>摘录</small><blockquote>'+esc(m.quote||'整篇想法')+'</blockquote>')+
 '<small>我的想法</small><p>'+esc(m.idea||'这条高亮还没有想法')+'</p><label for="addition">本次补充</label><textarea id="addition" maxlength="8000" placeholder="写下新的判断，保留先前记录"></textarea>'+
 '<section hidden id="difference"></section><p role="status" id="markFeedback"></p><small>仅追加到 '+esc(m.path)+' · 保存前备份</small>'+
 '<div class="markTools"><button id="markCancel">返回</button><button id="markCopy">复制草稿</button><button class="btn primary" id="markPreview">预览新增</button><button hidden class="btn primary" id="markSave">确认保存</button></div>';
 drawer.scrollTop=0;
 const input=$('addition');input.focus();
 let plan=null;
 input.oninput=()=>{plan=null;$('difference').hidden=true;$('markSave').hidden=true;$('markPreview').hidden=false;$('markFeedback').textContent=''};
 $('markCancel').onclick=()=>{if(discardMark())showMarks(m)};
 $('markCopy').onclick=async()=>{try{await navigator.clipboard.writeText(input.value);$('markFeedback').textContent='已复制'}catch{input.select();$('markFeedback').textContent='请按 ⌘ C 复制'}};
 async function request(write){
  if(markBusy||write&&!plan)return;
  markBusy=true;input.readOnly=true;
  const controls=$all('#annotations button');controls.forEach(b=>b.disabled=true);
  try{
   const args={path:m.path,id:m.id,source:m.source,sourceRev:m.sourceRev,rev:m.rev,value:input.value};
   if(!write){
    plan=await api('addition-preview',args);
    $('difference').textContent='+ '+plan.addition;$('difference').hidden=false;
    $('markPreview').hidden=true;$('markSave').hidden=false;
    $('markSave').scrollIntoView({block:'nearest'});
   }else{
    await api('addition-save',{...args,stamp:plan.stamp,proof:plan.proof});
    draftMark=null;drawer.close();
    if(note.path===m.path)await route({...history.state,...loc(),restore:true});
    else await Quick.refresh(m.source);
    toast('补充已保存到原阅读记录');check(true)
   }
  }catch(e){$('markFeedback').textContent=e.message+' 草稿已保留。';$('markFeedback').scrollIntoView({block:'nearest'})}
  finally{markBusy=false;input.readOnly=false;controls.forEach(b=>b.disabled=false)}
 }
 $('markPreview').onclick=()=>request(false);$('markSave').onclick=()=>request(true)
}


// The static pane stays mounted. An explicit toolbar click is required even
// for a remembered version; opening a search result never runs its scripts.
const Interactive=(()=>{
 const prompt=$('interactiveTrust'),view=$('interactiveView'),stage=$('interactiveStage');
 const remember=$('interactiveRemember'),forget=$('interactiveForget');
 let current=null;
 const records=()=>{
  const rows=readLocal('interactiveVersions');
  return Array.isArray(rows)?rows.filter(r=>typeof r?.path==='string'&&typeof r.rev==='string'):[]
 };
 function update(doc,keep){
  const rows=records().filter(r=>r.path!==doc.path);
  if(keep)rows.unshift({path:doc.path,rev:doc.rev});
  return writeLocal('interactiveVersions',rows.slice(0,80))
 }
 function stop(){
  current=null;
  stage.replaceChildren();
  if(view.open)view.close();
  if(prompt.open)prompt.close()
 }
 function request(){
  if(note?.kind!=='html'||editing||view.open||prompt.open)return;
  pin();
  const doc=note;
  current={doc};
  if(records().some(r=>r.path===doc.path&&r.rev===doc.rev))return present(doc,true,false);
  $('interactiveName').textContent=file(doc.path);
  $('interactiveFolder').textContent=folder(doc.path)||'笔记库根目录';
  remember.checked=false;
  prompt.showModal()
 }
 async function present(doc,known,keep){
  const opening=current;
  $('interactiveTitle').textContent=file(doc.path);
  forget.hidden=!known;
  stage.textContent='正在核对文件版本…';
  view.showModal();
  try{
   const result=await api('interactive-open',{path:doc.path,rev:doc.rev});
   if(!view.open||current!==opening||note!==doc)return;
   if(!/^\/interactive\/[A-Za-z0-9_-]{43}$/.test(result.url))throw Error('无法打开交互阅读，请重试。');
   if(keep)forget.hidden=!update(doc,true);
   const frame=document.createElement('iframe');
   frame.title='交互阅读 · '+file(doc.path);
   frame.setAttribute('sandbox','allow-scripts');
   frame.referrerPolicy='no-referrer';
   frame.onload=()=>{if(view.open&&frame.isConnected)frame.focus()};
   frame.src=result.url;
   stage.replaceChildren(frame)
  }catch(e){
   if(!view.open||current!==opening||note!==doc)return;
   stop();
   if(e.code===409)warn(e.message);
   else toast(e.message)
  }
 }
 $('interactiveCancel').onclick=stop;
 $('interactiveStart').onclick=()=>{
  const doc=current?.doc;
  if(!doc||doc!==note||!prompt.open)return stop();
  prompt.close();
  present(doc,false,remember.checked)
 };
 $('interactiveExit').onclick=stop;
 forget.onclick=()=>{
  if(current&&update(current.doc,false)){stop();toast('已取消信任，下次打开交互阅读需重新确认。')}
 };
 view.addEventListener('close',()=>{if(!view.open)stop()});
 prompt.addEventListener('close',()=>{if(!prompt.open&&!view.open)current=null});
 window.addEventListener('pagehide',stop);
 return {request,stop}
})();

function readerHeadings(){
 if(note?.kind==='html'){
  if($('headerToggle').hidden)return [];
  const doc=$('body').querySelector('iframe')?.contentDocument;
  return Array.from(doc?.querySelectorAll('h1,h2,h3,h4')||[]).filter(h=>h.textContent.trim()&&h.getClientRects().length)
 }
 return $all('#body [data-note-anchor]').filter(e=>/^H[1-4]$/.test(e.tagName))
}
function drawSide(){
 const headings=readerHeadings();
 const toc=headings.map((h,i)=>'<a href="#" class="l'+h.tagName[1]+'" data-jump="'+i+'">'+esc(h.textContent)+'</a>').join('');
 const links=note.links?.length?panel('文内链接',note.links.map(fileButton).join('')):'';
 $('side').innerHTML=(toc?panel('文章目录','<div class="toc">'+toc+'</div>'):'')+links+(note.related.length?panel('同一目录',note.related.map(fileButton).join('')):'')+panel('文件位置','<p class="hint break" id="documentPath">'+esc(note.path)+'</p>')
}
function toolbar(){
 $('reader').classList.toggle('editing',editing);
 $('marks').hidden=editing;
 $('compare').hidden=editing||!pairRole(note);
 $('outline').disabled=editing;
 $('crumb').disabled=editing;
 let t='';
 if(editing)t=(minutesDraft?'':button('preview',preview?'源文':'预览'))+button('cancel','取消')+button('save',saving?'正在保存…':'保存','','primary');
 else{
  t=($('body').querySelector('mark.found')?'<div class="matchnav"><button data-act="prevHit" aria-label="上一处">↑</button><small id="countHits"></small><button data-act="nextHit" aria-label="下一处">↓</button></div>':'')+starBtn(note.path);
  if(note.kind==='md')t+=button('minus','A−')+button('plus','A＋');
  if(note.kind==='html')t+=button('interactive','交互阅读','', 'interactiveTrigger')+button('html',htmlText?'网页排版':note.query?'纯文字定位':'纯文字');
  if(note.kind==='image')t+=button('minus','－')+button('fit','适应')+button('plus','＋');
  const focused=document.body.classList.contains('focus'),label=focused?'退出专注':'专注阅读';
  t+='<button class="square" data-act="focus" title="'+label+'" aria-label="'+label+'">'+ico(focused?'split':'focus')+'</button>';
  if(note.kind==='md'||note.minutes)t+=button('edit',minutesLoading?'读取中…':'编辑','pen','primary')
 }
 $('actions').innerHTML=t;if(!editing)jumpHit(0,false);
 if(saving||minutesLoading)$all('#actions button').forEach(b=>b.disabled=true)
}
function renderPage(phone=null){
 let frameReady;
 Quick.detachMain();
 $('body').className=note.kind==='md'?'prose':'';
 const word=htmlText?(note.query.match(/"[^"]+"|[^\s"]+/g)||[''])[0].replaceAll('"',''):'';
 const url=esc(media(note.path,{text:htmlText?'1':'0',hit:word}))+(word?'#match':'');
 if(note.kind==='md'){
  markdown($('body'),note.text);
  const first=$('body').querySelector(':scope > :not(.frontmatter)');
  if(first?.tagName==='H1'&&!first.querySelector('a,img')&&first.textContent.trim()===note.title.trim()){
   first.classList.add('repeat-title');first.setAttribute('aria-hidden','true')
  }
 }
 else if(note.kind==='html')frameReady=Quick.frame($('body'),note,htmlText,word);
 else if(note.kind==='pdf')$('body').innerHTML='<iframe title="PDF 阅读" src="'+url+'#'+(phone?'page='+(phone.position+1)+'&':'')+'view=FitH&navpanes=0"></iframe>';
 else{
  $('body').innerHTML='<div class="canvas"><img id="picture" src="'+url+'" alt="'+esc(file(note.path))+'"></div>';
 }
 markMatches();drawSide();toolbar();
 if(note.kind==='md')Quick.attach($('body'),note);
 return Promise.all([fetchMarks(note),frameReady])
}
async function route(st){
 Interactive.stop();
 releaseMinutes();Quick.detachMain();
 if(!st.path){pinned=false;prior=null;emptyReader('从左侧选择资料');if(!mobile.matches&&items.length)previewFirst();return}
 gallery=null;
 const id=++readId;
 active=st.path;manual=!st.auto;pinned=manual||!!st.restore;prior=st.ctx||null;pendingInitial=false;
 if(manual)closePanels();
 selectRow();
 editing=dirty=saving=preview=htmlText=false;zoom=1;note=null;
 $('reader').classList.remove('editing','wide');
 $('notice').hidden=true;$('editor').hidden=true;$('body').hidden=false;$('text').value='';$('draft').replaceChildren();
 $('body').replaceChildren();$('side').replaceChildren();$('actions').replaceChildren();
 $('idle').hidden=true;bread.hidden=false;scroller.hidden=false;
 document.body.classList.toggle('show-reader',manual);
 $('back').classList.toggle('has-back',!!st.back);
 scroller.scrollTop=0;
 $('recordSource')?.remove();$('meta').replaceChildren();setPageTitle('正在打开…','','');
 $('crumb').disabled=true;
 $('marks').hidden=true;$('compare').hidden=true;
 $('outline').disabled=true;
 try{
  const waiting=setTimeout(()=>{
   if(id===readId)$('body').innerHTML='<div class="empty" role="status">正在读取文件，Google Drive 可能正在下载。请稍候，轻阅会自动重试。</div>';
  },650);
  const doc=await api('read',{path:st.path,album:!!st.album}).finally(()=>clearTimeout(waiting));
  if(id!==readId)return;
  $('body').replaceChildren();
  note=doc;doc.fromQuote=!!st.quote;doc.query=$('query').value;
  if(manual){prior=prior||snapshot();recent=[doc.path,...recent.filter(x=>x!==doc.path)].slice(0,80);writeLocal('recent',recent)}
  $('reader').classList.toggle('wide',doc.kind!=='md');
  const parent=folder(doc.path).split('/').pop();
  const source=/^(article([._-].*)?|translation|enriched)\.[^.]+$/i.test(file(doc.path))
   ?file(doc.path):parent!==doc.title&&parent!==doc.zone?parent:'';
  const locationText=[doc.zone,source].filter(Boolean).join('　/　');
  setPageTitle(doc.title,locationText,doc.path);
  document.title=doc.title+' · 轻阅';
  $('meta').innerHTML='<div class="info-top"><span class="badge">'+types[doc.kind]+'</span><span>'+date(doc.time)+'</span><span>'+sz(doc.size)+'</span></div>';
  if(st.album&&doc.kind==='image'){
   const album=items.find(x=>x.path===doc.path)?.album||await albumFiles(doc.path);
   if(id!==readId)return;
   if(album.length>1){openAlbum(doc,album,st);return}
  }
  if(st.restore&&doc.kind==='html')htmlText=!!st.htmlText;
  const initialMarks=renderPage(st.phone);
  if(doc.kind==='md'){
   const savePos=document.createElement('button');savePos.className='sourceLink';savePos.textContent='从这里续读';
   savePos.onclick=()=>{closePanels();bookmark()};$('side').prepend(savePos)
  }
  const hit=candidate(doc.path);
  if(hit?.anchor){
   const btn=document.createElement('button');btn.className='sourceLink';btn.textContent=hit.origin?'查看来源 ↗':'来源未定位';btn.disabled=!hit.origin;
   btn.id='recordSource';
   btn.onclick=()=>go(hit.origin,'',hit.quote,false,{path:hit.path,id:hit.anchor});
   if($('reader').classList.contains('compact'))$('actions').after(btn);
   else $('meta').firstChild.append(btn)
  }
  requestAnimationFrame(async()=>{if(note===doc){
   if(st.phone){
    await initialMarks;
    if(note!==doc||editing||!st.phone.quote)return;
    if(doc.rev!==st.phone.digest){toast('版本已变化，已保留手机位置');return}
    const root=doc.kind==='html'?$('body').querySelector('iframe')?.contentDocument?.body:$('body');
    const range=root&&SelectionMap.locate(root,{quote:st.phone.quote,anchor:{kind:'text',
      exact:st.phone.quote,prefix:st.phone.before,suffix:st.phone.after}});
    const start=range?.startContainer;
    if(start)(start.nodeType===1?start:start.parentElement).scrollIntoView({block:'center'});
    else toast('无法确定手机段落，已从开头打开');
    return
   }
   if(st.restore){
    await initialMarks;
    if(note!==doc||editing)return;
    if(doc.kind==='html'&&st.inlinePlain)await locateHtml(null);
    if(note!==doc||editing)return;
    resume(st);return
   }
   if(st.markRef&&st.quote){
    await initialMarks;
    if(note!==doc||editing)return;
    const m=marks.find(x=>x.source===doc.path&&x.path===st.markRef.path&&x.id===st.markRef.id);
    if(!m||m.unlocated){toast('原句未定位，可返回查看摘录');return}
    if(m.picture){
     if(doc.kind==='html'&&htmlText){htmlText=false;await renderPage()}
     if(!Pictures.jump(m))toast('原图未定位，请在标注中查看留存图');
     return
    }
    if(doc.kind==='html'){locateHtml(m.quote,m);return}
    const target=locateMark(m);
    if(target)target.scrollIntoView({block:'center'});else toast('原句未定位，可返回查看摘录');
    return
   }
   if(st.quote){
    if(doc.kind==='html'){locateHtml(st.quote);return}
    const matches=Array.from($('body').children).filter(e=>e.innerText?.includes(st.quote));
    if(matches.length===1&&matches[0].innerText.split(st.quote).length===2)matches[0].scrollIntoView({block:'center'});else toast('原句未定位，可返回查看摘录');
    return
   }
   if(doc.minutes&&/^T\d+$/.test(st.anchor)){
    await initialMarks;
    if(note!==doc||editing)return;
    const target=$('body').querySelector('iframe')?.contentDocument?.getElementById(st.anchor);
    if(target?.matches('article.topic')){
     const toggle=target.querySelector('input.control');
     if(toggle)toggle.checked=true;
     target.scrollIntoView({block:'start'});
    }else toast('前次议题未定位，已打开该场会议纪要');
    return
   }
   if(st.anchor&&window.scrollNoteToHeading($('body'),st.anchor))return;
   if(!st.scroll&&hit?.anchor&&!$('query').value.trim()&&window.scrollNoteToHeading($('body'),hit.anchor))return;
   if(!st.scroll&&$('body').querySelector('mark.found'))jumpHit(0);
   else scroller.scrollTop=st.scroll||0
  }})
 }catch(e){
  if(id===readId){setPageTitle('资料不可用',st.path,st.path);$('body').innerHTML=errorFrame(e);
   if(e.code===503){
    const retry=document.createElement('button');
    retry.textContent='重新打开';retry.onclick=()=>route(st);
    $('body').firstChild.append(retry)
   }
  }
 }
}
let minutesDraft=null, minutesLoading=false;
function releaseMinutes(){
 minutesDraft?.editor.destroy();
 minutesDraft=null;minutesLoading=false
}
function minutesPlace(){
 const doc=$('body').querySelector('iframe')?.contentDocument;
 if(!doc)return null;
 const anchor=[...doc.querySelectorAll('section[id]')].filter(el=>el.getClientRects().length&&el.getBoundingClientRect().top<=84).pop();
 return {id:anchor?.id,offset:anchor?.getBoundingClientRect().top,top:doc.scrollingElement.scrollTop,
         methods:!!doc.querySelector('body > input#lessons:checked')}
}
function resumeMinutes(place){
 const doc=$('body').querySelector('iframe')?.contentDocument;
 if(!place||!doc)return;
 const lessons=doc.querySelector('body > input#lessons');
 if(place.methods&&lessons)lessons.checked=true;
 const el=place.id&&doc.getElementById(place.id);
 doc.scrollingElement.scrollTop=el?.getClientRects().length?el.offsetTop-place.offset:place.top
}
async function startMinutes(){
 if(editing||minutesLoading||!note?.minutes)return;
 const current=note;
 minutesLoading=true;toolbar();
 let mounted=false;
 try{
  const result=await api('minutes-open',{path:current.path,rev:current.rev});
  if(current!==note)return;
  const place=minutesPlace();
  Quick.detachMain();htmlText=false;mounted=true;
  const frameDoc=await Quick.frame($('body'),note,false,'','main',true);
  if(current!==note)return;
  if(!frameDoc)throw Error('纪要已变化，请重新读取。');
  const editor=MinutesView.edit(frameDoc,result.model,value=>{dirty=value},save);
  minutesDraft={editor,mdRev:result.mdRev};
  editing=true;dirty=preview=false;
  $('notice').hidden=true;resumeMinutes(place)
 }catch(e){
  if(current!==note)return;
  if(mounted)renderPage();
  warn(e.message)
 }finally{
  if(current===note){minutesLoading=false;toolbar()}
 }
}
async function returnToMinutes(){
 const current=note,place=minutesPlace();
 releaseMinutes();editing=dirty=preview=false;
 $('notice').hidden=true;
 await renderPage();
 if(note===current&&!editing)resumeMinutes(place)
}
async function saveMinutes(){
 if(saving||!minutesDraft)return;
 if(!minutesDraft.editor.ready()){toast('请先确认或取消当前人员选择');return}
 if(!dirty)return returnToMinutes();
 const {editor,mdRev}=minutesDraft;
 saving=true;editor.lock(true);toolbar();
 try{
  const updated=await api('minutes-save',{path:note.path,rev:note.rev,mdRev,model:editor.model});
  Object.assign(note,updated);note.justSaved=Date.now();
  $('meta').innerHTML='<div class="info-top"><span class="badge">HTML</span><span>已同步保存</span><span>'+sz(updated.size)+'</span></div>';
 }catch(e){
  saving=false;editor.lock(false);toolbar();warn(e.message);return
 }
 saving=false;
 toast('已同步保存 HTML 和同名 Markdown');
 try{await returnToMinutes()}catch{warn('两份原件已同步保存，请重新读取最新预览。')}
}
function copyMinutesDraft(){
 const m=minutesDraft.editor.model;
 const lines=[...Object.entries(m.people).map(([k,v])=>k+'　'+v.join('、')),
  ...m.actions.map(a=>[a.task,a.owner,a.due,a.status].join('　')),...m.fields.map(f=>f.value)];
 return lines.join('\n')
}

function edit(){
 if(note?.minutes)return startMinutes();
 if(note.kind!=='md')return;
 editing=true;dirty=preview=false;$('editor').hidden=false;$('body').hidden=true;$('draft').hidden=true;$('text').hidden=false;
 $('text').value=note.text;$('text').readOnly=false;toolbar();$('text').focus();scroller.scrollTop=0
}
function endEdit(){
 if(minutesDraft)return returnToMinutes();
 editing=preview=dirty=false;$('editor').hidden=true;$('text').value='';$('draft').replaceChildren();$('body').hidden=false;
 toolbar();scroller.scrollTop=0
}
function warn(t){$('notice').hidden=false;$('notice').innerHTML=esc(t)+' <button data-act="reload">重新读取</button>'+(dirty?'<button data-act="copy">复制草稿</button>':'')}
async function save(){
 if(minutesDraft)return saveMinutes();
 if(!editing||saving||note?.kind!=='md')return;
 if(!dirty){endEdit();return}
 if(!$('text').value.trim()&&note.text.trim()&&!confirm('确认清空这份笔记的全部内容吗？'))return;
 saving=true;$('text').readOnly=true;toolbar();
 try{
  const updated=await api('save',{path:note.path,rev:note.rev,text:$('text').value});
  Object.assign(note,updated);$('notice').hidden=true;
  note.justSaved=Date.now();note.size=new Blob([updated.text]).size;
  $('meta').innerHTML='<div class="info-top">Markdown　已保存　'+sz(note.size)+'</div>';
  endEdit();renderPage();toast('已保存到原笔记')
 }catch(e){warn(e.message);scroller.scrollTop=0}
 finally{saving=false;$('text').readOnly=false;toolbar()}
}
async function connectReader(){
 let hello;
 if(key){
  try{hello=await api('hello',{remember:fromLauncher})}
  catch(e){if(e.code!==403)throw e}
 }
 if(!hello){
  key=await ReaderSession.resume().catch(()=>'');
  if(!key)throw new Error('请在这台 Mac 上双击「打开轻阅」连接此浏览器。首次连接后，可直接打开本机地址。');
  hello=await api('hello')
 }
 fromLauncher=false;
 try{sessionStorage.setItem('session',key)}catch{}
 resident=!!hello.resident;
 if(resident){
  $('exit').textContent='暂时停止服务';
  $('residentInfo').hidden=false;
  $('residentInfo').textContent='轻阅随本机账户登录启动。关掉标签页后，服务仍在后台运行。';
  if(hello.pair){
   try{await ReaderSession.remember(hello.pair)}
   catch{toast('此浏览器未保存授权，下次请从「打开轻阅」进入。')}
  }
 }
 while(hello.waiting&&!stopped){
  $('live').textContent='等待笔记库';
  if(!mediaKey)$('rows').innerHTML='<div class="empty" role="status"><h3>正在等待笔记库</h3><p>请确认笔记库已在本机就绪。目录可用后，轻阅会自动载入。</p></div>';
  await new Promise(resolve=>setTimeout(resolve,2500));
  if(!stopped)hello=await api('hello')
 }
 mediaKey=hello.media
}
async function check(refresh=false){
 if(checking||stopped||!mediaKey)return;
 checking=true;const before=status.gen,doc=note;
 try{
  const params={path:doc?.path||'',refresh,hidden:document.hidden};
  let st,reconnected=false;
  try{st=await api('status',params)}
  catch(e){
   // Reconnect a live tab after the service is restarted. Never replay a save.
   if(e.code!==403||!resident)throw e;
   key='';await connectReader();
   if(stopped)return;
   st=await api('status',params);reconnected=true
  }
  if(stopped)return;
  updateStatus(st);
  if(st.stars)window.StarDesk?.receive(st.stars);
  if(doc?.kind==='md'&&doc===note&&!editing&&!document.hidden){
   window.retryNoteImages?.($('body'),reconnected||refresh||st.gen!==before)
  }
  if(!queryComposing&&(reconnected||st.gen!==before||st.visibilityRevision!==visibilityRevision||refresh||pendingInitial)){
   // A new record can push a visible article onto the next page in file view.
   const row=$('rows').querySelector('.row.selected')?.getBoundingClientRect(),box=$('rows').getBoundingClientRect();
   const keep=row&&row.bottom>box.top&&row.top<box.bottom&&['md','html'].includes(note?.kind);
   loadList(false,null,keep?active:'')
  }
  if(doc&&note===doc&&!st.busy&&doc.justSaved&&Date.now()-doc.justSaved<10000&&st.modified&&st.modified!==doc.time){doc.time=st.modified;doc.justSaved=0}
  else if(doc&&note===doc&&!st.busy&&st.modified!==doc.time&&!saving&&$('notice').hidden)warn(st.modified?'原文件已在其他地方更新。':'文件可能已移动或删除。');
  if(refresh){$('live').textContent='检查中';setTimeout(()=>check(),850)}
 }catch(e){if(!stopped){$('live').textContent='连接中断';if(refresh)toast(e.message)}}
 finally{checking=false}
}
function handleAction(a){
 if(gallery&&a==='prevPic')return gallery.step(-1);
 if(gallery&&a==='nextPic')return gallery.step(1);
 if(a==='reset')return resetHome();
 if(a==='more'){limit+=30;return loadList()}
 if(a==='prevHit'||a==='nextHit')return jumpHit(a==='prevHit'?-1:1);
 if(a==='reload'){if(canLeave())route({...history.state,scroll:0});return}
 if(a==='copy')return navigator.clipboard.writeText(minutesDraft?copyMinutesDraft():$('text').value).then(()=>toast('草稿已复制')).catch(()=>toast('请手动选中草稿复制'));
 if(a==='save')return save();
 if(a==='cancel'){if(canLeave())endEdit();return}
 if(a==='preview'){
  preview=!preview;$('draft').hidden=!preview;$('text').hidden=preview;
  if(preview)markdown($('draft'),$('text').value);toolbar();scroller.scrollTop=0;return
 }
 if(a==='edit')return edit();
 if(a==='focus'){document.body.classList.toggle('focus');if(gallery)return gallery.show(gallery.index);toolbar();return}
 if(a==='interactive')return Interactive.request();
 if(a==='html'){htmlText=!htmlText;renderPage();return}
 if(['plus','minus','fit'].includes(a)){
  if(note.kind==='md'){scale=scale||parseFloat(getComputedStyle($('body')).fontSize);scale=Math.max(13,Math.min(27,scale+(a==='plus'?1:-1)));$('reader').style.setProperty('--scale',scale+'px')}
  else if($('picture')){
   zoom=a==='fit'?1:Math.max(.2,Math.min(6,zoom*(a==='plus'?1.3:1/1.3)));
   const img=$('picture');
   if(gallery&&zoom!==1&&!img.classList.contains('zoomed'))img.dataset.fit=img.clientWidth;
   img.classList.toggle('zoomed',zoom!==1);img.style.width=zoom===1?'':Math.round((Number(img.dataset.fit)||Math.min(img.naturalWidth,img.parentElement.clientWidth-24,img.naturalWidth*innerHeight*.72/img.naturalHeight))*zoom)+'px'
  }
 }
}
document.addEventListener('click',e=>{
 const el=e.target.closest('button,[data-jump],.row,img.note-image');if(!el)return;
 const d=el.dataset;
 if('close' in d){closePanels();return}
 if(d.star){
  if(window.StarDesk)return StarDesk.toggle(d.star);
  const p=d.star;stars.has(p)?stars.delete(p):stars.add(p);writeLocal('stars',[...stars]);
  $all('[data-star]').filter(b=>b.dataset.star===p).forEach(b=>b.outerHTML=starBtn(p));
  if(tab==='star')loadList(!editing&&active===p);
  return
 }
 if(d.tab)return resetHome(d.tab);
 if(d.act)return handleAction(d.act);
 if('visibility' in d){VisibilityUI.choose(items[d.visibility]);return}
 if('versions' in d){const x=items[d.versions];modal('文章与相关记录',[x,...x.versions].map(y=>'<button data-path="'+esc(y.path)+'" class="pick"><b>'+esc(labelOf(y,true))+'</b>　'+esc(file(y.path))+'</button>').join(''));return}
 const rowEl=el.closest('.row');
 if(rowEl)return openResult(rowEl.dataset.path);
 if(d.path)return go(d.path);

 if('kind' in d){kind=d.kind;limit=30;return loadList(true)}
 if('area' in d){area=area===d.area?'':d.area;limit=30;closePanels();return loadList(true)}
 if('jump'in d){e.preventDefault();closePanels();if(!editing)readerHeadings()[+d.jump]?.scrollIntoView();return}
 if(el.matches('img.note-image')&&!el.closest('a'))modal(el.alt||'图片','<img src="'+esc(el.src)+'" alt="">',true)
});
$('onlyHidden').onclick=()=>{
 if(!ready)return;
 onlyHidden=!onlyHidden;limit=30;loadList(true)
};
function searchChanged(){
 if(!$('query').value.trim()&&note?.query)pin();
 onlyHidden=false;
 $('onlyHidden').hidden=true;
 limit=30;ready=false;clearTimeout(typing);++listId;
 typing=setTimeout(()=>{typing=null;loadList(true)},45)
}
$('query').addEventListener('compositionstart',()=>{
 // A pending search for the previous word must not read unfinished pinyin.
 queryComposing=true;clearTimeout(typing);typing=null
});
$('query').oninput=e=>{if(!e.isComposing&&!queryComposing)searchChanged()};
// Chromium can send the last input while composing. The commit needs a DOM listener.
$('query').addEventListener('compositionend',()=>{queryComposing=false;searchChanged()});
$('channel').onchange=()=>{$('scope').value='all';limit=30;loadList(true)};
$('viewMode').onchange=()=>{limit=30;loadList(true)};
$('query').onkeydown=e=>{
 if(queryComposing||e.isComposing||e.keyCode===229)return;
 if(!ready&&e.key==='Enter'){e.preventDefault();clearTimeout(typing);typing=null;const token=listId+1;loadList(false).then(()=>{if(token===listId&&ready&&items.length)openResult(items[0].path)});return}
 if(!ready||!items.length)return;
 if(e.key==='Enter'){e.preventDefault();openResult(items[Math.max(0,chosen)].path);return}
 if(!['ArrowUp','ArrowDown'].includes(e.key))return;
 e.preventDefault();chosen=Math.max(0,Math.min(items.length-1,chosen+(e.key==='ArrowDown'?1:-1)));
 $all('#rows .row').forEach((el,i)=>{el.classList.toggle('candidate',i===chosen);if(i===chosen)el.scrollIntoView({block:'nearest'})})
};
$('scope').onchange=$('sort').onchange=()=>{limit=30;loadList(true)};
$('brand').onclick=$('reset').onclick=()=>resetHome();
function resumeLocal(){
 const st=readLocal('continue');
 if(!st?.path){syncResumeButton();return}
 if(!canLeave())return;
 closePanels();
 if(active)history.replaceState({...history.state,...loc(),restore:true,ctx:prior||snapshot()},'','/');
 const next={...st,restore:true,back:true};history.pushState(next,'','/');route(next)
}
$('continue').onclick=()=>{
 const phone=window.StarDesk?.phone();
 if(!phone)return resumeLocal();
 const local=readLocal('continue'),button=$('resumePhone'),message=$('resumeNotice');
 const unit=phone.kind==='pdf'?'页':phone.kind==='gallery'?'张':'段';
 button.querySelector('span').textContent=phone.title+' · 第 '+(phone.position+1)+' '+unit;
 $('resumeLocal').hidden=!local?.path;
 $('resumeLocal').querySelector('span').textContent=local?.path||'';
 $('resumeLocal').onclick=resumeLocal;
 button.disabled=false;message.textContent='';
 button.onclick=async()=>{
  if(!canLeave())return;
  const current=readId;
  button.disabled=true;message.textContent='正在核对手机位置与本机版本…';
  try{
   const point=await StarDesk.resume(phone.rev);
   if(!$('resumeOptions').open||current!==readId)return;
   closePanels();
   if(active)history.replaceState({...history.state,...loc(),restore:true,ctx:prior||snapshot()},'','/');
   const next={path:point.path,back:true,ctx:snapshot()};
   // Keep the local bookmark intact. No quotation or mobile marker in browser history.
   history.pushState(next,'','/');route({...next,phone:point})
  }catch(e){message.textContent=e.message}
  finally{button.disabled=false}
 };
 openPanel('resumeOptions')
};
$('resumeOptions').onclose=()=>{
 $('resumePhone').onclick=null;
 for(const b of ['resumePhone','resumeLocal'])$(b).querySelector('span').textContent='';
 $('resumeNotice').textContent=''
};
$('refresh').onclick=()=>check(true);
$('back').onclick=backToList;
$('category').onclick=()=>openPanel('categories');
$('options').onclick=()=>openPanel('preferences');
$('menu').onclick=()=>openPanel('settings');
$('outline').onclick=$('crumb').onclick=()=>{
 // The HTML frame loads after the initial toolbar render.
 if(note?.kind==='html')drawSide();
 const meta=$('meta').cloneNode(true);
 meta.querySelector('button')?.remove();
 const info=document.createElement('small');
 info.textContent=Array.from(meta.querySelectorAll('span'),s=>s.textContent).join(' · ')||meta.textContent;
 $('headerDetails').hidden=$('headerToggle').hidden;
 $('headerDetails').replaceChildren($('title').textContent,info);
 if($('documentPath'))$('documentPath').textContent=$('crumb').title;
 openPanel('contents')
};
$all('dialog').forEach(d=>d.addEventListener('click',e=>{
 if(e.target!==d)return;
 const r=d.getBoundingClientRect();
 if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom){if(d===drawer)closeMarks();else d.close()}
}));
$('text').oninput=()=>{dirty=$('text').value!==note.text.replace(/\r\n?/g,'\n')};
$('close').onclick=()=>$('dialog').close();
$('help').onclick=()=>{closePanels();modal('使用轻阅','<p>点阅读区「标注」查看当前版本的记录，选中正文后点「划线」直接保存，或点「写想法」添加备注。原译对照两侧按各自版本保存。补充想法要先预览、再确认保存。左栏可选按文章或按文件，检索正文、标注或我的想法。双引号匹配短语。上下键选结果，回车打开。阅读时搜索不会换文，Esc 恢复查找前的列表。在 Markdown 目录点「从这里续读」，顶栏就会显示「续读」，点击可返回记下的位置。拖动中间的竖线调整两栏宽度，浏览器会记住设置。双击竖线恢复默认。点右上角目录图标查看文中标题、同目录文件和完整路径。专注阅读会收起列表，按 Esc 返回分栏。</p><p>在左栏点条目右侧的「…」，可单独收起文件，或点「平时不显示此目录…」先预览范围。默认包含子目录，取消勾选就只收起本层。要同时选择多个目录，点「分类」旁的筛选按钮，进入「管理平时不显示」→「添加目录」。输入关键词仍能搜到收起的资料，点「平时不显示」可只看这些命中。</p><p>按 ⌘ K 搜索。支持多个关键词，以空格分开。Markdown 和 HTML 支持正文搜索，图片和 PDF 支持文件名与路径。未筛选时，网页目录中的同文版本归到一行。</p><p>点击资料直接阅读。笔记双链和本地附件留在轻阅，外部网站在新标签打开。HTML 默认静态阅读，可切换纯文字。可信的单文件演示可点「交互阅读」，确认后在隔离窗口翻页和查看图表。退出后返回原阅读位置。已配置双文件编辑时，打开配套纪要 HTML，点「编辑」修改人员、待办和正文。点「保存」或按 ⌘ S 同步更新原 HTML 和同名 Markdown。PDF 使用浏览器内置阅读器。</p><p>编辑 Markdown 后点击保存或按 ⌘ S。写入前会校验原文版本，在本机「资源库 / Application Support / 轻阅 / 保存前备份」保留原件。未保存的草稿仅在当前页面。</p><p>打开期间约每 20 秒检查目录变化，页面上方可手动刷新。最近打开的路径和旧星标只保留在此浏览器。要在手机阅读，请在「我的星标」连接移动书架。此后在任一台已连接电脑点星，同篇会优先上架中译稿。取消最后一颗星会撤回星标授权，单独开放的目录不受影响。退出服务后双击「打开轻阅」重新启动。</p>')};
$('exit').onclick=async()=>{
 if(saving||unsent()||Quick.pending()){toast('请先处理未保存的内容。');return}
 const prompt=resident?'暂时停止轻阅？其他页面也会断开。下次登录 Mac 或双击「打开轻阅」会重新启动。':'退出轻阅本地服务？其他轻阅页面也会断开。';
 if(!confirm((dirty?'退出会丢弃未保存的草稿。':'')+prompt))return;
 try{
  await api('bye');stopped=true;listId++;dirty=false;
  try{sessionStorage.removeItem('session')}catch{}
  document.body.innerHTML='<div class="empty"><h2>轻阅已停止</h2><p>双击「打开轻阅」即可继续。'+(resident?'下次登录 Mac 会自动启动。':'')+'</p></div>'
 }catch(e){toast(e.message)}
};
window.onpopstate=e=>{
 if(stopped)return;
 if(Quick.pending()||!discardMark()||!canLeave()){history.pushState({path:active,back:true},'','/');return}
 restoreList(e.state?.ctx);
 route(e.state||{path:''})
};
window.onbeforeunload=e=>{rememberPage();if(dirty||saving||unsent()||Quick.pending()){e.preventDefault();e.returnValue=''}};
window.onkeydown=e=>{
 if(stopped||e.defaultPrevented||document.querySelector('dialog[open]')||e.isComposing)return;
 if(gallery&&gallery.index>=0&&!e.target.closest('input,textarea,select')&&['ArrowLeft','ArrowRight','Escape'].includes(e.key)){
  e.preventDefault();return e.key==='Escape'?gallery.show(-1):gallery.step(e.key==='ArrowLeft'?-1:1)
 }
 if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='s'&&editing){e.preventDefault();save()}
 if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();searchHere()}
 if(e.key==='Escape'&&e.target===$('query')&&pinned&&prior){
  e.preventDefault();restoreList(prior);scroller.focus();return
 }
 if(e.key==='Escape'&&document.body.classList.contains('focus')){
  document.body.classList.remove('focus');if(gallery)gallery.show(gallery.index);else if(note)toolbar()
 }
};
mobile.addEventListener('change',()=>{
 if(stopped)return;
 if(mobile.matches&&(editing||document.body.classList.contains('focus')))document.body.classList.add('show-reader');
 if(!mobile.matches&&!active&&!editing)previewFirst()
});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)check()});
// Wait for the deferred selection tools before opening a restored article.
document.addEventListener('DOMContentLoaded',async()=>{
 try{
  await connectReader();
  if(stopped)return;
  if(window.StarDesk)await StarDesk.init();
  const first=history.state;
  if(first.path){
   if(first.ctx)await restoreList(first.ctx,first.path);
   else await loadList(false,null,first.path);
   await route(first);
   if(active===first.path)revealSelection()
  }else await loadList(true);
  check();setInterval(()=>check(),4200)
 }catch(e){$('rows').innerHTML=errorFrame(e);$('live').textContent='未连接'}
},{once:true});

// Compare only named versions in a single capture directory.
function pairRole(d){
 if(!d||!['html','md'].includes(d.kind))return '';
 const dir=folder(d.path);
 if(!/^Learning\/web\/.+\//.test(dir)||/^(digest|[\d_-]+|articles|assets|reports|attachments)$/i.test(file(dir)))return '';
 const stem=file(d.path).toLowerCase().replace(/\.[^.]+$/,'');
 if(/^(index|transcript|article([._-](en|full|only))*)$/.test(stem))return '原文';
 if(!/^(article|translation|enriched)([._-](zh|cn|edited|full|only|enriched|v?\d+))*$/.test(stem))return '';
 if(stem.includes('enriched'))return '增强解读';
 if(stem.includes('edited'))return '修订稿';
 return /zh|cn|translation/.test(stem)?'普通译稿':''
}

// A shared line needs unique, literal evidence on both sides. Reject crossings.
function pairLinks(left,right){
 function collect(box){
  const keys=new Map();
  for(const p of box.querySelectorAll(':scope > p,:scope > blockquote,:scope > pre')){
   const text=p.textContent.trim().replace(/\s+/g,' ');
   const ids=[...new Set(text.match(/[A-Za-z][\w.-]{3,}|\b\d+(?:\.\d+)?%?/g)||[])];
   const tokens=[...p.querySelectorAll('a[href]')].map(a=>a.getAttribute('href')).filter(h=>/^https?:/.test(h));
   if(text.length>=24)tokens.push('='+text);
   if(ids.length>=3&&ids.some(t=>/\d/.test(t)))tokens.push(ids.join('|'));
   for(const key of new Set(tokens))keys.set(key,keys.has(key)?null:p)
  }
  return keys
 }
 const a=collect(left),b=collect(right),pairs=[];
 for(const [key,x] of a){
  const y=b.get(key);
  if(x&&y&&!pairs.some(([l,r])=>l===x&&r===y))pairs.push([x,y])
 }
 const ordered=pairs.filter(([x,y])=>pairs.every(([l,r])=>l===x&&r===y||
  l!==x&&r!==y&&l.compareDocumentPosition(x)===r.compareDocumentPosition(y)))
 // Require a second nearby anchor in the same order, even for unique URLs.
 const pos=[left,right].map(box=>new Map(Array.from(box.children,(p,i)=>[p,i])));
 return ordered.filter(([x,y],i)=>[ordered[i-1],ordered[i+1]].some(row=>{
  if(!row)return false;
  const a=pos[0].get(row[0])-pos[0].get(x),b=pos[1].get(row[1])-pos[1].get(y);
  return Math.max(Math.abs(a),Math.abs(b))<=3&&Math.abs(a-b)<=1
 }))

}

$('compare').onclick=()=>{
 if(!note||editing)return;
 pin();
 const doc=note,dialog=$('parallel'),grid=$('pairGrid'),info=$('pairInfo'),sync=$('pairSync'),align=$('pairAlign');
 const dir=folder(doc.path),key='pair:'+dir;
 const files=[doc,...doc.related].filter(d=>folder(d.path)===dir&&pairRole(d))
  .sort((a,b)=>file(a.path).localeCompare(file(b.path),'en'));
 const originals=files.filter(d=>pairRole(d)==='原文'),translations=files.filter(d=>pairRole(d)!=='原文');
 const revised=translations.filter(d=>pairRole(d)==='修订稿'),normal=translations.filter(d=>pairRole(d)==='普通译稿');
 const saved=readLocal(key);
 const preferred=(list,i)=>list.find(d=>d.path===saved[i]);
 const defaults=revised.length?revised:normal;
 const origin=originals.find(d=>file(d.path)==='article.md')||originals.find(d=>d.kind==='md')||originals[0];
 const keep=doc.fromQuote||doc.query?.trim()||scroller.scrollTop>0;
 const chosen=[originals.includes(doc)?doc:preferred(originals,0)||origin,
  translations.includes(doc)&&keep?doc:preferred(translations,1)||(defaults.length===1?defaults[0]:null)];
 const cache=new Map(),panes=[],views=[],raw=[false,false],seq=[0,0];
 let pairs=[],linked=true,manual=false,first=null,driver=-1;
 const hit=$('body').querySelector('.found.current'),bounds=scroller.getBoundingClientRect();
 const start=hit&&hit.getBoundingClientRect().bottom>bounds.top&&hit.getBoundingClientRect().top<bounds.bottom?hit:$('body').children[loc().block];
 const source=start?.closest('#body > *');
 $('pairTitle').textContent=doc.title;
 $('pairExit').onclick=()=>dialog.close();
 grid.replaceChildren();info.textContent='';
 dialog.onclose=()=>{
  if(dialog.open)return;
  Quick.detachPair();seq[0]++;seq[1]++;grid.replaceChildren();cache.clear();
  sync.onclick=align.onclick=dialog.onclose=null
 };
 dialog.showModal();
 function status(){
  sync.disabled=!pairs.length;align.disabled=!views[0]||!views[1]||raw.some(Boolean);
  sync.textContent=pairs.length?(linked?'联动中':'开启联动')+' · '+pairs.length:'独立滚动';
  sync.setAttribute('aria-pressed',String(linked&&pairs.length>0));
  align.textContent=manual?'取消对齐':'手动对齐';
  info.textContent=manual?(first?'再点另一栏的对应段落':'请点选一段，再点另一栏对应的段落'):
   !chosen[0]?(originals.length?'请选择原文':'未找到原文'):!chosen[1]?(defaults.length?'请选择译稿，核对文件名、修改时间和首段':translations.length?'只有增强解读，可选作参考':'未找到译稿'):
   raw.some(Boolean)?'原版查看中，切回纯文字可对齐':
   linked&&pairs.length?'仅在带绿色标记的对应段落联动，其他位置独立滚动':'两栏独立滚动，可手动指定对应段落';
  grid.classList.toggle('pairPicking',manual)
 }
 function reset(){
  first=null;manual=false;driver=-1;
  grid.querySelectorAll('.paired,.pairFirst').forEach(p=>p.classList.remove('paired','pairFirst'));
  pairs=views[0]&&views[1]&&!raw.some(Boolean)&&pairRole(chosen[1])!=='增强解读'?pairLinks(...views):[];
  pairs.flat().forEach(p=>p.classList.add('paired'));status()
 }
 sync.onclick=()=>{linked=!linked;status()};
 align.onclick=()=>{manual=!manual;first?.p.classList.remove('pairFirst');first=null;status()};
 function read(d){
  if(!cache.has(d.path))cache.set(d.path,(async()=>{
   const data=d.kind==='html'?await api('annotation-text',{path:d.path}):d===doc?doc:await api('read',{path:d.path});
   if(d.rev&&d.rev!==data.rev)throw Error('文件已变化，请重新打开文章');
   d.rev=data.rev;return data.text
  })());
  return cache.get(d.path)
 }
 function choose(i,d){
  chosen[i]=d;raw[i]=false;
  if(chosen.every(Boolean))writeLocal(key,chosen.map(x=>x.path));
  show(i)
 }
 async function show(i){
  const id=++seq[i],d=chosen[i],list=i?translations:originals,section=panes[i];
  Quick.detachPair(i);views[i]=null;reset();
  const head=document.createElement('div'),box=document.createElement('div');
  section.replaceChildren(head,box);head.className='pairHead';box.className='pairScroll';
  head.innerHTML='<b>'+(i?'译文':'原文')+'</b><select aria-label="'+(i?'选择译稿':'选择原文')+'"><option value="">查看版本详情</option>'+
   list.map((x,j)=>'<option value="'+j+'">'+pairRole(x)+' · '+esc(file(x.path))+'</option>').join('')+'</select>';
  const select=head.querySelector('select');
  select.value=d?String(list.indexOf(d)):'';
  select.onchange=()=>select.value===''?(chosen[i]=null,show(i)):choose(i,list[+select.value]);
  select.disabled=!list.length;
  function action(label,fn){
   const b=document.createElement('button');b.textContent=label;b.onclick=fn;head.append(b)
  }
  if(!d){
   box.classList.add('pairChoices');
   if(!list.length)box.textContent=i?'未找到译稿。可沿用原有翻译流程，保存后再打开对照。':'未找到原文';
   if(i&&!defaults.length)info.textContent=list.length?'只有增强解读，可选作参考':'未找到译稿';
   for(const x of list){
    const b=document.createElement('button');
    b.innerHTML='<b>'+pairRole(x)+' · '+esc(file(x.path))+'</b><small>修改于 '+new Date(x.time).toLocaleString('zh-CN')+'</small><span>正在读取首段…</span>';
    b.onclick=()=>choose(i,x);box.append(b);
    read(x).then(t=>{
     const first=t.replace(/^---\s*\n[\s\S]*?\n---\s*\n/,'').split(/\n+/).find(l=>l.trim()&&!/^#/.test(l));
     b.lastChild.textContent=first||'没有可预览的段落'
    }).catch(()=>b.lastChild.textContent='首段暂不可用')
   }
   return
  }
  box.addEventListener('copy',e=>{
   const selection=window.getSelection();
   if(!selection?.toString()||!box.contains(selection.anchorNode)||!box.contains(selection.focusNode))return;
   info.textContent='已复制'+(i?'右侧':'左侧')+' · '+pairRole(d)+' · '+file(d.path)
  });
  if(i&&revised.length&&!revised.includes(d))action('切换修订稿',()=>revised.length===1?choose(i,revised[0]):(chosen[i]=null,show(i)));
  if(d.kind==='html')action(raw[i]?'纯文字':'原版',()=>{raw[i]=!raw[i];show(i)});
  box.textContent='读取中…';
  try{
   const text=await read(d);
   if(id!==seq[i]||!dialog.open)return;
   if(raw[i]){Quick.frame(box,d,false,'',i);return}
   box.replaceChildren();box.classList.add('prose');
   if(d.kind==='md')window.renderNote(box,text,d.path,{assetUrl:target=>media(d.path,{target}),openLink:()=>{info.textContent='请退出对照后打开笔记链接'}});
   else for(const line of text.split('\n')){const p=document.createElement('p');p.textContent=line;box.append(p)}
   views[i]=box;Quick.attach(box,d,d.kind==='html',i,null,()=>{raw[i]=true;show(i)});
   if(d===doc&&source){
    const target=Array.from(box.children).find(p=>p.textContent===source.textContent);
    if(target&&scroller.scrollTop>0){
     box.scrollTop+=target.getBoundingClientRect().top-box.getBoundingClientRect().top-48;
     target.classList.add('pairReturn')
    }
   }
   reset();
   const anchor=grid.querySelector('.pairReturn');
   const match=anchor&&pairs.find(row=>row.includes(anchor));
   if(match&&linked){
    const j=match[0]===anchor?1:0;
    views[j].scrollTop+=match[j].getBoundingClientRect().top-views[j].getBoundingClientRect().top-48
   }
   for(const event of ['wheel','touchstart','pointerdown','keydown'])box.addEventListener(event,()=>driver=i,{passive:true});
   box.tabIndex=0;
   box.onscroll=()=>{
    if(driver!==i||!linked||manual)return;
    const top=box.getBoundingClientRect().top+48;
    const match=pairs.find(row=>{const r=row[i].getBoundingClientRect();return r.top<=top&&r.bottom>=top});
    if(match){
     const other=views[1-i];
     other.scrollTop+=match[1-i].getBoundingClientRect().top-other.getBoundingClientRect().top-48
    }
   };
   box.addEventListener('click',e=>{
    if(!manual)return;
    e.preventDefault();e.stopPropagation();
    const p=e.target.closest('.pairScroll > *');if(!p)return;
    if(!first||first.i===i){first?.p.classList.remove('pairFirst');first={i,p};p.classList.add('pairFirst');status();return}
    const row=i?[first.p,p]:[p,first.p];
    first.p.classList.remove('pairFirst');first=null;manual=false;linked=true;driver=-1;
    pairs=pairs.filter(old=>old[0]!==row[0]&&old[1]!==row[1]);pairs.push(row);
    grid.querySelectorAll('.paired').forEach(el=>el.classList.remove('paired'));
    pairs.flat().forEach(el=>el.classList.add('paired'));
    row.forEach((el,j)=>views[j].scrollTop+=el.getBoundingClientRect().top-views[j].getBoundingClientRect().top-48);status()
   },true)
  }catch(e){if(id===seq[i])box.textContent='读取失败。'+e.message}
 }
 for(let i=0;i<2;i++){const section=document.createElement('section');panes.push(section);grid.append(section)}
 show(0);show(1)
};

function openResult(path){
 return go(path,'','',!!items.find(x=>x.path===path)?.album)
}
// Directory is always part of the identity. Titles are display-only.
function pictureTopic(path){
 const dir=folder(path),parts=dir.split('/'),leaf=file(dir),stem=file(path).replace(/\.[^.]+$/,'');
 const date=/^20\d{2}[-_.]?[01]\d[-_.]?[0-3]\d[_ .-]+/;
 const assets=/^(?:images?|imgs?|assets|infographics|inline-illustrations|illustrations|diagrams|图片|charts|screenshots-raw|cover-options|images-yellow|images[_-]v\d+|inline-illustrations[-_].+|xhs-final|.*界面截图)$/i;
 const cards=/^(?:cards(?:[-_].*)?|monograph-v\d+)$/i;
 const page=stem.match(/^(\d{1,4})[_ .-]/);
 const number=page?+page[1]:/封面|^cover\b/i.test(stem)?0:1;
 function group(kind,title,n=number,identity=''){
  return {title,number:n,key:JSON.stringify([dir,kind,identity])}
 }
 if(parts.length>=3&&dir.startsWith('Work/KnowledgeCards/'))return group('work',titleAt(2));
 const single=()=>group('single',stem,0,path);
 const series=m=>group('series',m[1].trim(),+m[2],m[1].trim());
 if(/(?:^|[_ .-])20\d{2}[-_.]?[01]\d[-_.]?[0-3]\d$/.test(stem))return single();
 const dated=date.test(stem);
 if(dated){
  const m=stem.replace(date,'').match(/^(.+?)[_ .-]+(\d{1,4})(?:[_ .-]|$)/);
  if(m&&/[^\d_ .-]/.test(m[1]))return series(m)
 }
 function titleAt(i){
  const title=parts[i].replace(date,'').replace(/_\d{4}\.\d{4,5}(?:v\d+)?$/,'').replaceAll('_',' ');
  const suffix=parts.slice(i+1).filter(x=>!/^cards$/i.test(x));
  return [title||parts[i],...suffix].join(' · ')
 }

 const card=parts.findIndex(x=>cards.test(x));
 if(card>=0){
  const research=dir.startsWith('Learning/research/')&&parts.length>2;
  return group('cards',titleAt(research?2:Math.max(0,card-1)))
 }
 // Match retrieval._LOCALIZED_ASSETS. Preserve the locale in the title and the full path in the key.
 const localized=leaf.match(/^(?:images?|imgs?|assets)[._-]([a-z]{2}(?:[-_][a-z]{4})?(?:[-_](?:[a-z]{2}|[0-9]{3}))?)$/i);
 if(parts.length>1&&(assets.test(leaf)||localized)){
  const i=parts.length-2;
  const title=titleAt(i).replace(' · '+leaf,'');
  const locale=localized?.[1].replaceAll('_','-');
  return group('assets',locale?title+' · '+(/^zh-cn$/i.test(locale)?'中文版':locale):title)
 }
 if(date.test(leaf)&&/^(Learning|Work|Life)$/.test(parts[0]))return group('collection',titleAt(parts.length-1));
 if(dir&&(/^(?:\d{1,4}|cover)$/i.test(stem)||/^(?:article_images|xhs)[_-].+/i.test(leaf)))return group('pages',titleAt(parts.length-1));
 if(dated)return single();
 if(page)return dir&&date.test(leaf)?group('pages',titleAt(parts.length-1)):single();
 const m=stem.match(/^(.+?)[_ .-]+(\d{1,4})(?:[_ .-]+.*)?$/)||stem.match(/^(.*[^\d_ .-])(\d{1,4})$/);
 return m&&/[^\d_ .-]/.test(m[1])?series(m):single()
}
function sortPics(pics){
 const collator=new Intl.Collator('zh-CN',{numeric:true});
 const order=new Map(pics.map(x=>[x.path,pictureTopic(x.path).number]));
 return pics.sort((a,b)=>order.get(a.path)-order.get(b.path)||collator.compare(file(a.path),file(b.path)))
}
async function albumFiles(path){
 const key=pictureTopic(path).key;
 const result=await api('search',{phase:1,files:true,kind:'image',limit:1000000,names:true});
 return sortPics(result.items.filter(x=>pictureTopic(x.path).key===key))
}
async function albumSearch(params){
 const albums=!params.files&&!params.saved&&(!params.kind||params.kind==='image');
 let result=await api('search',{...params,albums});
 if(!albums)return result;
 // Existing sessions can keep their service running until the next normal restart.
 if(result.albums&&result.albums!=='structure1')result=await api('search',params);
 if(result.albums!=='structure1'&&result.state.counts.image&&params.channel==='all'){
  if(result.items.length===result.total&&!result.items.some(x=>x.kind==='image'))return result;
  if(result.total>result.items.length)result=await api('search',{...params,limit:result.total});
  const groups=new Map(),rows=[];
  for(const x of result.items){
   if(x.kind!=='image'){rows.push(x);continue}
   const dir=pictureTopic(x.path).key;
   if(!groups.has(dir)){groups.set(dir,[]);rows.push(x)}
   groups.get(dir).push({...x})
  }
  result.total=rows.length;result.items=rows.slice(0,params.limit);
  if(params.q&&groups.size){
   const all=await api('search',{phase:1,files:true,kind:'image',limit:result.state.counts.image});
   groups.clear();
   for(const x of all.items){
    const dir=pictureTopic(x.path).key;
    if(!groups.has(dir))groups.set(dir,[]);
    groups.get(dir).push(x)
   }
  }
  for(const x of result.items)if(x.kind==='image'){
   const pics=groups.get(pictureTopic(x.path).key);
   if(pics?.length>1)x.album=pics
  }
 }
 for(const row of result.items)if(row.album)sortPics(row.album);
 return result
}
function openAlbum(doc,pics,st){
 const grid=document.createElement('div'),body=$('body'),dir=folder(doc.path);
 grid.className='albumGrid';grid.tabIndex=0;
 const {title,key}=pictureTopic(doc.path);
 const layer=document.createElement('div');
 layer.className='albumOverlay';
 layer.setAttribute('role','group');
 layer.setAttribute('aria-label','图集预览');
 layer.innerHTML='<button class="picArrow" data-act="prevPic" aria-label="上一张" title="上一张（←）">'+ico('back')+'</button>'+
  '<div class="canvas" tabindex="0" role="button" aria-label="收起大图"></div>'+
  '<button class="picArrow" data-act="nextPic" aria-label="下一张" title="下一张（→）">'+ico('right')+'</button>'+
  '<span class="picPosition" role="status"></span>';
 const canvas=layer.querySelector('.canvas'),[prev,next]=layer.querySelectorAll('.picArrow');
 layer.onclick=e=>{if(!e.target.closest('button'))show(-1)};
 canvas.onkeydown=e=>{
  if(e.key==='Enter'||e.key===' '){e.preventDefault();show(-1)}
 };
 let touch=null;
 canvas.ontouchstart=e=>{touch=zoom===1&&e.touches.length===1?e.touches[0]:null};
 canvas.ontouchcancel=()=>{touch=null};
 canvas.addEventListener('touchend',e=>{
  if(!touch||zoom!==1)return;
  const dx=e.changedTouches[0].clientX-touch.clientX,dy=e.changedTouches[0].clientY-touch.clientY;
  touch=null;
  if(Math.abs(dx)>48&&Math.abs(dx)>1.5*Math.abs(dy)){
   e.preventDefault();gallery.step(dx<0?1:-1)
  }
 },{passive:false});
 grid.innerHTML=pics.map((x,i)=>'<button class="tile" data-pic="'+i+'" title="'+esc(file(x.path))+'"><img alt="" loading="lazy" decoding="async" src="'+esc(media(x.path))+'"><span>'+esc(file(x.path))+'</span></button>').join('');
 if(doc.query){
  const match=pics.findIndex(x=>x.path===doc.path);
  grid.children[match]?.classList.add('picHit')
 }
 grid.onclick=e=>{const tile=e.target.closest('.tile');if(tile)show(+tile.dataset.pic)};
 gallery={index:-1,show,refresh(rows){
  const updated=rows.find(r=>r.album&&pictureTopic(r.path).key===key)?.album;
  if(!updated||updated.length===pics.length&&updated.every((x,j)=>x.path===pics[j].path&&x.time===pics[j].time))return;
  const current=pics[this.index],scroll=grid.scrollTop;
  if(current&&!updated.some(x=>x.path===current.path))return;
  openAlbum(doc,updated,st);
  body.firstChild.scrollTop=scroll;
  if(current)gallery.show(updated.findIndex(x=>x.path===current.path));
 },step(delta){
  const next=this.index+delta;
  if(next>=0&&next<pics.length)show(next)
 }};
 $('marks').hidden=$('compare').hidden=true;
 $('outline').disabled=$('crumb').disabled=false;
 drawSide();
 function show(i){
  const last=gallery.index;
  if(grid.isConnected)pin();
  gallery.index=i;zoom=1;body.className='';
  const x=pics[i];
  setPageTitle(x?file(x.path):title,dir||title,x?.path||dir||doc.path);
  $('meta').textContent=x?(i+1)+' / '+pics.length+'　'+sz(x.size):pics.length+' 张图片　·　按序号排列';
  if(!x){
   $('actions').innerHTML=button('focus',document.body.classList.contains('focus')?'退出专注':'专注');
   layer.remove();canvas.replaceChildren();grid.inert=false;
   if(!grid.isConnected)body.replaceChildren(grid);
   if(last>=0){
    const tile=grid.children[last];
    tile.focus({preventScroll:true});
    const rect=tile.getBoundingClientRect(),view=grid.getBoundingClientRect();
    if(rect.bottom<=view.top||rect.top>=view.bottom)tile.scrollIntoView({block:'nearest'})
   }
   else if(doc.query)grid.children[pics.findIndex(pic=>pic.path===doc.path)]?.scrollIntoView({block:'nearest'});
   return
  }
  $('actions').innerHTML=starBtn(x.path)+button('minus','－')+button('fit','适应')+button('plus','＋');
  prev.hidden=i===0;next.hidden=i===pics.length-1;
  layer.querySelector('.picPosition').textContent=(i+1)+' / '+pics.length;
  grid.inert=true;
  if(!layer.isConnected)body.append(layer);
  canvas.innerHTML='<img draggable="false" id="picture" alt="'+esc(file(x.path))+'" src="'+esc(media(x.path))+'">';
  canvas.scrollTo(0,0);
  if(!layer.contains(document.activeElement)||document.activeElement.hidden)canvas.focus({preventScroll:true});

 }
 show(-1)
}

// A failed thumbnail can predate the file becoming local. Retry just that
// image, leaving the current article, album order and scroll position alone.
const imageRetries=new WeakMap();
document.addEventListener('load',event=>{
 const img=event.target;
 if(imageRetries.delete(img)&&img.matches('.albumGrid .tile img'))img.alt='';
},true);
document.addEventListener('error',event=>{
 const img=event.target;
 if(!(img instanceof HTMLImageElement)||!img.isConnected||
    !img.matches('#picture,#rows .row img,.albumGrid .tile img'))return;
 const src=img.src,attempt=imageRetries.get(img)||0;
 if(attempt<2){
  imageRetries.set(img,attempt+1);
  if(img.matches('.albumGrid .tile img'))img.alt='正在重新加载…';
  setTimeout(()=>{
   if(img.isConnected&&img.src===src&&!img.naturalWidth)img.src=src
  },attempt===0?1500:5000);
  return
 }
 if(img.id==='picture'){
  const retry=document.createElement('button');
  retry.textContent='图片暂不可用，点此重试';
  retry.onclick=()=>{retry.remove();imageRetries.delete(img);img.hidden=false;img.src=src};
  img.hidden=true;img.after(retry)
 }else if(img.matches('.albumGrid .tile img'))img.alt='点此重新打开图片';
},true);
