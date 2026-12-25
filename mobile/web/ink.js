'use strict';

// Thoughts and editing proofs stay in memory. The offline store accepts
// only the current edition's ranges, dot indicators and new line events.
function createInk() {
  const content=$('content'), sheet=$('inkSheet'), panel=$('inkPanel'), button=$('underline');
  let epoch='', active=null, queue=[], flight=null, retry, undo, undoTimer, pressed, deferred;
  let dialogVersion=0;
  const id=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  const scope=()=>({id:book.id,version:book.version,epoch,continuity});
  const here=q=>active && q.epoch===epoch && q.continuity===continuity && same(q,book);
  const target=row=>({mark:row.mark,seal:row.seal});
  const quote=row=>active.text.slice(row.start,row.end);

  function dismiss() {
    dialogVersion++;
    sheet.close();
    panel.replaceChildren();
    $('inkTitle').textContent='';
  }
  function action(label,className,callback) {
    const b=el('button',className,label);
    b.type='button';
    b.onclick=callback;
    return b;
  }
  function present(title) {
    dialogVersion++;
    panel.replaceChildren();
    $('inkTitle').textContent=title;
    if(!sheet.open)sheet.showModal();
    panel.scrollTop=0;
    return dialogVersion;
  }
  function keepDraft(value,message) {
    // A concurrent edit is not permission to overwrite either thought.
    // Offer the draft only on the original open page, never in storage.
    present('想法未保存');
    const text=el('textarea');
    text.setAttribute('aria-label','未保存的想法');
    text.readOnly=true;
    text.rows=4;
    text.autocomplete='off';
    text.spellcheck=false;
    text.value=value;
    const actions=el('div','inkActions');
    actions.append(action('关闭','',dismiss),action('选中草稿','primary',()=>text.select()));
    panel.append(el('p','inkWarning',message+' 可先复制草稿，关闭或切到后台后将清空。'),text,actions);
  }
  $('inkClose').onclick=dismiss;
  sheet.oncancel=e=>{e.preventDefault();dismiss()};
  sheet.onclick=e=>{
    if (e.target!==sheet) return;
    const b=sheet.getBoundingClientRect();
    if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)dismiss();
  };

  function choose(rows) {
    if(rows.length===1)return detail(rows[0]);
    present('选择一处划线');
    for(const row of rows)panel.append(action(quote(row),'inkChoice',()=>detail(row)));
  }
  async function detail(row) {
    if(row.saved){
      present('本机划线');
      panel.append(el('blockquote','',quote(row)));
      if(!row.sent)panel.append(action('撤销本机划线','inkRemove',async()=>{
        dismiss();await offline.unsend(book,row.mark);failed(row.mark);
      }));
      else panel.append(el('p','inkWarning','等待主机确认后才能取消。'));
      return;
    }
    if(row.pending){flash();return}
    if(offline?.local){
      present('划线');
      panel.append(el('blockquote','',quote(row)),el('p','inkWarning','连接书架后可以查看、补写想法或取消旧线。'));
      return;
    }
    if(!row.seal){
      const parent=active;
      await refresh();
      if(active!==parent)return;
      const server=active.lines.find(m=>m.mark===row.mark);
      if(server?.seal)return detail(server);
      toast('正在核对划线，请稍后点线。');
      return;
    }
    const ticket=present('划线');
    const q=el('blockquote','',quote(row));
    panel.append(q);
    if(row.hasIdea){
      const value=el('div','inkIdea','正在读取想法…');
      panel.append(value);
      const result=await post('ink',{...scope(),op:'idea',...target(row)});
      if(!result||ticket!==dialogVersion||!sheet.open)return;
      if(result.error){
        value.textContent=result.error==='retry'?'暂时无法读取，请稍后点线。':'这条记录已变化，请重新点线。';
        refresh();
        return;
      }
      value.textContent=result.idea;
    }
    const actions=el('div','inkActions');
    if(!row.hasIdea&&row.remove)actions.append(action('取消划线','inkRemove',()=>{
      present('取消这条划线？');
      const line=el('p','inkWarning','将同时从手机、电脑轻阅和知见录取消。');
      const controls=el('div','inkActions');
      controls.append(action('保留','',dismiss),action('确认取消','inkDanger',()=>{
        dismiss();enqueue({op:'remove',...target(row)});
      }));
      panel.append(q,line,controls);
    }));
    actions.append(action(row.hasIdea?'补写想法':'写想法','primary',()=>{
      const field=el('textarea');
      field.placeholder='写下此刻的想法…';
      field.setAttribute('aria-label','想法');
      field.rows=4;
      field.maxLength=1600;
      field.autocomplete='off';
      field.spellcheck=false;
      field.setAttribute('autocorrect','off');
      field.setAttribute('autocapitalize','off');
      const hint=el('p','inkWarning');
      hint.hidden=true;
      const save=action('保存想法','primary',()=>{
        const value=field.value.trim();
        if(!value)return;
        if(/^(?:## |### ann_|>|我的想法：|-\s+[^:]+:)/m.test(value)){
          hint.textContent='这段文字可能被误认成引文或属性，请改成普通段落。';
          hint.hidden=false;
          return;
        }
        dismiss();enqueue({op:'append',...target(row),value});
      });
      save.disabled=true;
      field.oninput=()=>{save.disabled=!field.value.trim();hint.hidden=true};
      actions.replaceChildren(action('取消','',dismiss),save);
      actions.before(field,hint);
      field.focus();
    }));
    panel.append(actions);
  }

  function selection() {
    const sel=window.getSelection();
    if(!active||sheet.open||!sel||sel.rangeCount!==1||sel.isCollapsed)return;
    const range=sel.getRangeAt(0);
    function position(node,offset) {
      const dest=(node.nodeType===3?node.parentElement:node)?.closest('[data-index]');
      if(!dest||!content.contains(dest))return;
      const before=document.createRange();
      before.selectNodeContents(dest);
      before.setEnd(node,offset);
      return active.base[Number(dest.dataset.index)]+before.toString().length;
    }
    let start=position(range.startContainer,range.startOffset), end=position(range.endContainer,range.endOffset);
    if(start==null||end==null)return;
    const portion=active.text.slice(start,end);
    if(!portion.trim())return;
    start+=portion.length-portion.trimStart().length;
    end-=portion.length-portion.trimEnd().length;
    return {start,end};
  }
  function showButton(show) {
    button.hidden=!show;
    $('save').hidden=!!show;
  }
  document.addEventListener('selectionchange',()=>{
    if(!active)return;
    const range=selection();
    showButton(range||pressed);
    if(!range&&deferred&&!pressed)paint();
  });
  button.onpointerdown=()=>{pressed=selection()};
  button.onmousedown=e=>e.preventDefault();
  button.onpointercancel=()=>{pressed=null;showButton(selection())};
  button.onclick=()=>{
    const pos=selection()||pressed;
    pressed=null;
    if(!active||!pos){showButton(false);return}
    window.getSelection()?.removeAllRanges();
    showButton(false);
    if(pos.end-pos.start>12000||/^=|=$/.test(quote(pos))){
      toast('请缩短选区，避开首尾的等号。');return;
    }
    const existing=allRows().filter(m=>m.start===pos.start&&m.end===pos.end);
    if(existing.length){choose(existing);return}
    const event=id();
    undo={...scope(),creation:event,until:Date.now()+10000};
    clearTimeout(undoTimer);
    undoTimer=setTimeout(()=>{undo=null;flash()},10000);
    if(offline?.active&&book.offline){
      $('inkFlash').hidden=false;
      $('inkState').textContent='正在存到本机';
      const selected=book, grant=epoch;
      offline.addLine(book,{...pos,event}).then(result=>{
        if(result==='online'&&active&&book===selected&&grant===epoch&&!offline.local)
          enqueue({op:'create',...pos,event});
      });
    }else enqueue({op:'create',...pos,event});
  };
  function allRows() {
    const rows=new Map(active.lines.map(m=>[m.mark,m]));
    for(const q of offline?.pending(book)||[])if(!rows.has(q.mark))rows.set(q.mark,q);
    for(const q of queue.filter(here)){
      if(q.op==='remove'||q.op==='undo')rows.delete(q.mark||q.creation);
      else if(q.op==='create')rows.set(q.event,{...q,mark:q.event,pending:true});
      else if(rows.has(q.mark))rows.set(q.mark,{...rows.get(q.mark),pending:true,hasIdea:true});
    }
    return [...rows.values()];
  }

  // Slice text nodes at interval boundaries. Wrapping only affected runs
  // leaves the article, scroll offsets, chapter selection and images intact.
  function paint(force=false) {
    if(!active)return;
    if(!force && (selection()||pressed)){deferred=true;return}
    deferred=false;
    const rows=allRows();
    const slices=new Map();
    for(const mark of rows){
      let lo=0,hi=active.base.length;
      while(lo+1<hi){
        const mid=(lo+hi)>>1;
        if(active.base[mid]<=mark.start)lo=mid;else hi=mid;
      }
      for(let i=lo;i<active.nodes.length&&active.base[i]<mark.end;i++){
        if(!slices.has(i))slices.set(i,[]);
        slices.get(i).push(mark);
      }
    }
    for(const i of new Set([...active.marked,...slices.keys()])){
      const node=active.nodes[i], value=book.blocks[i].text;
      if(!slices.has(i)){node.textContent=value;continue}
      const offset=active.base[i],stop=offset+value.length, marks=slices.get(i);
      const points=new Set([offset,stop]);
      for(const m of marks){points.add(Math.max(m.start,offset));points.add(Math.min(m.end,stop))}
      const parts=[],edges=[...points].sort((a,b)=>a-b);
      for(let j=1;j<edges.length;j++){
        const left=edges[j-1],right=edges[j];
        const text=value.slice(left-offset,right-offset);
        const group=marks.filter(m=>m.start<right&&m.end>left);
        if(!group.length){parts.push(text);continue}
        const run=el('mark','inkLine',text);
        run.classList.toggle('withIdea',group.some(m=>m.hasIdea&&m.end===right));
        run.classList.toggle('waiting',group.some(m=>m.pending));
        run.setAttribute('role','button');
        run.setAttribute('aria-label',group.length>1?'选择重叠划线':group[0].hasIdea?'查看想法':'查看划线');
        run.tabIndex=0;
        run.onclick=e=>{
          e.stopPropagation();
          if(window.getSelection()?.isCollapsed)choose(group);
        };
        run.onkeydown=e=>{
          if(e.key==='Enter'||e.key===' '){e.preventDefault();choose(group)}
        };
        parts.push(run);
      }
      node.replaceChildren(...parts);
    }
    active.marked=new Set(slices.keys());
  }

  function flash() {
    const offer=!!(undo&&here(undo)&&Date.now()<undo.until);
    $('undoInk').hidden=!offer;
    const pending=active&&offline?.pending(book)||[];
    const unsent=pending.some(q=>q.mark===undo?.creation);
    if(unsent&&pending.find(q=>q.mark===undo?.creation)?.sent)$('undoInk').hidden=true;
    $('inkFlash').hidden=(!offer&&!queue.length&&!pending.length)||!epoch;
    $('inkState').textContent=queue.length?'待保存，请勿关闭页面':pending.length?'已存本机，待送达':offer?'已划线':'';
  }
  $('undoInk').onclick=async()=>{
    if(!undo||!here(undo))return;
    const creation=undo.creation;
    undo=null;
    if(offline?.active&&await offline.unsend(book,creation)){flash();return}
    if(offline?.local){toast('已送达的线请连回书架后取消');flash();return}
    // Deliver the cancellation even if the original response is missing.
    queue=queue.filter(q=>q.event!==creation);
    if(flight?.event===creation)flight=null;
    enqueue({op:'undo',creation});
  };
  function enqueue(fields) {
    if(fields.mark&&fields.mark===undo?.creation)undo=null;
    queue.push({...scope(),event:id(),...fields});
    active.seq++;
    paint();
    flash();
    drain();
  }

  function update(result,fromList=false) {
    // The prior edition may change independently of this page revision.
    if(fromList && (active.prior||result.markedEdition) && !same(active.prior,result.markedEdition)){
      active.prior=result.markedEdition;
      showAlternate();
    }
    if(result.rev!==active.rev){
      active.rev=result.rev;
      active.lines=result.lines;
      offline?.lines(book,result);
      if(undo&&here(undo)&&!allRows().some(r=>r.mark===undo.creation&&!r.hasIdea))undo=null;
      paint();
      flash();
    }
    if(result.notice&&result.notice!==active.notice){
      active.notice=result.notice;
      toast('电脑记录已变化，已保留原记录。请核对后再操作。');
      post('ink',{...scope(),op:'dismiss',notice:result.notice});
    }
  }
  async function drain() {
    if(offline?.local||!epoch||flight||!queue.length||suspended||document.hidden)return;
    const q=queue[0], attempt={event:q.event};
    // A pagehide abort may settle after a pageshow retry of the same
    // operation. Only this specific attempt may consume a response.
    flight=attempt;
    const result=await post('ink',q);
    if(flight!==attempt)return;
    flight=null;
    if(!result)return;
    if(result.error==='retry'){
      clearTimeout(retry);
      retry=setTimeout(drain,2200);
      return;
    }
    queue.shift();
    const current=here(q);
    if(result.error){
      if(undo?.creation===q.event)undo=null;
      const errors={elapsed:'撤销时间已过。点线可确认取消。',changed:'记录已变化，未修改原记录。',
        'ink-denied':'划线权限已关闭，未保存。',missing:'这份资料已变化，未保存。',
        full:'保存空间不足，请在电脑上核对。',thought:'想法包含受保护内容或格式，未保存。',
        selection:'无法确认选区，请重新选字。'};
      const message=errors[result.error]||'未能保存，请重新核对。';
      if(current&&q.op==='append'&&!sheet.open&&['changed','thought','full'].includes(result.error)){
        keepDraft(q.value,message);
      }else toast(message);
      if(current){
        paint();
        refresh();
      }
      if(result.error==='ink-denied')ready('');
    }else if(current){
      active.seq++;
      update(result);
      if(q.op==='create'&&result.duplicate){
        undo=null;
        paint();
        const row=result.lines.find(m=>m.mark===result.mark);
        if(row)detail(row);
      }else if(q.op==='append')toast('想法已保存');
      else if(q.op==='remove')toast('已提交取消，将核对电脑上的记录。');
      else if(q.op==='undo')toast('已撤销');
    }
    flash();
    drain();
  }
  async function refresh() {
    // A poll must not invalidate an earlier, still-pending read. A write,
    // a change of edition or a change of grant must still invalidate it.
    if(offline?.local||!active||active.loading||queue.some(here)||!epoch||suspended)return;
    const current=active, seq=++current.seq;
    current.loading=true;
    let result;
    try {
      result=await post('ink',{...scope(),op:'list'});
    } finally {
      current.loading=false;
    }
    if(!result||active!==current||seq!==active.seq)return;
    if(result.error){
      if(result.error==='ink-denied')ready('');
      if(result.error==='missing')close(true);
      return;
    }
    update(result,true);
  }
  function close(clear=false) {
    if(clear&&active){
      for(const i of active.marked)active.nodes[i].textContent=book.blocks[i].text;
    }
    active=null;
    if(clear)showAlternate();
    deferred=false;
    pressed=null;
    showButton(false);
    dismiss();
    flash();
  }
  function seal(remember) {
    epoch='';
    flight=null;
    clearTimeout(retry);
    if(!remember){queue=[];undo=null}
    close();
  }
  function authorize(value) {
    if(epoch!==value){
      close(true);
      epoch=value;
    }
  }
  function ready(value) {
    authorize(value);
    const pending=queue.length;
    queue=queue.filter(q=>epoch && q.epoch===epoch&&q.continuity===continuity&&findBook(q));
    if(flight&&flight.event!==queue[0]?.event)flight=null;
    if(pending!==queue.length)toast('资料或授权已变化，未确认的操作已停止。');
    if(undo&&(undo.epoch!==epoch||undo.continuity!==continuity||!findBook(undo)))undo=null;
    flash();
    if(!epoch)return;
    if(!active)open();else if(!sheet.open)refresh();
    drain();
  }
  function open(initial) {
    if(!epoch||!book||!findBook(book)||!['md','html'].includes(book.kind))return;
    let n=0;
    const base=book.blocks.map(b=>{const at=n;n+=b.text.length+1;return at});
    active={base,nodes:content.querySelectorAll('article [data-index]'),
      text:book.blocks.map(b=>b.text).join('\n'),marked:new Set(),lines:[],seq:0};
    if(initial&&!queue.some(here)){
      update(initial,true);
      return;
    }
    paint();flash();refresh();
  }
  function failed(event) {
    if(undo?.creation===event)undo=null;
    paint();flash();
  }
  function received(event,result) {
    if(!active)return;
    active.seq++;
    update(result);
    const mine=undo?.creation===event;
    if(result.duplicate&&mine)undo=null;
    paint();flash();
    if(result.duplicate&&mine&&!result.received&&!sheet.open){
      const row=result.lines.find(m=>m.mark===result.mark);
      if(row)detail(row);
    }
  }
  function repaint(){paint();flash()}
  return {open,close,seal,authorize,ready,refresh,received,repaint,failed,get markedEdition(){return active?.prior},get epoch(){return epoch},get waiting(){return queue.length>0}};
}
