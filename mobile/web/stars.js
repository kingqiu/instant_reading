'use strict';
(()=>{
 const dialog=el('computerDialog'),vault=el('computerVault'),peers=el('computerPeer');
 const call=(action,body={})=>api('stars-'+action,body);
 const warning=(text='')=>{el('computerError').textContent=text};
 const errorText={
  'different-vault':'星标和已发布目录须使用同一个库。',
  'phone-first':'请先用右侧「用手机阅读」开启私网入口，再连接电脑。',
  'changed':'设备或资料已变化，请重新查找。',
  'already-linked':'当前已经有电脑连接。更换电脑前请先移除原连接。',
  'stale':'列表已变化，请重新打开。',
  'offline':'请确认两台 Mac 都已连接 Tailscale。',
  'private':'该文件含有私密标记或疑似凭据，已阻止上架。',
  'pending':'等待资料同步','large':'文件超出限制','unsafe':'文件不在允许范围',
  different:'版本不同，请在点星的电脑上核对',missing:'等待文件到达',
  'capacity':'书架已达容量限制。','empty':'文件暂时为空','format':'文件格式无法阅读'
 };
 let mode='',run=0,latest,files=[],favorites=[],browsing=false,loading=false,last='',approving=false;
 async function explain(error){
  if(error?.status===401){lock('管理会话已过期，请重新进入。');return}
  const result=await error?.json?.().catch(()=>({}));
  const message=errorText[result?.error]||'操作未完成，请检查本机资料和私网连接。';
  if(dialog.open)warning(message);else notify(message,true)
 }
 function reset(){
  run++;mode='';last='';files=[];favorites=[];browsing=false;loading=false;
  el('computerRequest').hidden=true;
  el('requestName').textContent='';
  for(const n of [vault,peers,el('computerList')])n.replaceChildren();
  el('computerDestination').textContent=el('starStats').textContent=el('starSearch').value='';
  if(dialog.open)dialog.close()
 }
 function show(section){
  for(const s of ['Setup','Waiting','Files','Connected'])el('computer'+s).hidden=s!==section;
  mode=section;
  el('computerHeading').textContent=({Setup:'连接电脑',Waiting:'已允许连接',Files:'我的星标',Connected:'电脑已连接'})[mode];
  warning();
  if(!dialog.open)dialog.showModal()
 }
 function close(){reset();if(latest)render(latest)}
 el('computerClose').onclick=el('computerWaitDone').onclick=el('computerDone').onclick=close;
 dialog.oncancel=e=>{e.preventDefault();close()};
 async function devices(){
  const current=run;
  warning();peers.replaceChildren();
  el('allowComputer').disabled=true;el('findComputer').disabled=true;
  el('deviceAdvice').textContent='正在查找同账号下的 Mac…';
  try{
   const data=await call('devices');
   if(current!==run)return;
   for(const d of data.devices)peers.append(new Option(d.name,d.id));
   el('deviceAdvice').textContent=data.devices.length?'仅列出同一 Tailscale 账号下的在线 Mac。':'没有找到电脑。请确认两台 Mac 都已连接 Tailscale。';
   if(data.devices.length>1)peers.selectedIndex=-1
  }catch(e){
   if(current===run){el('deviceAdvice').textContent='';await explain(e)}
  }finally{el('findComputer').disabled=false;buttons()}
 }
 function buttons(){
  el('allowComputer').disabled=approving||!vault.value||!peers.value;
  el('quickAllow').disabled=approving;
  el('enableHere').disabled=!vault.value;
  el('enableHere').hidden=!!latest?.active;
  vault.disabled=el('pickComputerVault').hidden=!!(latest?.active||state?.folders?.active)
 }
 peers.onchange=vault.onchange=buttons;
 async function sources(pick=false){
  const current=run;
  const data=await api(pick?'folders-pick':'folders-sources');
  if(current!==run)return;
  const selected=latest?.vault||state.folders.vault||data.chosen;
  vault.replaceChildren(...data.vaults.map(v=>new Option(v.source||v.name,v.id)));
  if(selected)vault.value=selected;
  else if(data.vaults.length>1)vault.selectedIndex=-1;
  buttons()
 }
 async function setup(relink=false){
  if(latest.allowed){show('Waiting');waiting(latest.allowed);return}
  if(latest.connected&&relink!==true){show('Connected');return}
  show('Setup');
  el('allowComputer').textContent=latest.connected?'重新允许':'允许连接';
  el('allowComputer').disabled=el('enableHere').disabled=true;
  try{await sources();await devices()}catch(e){await explain(e)}
 }
 el('pickComputerVault').onclick=()=>sources(true).catch(explain);
 el('findComputer').onclick=devices;
 async function enable(){
  if(!latest.active){
   latest=await call('enable',{vault:vault.value});
   await refresh()
  }
 }
 el('enableHere').onclick=async()=>{
  try{await enable();close();notify('已启用。现在可以在这台 Mac 点星。')}
  catch(e){await explain(e)}
 };
 function waiting(info){
  const note={'different-vault':'两边的同名文件内容不同，请确认笔记库。','vault-wait':'两边的文件暂时不齐，正在等待同步。',renew:'这台电脑重新发起了申请，请核对设备后允许新请求。'};
  const renew=info.problem==='renew'&&latest.requests.some(d=>d.id===info.id);
  el('renewComputer').hidden=!renew;
  el('computerWaitDone').hidden=renew;
  el('computerWaitingHelp').hidden=renew;
  el('computerDestination').textContent=info.name+' · '+(note[info.problem]||'等待另一台 Mac 完成连接')
 }
 async function allow(id,replace){
  if(approving||!id)return;
  const current=run;
  approving=true;buttons();
  try{
   await enable();
   if(current!==run)return;
   const result=await call('allow',{id,replace});
   if(current===run){
    latest={...latest,...result};
    show('Waiting');waiting(result.allowed)
   }
   await refresh()
  }catch(e){await explain(e)}
  finally{approving=false;buttons()}
 }
 function approve(id){
  if(latest.connected){
   ask('重新允许这台电脑？','仅限之前连接的同一台 Mac。核对成功后旧连接将失效，手机配对和已上架的星标保留。','重新允许',()=>allow(id,true))
  }else allow(id,false)
 }
 el('allowComputer').onclick=()=>approve(peers.value);
 el('renewComputer').onclick=()=>{
  const info=latest.allowed;
  if(info?.problem==='renew'&&latest.requests.some(d=>d.id===info.id))approve(info.id)
 };
 el('quickAllow').onclick=()=>{
  if(latest.requests.length===1&&latest.active)approve(latest.requests[0].id)
 };
 el('relinkComputer').onclick=()=>setup(true);
 el('cancelComputer').onclick=async()=>{
  try{latest=await call('cancel');close();await refresh();notify('本次允许已取消。')}catch(e){await explain(e)}
 };
 async function revoke(action,text){
  try{await call(action);close();await refresh();notify(text)}
  catch(e){await explain(e)}
 }
 el('unpairComputer').onclick=()=>ask('移除电脑连接？','此电脑将无法继续同步，已上架的星标仍会保留。','移除连接',()=>revoke('unpair','已移除电脑连接'));
 el('endStars').onclick=()=>ask('撤回全部星标？','手机上的星标文章、配图与相应的续读记录将撤回，电脑连接也会解除。原文件和独立开放的目录保留。','撤回星标',()=>revoke('disable','已撤回全部星标'));
 async function loadStars(){
  const current=run;
  const result=await call('list');
  if(current!==run||mode!=='Files')return;
  favorites=result.items.sort((a,b)=>b.at-a.at);
  rows()
 }
 function rows(){
  const list=el('computerList'),q=el('starSearch').value.trim().toLocaleLowerCase();
  const starred=new Map(favorites.map(item=>[item.path.normalize(),item]));
  const items=(browsing?files:favorites).filter(i=>i.path.toLocaleLowerCase().includes(q));
  el('starStats').textContent=(browsing?'仅这台电脑可见 · ':'')+items.length+' 份';
  el('browseFiles').textContent=browsing?'返回星标':'从笔记库点星';
  const before=list.scrollTop;
  list.replaceChildren();
  const more=button('显示更多','',append);
  let from=0;
  function append(){
   more.remove();
   for(const item of items.slice(from,from+60)){
    const star=starred.get(item.path.normalize()),row=node('div','line');
    const detail=node('div','entryInfo');
    detail.append(node('strong','',item.path.split('/').pop()));
    detail.append(node('small','',[item.path.split('/').slice(0,-1).join(' / '),
      star?(star.state==='ready'?'已上架':errorText[star.state]||'待同步'):''].filter(Boolean).join(' · ')));
    const toggle=button(star?'★':'☆','',async()=>{
     if(loading)return;
     toggle.disabled=loading=true;warning();
     try{
      const data=await (star?call('remove',{id:star.id}):call('add',{file:item.id}));
      await loadStars();await refresh();
      if(star){
       const via=[data.withdrawn?.sibling?'同篇的其他星标':'',data.withdrawn?.directory?'已开放目录':''].filter(Boolean);
       warning('已撤回'+(via.length?' · 仍可通过'+via.join('和')+'阅读':''))
      }
     }catch(error){await explain(error)}
     finally{toggle.disabled=loading=false}
    });
    toggle.setAttribute('aria-label',(star?'取消星标':'加星标')+' · '+item.path);
    toggle.setAttribute('aria-pressed',String(!!star));
    row.append(detail,toggle);list.append(row)
   }
   from+=60;
   if(from<items.length)list.append(more)
  }
  append();
  if(!items.length)list.append(node('p','muted',q?'没有找到相关文件。':'在电脑轻阅点星，或点「从笔记库点星」。'));
  list.scrollTop=before
 }
 el('starSearch').oninput=rows;
 el('browseFiles').onclick=async()=>{
  const current=run;
  el('browseFiles').disabled=true;
  try{
   if(!browsing){
    const result=await call('browse');
    if(current!==run)return;
    files=result.items.sort((a,b)=>a.path.localeCompare(b.path,'zh-CN'))
   }
   browsing=!browsing;el('starSearch').value='';rows();el('starSearch').focus()
  }catch(e){await explain(e)}
  finally{el('browseFiles').disabled=false}
 };
 el('computerOpen').onclick=()=>{
  if(!latest.active)return setup();
  show('Files');loadStars().catch(explain)
 };
 el('manageComputers').onclick=setup;
 function render(data){
  if(!data)return;
  latest=data;
  document.querySelector('.collection>.shelf').hidden=state.folders.active||data.active;
  el('computerOpen').textContent=data.active?'我的星标':'连接电脑';
  el('computerActions').hidden=!data.active;
  el('manageComputers').textContent=data.allowed?'查看连接进度':data.connected?'管理电脑连接':'连接电脑';
  const request=data.requests?.length===1&&data.active&&(!data.allowed||
   (data.allowed.problem==='renew'&&data.requests[0].id===data.allowed.id))?data.requests[0]:null;
  el('computerRequest').hidden=!request;
  el('requestName').textContent=request?request.name+' 申请同步「'+data.name+'」的星标':'';
  el('quickAllow').textContent=data.allowed?.problem==='renew'?'允许新请求':data.connected?'重新允许':'允许连接';
  el('computerSummary').textContent=data.problem?'已暂停星标上架，请检查笔记库和同步状态。':
   data.active?(data.name+' · '+data.total+' 颗星标 · 手机可读 '+data.count+' 份'+(data.allowed?' · 等待 '+data.allowed.name:data.connected?' · 另一台电脑已连接':'')):
   '在电脑轻阅点星，手机自动收到同篇的中文稿。首次连接不会导入旧星标。';
  if(mode==='Waiting'){
   if(data.allowed)waiting(data.allowed);
   else if(data.connected)show('Connected');
   else{close();notify('本次允许已结束，请重新选择电脑。',true)}
  }
  const signature=JSON.stringify(data);
  if(mode==='Files'&&last!==signature)loadStars().catch(explain);
  last=signature
 }
 window.starManager={render,lock:reset}
})();
