'use strict';
// Keep file selection, rule previews and preferences separate from reader navigation.
const VisibilityUI=(()=>{
 const panel=$('visibility'),heading=$('vHeading'),body=$('vBody'),footer=$('vFooter'),error=$('vError');
 let data,folders,session=0,requestId=0,busy=false;
 const element=(tag,text,cls='')=>{
  const node=document.createElement(tag);
  node.className=cls;node.textContent=text;
  return node
 };
 function action(text,fn,cls='btn'){
  const node=element('button',text,cls);
  node.type='button';
  node.onclick=()=>{if(!busy)fn()};
  return node
 }
 const done=()=>action('完成',()=>panel.close(),'btn primary');
 const hint=text=>element('p',text,'v-hint');
 function page(title){
  heading.textContent=title;
  body.replaceChildren();footer.replaceChildren();error.hidden=true;
  panel.scrollTop=0;
  if(panel.open)heading.focus({preventScroll:true})
 }
 function fail(message){
  error.hidden=false;error.textContent=message;
  error.scrollIntoView({block:'nearest'})
 }
 async function request(params,render,onError){
  const token=session,id=++requestId;
  const readOnly=['list','preview','folders','previewFolders'].includes(params.op);
  busy=true;panel.setAttribute('aria-busy','true');error.hidden=true;
  try{
   const result=await api('visibility',{revision:data?.revision,...params});
   if(!readOnly)loadList();
   if(session!==token||id!==requestId||!panel.open)return;
   if(result.warning){
    page('暂时无法管理');fail(result.warning);footer.append(done());return
   }
   if(params.op==='list'||!readOnly){
    data=result;
    folders=new Map((data.folders||[]).map(r=>[r.path,r]))
   }
   render(result)
  }catch(e){
   if(session===token&&id===requestId&&panel.open){
    if(onError)onError(e);else fail(e.message)
   }
  }finally{
   if(session===token&&id===requestId){busy=false;panel.removeAttribute('aria-busy')}
  }
 }
 function open(render){
  session++;data=null;page('正在读取显示设置…');
  openPanel('visibility');
  request({op:'list'},render)
 }
 function choose(item){
  const files=item.album||[item,...(item.versions||[])];
  const dirs=[...new Set(files.map(f=>folder(f.path)))];
  function display(){
   if(files.length===1)return single(item.path);
   page(item.album?'选择一张图片':'选择一份文件');
   folderShortcut(dirs,display);
   body.append(hint('也可以只调整下面的一份文件。'));
   for(const f of files){
    const b=action('',()=>single(f.path),'v-pick');
    b.append(element('strong',file(f.path)),element('small',(f.hidden?'平时不显示 · ':'')+folder(f.path)));
    body.append(b)
   }
  }
  open(display)
 }
 function matching(path){
  const names=data.rules.filter(r=>r.enabled&&r.paths.includes(path)).map(r=>r.label);
  const parent=folder(path);
  for(const r of folders.values()){
   if(r.enabled&&(r.recursive?path.startsWith(r.path+'/'):parent===r.path))names.push('目录 '+r.path)
  }
  return names
 }
 function reasons(path){
  const names=matching(path);
  return [data.overrides[path]==='show'?'已设为始终显示':data.overrides[path]==='hide'?'已单独收起':'',
          names.length?'符合「'+names.join('」「')+'」规则':''].filter(Boolean).join(' · ')
 }
 function single(path){
  const override=data.overrides[path],hidden=override?override==='hide':matching(path).length>0;
  page('这份资料的显示方式');
  body.append(element('strong',file(path),'v-filename'),element('small',folder(path)||'笔记库根目录','v-location'));
  if(reasons(path))body.append(hint(reasons(path)));
  folderShortcut([folder(path)],()=>single(path));
  body.append(hint('下方操作仅调整这份文件，仍可搜索、打开和加星。'));
  if(override)footer.append(action('跟随规则',()=>change(path,'')));
  if(hidden)footer.append(action('始终显示',()=>change(path,'show'),'btn primary'));
  else footer.append(action('平时不显示',()=>change(path,'hide'),'btn primary'));
  if(override==='hide')footer.prepend(action('应用到同类',()=>preview(path)))
 }
 function change(path,value){
  const previous=data.overrides[path]||'';
  request({op:'set',path,value},()=>{
   page(value==='hide'?'已单独收起':value==='show'?'已设为始终显示':'已恢复跟随规则');
   body.append(element('strong',file(path),'v-filename'));
   if(value==='hide')body.append(hint('输入关键词就能搜到它。要调整同类文件，可以先预览范围。'));
   else body.append(hint(reasons(path)||'当前没有匹配的收起规则。'));
   footer.append(action('撤销',()=>request({op:'set',path,value:previous},()=>panel.close())));
   if(value==='hide')footer.append(action('应用到同类',()=>preview(path)));
   footer.append(done())
  })
 }
 function ruleInfo(rule){
  const box=element('div','','v-info');
  box.append(element('strong',rule.scope),element('p',rule.condition));
  return box
 }
 function preview(path){
  request({op:'preview',path},rule=>{
   if(rule.unavailable){fail(rule.unavailable);return}
   page('预览同类规则');
   const exceptions=rule.paths.filter(p=>data.overrides[p]==='show').length;
   body.append(ruleInfo(rule),hint('符合条件的 '+fmt(rule.paths.length)+' 份资料和以后新增的同类文件都将适用。'+
    (exceptions?fmt(exceptions)+' 份「始终显示」例外会保留。':'')+'停用规则后，单独收起的文件仍保持收起。'));
   const list=element('ol','','v-preview');list.tabIndex=0;
   for(const p of rule.paths)list.append(element('li',p+(data.overrides[p]==='show'?'（始终显示）':data.overrides[p]==='hide'?'（单独收起）':'')));
   body.append(list);
   footer.append(action('取消',()=>panel.close()),action('确认应用',()=>{
    request({op:'apply',path,previewToken:rule.previewToken},()=>{
     page('已应用同类规则');
     body.append(ruleInfo(rule),hint('可在左栏筛选菜单的「管理平时不显示」中查看和停用。'));
     footer.append(action('管理平时不显示',()=>manage()),done())
    })
   },'btn primary'))
  })
 }
 function folderShortcut(dirs,back){
  const choices=dirs.filter(Boolean);
  if(!choices.length)return;
  const path=choices[0],multi=dirs.length>1,current=folders.get(path);
  const label=multi?'选择所在目录…':current?.enabled?'管理此目录规则':'平时不显示此目录…';
  const pick=action('',()=>{
   if(multi)return pickFolders(back,choices);
   if(current?.enabled)return manage('folder:'+path);
   reviewFolders(new Map([[path,current?.recursive??true]]),back)
  },'v-folder-shortcut');
  const text=element('span','');
  text.append(element('strong',label),element('small',multi?'这些文件的位置不同，请先选择目录。':path));
  pick.setAttribute('aria-label',label);
  pick.append(text,element('span','›','v-arrow'));
  body.append(pick)
 }
 function searchInput(label){
  const input=element('input','','v-search');
  input.type='search';input.placeholder=label;input.autocomplete='off';
  input.setAttribute('aria-label',label);
  return input
 }
 const normal=s=>s.normalize('NFC').toLowerCase();
 // Limit DOM work for large directories. Searching always covers all matches.
 function paged(box,rows,render,visible=0){
  box.replaceChildren();box.scrollTop=0;
  if(!rows.length){box.append(hint('没有匹配的结果。'));return}
  let offset=0;
  const next=action('显示更多',addPage);
  function addPage(){
   next.remove();
   const end=Math.min(Math.max(offset+80,visible),rows.length);
   for(;offset<end;offset++)box.append(render(rows[offset]));
   if(offset<rows.length){
    next.textContent='继续显示 · 还有 '+fmt(rows.length-offset)+' 项';box.append(next)
   }
  }
  addPage()
 }
 function fileList(box,paths,render,restore={}){
  const list=element('div','','v-file-list');
  function filter(value,visible){
   const term=normal(value.trim());
   paged(list,term?paths.filter(p=>normal(p).includes(term)):paths,render,visible)
  }
  let input;
  if(paths.length>15){
   input=searchInput('按文件名或路径查找');
   input.value=restore.term||'';
   input.oninput=()=>filter(input.value);
   box.append(input)
  }
  box.append(list);filter(input?.value||'',restore.visible);
  list.scrollTop=restore.top||0
 }
 function pickFolders(back,limit){
  request({op:'folders'},({counts})=>{
   const directories=Object.keys(counts).filter(d=>!limit||limit.includes(d));
   const collator=new Intl.Collator('zh-CN',{numeric:true});
   directories.sort(collator.compare);
   const children=new Map(),expanded=new Set(),selected=new Map();
   for(const path of directories){
    const parent=folder(path);
    if(!children.has(parent))children.set(parent,[]);
    children.get(parent).push(path)
   }
   const input=searchInput('搜索目录名或完整路径');
   const tree=element('div','','v-tree'),chips=element('div','','v-picked');
   let next,count;
   function selection(){
    count.textContent='已选 '+selected.size+' 个目录';
    next.disabled=!selected.size;
    chips.replaceChildren();
    for(const path of selected.keys()){
     const chip=action(path+' ×',()=>{selected.delete(path);draw();selection()},'v-chip');
     chip.setAttribute('aria-label','取消选择 '+path);chips.append(chip)
    }
   }
   function row(path,depth,flat){
    const line=element('div','','v-branch');
    line.style.paddingInlineStart=Math.min(depth,5)*16+'px';
    if(!flat&&children.has(path)){
     const open=expanded.has(path);
     const arrow=action(open?'⌄':'›',()=>{
      if(open)expanded.delete(path);else expanded.add(path);
      const y=tree.scrollTop;draw();tree.scrollTop=y;
      Array.from(tree.querySelectorAll('button')).find(b=>b.dataset.branch===path)?.focus({preventScroll:true})
     },'v-expand');
     arrow.dataset.branch=path;
     arrow.setAttribute('aria-expanded',String(open));
     arrow.setAttribute('aria-label',(open?'折叠 ':'展开 ')+path);
     line.append(arrow)
    }else if(!flat)line.append(element('span','','v-space'));
    const label=element('label','','v-check'),check=document.createElement('input');
    label.title=path;check.type='checkbox';check.value=path;check.setAttribute('aria-label',path);
    check.checked=selected.has(path);
    const existing=folders.get(path);
    check.disabled=!!existing?.enabled;
    check.onchange=()=>{
     if(check.checked)selected.set(path,existing?.recursive??true);else selected.delete(path);
     selection()
    };
    label.append(check,element('span',flat?path:file(path)),
     element('small',check.disabled?'已设置 · '+(existing.recursive?'含下级':'仅本层'):fmt(counts[path])+' 份'));
    line.append(label);return line
   }
   function draw(){
    const term=normal(input.value.trim()).replace(/^\/+|\/+$/g,'');
    if(term||limit){
     const hits=directories.filter(d=>normal(d).includes(term));
     hits.sort((a,b)=>Number(normal(b)===term)-Number(normal(a)===term));
     paged(tree,hits,path=>row(path,0,true));return
    }
    tree.replaceChildren();
    function append(parent,depth){
     for(const path of children.get(parent)||[]){
      tree.append(row(path,depth,false));
      if(expanded.has(path))append(path,depth+1)
     }
    }
    append('',0);
    if(!tree.childElementCount)tree.append(hint('没有可选择的目录。'))
   }
   let treeY=0;
   function display(){
    page(limit?'选择所在目录':'添加目录');
    body.append(hint('可多选，数量包含下级文件。下一步可按目录取消「包含子目录」。'));
    if(!limit)body.append(input);
    body.append(chips,tree);
    count=element('small','','v-picked-count');count.setAttribute('aria-live','polite');
    next=action('预览范围',()=>{treeY=tree.scrollTop;reviewFolders(selected,display)},'btn primary');
    footer.append(count,action('返回',back),next);
    selection();if(!tree.childElementCount)draw();tree.scrollTop=treeY;if(!limit)input.focus()
   }
   input.oninput=()=>{tree.scrollTop=0;draw()};
   display()
  })
 }
 function reviewFolders(selected,back,focus=''){
  const scopes=Object.fromEntries(selected);
  const previousY=panel.scrollTop;
  const scopeY=body.querySelector('.v-scopes')?.scrollTop||0;
  function retry(e){
   page('请重新核对目录');
   fail(e.message);
   footer.append(action('返回',back),action('取消',()=>panel.close()),
    action('重新预览',()=>request({op:'list'},()=>reviewFolders(selected,back)),'btn primary'))
  }
  request({op:'previewFolders',scopes},preview=>{
   const {files,counts,restored,previewToken}=preview;
   const added=files.filter(f=>f.status==='new'),kept=files.filter(f=>f.status==='show').length;
   const prior=files.length-added.length-kept;
   const adjusting=[...selected.keys()].some(path=>folders.get(path)?.enabled);
   const changed=[...selected].some(([path,sub])=>!folders.get(path)?.enabled||folders.get(path).recursive!==sub);
   page('预览目录范围');
   const paths=element('div','','v-scopes');
   let refocus;
   for(const [path,sub] of selected){
    const line=element('div','','v-scope'),label=element('label','','v-check');
    const check=document.createElement('input');
    check.type='checkbox';check.checked=sub;check.value=path;
    if(selected.size>1)check.setAttribute('aria-label',path+' 包含子目录');
    check.onchange=()=>{
     if(busy){check.checked=sub;return}
     selected.set(path,check.checked);reviewFolders(selected,back,path)
    };
    if(path===focus)refocus=check;
    label.append(check,'包含子目录');
    const name=element('div','');
    name.append(element('strong',path),element('small',fmt(counts[path])+' 份'));
    line.append(name,label);paths.append(line)
   }
   const impact=element('div','','v-impact');impact.setAttribute('role','status');
   impact.append(element('strong','本次新增收起 '+fmt(added.length)+' 份'+(restored.length?'，恢复显示 '+fmt(restored.length)+' 份':'')));
   impact.append(element('div','共 '+fmt(files.length)+' 份　·　已收起 '+fmt(prior)+' 份　·　始终显示 '+fmt(kept)+' 份'));
   const formats=[];
   for(const [kind,label] of Object.entries(types)){
    const n=added.filter(f=>f.kind===kind).length;
    if(n)formats.push(fmt(n)+(kind==='image'?' 张':' 份 ')+label)
   }
   if(formats.length)impact.append(element('div','新增中有 '+formats.join('、')));
   body.append(paths,impact);
   if(Object.values(counts).reduce((a,b)=>a+b,0)>files.length)body.append(hint('所选目录有重叠，每份文件只计一次。'));
   if(!files.length)body.append(hint('当前范围内没有文件，以后放入的资料仍会收起。'));
   const statuses={new:'本次新增收起',hidden:'已收起',show:'始终显示'};
   const byPath=new Map(files.map(f=>[f.path,statuses[f.status]]));
   function details(label,items,render){
    if(!items.length)return;
    const section=element('details','','v-file-preview');
    const list=element('div','');
    section.append(element('summary',label+'（'+fmt(items.length)+'）'),list);
    section.ontoggle=()=>{if(section.open&&!list.childElementCount)fileList(list,items,render)};
    body.append(section)
   }
   details('查看全部匹配文件',[...byPath.keys()],p=>{
    const line=element('div',p,'v-file');
    line.append(element('small',byPath.get(p)));return line
   });
   details('查看将恢复显示的文件',restored,p=>element('div',p,'v-file'));
   body.append(hint('按完整目录统计，不受当前搜索或筛选影响。今后放入所选范围的资料也会收起，仍可搜索、从最近打开或星标找回。原文件和标注保持不变。'));
   const confirm=action(adjusting?'保存范围':'确认收起',()=>{
    request({op:'applyFolders',scopes,previewToken},result=>{
     folderSaved(result,adjusting?'已调整目录范围':'已应用目录规则',
      '共 '+fmt(selected.size)+' 个目录。'+impact.firstChild.textContent+'。',selected)
    },retry)
   },'btn primary');
   confirm.disabled=!changed;
   footer.append(action('返回',back),action('取消',()=>panel.close()),confirm);
   if(refocus){panel.scrollTop=previousY;paths.scrollTop=scopeY;refocus.focus({preventScroll:true})}
  },retry)
 }
 function folderSaved(result,title,message,scopes){
  page(title);body.append(element('strong',message));
  const list=element('div','','v-saved');
  for(const [path,sub] of scopes)list.append(element('div',path+' · '+(sub?'包含子目录':'仅本层')));
  body.append(list,hint('可在左栏筛选菜单的「管理平时不显示」中调整。'));
  footer.append(action('撤销',()=>request({op:'undoFolders',undoToken:result.undoToken},()=>{
   panel.close();toast('已撤销本次目录设置')
  })),action('管理平时不显示',()=>manage()),done())
 }
 function removeFolder(rule,remove){
  request({op:remove?'removeFolder':'disableFolder',path:rule.path},result=>{
   const remaining=rule.paths.filter(p=>data.overrides[p]==='hide'||(!data.overrides[p]&&matching(p).length)).length;
   const message=remaining?'另有 '+fmt(remaining)+' 份资料仍因其他规则或单份设置收起。':'其他规则和单份设置保持不变。';
   folderSaved(result,remove?'已移除目录规则':'已停用目录规则',message,new Map([[rule.path,rule.recursive]]))
  })
 }
 function group(label,id){
  const box=element('details','','v-rule');
  box.dataset.rule=id;
  box.append(element('summary',label));
  body.append(box);return box
 }
 function manage(reveal=''){
  // Updating an exception must not reset a filtered or paginated directory.
  const expanded=new Map();
  for(const box of body.querySelectorAll('.v-rule[open]')){
   const list=box.querySelector('.v-file-list');
   expanded.set(box.dataset.rule,{
    term:box.querySelector('.v-search')?.value,
    visible:list?.querySelectorAll('.v-entry').length,
    top:list?.scrollTop
   })
  }
  const y=panel.scrollTop;
  page('管理平时不显示');
  body.append(hint('规则只影响当前笔记库的日常浏览。展开可查看匹配的文件和例外。'));
  const overrides=Object.keys(data.overrides);
  function update(params){
   request(params,()=>manage())
  }
  function entry(p,isOverride){
   const row=element('div','','v-entry'),name=element('div',p);
   const reason=reasons(p);
   if(reason)name.append(element('small',reason));
   const reset=isOverride||data.overrides[p]==='show';
   const actions=element('div','','v-buttons');
   if(isOverride&&data.overrides[p]==='hide')actions.append(action('始终显示',()=>update({op:'set',path:p,value:'show'})));
   actions.append(action(reset?'跟随规则':'始终显示',()=>update({op:'set',path:p,value:reset?'':'show'})));
   row.append(name,actions);return row
  }
  const bar=element('div','','v-folders-bar');
  const add=action('添加目录',()=>pickFolders(()=>manage()),'btn v-add');
  add.setAttribute('aria-label','添加目录');
  bar.append(element('strong','目录规则'+(folders.size?' · '+fmt(folders.size):'')),add);
  body.append(bar);
  if(!folders.size)body.append(hint('选择一个或多个目录，预览后一起收起。'));
  for(const rule of folders.values()){
   const id='folder:'+rule.path;
   const box=group(rule.path,id);
   const status=rule.available?(rule.recursive?'包含子目录':'仅本层')+' · '+fmt(rule.paths.length)+' 份':'目录未找到或暂无可索引文件';
   box.firstChild.append(element('small',status+(rule.enabled?'':' · 已停用')));
   const controls=element('div','','v-folder-controls');
   if(rule.available)controls.append(action(rule.enabled?'调整范围':'启用',()=>
    reviewFolders(new Map([[rule.path,rule.recursive]]),()=>manage(id))));
   if(rule.enabled)controls.append(action('停用',()=>removeFolder(rule,false)));
   controls.append(action('移除',()=>removeFolder(rule,true)));
   box.append(controls);
   if(rule.paths.length){
    const list=element('div','','v-members');
    box.append(list);
    const populate=()=>fileList(list,rule.paths,p=>entry(p,false),expanded.get(id));
    if(expanded.has(id)&&!reveal){box.open=true;populate()}
    box.ontoggle=()=>{if(box.open&&!list.childElementCount)populate()}
   }
  }
  body.append(element('strong','单份设置与同类规则','v-section'));
  if(overrides.length){
   const box=group('单份设置 · '+fmt(overrides.length),'overrides');
   for(const p of overrides)box.append(entry(p,true));
  }
  for(const rule of data.rules){
   const box=group(rule.label+' · '+fmt(rule.paths.length)+(rule.enabled?'':'　已停用'),rule.id);
   const info=ruleInfo(rule);
   info.append(action(rule.enabled?'停用':'启用',()=>update({op:'toggle',id:rule.id,enabled:!rule.enabled})));
   box.append(info);
   for(const path of rule.paths)box.append(entry(path,false))
  }
  for(const box of body.querySelectorAll('details')){
   box.open=reveal?box.dataset.rule===reveal:expanded.has(box.dataset.rule);
   if(reveal&&box.open)box.firstChild.focus()
  }
  footer.append(done());
  if(!reveal)panel.scrollTop=y
 }
 $('manageVisibility').onclick=()=>open(()=>manage());
 return {choose}
})();
