'use strict';
const $=id=>document.getElementById(id);
const uid=location.hash.slice(1);
history.replaceState(null,'','/');
const msg={
  stale:'资料有变化，请刷新后再试。',private:'这份资料标记为私密或包含疑似凭据，不能上架。',
  empty:'尚无可读内容',large:'资料超出限制',unsafe:'资料不在可读范围',pending:'等待文件同步',
  different:'版本不同，请在点星的电脑上核对',missing:'等待文件到达',
  ready:'已上架',capacity:'星标数量已达上限',changed:'原文件已变化，需要核对',busy:'请稍后再试。'
};
let files=[],stars=new Map(),current=null,favorites=false,seq=0,stamp=0,timer,writing=false,locked=false;
const elem=(tag,text,cls='')=>{
  const node=document.createElement(tag);
  node.className=cls;
  node.textContent=text;
  return node
};
const name=p=>p.split('/').pop();
const fileStar=p=>stars.get(p.normalize());
function notice(text){
  clearTimeout(timer);
  $('notice').textContent=text;$('notice').hidden=false;
  timer=setTimeout(()=>$('notice').hidden=true,4200)
}
function clear(){
  seq++;
  current=null;
  document.body.classList.remove('reading');
  $('body').replaceChildren();
  document.querySelector('article').hidden=true;
  $('empty').hidden=false
}
function seal(){
  if(locked)return;
  locked=true;clear();files=[];stars.clear();$('search').value='';
  document.body.replaceChildren(elem('p','本次阅读已结束。请在这台 Mac 上重新打开「电脑星标」。'))
}
async function post(action,args={}){
  if(locked)throw new Error('closed');
  const res=await fetch('/api/desk/'+action,{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(args),
    credentials:'same-origin',cache:'no-store',redirect:'error',signal:AbortSignal.timeout(30000)
  });
  if(res.status===401)seal();
  const data=await res.json();
  if(!res.ok||locked)throw new Error(data.error||'closed');
  return data
}
function issue(error){
  if(!locked)notice(msg[error.message]||'暂时无法读取，请确认文件已同步到本机。')
}
function label(b,item,full=false){
  const star=fileStar(item.path);
  b.textContent=(star?'★':'☆')+(full?(star?' 取消星标':' 加星标'):'');
  b.setAttribute('aria-label',(star?'取消星标':'加星标')+' · '+item.path);
  b.setAttribute('aria-pressed',String(!!star));
  b.disabled=writing||(!star&&!item.file);
  b.onclick=()=>toggle(item,star);
  if(full)$('state').textContent=star?msg[star.state]||'待上架':''
}
function render(){
  const q=$('search').value.trim().normalize().toLocaleLowerCase();
  const list=$('files'),before=list.scrollTop;
  const data=favorites?[...stars.values()]:files;
  const rows=q?data.filter(f=>f.path.normalize().toLocaleLowerCase().includes(q)):data;
  $('library').setAttribute('aria-pressed',String(!favorites));
  $('favorites').setAttribute('aria-pressed',String(favorites));
  $('heading').textContent=q?'搜索结果':favorites?'我的星标':'最近更新';
  $('total').textContent=rows.length.toLocaleString('zh-CN');
  list.replaceChildren();
  const more=elem('button','显示更多');
  more.id='more';
  let pos=0;
  function append(amount=60){
    more.remove();
    for(const f of rows.slice(pos,pos+amount)){
      const row=elem('div','','row'+(current?.path===f.path?' active':''));
      const button=elem('button',name(f.path),'item'),star=elem('button','','star');
      const s=fileStar(f.path);
      button.append(elem('small',[f.path.split('/').slice(0,-1).join(' / ')||'笔记库',
        s?msg[s.state]||'待上架':''].filter(Boolean).join(' · ')));
      button.title=f.path;
      button.onclick=()=>openFile(f);
      label(star,f);
      row.append(button,star);list.append(row)
    }
    pos+=amount;
    if(pos<rows.length)list.append(more)
  }
  more.onclick=()=>append();
  append(Math.max(60,Math.ceil(before/50)+60));
  if(!rows.length)list.append(elem('p',q?'没有找到匹配文件。':favorites?'在笔记库点星即可收藏。':'暂无可用资料。'));
  list.scrollTop=before;
  if(current)label($('star'),current,true)
}
function commit(data){
  const ids=new Map(files.map(f=>[f.path.normalize(),f.file]));
  const ordered=data.items.sort((a,b)=>b.at-a.at);
  stars=new Map(ordered.map(s=>[s.path.normalize(),{...s,file:ids.get(s.path.normalize())}]));
  render()
}
async function update(fresh=false){
  if(locked||writing)return;
  const id=++stamp;
  try{
    const all=fresh?await post('browse'):null;
    const data=await post('list');
    if(id!==stamp||locked)return;
    if(all){
      files=all.items.sort((a,b)=>b.modified-a.modified).map(f=>({path:f.path,file:f.id}));
      if(current){
        const next=files.find(f=>f.path===current.path);
        if(next)current=next;else clear()
      }
    }
    if(fresh||JSON.stringify([...stars.values()].map(({file,...s})=>s))!==JSON.stringify(data.items.sort((a,b)=>b.at-a.at)))
      commit(data)
  }catch(e){issue(e)}
}
async function toggle(item,star){
  if(writing)return;
  writing=true;stamp++;
  try{
    const data=await (star?post('remove',{id:star.id}):post('add',{file:item.file}));
    writing=false;
    const via=[data.withdrawn?.sibling?'同篇的其他星标':'',data.withdrawn?.directory?'已开放目录':''].filter(Boolean);
    commit(data);notice(star?'已撤回'+(via.length?' · 仍可通过'+via.join('和')+'阅读':''):'已收藏 · 正在准备手机阅读');
    setTimeout(()=>update(),1100)
  }catch(e){issue(e)}
  finally{writing=false}
}
async function openFile(item){
  if(!item.file){notice('请先刷新笔记库。');return}
  const id=++seq;
  try{
    const data=await post('read',{file:item.file});
    if(locked||seq!==id)return;
    current=item;
    document.querySelector('article').hidden=false;
    $('empty').hidden=true;
    document.body.classList.add('reading');
    $('kind').textContent=({html:'HTML · 纯文字',md:'Markdown',gallery:'图片',pdf:'PDF · 首页预览'})[data.kind];
    const body=$('body');
    body.replaceChildren(elem('h2',data.title||name(item.path)));
    if(data.image){
      const img=elem('img','');
      img.alt=name(item.path);
      img.src='data:image/jpeg;base64,'+data.image;
      body.append(img)
    }
    for(const block of data.blocks||[])body.append(elem(block.type==='h2'?'h3':'p',block.text));
    body.scrollTop=0;
    render()
  }catch(e){issue(e)}
}
$('back').onclick=()=>{clear();render()};
$('search').oninput=()=>{ $('files').scrollTop=0;render() };
for(const id of ['favorites','library'])$(id).onclick=()=>{
  if(locked)return;
  favorites=id==='favorites';$('search').value='';$('files').scrollTop=0;clear();render();update()
};
$('exit').onclick=async()=>{try{await post('exit')}catch{}finally{seal()}};
$('refresh').onclick=()=>{clear();update(true)};
window.addEventListener('pagehide',seal);
window.addEventListener('focus',()=>{if(files.length)update()});
(async()=>{
  try{
    if(uid)await post('enter',{key:uid});
    await update(true);
    if(!locked)setInterval(()=>{if(!document.hidden)update()},5000)
  }catch{seal()}
})();
