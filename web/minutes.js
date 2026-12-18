// All executable code belongs to the reader. The vault page stays a script-free sandbox.
window.MinutesView = (() => {
  const v36Main = 'main[data-minutes-revision="3.6"]';
  const compactMain = 'main[data-minutes-revision="3.5"],'+v36Main;
  function setupCompact(doc, source) {
    // Recreate known CSS controls in the reader. Never import inputs, event
    // handlers or scripts from a vault document, even when it looks like minutes.
    const header = doc.querySelector('body > header');
    const group = header?.querySelector('.modes');
    if (!group || doc.getElementById('summary')) return;
    function control(id, parent, next, name) {
      const input = doc.createElement('input');
      input.type = name ? 'radio' : 'checkbox';
      input.className = 'control'; input.id = id;
      if (name) input.name = name;
      parent.insertBefore(input,next);
      const label = doc.createElement('label');
      label.htmlFor = id;
      return label;
    }
    group.replaceChildren();
    const v36 = !!doc.querySelector(v36Main);
    const views = [['summary','摘要']];
    if (!v36) views.push(['full','完整']);
    else if (doc.querySelector('main > #methods > article.lesson')) views.push(['lessons','方法与经验']);
    views.push(['audit','溯源']);
    for (const [id,word] of views) {
      const tab = control(id, doc.body, header, 'read');
      tab.textContent = word;
      group.append(tab);
    }
    doc.getElementById('summary').checked = true;
    const nav = header.querySelector('nav.jump');
    const parts = nav?.querySelectorAll(':scope > span');
    if (v36 && parts?.length===2) {
      const label = control('all-open',doc.body,header);
      label.className = 'showall';
      label.append(...parts);
      nav.append(label);
    }
    for (const [i,topic] of doc.querySelectorAll('#topics article.topic').entries()) {
      const heading = topic.querySelector(':scope > h3');
      if (!heading) continue;
      const title = heading.querySelector('span');
      if (!title) continue;
      const label = control('topic-'+i, topic, heading);
      label.append(title.cloneNode(true));
      heading.replaceChildren(label, title);
    }
    for (const id of ['actions','risks']) {
      const section = doc.getElementById(id);
      const parts = section?.querySelectorAll(':scope > span');
      if (parts?.length!==2 || !section.querySelector('tr.more')) continue;
      const label = control(id+'-more',section,parts[0]);
      label.className = 'expand';
      label.append(...parts);
      section.append(label);
    }
    // Only navigate to a document the library already resolved from this HTML.
    // The sandbox never receives a path to write to or permission to navigate out.
    if (source) for (const link of doc.querySelectorAll('#changes .prev[data-topic]')) {
      const match = /^\.\/([^\/#?]+\.html)#(T\d+)$/.exec(link.dataset.topic);
      if (!match) continue;
      let name;
      try { name=decodeURIComponent(match[1]); } catch { continue; }
      if (/[\/\\]/.test(name)) continue;
      const target=source.path.slice(0,source.path.lastIndexOf('/')+1)+name;
      const resolved=source.links?.find(l=>l.path.normalize()===target.normalize());
      if (!resolved || resolved.path===source.path) continue;
      link.href='#'+match[2];
      link.addEventListener('click',e=>{
        e.preventDefault();
        if (source===note && !editing) go(resolved.path,match[2]);
      });
    }
    doc.body.style.padding = '0';
  }
  function setup(doc, source) {
    if (doc.querySelector(compactMain)) return setupCompact(doc,source);
    const group = doc.querySelector('main .mast .audit-toggle');
    if (!group || doc.getElementById('reading-mode')) return;
    // The HTML sanitizer strips the two native radio controls. Restore only this known pair.
    const main = group.closest('main');
    for(const cell of doc.querySelectorAll('#follow-ups .group-row th'))cell.colSpan=4;
    group.replaceChildren();
    for (const [id, label, cls] of [['reading-mode','阅读版','mode-brief'],['audit-mode','溯源审计','mode-audit']]) {
      const radio = doc.createElement('input');
      radio.type = 'radio'; radio.name = 'meeting-view'; radio.id = id;
      radio.className = 'audit-control'; radio.checked = id === 'reading-mode';
      radio.addEventListener('change',()=>{
        for(const cell of doc.querySelectorAll('#follow-ups .group-row th'))cell.colSpan=id==='audit-mode'?5:4;
      });
      main.insertBefore(radio, group.closest('.mast'));
      const tab = doc.createElement('label');
      tab.htmlFor = id; tab.textContent = label; tab.className = cls;
      group.append(tab);
    }
  }

  const css = `
    .qm-field,.qm-choice,.qm-date{box-sizing:border-box;min-width:0;max-width:100%;font:inherit;line-height:1.45;color:inherit;border:1px solid #ccd8d3;background:white;border-radius:6px;padding:6px 8px}
    .qm-field{display:block;width:100%;resize:vertical;overflow-wrap:anywhere;field-sizing:content;min-height:2.5em}
    .qm-field:focus,.qm-choice:focus,.qm-date:focus{outline:2px solid #17614e;outline-offset:1px}
    .qm-field:hover,.qm-choice:hover,.qm-date:hover{border-color:#74a590}
    .qm-date{width:100%;font-size:13px;padding-inline:5px}
    .qm-choice{cursor:pointer;font-size:13px;align-self:start;flex:none}
    .mast h1 .qm-field{font-size:clamp(20px,3vw,32px);font-weight:700;min-height:1.9em}
    .brief header h3{flex:1;min-width:0}
    .brief .qm-field{font-size:14px}
    .brief p .qm-field{min-height:4.05em}
    .brief header{align-items:flex-start}
    .audit-toggle{display:none!important}
    .qm-compact:not(.qm-methods) .modes{display:none}
    .qm-compact .modes label[for="audit"],.qm-compact label[for="all-open"]{display:none!important}
    .qm-methods .lesson textarea{color:var(--ink)}
    .qm-methods .lesson h3 textarea{min-height:2.2em}
    .qm-methods .steps li{min-width:0}
    .qm-methods .qm-kicker{font-size:12px}
    .qm-compact .card-top{align-items:start}
    .qm-compact .card-top h3{flex:1;min-width:0}
    .qm-compact .card-top .qm-field{font-size:14px}
    .qm-compact .qm-field{padding-inline:6px}
    .qm-compact .tasks th:nth-child(4){width:165px}
    .qm-compact .tasks th:nth-child(5){width:127px}
    .qm-compact .tasks th:nth-child(3){width:18%}
    .qm-compact .qm-condition{display:block;font-size:12px;margin-top:3px;color:#666}
    @media(max-width:950px){
      .qm-compact .tasks th,.qm-compact .tasks td{padding-inline:4px}
      .qm-compact .tasks th:first-child{width:61px}
    }
    @media(max-width:560px){.qm-kicker{display:none}}
    .meeting-info [data-field="people"]{display:block;grid-column:1/-1}
    #follow-ups [data-action-board] th:last-child:not([colspan]),#follow-ups [data-action-board] td[data-label="溯源"]{display:none}
    .qm-kicker{font-size:13px;color:#17614e;background:#eef7f1;border-radius:6px;font-weight:500;padding:4px 10px;margin-inline-start:auto}
    .qmp-owner,.qmp-status{font-size:13px;line-height:1.5}
    .qmp-owner,.qmp-status,.qm-date{min-height:35px}
    @media(min-width:691px){
      #follow-ups table,#priorities table{table-layout:fixed}
      #follow-ups table th:nth-child(2){width:23%}
      #follow-ups table th:nth-child(3),#priorities table tr>:nth-child(4){width:153px}
      #follow-ups table th:nth-child(4){width:128px}
      #priorities table tr>:first-child{width:52px}
      #priorities table tr>:nth-child(2){width:23%}
      #priorities table tr>:nth-child(3){width:20%}
    }
    @media(max-width:840px){
      #priorities td,#priorities th,#follow-ups td,#follow-ups th{padding-inline:5px}
      .briefs{grid-template-columns:1fr}
    }
  `;
  function edit(doc, model, dirty, onSave) {
    const compact = !!model.compact;
    if (compact !== !!doc.querySelector(compactMain)) throw Error('纪要版本不匹配，请刷新后重试。');
    if (compact) {
      // Audit is read-only. Keep a view switch in the editor only for actual lessons.
      const hasMethods = !!doc.querySelector(v36Main+' > #methods > article.lesson');
      if (hasMethods !== model.fields.some(f=>f.section==='methods'))
        throw Error('无法核对方法与经验，已保留原件。');
      if (hasMethods) doc.body.classList.add('qm-methods');
      const expand = doc.getElementById('all-open') || doc.getElementById('full');
      if (expand) expand.checked = true;
      for (const control of doc.querySelectorAll('body > input.control')) {
        control.disabled = !(hasMethods && ['summary','lessons'].includes(control.id));
      }
      doc.body.classList.add('qm-compact');
    }
    const style = doc.createElement('style'); style.textContent = css; doc.head.append(style);
    const tag = doc.createElement('span');
    tag.className='qm-kicker'; tag.textContent='同步编辑 HTML 和 Markdown';
    doc.querySelector(compact?'header .bar':'.mast .top')?.append(tag);
    const before = JSON.stringify(model);
    const board = [...doc.querySelectorAll(compact?'#actions .tasks tbody tr':'#follow-ups tbody tr:not(.group-row)')];
    const rankTable=doc.querySelector('#priorities table') || [...doc.querySelectorAll('#open-questions table')].find(
      table=>table.tHead?.rows[0]?.cells[1]?.textContent.trim()==='待办');
    const ranks=rankTable?[...rankTable.querySelectorAll('tbody tr')]:[];
    if(rankTable&&!doc.getElementById('priorities'))rankTable.parentElement.id='priorities';
    const roster = doc.querySelector(compact?'main .people':'.meeting-info [data-field="people"] dd');
    const cards = [...doc.querySelectorAll('.kpis dd strong')];
    const dates = new Set();
    for(let n=0;model.date&&n<7;n++){
      const d = new Date(Date.parse(model.date)+n*86400000).toISOString().slice(0,10);
      dates.add(d); dates.add(d.slice(5));
    }
    if(!roster || board.length !== model.actions.length || ranks.length !== model.ranked.length ||
        (compact && board.some((row,i)=>row.id!==model.actions[i].id)))
      throw Error('无法核对人员名单或行动表，已保留原件。');
    const statuses = model.fields.filter(f=>f.kind==='status');
    const startDate = /^((?:\d{4}-)?\d\d-\d\d 启动，完成日)\s*/;
    const completion = due => due.replace(startDate,'').replace(/ 开测前$/,'');
    function update() {
      dirty(JSON.stringify(model) !== before);
      const recent = model.actions.filter(a=>dates.has(completion(a.due).split(' ')[0])).length;
      if(compact){
        const counts=doc.querySelectorAll('#actions .heading small > span');
        if(counts.length===3){
          if(model.date)counts[1].textContent='7 天内到期 '+recent+' 项';
          counts[2].textContent='待补姓名或认领 '+model.actions.filter(a=>a.status!=='已明确').length+' 项';
        }
        return;
      }
      if(cards.length !== 4) return;
      if(statuses.length === doc.querySelectorAll('#decisions .brief').length){
        cards[0].textContent = statuses.filter(f=>f.value==='已拍板').length;
        cards[1].textContent = statuses.filter(f=>f.value==='待核实').length;
      }
      const hint = cards[2].parentElement.querySelector('small');
      if(hint) hint.textContent = '近期截止 '+recent+' 项';
      cards[3].textContent = model.actions.filter(a=>a.status!=='已明确').length;
    }
    function field(label,value,changed) {
      const el=doc.createElement('textarea');
      el.className='qm-field'; el.setAttribute('aria-label',label); el.rows=1; el.value=value;
      el.addEventListener('keydown', e=>{
        if(e.key==='Enter'&&!e.isComposing) e.preventDefault();
      });
      el.addEventListener('input',()=>{
        el.value=el.value.replace(/[\r\n]+/g,' ');
        changed(el.value); update();
      });
      return el;
    }
    // Bind text nodes only inside their original section. Never edit markup, links or citations.
    const nodes = new Map();
    for(const section of new Set(model.fields.map(f=>f.section))){
      const root = section==='intro'?doc.querySelector(compact?'main':'.mast'):doc.getElementById(section);
      if(!root) continue;
      const walk=doc.createTreeWalker(root,NodeFilter.SHOW_TEXT);
      while(walk.nextNode()){
        const node=walk.currentNode;
        if(compact && ((section==='intro' && !node.parentElement.matches('main > h1,main > .lead')) ||
            node.parentElement.closest('.origin,.prior,.heading,h3 label,.stages b'))) continue;
        if(section==='methods' && !node.parentElement.matches('.lesson h3,.lesson .case,.lesson .steps li,.lesson .reason'))continue;
        if(!node.textContent.trim() || node.parentElement.closest('code,svg,.cite,a,.top,.meeting-info,.kpis,h2,thead,strong,.decision-badge,#priorities td:not(:last-child)'))continue;
        const key=section+'\n'+node.textContent.trim();
        if(!nodes.has(key))nodes.set(key,[]);
        nodes.get(key).push(node);
      }
    }
    for(const f of model.fields){
      const node=nodes.get(f.section+'\n'+f.value)?.shift();
      if(!node)continue;
      const parent=node.parentElement;
      if(f.kind==='status'){
        const select=doc.createElement('select');
        select.className='qm-choice'; select.setAttribute('aria-label','决策状态');
        for(const title of ['已拍板','待核实','拟试跑','已否决']){
          const o=doc.createElement('option');o.textContent=title;select.append(o);
        }
        select.value=f.value;
        select.onchange=()=>{
          f.value=select.value;
          const cls={'已拍板':'settled','待核实':'pending','拟试跑':'direction','已否决':'rejected'};
          const card=select.closest('.brief');
          if(card)card.className='brief '+cls[f.value];
          if(compact)select.closest('article').className=f.value==='拟试跑'?'trial':cls[f.value];
          update();
        };
        parent.replaceWith(select);
      }else{
        const label=({title:'会议标题',decision:'决策标题',lessonTitle:'方法标题',lessonCase:'案例背景',lessonStep:'方法步骤',lessonWhy:'判断依据'})[f.kind]||
          parent.closest('td')?.dataset.label||parent.closest('section')?.querySelector('h2')?.textContent||'会议导语';
        const input=field(label,f.value,v=>{f.value=v});
        if(f.kind==='text'&&f.section==='intro')input.maxLength=120;
        node.replaceWith(input);
      }
    }
    const people=window.MinutesPeople(doc,model,update);
    roster.replaceChildren(); people.roster(roster);
    const mirrors = new Map();
    function bind(row,index,rank){
      const a=model.actions[index];
      if(!a)throw Error('待办编号不一致，请核对纪要。');
      function cell(i) {
        const td=row.cells[i+(rank||compact?1:0)];
        const el=td.querySelector(compact?':scope > div':'.cell-content')||td;
        el.replaceChildren();
        return el;
      }
      if(!mirrors.has(a.id))mirrors.set(a.id,[]);
      const refs=mirrors.get(a.id);
      const task=field('事项 · '+a.id,a.task,v=>{
        a.task=v;
        for(const entry of refs)if(entry.task!==task)entry.task.value=v;
      });
      task.maxLength=35;task.dataset.action=a.id;cell(0).append(task);
      const entry={task};refs.push(entry);
      if(rank&&row.cells.length===3)return;
      people.owner(cell(1),index);
      if(!rank)people.owner(cell(3),index,true);
      const date=doc.createElement('input');
      date.type='date';date.className='qm-date';date.dataset.action=a.id;
      date.setAttribute('aria-label','截止时间 · '+a.id);
      const start=a.due.match(startDate)?.[1];
      const condition=a.due.endsWith(' 开测前')?' 开测前':'';
      const [day,time]=completion(a.due).split(' ');
      if(day!=='待定')date.value=day.length===5?model.date.slice(0,5)+day:day;
      if(time)date.title='保留原截止时刻 '+time;
      date.addEventListener('change',()=>{
        const iso=date.value;
        const formatted=iso.slice(0,4)===model.date.slice(0,4)?iso.slice(5):iso;
        const deadline=iso?formatted+(time?' '+time:'')+condition:'待定';
        a.due=start?start+(iso?' ':'')+deadline:deadline;
        for(const item of refs)if(item.date)item.date.value=iso;
        update();
      });
      const holder=cell(2);
      entry.date=date;holder.append(date);
      if(compact && (start||condition||time)){
        const hint=doc.createElement('span');
        hint.className='qm-condition';
        hint.textContent=start?start.split(' ')[0]+' 启动，此处选完成日':(time||'')+condition;
        holder.append(hint);
      }
    }
    board.forEach((row,i)=>bind(row,i,false));
    ranks.forEach((row,i)=>bind(row,model.actions.findIndex(a=>a.id===model.ranked[i]),true));
    const shortcut=e=>{
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='s'){
        e.preventDefault();if(!doc.querySelector('dialog[open]'))onSave();
      }
    };
    doc.addEventListener('keydown',shortcut);
    return {
      model,
      ready(){return !doc.querySelector('dialog[open]')},
      lock(value){doc.body.inert=value},
      destroy(){people.destroy();doc.removeEventListener('keydown',shortcut)}
    };
  }
  return {setup,edit};
})();
