'use strict';
// The classic browser set is a private, opt-in import. Never infer a mobile
// grant by reconciling the entire contents of localStorage.
window.StarDesk=(()=>{
 const panel=$('starPanel'),form=$('starConnect'),review=$('starReview'),report=$('starReport');
 const status=$('starFeedback'),choices=$('starChoices');
 const reasons={
  offline:'暂时连不上 Mac mini。请确认两台电脑已连接 Tailscale，手机入口已开启。',
  closed:'Mac mini 未认可当前连接。请在 Mac mini 查看「管理电脑连接」。如已移除，请断开本机后重新连接。',
  changed:'文件或笔记库身份已改变，请核对原件后重新点星。',
  'different-vault':'两边的同名文件内容不同。请确认使用同一个笔记库，轻阅会在同步后自动核对。',
  'no-sample':'这台 Mac 还没有足够的本地资料，轻阅会在同步后自动核对。',
  'vault-wait':'Mac mini 还没有足够的相同文件，轻阅会在同步后自动核对。',
  'device-changed':'无法确认这台 Mac 的身份。请检查 Tailscale，设备有变化时请取消再选。',
  service:'尚未接通书架。请确认 Mac mini 已装轻阅 4C R7.1 并开启手机入口。轻阅会自动重试。',
  certificate:'无法验证书架的 HTTPS 证书，连接已被阻止。请检查两台 Mac 的时间和 Tailscale。',
  clock:'两台 Mac 的时间相差过大，请开启系统自动设置日期与时间。',
  replace:'这台电脑有旧连接。请在 Mac mini 的「管理电脑连接」中点「重新允许」。',
  renew:'已重新申请。请在 Mac mini 的轻阅里点「允许新请求」。',
  occupied:'书架已连接另一台电脑。如需更换，请先在 Mac mini 移除旧电脑。',
  paused:'这次连接已暂停。点「继续连接」后可重新申请。',
  https:'这台 Mac 的 Tailscale 私网地址还未就绪，轻阅会自动重试。',
  unavailable:'Tailscale 暂时不可用。请确认已在这台 Mac 上登录。',
  finishing:'正在保存连接，请稍候。',
  broken:'这台电脑的连接记录无法读取，已暂停同步。',
  unpaired:'连接已断开，请重新连接。',stale:'资料已变化，请刷新后重试。',
  capacity:'已达到容量限制，请减少本次选择。',private:'资料已标记为私密或包含疑似凭据',
  unsafe:'此文件不允许上架',format:'暂不支持此文件',large:'文件超出阅读限制',
  empty:'文件还没有正文，内容到达后自动重试',pending:'等待 Mac mini 核对文件',queued:'待同步',ready:'手机可读',
  moved:'本机找不到原位置，文件可能已移动',different:'两台电脑的文件版本不同',
  missing:'Mac mini 还没收到文件，到达后会自动上架',withdrawing:'已取消星标，等待 Mac mini 确认撤回'
 };
 let state=null,legacy=new Set(stars),storage='stars',queue=Promise.resolve(),busy=0,version=0;
 let expected=new Set(),removing=new Set(),importing=false,previewId=0,linking=false;
 const verify=$('starVerify'),target=$('starTarget'),approve=$('starRecheck');
 let reviewing=null,ticket='';
 const call=(action,args={})=>api('stars',{action,...args});
 const message=e=>reasons[e.message]||(/^[a-z-]+$/.test(e.message)?'请稍后重试。':e.message);
 function historyKey(scope){
  const owner='qingyue.starOwner';
  try{
   if(!localStorage.getItem(owner))localStorage.setItem(owner,scope);
   return localStorage.getItem(owner)===scope?'stars':'stars.'+scope;
  }catch{return 'stars.'+scope}
 }
 function redraw(){
  for(const b of $all('button[data-star]')){
   const p=b.dataset.star;
   if((b.getAttribute('aria-pressed')==='true')!==stars.has(p))b.outerHTML=starBtn(p)
  }
 }
 function category(item){
  if(item.state==='withdrawing')return '撤回中';
  if(['unsafe','private','large','format'].includes(item.state))return '受保护';
  if(item.state==='ready'&&item.visible)return '';
  if(item.state==='queued')return '待同步';
  if(['empty','missing','pending','unavailable'].includes(item.state))return '等待文件';
  return '待核对'
 }
 function exceptions(){
  return [...(state.withdrawing||[]).map(path=>({path,state:'withdrawing'})),...state.items.filter(category)]
 }
 function controls(){
  const enabled=state?.connected;
  const counts=new Map();
  if(enabled)for(const item of exceptions()){
   const k=category(item);
   counts.set(k,(counts.get(k)||0)+1)
  }
  const pending=['撤回中','待核对','等待文件','受保护','待同步'].filter(k=>counts.has(k)).map(k=>k+' '+counts.get(k)).join(' · ');
  $('starSetup').textContent=state?.pairing?(state.pairing.phase==='paused'?'继续连接':'查看连接进度'):
    !enabled?'连接移动书架':state.issue==='closed'?'管理电脑连接':
    pending||(state.issue?'星标待同步':state.inkDrafts?'手机划线待核对':state.inkIssue?'手机标注待同步':'已连接移动书架');
  $('oldPreview').hidden=$('starPast').hidden=!enabled||!legacy.size
 }
 function receive(data,force=false){
  if(!data||(!force&&busy))return;
  if(state?.instance===data.instance&&data.view<state?.view)return;
  if(!state||state.scope!==data.scope){
   storage=historyKey(data.scope);
   legacy=new Set(readLocal(storage).filter(x=>typeof x==='string'));
   expected.clear();removing.clear()
  }
  const connected=state?.pairing&&data.connected;
  state=data;
  const merged=new Set([...legacy,...state.items.filter(i=>i.visible).map(i=>i.path)]);
  const changed=[...merged].join('\n')!==[...stars].join('\n');
  stars=merged;
  redraw();controls();syncResumeButton();
  if(changed&&tab==='star'&&!editing&&!saving)loadList(false);
  for(const i of data.items){
   if(i.state==='ready'&&expected.delete(i.path))toast('手机可读 · 已加入「我的星标」')
  }
  for(const path of data.superseded||[]){
   if(expected.delete(path))toast('这颗星已在另一台电脑更新，旧操作未生效')
  }
  for(const removed of data.withdrawn||[]){
   if(!removing.delete(removed.path))continue;
   const routes=[removed.sibling?'同篇的其他星标':'',removed.directory?'已开放目录':''].filter(Boolean);
   const text=data.items.some(i=>i.path===removed.path)?'此文件的星标已在另一台电脑更新':
     '已撤回'+(routes.length?' · 仍可通过'+routes.join('和')+'阅读':'');
   toast(text);if(panel.open&&!report.hidden)status.textContent=text
  }
  if(connected){
   if(panel.open&&!form.hidden)panel.close();
   toast('已连接移动书架，以后点星就能在手机读。')
  }else if(panel.open&&!form.hidden&&data.pairing)progress(data.pairing);
  if(panel.open&&!report.hidden)showReport()
 }
 function setLegacy(p,on){
  if(on)legacy.add(p);else legacy.delete(p);
  writeLocal(storage,[...legacy])
 }
 function update(paths,on){
  const scope=state.scope;
  const id=++version;busy++;
  queue=queue.catch(()=>{}).then(async()=>{
   try{
    const response=await call('set',{paths,on,scope});
    for(const p of paths){
     if(legacy.has(p))legacy.delete(p);
     if(on){expected.add(p);removing.delete(p)}
     else{expected.delete(p);removing.add(p)}
    }
    writeLocal(storage,[...legacy]);
    if(version===id){
     if(!importing)toast(on?'已收藏 · 待同步':'撤回中');
     receive(response,true)
    }
    // Refresh promptly once the worker has received the Mini's approval.
    for(const ms of [1200,3200])setTimeout(()=>{if(!stopped&&!busy&&version===id)
      call('status').then(data=>{if(version===id)receive(data)}).catch(()=>{})},ms)
   }catch(e){
    if(version===id){receive(state,true);toast(message(e))}
    throw e
   }finally{busy--}
  });
  return queue
 }
 function toggle(p){
  const on=!stars.has(p);
  const check=on&&!busy&&state?.items.find(i=>i.path===p&&i.review);
  if(check){beginReview(check);return}
  if(on)stars.add(p);else stars.delete(p);
  redraw();
  if(tab==='star')loadList(false);
  if(!state?.connected||(!on&&legacy.has(p)&&!state.items.some(i=>i.path===p))){
   setLegacy(p,on);controls();
   if(on&&state?.pairing)toast('已收藏在电脑，连接后可从「导入旧星标」加入手机。');
   return
  }
  update([p],on).catch(()=>{})
 }
 function open(mode){
  status.textContent='';
  verify.hidden=mode!=='verify';
  if(verify.hidden)resetReview();
  review.hidden=mode!=='old';report.hidden=mode!=='report';form.hidden=mode!=='join';
  $('starHeading').textContent={old:'导入旧星标',report:'电脑与移动书架',join:'连接移动书架',verify:'核对这份'}[mode];
  if(!panel.open)panel.showModal()
 }
 function showReport(){
  const waiting=exceptions();
  $('starHelp').textContent=state.issue?reasons[state.issue]||'暂时无法同步。':'新星标自动上架。手机只展示已能打开的内容，同篇译稿合并显示。';
  if(state.inkDrafts)$('starHelp').textContent+=' 原文或记录有变化，未覆盖原记录。草稿保存在本机轻阅设置的「星标连接 → 手机划线待核对」文件夹中。';
  if(state.inkIssue)$('starHelp').textContent+=' 暂时无法核对部分手机标注，将自动重试。';
  const holder=$('starWaiting');
  const before=holder.scrollTop;
  holder.replaceChildren();
  for(const item of waiting){
   const line=document.createElement('div'),text=document.createElement('span'),remove=document.createElement('button');
   const title=document.createElement('strong'),reason=document.createElement('small');
   title.textContent=category(item)+' · '+item.path;
   reason.textContent=(item.state==='ready'?'等待本机文件':item.review&&item.state==='changed'?'原文件身份已改变，核对当前版本后才能上架。':reasons[item.state]||'等待同步')+
    (category(item)==='受保护'?'，已暂停上架。取消星标不会删除原文件。':'');
   text.append(title,reason);line.append(text);
   if(item.review){
    const check=document.createElement('button');
    check.className='btn reviewFile';check.textContent='核对这份';
    check.onclick=()=>beginReview(item);
    line.append(check)
   }
   remove.className='btn';remove.textContent='取消星标';
   remove.onclick=()=>update([item.path],false).catch(e=>status.textContent=message(e));
   if(item.state!=='withdrawing')line.append(remove);
   holder.append(line)
  }
  holder.scrollTop=before;
  if(!waiting.length)holder.textContent=state.items.length?'已上架 '+state.items.length+' 份星标文件':'现在可以直接点星了。';
  $('starDisconnect').disabled=!!busy
 }
 function resetReview(){
  reviewing=null;ticket='';target.value='';approve.disabled=true;
  $('starVersion').textContent=''
 }
 function beginReview(item){
  open('verify');reviewing=item;target.value=item.path;
  $('starHelp').textContent='请核对「'+item.path+'」的本机版本。若原件改名，可填写新路径。确认后，Mac mini 只在内容一致时上架。';
  inspect()
 }
 async function inspect(){
  const item=reviewing,id=++previewId;
  if(!item)return;
  approve.disabled=true;ticket='';status.textContent='';
  $('starVersion').textContent='正在核对本机文件…';
  try{
   const v=await call('review',{scope:state.scope,path:item.path,target:target.value});
   if(id!==previewId||item!==reviewing)return;
   $('starVersion').textContent=[v.title,v.path,new Date(v.modified).toLocaleString('zh-CN')+' · '+v.size.toLocaleString('zh-CN')+' 字节'].join('\n');
   ticket=v.ticket;approve.disabled=false
  }catch(e){if(id===previewId&&item===reviewing)$('starVersion').textContent=message(e)}
 }
 target.oninput=()=>{previewId++;ticket='';approve.disabled=true;$('starVersion').textContent='';status.textContent=''};
 $('starInspect').onclick=inspect;
 $('starReturn').onclick=()=>{open('report');showReport()};
 approve.onclick=async()=>{
  if(!ticket||!reviewing)return;
  const item=reviewing,chosen=target.value;
  approve.disabled=true;
  try{
   const data=await call('confirm',{scope:state.scope,ticket});
   expected.add(chosen);receive(data);
   if(reviewing===item){open('report');showReport();status.textContent='已确认，等待 Mac mini 核对同一版本。'}
  }catch(e){if(reviewing===item)status.textContent=message(e)}
 };
 const device=$('starDevice'),box=$('starDeviceBox'),next=$('starNext'),cancel=$('starCancel');
 function hint(title,body){
  const strong=document.createElement('strong');strong.textContent=title;
  $('starProgress').replaceChildren(strong,body)
 }
 function progress({phase,name}){
  const working=['starting','checking','saving','waiting','renew'].includes(phase);
  box.hidden=true;cancel.hidden=false;
  cancel.disabled=phase==='saving'||linking;next.hidden=working;
  next.textContent=phase==='paused'?'继续连接':'立即重试';
  const messages={
   starting:'正在通过 Tailscale 核对设备…',
   waiting:'请在 Mac mini 的轻阅里点「允许连接」。确认后自动完成，可以关闭这个窗口。',
   checking:'正在核对两边的笔记库…',
   saving:'正在保存连接…'
  };
  hint((phase==='waiting'?'等待确认 · ':'')+name,messages[phase]||reasons[phase]||reasons.service)
 }
 async function connect(action='connect',target=''){
  if(linking)return;
  linking=next.disabled=cancel.disabled=true;status.textContent='';
  const scope=state.scope;
  if(action==='connect'){
   next.hidden=box.hidden=cancel.hidden=true;
   hint('正在查找移动书架','只查找同一 Tailscale 账号下的 Mac。')
  }
  try{
   const result=await call(action,action==='connect'?{target,scope}:{scope});
   if(result.choices){
    const found=!!result.choices.length;
    device.replaceChildren(...result.choices.map(d=>new Option(d.name,d.id)));
    device.selectedIndex=-1;box.hidden=!found;
    next.hidden=false;next.textContent=found?'连接所选电脑':'重新查找';
    hint(found?'请选择 Mac mini':'没有找到在线的 Mac',found?
      '只有你选定并在另一端确认的电脑才能连接。':'请确认 Mac mini 已开机，两台电脑已登录同一 Tailscale 账号。')
   }else{
    receive(result,true);
    if(action==='cancel'&&panel.open&&!form.hidden)panel.close()
   }
  }catch(e){
   if(panel.open&&!form.hidden){
    if(!state.pairing){hint('暂时无法连接',message(e));next.textContent='重新查找';next.hidden=false;box.hidden=true}
    else status.textContent=message(e)
   }
   try{receive(await call('status'))}catch{}
  }finally{
   linking=false;
   next.disabled=!box.hidden&&!device.value;
   cancel.disabled=state?.pairing?.phase==='saving'
  }
 }
 device.onchange=()=>{next.disabled=linking||!device.value};
 next.onclick=()=>state?.pairing?connect('retry'):connect('connect',box.hidden?'':device.value);
 cancel.onclick=()=>connect('cancel');
 $('starSetup').onclick=async()=>{
  if(!state){
   try{receive(await call('status'))}catch(e){toast(message(e));return}
  }
  if(state.connected){open('report');showReport();return}
  if(state.issue){toast(reasons[state.issue]||reasons.broken);return}
  open('join');
  $('starHelp').textContent='首次确认后，新星标会自动加入手机。旧星标由你选择导入。';
  if(state.pairing)progress(state.pairing);
  else await connect()
 };
 function count(){
  const boxes=[...choices.querySelectorAll('input:enabled')];
  const selected=boxes.filter(b=>b.checked).length;
  $('starAll').checked=selected>0&&selected===boxes.length;
  $('starAll').indeterminate=selected>0&&selected<boxes.length;
  $('starCount').textContent='已选 '+selected+' 份';
  $('starAll').disabled=!boxes.length||importing;
  $('starImport').disabled=!selected||importing||selected>1000;
  if(selected>1000)status.textContent='一次最多加入 1,000 份。';
  else if(status.textContent.startsWith('一次最多'))status.textContent=''
 }
 $('starAll').onchange=()=>{
  for(const b of choices.querySelectorAll('input:enabled'))b.checked=$('starAll').checked;
  count()
 };
 $('oldPreview').onclick=$('starPast').onclick=async()=>{
  open('old');
  const request=++previewId;
  $('starHelp').textContent='这些星标来自本浏览器。只把你勾选的资料加入两台电脑和手机。';
  choices.replaceChildren();count();
  const paths=[...legacy].reverse();
  let entries;
  try{entries=(await call('preview',{paths,scope:state.scope})).rows}
  catch(e){if(request===previewId)status.textContent=message(e);return}
  if(request!==previewId||!panel.open||review.hidden)return;
  for(const [index,path] of paths.entries()){
   const row=document.createElement('label'),box=document.createElement('input'),text=document.createElement('span');
   box.type='checkbox';box.value=path;box.onchange=count;
   const entry=entries[index],added=state.items.some(i=>i.path.normalize()===path.normalize());
   box.disabled=!!entry.error||added;
   const title=document.createElement('strong'),where=document.createElement('small');
   title.textContent=entry.title||path.split('/').pop();
   where.textContent=path+(added?' · 已加入':entry.error==='unsafe'?' · 不可上架':entry.error?' · 本机未找到':'');
   text.append(title,where);
   row.append(box,text);choices.append(row)
  }
  count()
 };
 $('starImport').onclick=async()=>{
  const paths=Array.from(choices.querySelectorAll('input:checked:enabled'),b=>b.value);
  if(!paths.length||importing)return;
  importing=true;count();
  try{
   await update(paths,true);
   panel.close();toast('已加入 '+paths.length+' 份 · 正在同步')
  }catch(e){status.textContent=message(e)}
  finally{importing=false;count()}
 };
 $('starDisconnect').onclick=async()=>{
  if(!confirm('断开本机将丢弃尚未发送的操作。已上架的资料仍在 Mac mini 和手机上，可在 Mac mini 撤回。继续吗？'))return;
  try{receive(await call('leave',{scope:state.scope}),true);panel.close()}
  catch(e){status.textContent=message(e)}
 };
 $('closeStars').onclick=()=>panel.close();
 panel.onclose=()=>{previewId++;resetReview();device.replaceChildren();choices.replaceChildren();$('starWaiting').replaceChildren()};
 return {toggle,receive,phone:()=>state?.phone,
  async resume(rev){
   if(!state?.phone||state.phone.rev!==rev)throw Error('手机位置有变化，请重新选择。');
   try{return await call('resume',{scope:state.scope,rev})}
   catch(e){throw Error(message(e))}
  },async init(){
  try{receive(await call('status'))}
  catch{toast('星标服务暂不可用，已保留原浏览器收藏。')}
 }}
})();
