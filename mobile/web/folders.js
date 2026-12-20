'use strict';
// Only served on the authenticated controller's origin. All vault strings
// (including document text and paths) are inserted as text, never as markup.
(() => {
  const dialog=el('directoryDialog'), tree=el('folderTree'), vault=el('sourceVault');
  const next=el('dirNext'), back=el('dirBack'), preview=el('filePreview'), list=el('fileList');
  const sample=document.querySelector('.collection > .shelf');
  el('choose').textContent='试读示例';
  sample.querySelector('.muted').textContent='启用星标或首次发布 Obsidian 目录后，示例会自动移出书架。';
  const call=(name,data={})=>api('folders-'+name,data);
  const types={md:'Markdown',html:'HTML · 纯文字',pdf:'PDF',gallery:'图片'};
  const errors={
    'different-vault':'星标和目录需要使用同一个笔记库。请切回已连接的库。',
    unavailable:'暂时读不到资料，请检查本机文件、同步状态和读取权限。',
    storage:'本机书架保存失败，请检查磁盘空间和权限。',
    space:'本机可用空间不足，请释放空间后重试。',
    corrupt:'本地副本校验未通过，请重新预览目录。',
    capacity:'已超过书架容量，请减少目录或取消包含子目录。',
    stale:'书架、预览或源文件有变化，请重新预览。',
    unknown:'目录列表已过期，请关闭后重新选择。',
    moved:'库或目录已移动、更换或无法访问，请核对后重新选择。',
    unsafe:'已跳过不安全的路径或特殊文件。',
    nested:'包含独立笔记库，需单独选择该库。',
    private:'检测到私密标记、草稿或疑似凭据。',
    empty:'文件内容为空。', format:'无法转换为只读内容。', large:'大小、页数或内容超出限制。',
    manual:'手动目录的原文件已变动，请重新预览。', cancelled:'已取消选择。',
    notvault:'请选择包含 .obsidian 的笔记库根目录。', missing:'预览内容已失效，请重新预览。'
  };
  let current, rendered='', source='', revision='', stage='', task='', timer;
  let run=0, doc=0, audit, active='', shown=[], limit=0, fetching=false;
  const choices=new Map(), nodes=new Map(), expanded=new Set(), excluded=new Set();
  const include=()=>[...choices.values()].filter(r=>r.include);
  const describe=r=>!r.include?'排除此目录及子目录':
    (r.deep?'包含子目录':'仅本层')+' · '+(r.auto?'自动同步':'手动发布');
  function status(key) { return errors[key]||errors.unavailable; }
  function warning(text='') {
    el('dirError').textContent=text;
    el('dirError').hidden=!text;
  }
  async function explain(err) {
    if (err.status===401) {
      lock('管理会话已失效，请重新进入。');
      return '';
    }
    if (typeof err==='string') return status(err);
    const data=err.json ? await err.json().catch(()=>({})) : {};
    return status(data.error);
  }
  function check(label,selected,fn,cls='') {
    const wrap=node('label','dirCheck '+cls);
    const box=node('input');
    box.type='checkbox';
    box.checked=selected;
    box.onchange=()=>fn(box.checked);
    wrap.append(box,node('span','',label));
    return wrap;
  }
  function entry(path,detail) {
    const body=node('div','entryInfo');
    body.append(node('strong','',path),node('small','',detail));
    return body;
  }
  async function change(action,id) {
    try {
      const rev=state.revision;
      await call(action,id?{id,revision:rev}:{revision:rev});
      await refresh();
      notify(id?'已撤回，原文件和手机配对保留。':'正在检查变动，手动目录不会自动上架新内容。');
    } catch (err) {
      const text=await explain(err);
      if (text) notify(text,true);
    }
  }
  function render(data) {
    if (!data) return;
    current=data;
    if (dialog.open && stage!=='publishing' && revision!==state.revision) {
      close();
      notify('书架已有更新。请根据最新目录重新预览。',true);
    }
    const signature=JSON.stringify(data);
    if (rendered===signature) return;
    rendered=signature;
    sample.hidden=data.active||state.stars?.active;
    el('chooseFolders').textContent=data.active?'管理目录':'选择目录';
    el('dirSummary').textContent=data.active?
      data.name+' · '+data.rules.filter(r=>r.include).length+' 个目录 · 手机可读 '+data.count+' 份'+
      (data.excluded?' · 已排除 '+data.excluded+' 份':''):
      '尚未开放任何目录。选好后先在本机预览，再决定哪些资料可以上架。';
    el('dirActions').hidden=!data.active;
    const box=el('liveFolders');
    box.replaceChildren();
    for (const rule of data.rules) {
      const row=node('div','line dirLive'+(rule.include?'':' negative'));
      row.append(entry(rule.path,describe(rule)+(rule.include?' · '+rule.count+' 份':'')));
      if (rule.include) row.append(button('撤回','right revoke',()=>
        ask('撤回这个目录？',rule.path+' 及其中单独勾选的子目录会一并撤回并停止同步。保留 Mac 上的原文件。','撤回目录',()=>change('remove',rule.id))));
      box.append(row);
    }
    el('syncNow').disabled=data.syncing || !data.vault;
    const stamp=data.checked?new Date(data.checked*1000).toLocaleString('zh-CN',{hour12:false}):'';
    const skipped=Object.values(data.skipped).reduce((a,b)=>a+b,0);
    const line=el('dirStatus');
    line.hidden=!data.active;
    line.classList.toggle('trouble',!!data.problem);
    line.textContent=data.problem?'已暂停提供目录内容。'+status(data.problem):data.syncing?'正在检查资料…':
      stamp?'上次检查 '+stamp+(skipped?' · 已跳过 '+skipped+' 份，可在预览中查看。':''):'正在核对已授权目录…';
  }
  function clearAudit() {
    audit=null;
    active='';
    excluded.clear();
    shown=[];
    doc++;
    clearTimeout(timer);
    for (const id of ['fileList','filePreview','finalScopes','ruleSummary']) el(id).replaceChildren();
    el('dirSearch').value='';
    el('dirFilter').value='all';
    el('reviewRules').open=false;
  }
  function cancel() {
    if (task) call('cancel',{ticket:task}).catch(()=>{});
    task='';
    clearAudit();
  }
  function close() {
    run++;
    cancel();
    source=stage='';
    nodes.clear(); expanded.clear(); choices.clear();
    for (const id of ['sourceVault','folderTree','scopeList','dirCount','dirError','dirHint','scanLabel'])
      el(id).replaceChildren();
    dialog.close();
  }
  function reset() {
    close();
    rendered='';
    current=null;
    for (const id of ['dirSummary','dirStatus','liveFolders']) el(id).replaceChildren();
  }
  function phase(name) {
    stage=name;
    const pick=name==='pick', review=name==='review', saving=name==='publishing';
    warning();
    el('dirHeading').textContent=pick?'选择目录':review?'确认手机可读内容':saving?'正在发布':'正在生成只读副本';
    el('dirStep').textContent=pick?'1 / 2':'2 / 2';
    el('dirHint').textContent=pick?'勾选要开放的目录。默认包含子目录，自动同步需逐项开启。':
      saving?'发布完成后，已配对的手机将使用新书架。':
      review?'取消勾选可持续排除该文件。已跳过的内容本次不上架。预览 15 分钟内有效。':
      '只处理选中的目录。扫描期间手机仍显示原书架。';
    el('pickFolders').hidden=!pick;
    el('reviewFolders').hidden=!review;
    el('scanningFolders').hidden=pick || review;
    el('dirCount').textContent='';
    next.hidden=!pick&&!review;
    next.textContent=pick?'预览资料':'确认发布';
    back.textContent=pick?'取消':'返回调整';
    el('dirClose').disabled=back.disabled=saving;
    if (!pick && !review) {
      el('scanLabel').textContent=saving?'正在复核文件…':'正在整理文件…';
      el('scanMeter').removeAttribute('value');
    }
  }
  function inherited(path) {
    let prefix=path;
    while (prefix.includes('/')) {
      prefix=prefix.slice(0,prefix.lastIndexOf('/'));
      const rule=choices.get(prefix);
      if (rule) return rule;
    }
    return null;
  }
  function choose(row,yes) {
    const parent=inherited(row.path);
    for (const key of [...choices.keys()]) {
      if (key===row.path || (!yes && key.startsWith(row.path+'/'))) choices.delete(key);
    }
    if (yes) {
      choices.set(row.path,{path:row.path,id:row.id,include:true,deep:true,auto:false});
    } else if (parent?.include && parent.deep) {
      choices.set(row.path,{path:row.path,id:row.id,include:false,deep:false,auto:false});
    }
    redraw();
  }
  function drawScope() {
    const count=include().length;
    const box=el('scopeList');
    box.replaceChildren();
    el('scopeCount').textContent=count;
    next.disabled=fetching || !count || !source;
    const auto=include().filter(r=>r.auto).length;
    el('dirCount').textContent='已选 '+count+' 个目录 · 自动同步 '+auto+' 个';
    if (!count) box.append(node('p','scopeEmpty','在左侧勾选目录后，可在这里设置每个目录的范围和同步方式。'));
    for (const r of [...choices.values()].sort((a,b)=>a.path.localeCompare(b.path,'zh-CN'))) {
      const card=node('div','scopeCard');
      const line=node('div','line');
      const remove=button(r.include?'移除':'取消排除','right',()=>{
        if (!r.include) { choices.delete(r.path); redraw(); }
        else choose(r,false);
      });
      remove.setAttribute('aria-label',remove.textContent+' '+r.path);
      line.append(node('strong','',r.path),remove);
      card.append(line);
      if (!r.include) card.append(node('small','','排除此目录和全部子目录'));
      else {
        const controls=node('div','scopeChecks');
        controls.append(check('包含子目录',r.deep,value=>{r.deep=value; redraw();},'deep'),
                        check('自动同步',r.auto,value=>{r.auto=value; redraw();},'auto'));
        card.append(controls);
      }
      box.append(card);
    }
    const note=el('autoNote');
    note.classList.toggle('enabled',auto>0);
    note.textContent=auto?'开启自动同步的目录每分钟检查一次。新增和修改的资料无需再次确认即可上架。':
      '手动目录只发布本次确认的内容。文件变更或删除后，旧副本会撤回。';
  }
  function drawChildren(box,path,depth) {
    const rows=nodes.get(path);
    if (!rows) return;
    if (!rows.length) box.append(node('p','muted emptyBranch',path?'没有可选的子目录':'这个库中没有可选的目录。'));
    for (const row of rows) {
      const parent=inherited(row.path), rule=choices.get(row.path);
      const covered=!rule && parent?.include && parent.deep;
      const blocked=parent && !parent.include;
      const wrap=node('div','treeRow'+(rule?.include?' explicit':''));
      const title=row.path.split('/').pop();
      const open=expanded.has(row.path);
      const arrow=button(open?'⌄':'›','treeExpand',async()=>{
        if (open) { expanded.delete(row.path); redraw(); return; }
        const token=run;
        arrow.disabled=true;
        warning();
        try {
          if (!nodes.has(row.path)) {
            const answer=await call('list',{vault:source,folder:row.id});
            if (token!==run || stage!=='pick') return;
            nodes.set(row.path,answer.rows);
          }
          expanded.add(row.path);
          redraw();
        } catch (err) {
          if (token===run) warning(await explain(err));
        } finally { arrow.disabled=false; }
      });
      arrow.setAttribute('aria-label',(open?'收起 ':'展开 ')+row.path);
      arrow.setAttribute('aria-expanded',String(open));
      const field=check(title,!!(rule?.include || covered),yes=>choose(row,yes));
      const input=field.firstChild;
      input.disabled=!!blocked;
      input.setAttribute('aria-label',row.path);
      input.indeterminate=!rule && !covered && include().some(r=>r.path.startsWith(row.path+'/'));
      wrap.append(arrow,field);
      if (covered) {
        const own=button('单独设置','splitScope',()=>choose(row,true));
        own.title='当前跟随上级目录。可单独选择子目录和自动同步。';
        wrap.append(own);
      } else if (blocked || rule?.include===false) wrap.append(node('small','','已排除'));
      box.append(wrap);
      if (open) {
        const branch=node('div',depth<8?'subTree':'');
        drawChildren(branch,row.path,depth+1);
        box.append(branch);
      }
    }
  }
  function redraw() {
    const focus=document.activeElement;
    const loc=focus?.getAttribute('aria-label');
    const text=focus?.closest('.scopeCard')?.querySelector('strong')?.textContent;
    const cls=focus?.parentElement?.classList.contains('auto')?'auto':'deep';
    const scroll=tree.scrollTop, other=el('scopeList').scrollTop;
    tree.replaceChildren();
    drawChildren(tree,'',0);
    drawScope();
    tree.scrollTop=scroll;
    el('scopeList').scrollTop=other;
    if (loc) [...tree.querySelectorAll('[aria-label]')].find(n=>n.getAttribute('aria-label')===loc)?.focus({preventScroll:true});
    else if (text) [...el('scopeList').children].find(n=>n.querySelector('strong')?.textContent===text)
      ?.querySelector('.'+cls+' input')?.focus({preventScroll:true});
  }
  async function loadVault() {
    const token=++run;
    warning();
    source=vault.value;
    nodes.clear(); expanded.clear(); choices.clear();
    fetching=true;
    tree.replaceChildren(node('p','muted emptyBranch',source?'正在读取目录…':'选择一个笔记库后显示目录。'));
    drawScope();
    try {
      if (!source) return;
      const data=await call('list',{vault:source,folder:''});
      if (token!==run) return;
      nodes.set('',data.rows);
      if (source===current.vault) for (const r of current.rules) choices.set(r.path,{...r});
      redraw();
      if (current.active && source!==current.vault)
        warning('确认发布后，当前库的书架将被替换，旧目录停止同步。');
    } catch(err) {
      if (token===run) warning(await explain(err));
    } finally {
      if (token===run) { fetching=false; drawScope(); }
    }
  }
  async function sources(native=false) {
    const token=++run;
    const picked=vault.value;
    fetching=true;
    warning();
    vault.disabled=el('findVault').disabled=next.disabled=true;
    try {
      const data=await call(native?'pick':'sources');
      if (token!==run) return;
      vault.replaceChildren(new Option(data.vaults.length?'选择笔记库':'未找到已注册的库',''));
      for (const v of data.vaults) vault.append(new Option(v.source||v.name,v.id));
      const value=data.chosen || picked || current.vault || (data.vaults.length===1?data.vaults[0].id:'');
      vault.value=value;
      vault.disabled=el('findVault').disabled=false;
      if (!native || value!==source) await loadVault();
    } catch (err) {
      if (token===run) warning(await explain(err));
    } finally {
      if (token===run) {
        fetching=false;
        vault.disabled=el('findVault').disabled=false;
        drawScope();
      }
    }
  }
  function start() {
    if (dialog.open) return;
    revision=state.revision;
    phase('pick');
    dialog.showModal();
    sources();
  }
  function goBack(message='') {
    run++;
    cancel();
    phase('pick');
    redraw();
    warning(message);
  }
  async function watch(token) {
    if (token!==run) return;
    try {
      const data=await call('job',{ticket:task});
      if (token!==run) return;
      if (data.phase==='review') {
        phase('review');
        audit=data;
        for (const row of data.items) if (!row.selected) excluded.add(row.id);
        drawReview();
        return;
      }
      if (data.phase==='error') { goBack(status(data.error)); return; }
      if (data.phase==='published') {
        task='';
        close();
        await refresh('publish');
        notify('已发布 '+data.count+' 份资料，手机可在原书签中阅读。');
        return;
      }
      if (data.phase==='scanning' && data.total>0) {
        el('scanMeter').max=data.total;
        el('scanMeter').value=data.count;
        el('scanLabel').textContent='正在处理 '+data.count+' / '+data.total+' 份资料';
      }
      timer=setTimeout(()=>watch(token),450);
    } catch (err) {
      if (token===run) {
        const message=await explain(err);
        if (message) goBack(message);
      }
    }
  }
  async function proceed() {
    if (next.disabled) return;
    const token=++run;
    try {
      if (stage==='pick') {
        const rules=[...choices.values()].map(({id,deep,auto,include})=>({id,deep,auto,include}));
        phase('scanning');
        const data=await call('preview',{revision,vault:source,rules});
        if (token!==run) { call('cancel',data).catch(()=>{}); return; }
        task=data.ticket;
      } else if (stage==='review') {
        phase('publishing');
        await call('publish',{ticket:task,exclude:[...excluded]});
      } else return;
      await watch(token);
    } catch (err) {
      if (token===run) {
        const message=await explain(err);
        if (message) goBack(message);
      }
    }
  }
  function image(item) {
    const img=node('img');
    img.alt=item.caption||'插图';
    img.loading='lazy';
    img.src=item.url;
    return img;
  }
  async function display(row) {
    const seq=++doc;
    active=row.id;
    for (const n of list.querySelectorAll('.fileRow')) n.classList.toggle('active',n.dataset.id===active);
    preview.replaceChildren(node('p','muted','正在打开预览…'));
    try {
      const data=await call('book',{ticket:task,id:row.id});
      if (seq!==doc || stage!=='review') return;
      const book=data.book;
      const title=node('h3','',book.title);
      preview.replaceChildren(title);
      if (excluded.has(row.id)) preview.append(node('p','muted','此文件已排除，以下内容仅供本机预览。'));
      if (book.kind==='pdf') {
        let index=0;
        const strip=node('div','line previewPager'), count=node('small'), page=node('div');
        const move=(i)=>{
          index=i; prev.disabled=!index; after.disabled=index===book.media.length-1;
          count.textContent='第 '+(i+1)+' / '+book.count+' 页';
          page.replaceChildren(image(book.media[i]));
        };
        const prev=button('上一页','',()=>move(index-1)), after=button('下一页','',()=>move(index+1));
        strip.append(prev,count,after); preview.append(strip,page); move(0);
      } else {
        const insert=i=>book.media.filter(m=>(m.after??0)===i && !excluded.has(m.owner)).forEach(m=>preview.append(image(m)));
        insert(0);
        book.blocks.forEach((b,i)=>{
          preview.append(node(b.type==='h2'?'h4':'p','',b.text));
          insert(i+1);
        });
      }
      preview.scrollTop=0;
    } catch (err) {
      if (seq===doc) {
        const message=await explain(err);
        if (message) preview.replaceChildren(node('p','muted',message));
      }
    }
  }
  function reviewCount() {
    const enabled=include().filter(r=>r.auto);
    const count=audit.items.length-excluded.size;
    const except=excluded.size?' · 排除 '+excluded.size:'';
    const removed=audit.removed?' · 将移出 '+audit.removed:'';
    const redirect=current.active && current.vault!==source?' · 替换原库':'';
    el('dirCount').textContent='将发布 '+count+' 份'+except+removed+' · 跳过 '+audit.issues.length+redirect;
    el('ruleSummary').textContent=include().length+' 个目录'+(enabled.length?'，其中 '+enabled.length+' 个将自动上架新增和修改的文件':'，均为手动发布')+'。查看范围';
    el('ruleSummary').classList.toggle('allowAuto',enabled.length>0);
    next.disabled=!count && !enabled.length;
    next.textContent=count?'确认发布':'启用自动同步';
    el('exceptShown').disabled=!shown.some(r=>r.id && !excluded.has(r.id));
  }
  function appendRows() {
    list.querySelector('.moreFiles')?.remove();
    for (const row of shown.slice(limit,limit+100)) {
      const line=node('div','fileRow');
      if (row.reason) {
        line.append(entry(row.path,status(row.reason)));
      } else {
        line.dataset.id=row.id;
        line.classList.toggle('active',active===row.id);
        const field=check('',!excluded.has(row.id),yes=>{
          if (yes) excluded.delete(row.id); else excluded.add(row.id);
          if (el('dirFilter').value==='off') drawReview();
          else {
            reviewCount();
            const currentRow=audit.items.find(r=>r.id===active);
            if (currentRow) display(currentRow);
          }
        });
        field.firstChild.setAttribute('aria-label','发布 '+row.path);
        const action=button('','openFile',()=>display(row));
        const change=row.change==='same'?'':row.change==='new'?' · 新增':' · 修改';
        action.append(entry(row.title,types[row.kind]+change+' · '+row.path));
        line.append(field,action);
      }
      list.append(line);
    }
    limit+=100;
    if (limit<shown.length) list.append(button('显示更多','moreFiles',appendRows));
  }
  function drawReview() {
    const q=el('dirSearch').value.trim().toLocaleLowerCase();
    const filter=el('dirFilter').value;
    const pool=filter==='skip'?audit.issues:audit.items;
    shown=pool.filter(r=>(filter!=='new'||r.change!=='same') && (filter!=='off'||excluded.has(r.id))
      && (!q || (r.path+' '+(r.title||'')).toLocaleLowerCase().includes(q)));
    el('finalScopes').replaceChildren(...audit.scopes.map(r=>entry(r.path,describe(r))));
    limit=0;
    list.replaceChildren(); list.scrollTop=0;
    appendRows();
    reviewCount();
    if (!shown.length) list.append(node('p','muted emptyBranch','此筛选下没有资料。'));
    if (shown[0]?.id) display(shown[0]);
    else {
      doc++;
      active='';
      preview.replaceChildren(node('p','muted',filter==='skip'?'未通过检查的文件不会发布。':'选中一份资料后，在这里预览。'));
    }
  }
  el('dirSearch').oninput=()=>{if (audit) drawReview();};
  el('dirFilter').onchange=()=>{if (audit) drawReview();};
  el('exceptShown').onclick=()=>{
    for (const row of shown) if (row.id) excluded.add(row.id);
    drawReview();
  };
  el('findVault').onclick=()=>sources(true);
  vault.onchange=loadVault;
  el('dirClose').onclick=close;
  dialog.oncancel=e=>{ e.preventDefault(); if (stage!=='publishing') close(); };
  el('chooseFolders').onclick=start;
  back.onclick=()=>stage==='pick'?close():goBack();
  next.onclick=proceed;
  el('syncNow').onclick=()=>change('sync');
  el('removeAllFolders').onclick=()=>ask('撤回全部目录？','停止所有目录同步，清空手机书架。Mac 上的原文件和现有配对会保留。','全部撤回',()=>change('remove','all'));
  window.folders={render,lock:reset,close};
  if (state?.folders) render(state.folders);
})();
