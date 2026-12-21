'use strict';

const el = id => document.getElementById(id);
const resident = document.documentElement.dataset.edition === '4C';
function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined) n.textContent = text;
  return n;
}
function button(label, className, action) {
  const b = node('button', className, label);
  b.addEventListener('click', action);
  return b;
}
const gate = el('gate'), desk = el('desk'), review = el('review'), confirmAction = el('confirmAction');
let state = null, stale = false, busy = false, polling = false, requestId = 0;
let ticket = null, expiryTimer, noticeTimer;
let phonePanel = null, scanAfter = 0, scanning = false;
let selectedPhone = null, addSeq=0, addScanAt=0, fetchingPhones=false;
const rowById = new Map();

async function api(action, body = {}) {
  const response = await fetch('/api/admin/' + action, {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
    cache:'no-store', credentials:'same-origin', redirect:'error',
    signal:AbortSignal.timeout(action === 'folders-pick' ? 100000 : ['phone-open','phone-add'].includes(action) ? 30000 : 12000)
  });
  if (!response.ok) throw response;
  return response.json();
}

function notify(text, warning = false) {
  const box = el('notice');
  box.classList.toggle('warning', warning);
  box.textContent = text;
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, warning ? 6500 : 3200);
}

function closeReview() {
  review.close();
  clearTimeout(expiryTimer);
  ticket = null;
  el('pages').replaceChildren();
  el('sections').replaceChildren();
  el('changes').textContent = '';
}

function lock(message) {
  window.starManager?.lock();
  window.folders?.lock();
  closeReview();
  confirmAction.close();
  state = null;
  showPhone(null);
  rowById.clear();
  for (const id of ['items','pending','devices']) el(id).replaceChildren();
  el('readerLink').removeAttribute('href');
  el('notice').hidden = true;
  desk.hidden = true;
  gate.hidden = false;
  el('code').value = '';
  el('loginError').textContent = message;
  el('code').focus();
}

function ask(title, detail, verb, onYes) {
  el('promptTitle').textContent = title;
  el('promptBody').textContent = detail;
  el('confirmYes').textContent = verb;
  el('confirmYes').onclick = () => {
    confirmAction.close();
    onYes();
  };
  confirmAction.showModal();
}
el('confirmNo').onclick = () => confirmAction.close();

function currentSelection() {
  const selection = [];
  for (const [id, row] of rowById) {
    if (!row.querySelector('.pick').checked) continue;
    const options = Array.from(row.querySelectorAll('.option:checked'), option => option.value);
    selection.push({id, options});
  }
  return selection;
}

function publishedSelection() {
  return state.items.filter(i => i.selected).map(i => ({
    id:i.id, options:i.options.filter(o => o.selected).map(o => o.id)
  }));
}
const dirty = () => JSON.stringify(currentSelection()) !== JSON.stringify(publishedSelection());

function refreshCounts() {
  const selected = currentSelection(), published = publishedSelection(), changed = dirty();
  const needsImage = selected.some(i => rowById.get(i.id).dataset.kind === 'gallery' && !i.options.length);
  el('summary').textContent = '已选 ' + selected.length + ' 份' + (changed ? ' · 待发布' : '');
  el('published').textContent = '已发布 ' + published.length + ' 份';
  el('conflict').hidden = !stale;
  el('preview').disabled = stale || needsImage || (!changed && !selected.length);
  el('reset').hidden = !stale && !changed;
  el('reset').textContent = stale ? '载入最新书架' : '还原选择';
}

function renderShelf(selection = publishedSelection()) {
  stale = false;
  rowById.clear();
  for (const item of state.items) {
    const row = node('div', 'book');
    rowById.set(item.id, row);
    row.dataset.id = item.id;
    row.dataset.kind = item.kind;
    const choice = selection.find(i => i.id === item.id);
    const title = node('label', 'title');
    const pick = node('input', 'pick');
    pick.type = 'checkbox';
    pick.checked = Boolean(choice);
    const name = node('span', '', item.title);
    name.append(node('small', '', item.label));
    title.append(pick, name);
    const line = node('div', 'line');
    line.append(title);
    if (item.selected) {
      line.append(button('撤回', 'withdraw', () => {
        const revision = state.revision;
        ask('撤回这份资料？', '《' + item.title + '》将立即从所有配对浏览器的书架移除。', '确认撤回',
          () => act('withdraw', {id:item.id, revision}));
      }));
    }
    row.append(line);
    const options = node('div', 'options');
    for (const opt of item.options) {
      const label = node('label');
      const box = node('input', 'option');
      box.type = 'checkbox';
      box.value = opt.id;
      box.checked = choice?.options.includes(opt.id) || false;
      label.append(box, opt.label);
      options.append(label);
    }
    const hint = node('span', 'warning', '请至少选一张');
    options.append(hint);
    row.append(options);
    function toggle() {
      options.hidden = !pick.checked || !item.options.length;
      hint.hidden = item.kind !== 'gallery' || Boolean(options.querySelector(':checked'));
    }
    row.onchange = () => {
      if (!pick.checked) options.querySelectorAll('input').forEach(box => { box.checked = false; });
      toggle();
      refreshCounts();
    };
    toggle();
  }
  el('items').replaceChildren(...rowById.values());
  refreshCounts();
}
el('reset').onclick = () => renderShelf();

function deviceLabel(item) {
  const name = node('bdi', '', item.name);
  const label = item.saved ? (item.passkey ? '已记住 · 通行密钥' : '已记住') :
    item.phone ? '手机私网' : '本机浏览器';
  name.append(node('span', 'channel', label));
  return name;
}

function pairRow(item) {
  const row = node('div', 'pair'), title = node('div', 'line'), buttons = node('div', 'line');
  const phone=state.phones?.find(p=>p.id===item.phoneId);
  if(phone)row.append(node('strong','requestPhone',phone.name+' · '+platformName(phone)));
  title.append(deviceLabel(item), node('small','right'));
  row.append(title,node('div','code',item.code));
  const ink=node('input','pairInk'), fence=state.ink?.fence;
  if(phone && state.ink?.available){
    ink.type='checkbox';
    const label=node('label','grantInk');
    label.append(ink,'同时开启「划线和想法」');
    row.append(label,node('small','inkHelp','可查看已开放文章中的私人想法，也能划线和补写。'));
  }
  buttons.append(
    button('核对无误，批准', 'approve primary', () => act('approve', {id:item.id,code:item.code,
      ...(ink.checked?{ink:true,fence}:{})})),
    button('拒绝','deny', () => act('deny', {id:item.id}))
  );
  row.append(buttons);
  return row;
}

function deviceRow(item) {
  const row = node('div', 'device line');
  row.append(deviceLabel(item));
  const ink=state.ink;
  if (item.saved && item.phone && ink && (ink.available || ink.selected.includes(item.id))) {
    const active=ink.selected.includes(item.id);
    const switcher=button('划线和想法','inkSwitch',()=>{
      ask(active?'关闭划线和想法？':'为「'+item.name+'」开启划线和想法？',
        active?'这个浏览器将恢复只读。已经保存的划线和想法会保留。':
        '仅限已开放的文章。这个浏览器能查看已有想法、划线和补写，也能取消电脑和知见录的纯划线。',
        active?'恢复只读':'确认开启',()=>act('ink',{id:item.id,enabled:!active,fence:ink.fence}));
    });
    switcher.setAttribute('aria-pressed',String(active));
    row.append(switcher);
  }
  row.append(button('撤销','revoke right', () => {
    ask('撤销浏览器配对？', '「' + item.name + '」将失去阅读权限，再次访问需重新配对。', '确认撤销',
      () => act('revoke', {id:item.id}));
  }));
  return row;
}

// Keep existing controls mounted during polling, including the button under the pointer.
function syncRows(parent, entries, create) {
  const existing = new Map(Array.from(parent.children, n => [n.dataset.id,n]));
  for (const item of entries) {
    let row = existing.get(item.id);
    const badge = String(!!item.saved) + String(!!item.passkey) + (item.saved ? state.ink?.fence||'' : '') +
      (create===pairRow ? JSON.stringify([item.phoneId,!!state.ink?.available,state.ink?.fence,state.phones?.find(p=>p.id===item.phoneId)?.name]):'');
    if (row && row.dataset.badge !== badge) {
      row.remove();
      row = null;
    }
    if (!row) {
      row = create(item);
      row.dataset.id = item.id;
      row.dataset.badge = badge;
      parent.append(row);
    }
    existing.delete(item.id);
    if (create === pairRow) row.querySelector('small').textContent = item.expiresIn + ' 秒后失效';
  }
  for (const row of existing.values()) row.remove();
}

function platformName(phone){
  return {android:'Android',ios:'iPhone',ipados:'iPad'}[phone.platform]||'手机'
}

// Preserve the controls for unrelated phones through approval and polling.
function phoneRows(phones,devices) {
  const root=el('devices');
  // Before the first phone is added this container can hold multiple
  // ungrouped local previews. They have no group id and must all be replaced.
  if(root.firstElementChild && !root.firstElementChild.dataset.group)root.replaceChildren();
  const groups=new Map(Array.from(root.children,n=>[n.dataset.group,n]));
  const list=phones.slice();
  if(devices.some(d=>!d.phoneId))list.push({id:'local',name:'本机预览'});
  for(const phone of list){
    const local=phone.id==='local';
    let group=groups.get(phone.id);
    if(!group){
      group=node('section','phoneGroup');
      group.dataset.group=phone.id;
      const title=node('div','phoneHeading line');
      title.append(node('bdi'),node('small','right'));
      group.append(title,node('div','browsers'));
      if(!local)group.append(button('移除此手机','removePhone',()=>{
        const current=state.phones.find(p=>p.id===phone.id);
        if(!current)return;
        ask('移除「'+current.name+'」？',
          '这台手机的所有浏览器配对、待批准申请和通行密钥都会失效。其他手机和已保存的进度、划线、想法保留。',
          '确认移除',()=>act('phone-remove',{id:phone.id}));
      }));
      root.append(group);
    }
    groups.delete(phone.id);
    group.querySelector('bdi').textContent=phone.name;
    const badge=group.querySelector('small');
    badge.textContent=local?'':!phone.verified?'等待核验':platformName(phone)+(phone.online?' · 在线':' · 离线');
    badge.classList.toggle('online',!!phone.online);
    const rows=devices.filter(d=>local?!d.phoneId:d.phoneId===phone.id);
    const browsers=group.querySelector('.browsers');
    if(rows.length)syncRows(browsers,rows,deviceRow);
    else if(!browsers.querySelector('p'))browsers.replaceChildren(node('p','muted','等待手机扫码申请配对'));
  }
  for(const group of groups.values())group.remove();
}

function closeAdd(){
  ++addSeq;
  el('addChoices').hidden=true;
  el('phoneAdd').textContent='添加手机';
  el('phoneAdd').setAttribute('aria-expanded','false');
  el('phoneCandidates').replaceChildren();
  el('addHint').textContent='';
}

async function candidates(){
  if(fetchingPhones||busy||!state?.enabled||el('addChoices').hidden)return;
  const seq=++addSeq;
  fetchingPhones=true;
  const list=el('phoneCandidates');
  if(!list.children.length)el('addHint').textContent='正在查找已连接的手机…';
  try{
    const info=await api('phone-candidates');
    if(seq!==addSeq||!state?.enabled||el('addChoices').hidden)return;
    const phones=info.devices.filter(d=>!d.added);
    el('addHint').textContent=phones.length?'选择一台手机，再用它扫描下方二维码。':
      '暂未发现其他手机。请在新手机上用同一账号连接 Tailscale。';
    const existing=new Map(Array.from(list.children,n=>[n.dataset.id,n]));
    for(const phone of phones){
      let row=existing.get(phone.id);
      if(!row){
        row=button('','addCandidate',()=>act('phone-add',{device:phone.id,domain:info.domain,consent:true}));
        row.dataset.id=phone.id;
        row.append(node('bdi'),node('small'));
        list.append(row)
      }
      row.querySelector('bdi').textContent=phone.name+' · '+platformName(phone);
      row.querySelector('small').textContent=phone.online?'允许申请配对':'离线，连接 Tailscale 后可添加';
      row.disabled=!phone.online;
      existing.delete(phone.id)
    }
    for(const row of existing.values())row.remove();
  }catch(error){
    if(seq!==addSeq)return;
    if(error.status===401)return lock('管理会话已失效，请重新进入。');
    list.replaceChildren();
    el('addHint').textContent='暂时无法核对设备，请检查私网连接。';
  }finally{
    fetchingPhones=false;
    addScanAt=Date.now()+3300;
  }
}

el('phoneAdd').onclick=()=>{
  if(!el('addChoices').hidden)return closeAdd();
  el('addChoices').hidden=false;
  el('phoneAdd').textContent='取消添加';
  el('phoneAdd').setAttribute('aria-expanded','true');
  candidates();
};
el('addRefresh').onclick=candidates;

const phoneErrors = {
  offline:'请先在这台 Mac 上连接 Tailscale。',
  unavailable:'无法读取 Tailscale 状态。请检查这台 Mac 上的 Tailscale 是否已安装并登录。',
  https:'当前私网未提供 MagicDNS 或 HTTPS。轻阅不会改动网络设置。',
  occupied:'轻阅的 17849 端口或本机接收地址与现有转发冲突。已保留原有服务，未开启手机入口。',
  unsafe:'无法确认现有转发与轻阅相互独立。已保留原有服务，未开启手机入口。',
  changed:'刚才选择的设备或网络已变化，请重新查找。',
  tls:'与这台 Mac 的私网 HTTPS 连接提前断开。请确认 Tailscale 仍在线后重试。',
  certificate:'证书与域名不符或不受信任。轻阅已停止连接，请检查系统时间和 Tailscale 的 HTTPS 设置。',
  tls_timeout:'等待私网 HTTPS 证书超时。请稍后重试。',
  listening:'这台 Mac 的私网端口暂时无法连接。请确认 Tailscale 已连接后重试。',
  failed:'未能建立私网入口，已停止这次转发。请检查 Mac 的 Tailscale 状态。',
  lost:'无法继续确认设备身份或转发状态。入口已关闭，手机需要重新配对。'
};

const phoneStartErrors = {
  tls:'私网 HTTPS 握手中断',
  certificate:'私网证书未通过验证',
  tls_timeout:'私网证书验证超时',
  listening:'私网端口未就绪',
  failed:'私网转发启动失败',
  unavailable:'无法核对 Tailscale 状态',
  changed:'设备或私网已变化',
  occupied:'手机入口与已有转发冲突',
  unsafe:'无法确认转发配置',
  offline:'这台 Mac 未连接私网',
  https:'当前私网未提供 HTTPS',
  lost:'手机入口已关闭'
};

function showPhone(info) {
  phonePanel = info;
  const body = el('phoneBody'), phase = info?.phase;
  if (!info || ['on','resuming','scanning','choose','waiting'].includes(phase)) selectedPhone = null;
  body.replaceChildren();
  el('phoneAdd').hidden=!resident||!['on','resuming'].includes(phase);
  if(el('phoneAdd').hidden)closeAdd();
  el('phonePanel').hidden = !info;
  el('phoneStart').hidden = !state?.enabled || !!info;
  el('phoneStart').setAttribute('aria-expanded', String(!!info));
  el('phoneCancel').hidden = ['on','opening','preparing','resuming'].includes(phase);
  el('phoneTitle').textContent = '';
  if (!info) return;
  const title = text => { el('phoneTitle').textContent = text; };
  const paragraph = text => body.append(node('p','',text));
  const control = (label, id, action, style = '') => {
    const b = button(label, style, action);
    b.id = id;
    body.append(b);
  };
  const image = (parent, label, style) => {
    if (!info.qr) return;
    const img = node('img', style);
    img.alt = label;
    img.src = info.qr;
    parent.append(img, node('small', 'caption', label));
  };
  if (phase === 'scanning' || phase === 'opening') {
    title(phase === 'scanning' ? '正在查找设备…' : '正在开启私网阅读…');
    return;
  }
  const closePhone = () => {
    if (!resident) return act('phone-close', {});
    ask('关闭手机入口并清除全部手机配对？', '所有手机的浏览器和通行密钥将失效。日常使用可以直接关掉管理页，轻阅仍会在后台运行。',
      '关闭并清除', () => act('phone-close', {}));
  };
  if (phase === 'resuming') {
    title('正在恢复手机入口');
    paragraph('配对已保存。' + (phoneErrors[info.reason === 'lost' ? '' : info.reason] ||
      '等这台 Mac 和原手机连上同一私网后，轻阅会自动重试。'));
    control(resident?'关闭入口并清除全部手机配对':'关闭手机入口', 'phoneClose', closePhone);
    return;
  }
  if (phase === 'preparing') {
    title('正在验证私网 HTTPS');
    paragraph('首次签发证书可能需要一分钟。验证完成后，这里会自动显示手机书架二维码。');
    if(!state?.phones?.length)control('取消开启', 'phoneClose', closePhone);
    return;
  }
  if (phase === 'on') {
    title(resident ? '手机固定网址' : '手机私网已开启');
    paragraph(resident?'已添加的手机共用这个网址。首次扫码请用常用浏览器打开，配对后保存书签。':
      '仅限「'+info.name+'」。用这台设备扫码，在浏览器申请配对。');
    image(body, '扫码打开移动书架', 'shelfQR');
    const url = node('input');
    url.id = 'phoneUrl';
    url.setAttribute('aria-label','手机专用网址');
    url.readOnly = true;
    url.value = info.url;
    url.onclick = () => url.select();
    body.append(url);
    control('复制手机网址', 'phoneCopy', async () => {
      try {
        await navigator.clipboard.writeText(info.url);
        notify('已复制手机网址');
      } catch {
        url.select();
        notify('网址已选中，请按 ⌘ C 复制。');
      }
    }, 'copy');
    paragraph(resident ? '可以关掉管理页。请保持这台 Mac 已登录、唤醒并连接 Tailscale。' :
      '保持这台 Mac 唤醒。关闭入口后，手机配对会失效。');
    control(resident?'关闭入口并清除全部手机配对':'关闭手机入口', 'phoneClose', closePhone);
    return;
  }
  if (phase === 'choose') {
    title('选择允许阅读的设备');
    const choice = node('select');
    choice.id = 'phoneDevice';
    choice.setAttribute('aria-label','允许阅读的设备');
    info.devices.forEach(d => choice.add(new Option(d.name, d.id)));
    choice.onchange = () => { choice.title = choice.selectedOptions[0].textContent; };
    choice.onchange();
    body.append(choice);
    paragraph(resident ? '轻阅会记住这台设备，登录 Mac 后自动恢复私网入口。只允许选中的设备申请配对。' :
      '只允许选中的设备申请配对。书架内容仍需在这里发布。');
    const privacy = node('p','disclosure','首次签发 HTTPS 证书时，公开证书日志会永久记录这台 Mac 的域名。书架内容和配对码不会写入日志。');
    privacy.append(node('code','', info.domain));
    body.append(privacy);
    control('同意并开启私网阅读','phoneOpen', () => {
      selectedPhone = {name:choice.selectedOptions[0].textContent,
        request:{device:choice.value, domain:info.domain, consent:true}};
      act('phone-open', selectedPhone.request);
    }, 'primary');
  } else if (phase === 'waiting') {
    title('正在等手机连接');
    paragraph('在 iPhone、iPad 或 Android 手机上用与这台 Mac 相同的账号登录 Tailscale 并连接。Wi-Fi 和蜂窝网络都可以。');
    paragraph('连接后这里会自动显示设备。如需设备审批，请先在 Tailscale 批准加入。');
    const details = node('details');
    details.append(node('summary', '', '还没安装 Tailscale？'));
    if (info.qr) image(details, '扫码前往 App Store 安装 Tailscale', 'appQR');
    else details.append(node('p','','在 App Store 搜索 Tailscale 并安装。'));
    details.append(node('p','','Android 手机可在应用商店搜索 Tailscale。'));
    body.append(details);
  } else if (info.devices?.length) {
    title('已找到设备，手机入口暂未开启');
    paragraph(info.devices.map(d => d.name).join('、'));
    paragraph(phoneErrors[phase] || phoneErrors.failed);
  } else {
    title(phoneStartErrors[phase] || '手机入口未能开启');
    paragraph(phoneErrors[phase] || phoneErrors.failed);
    if (selectedPhone && ['tls','certificate','tls_timeout','listening','failed','unavailable'].includes(phase)) {
      const previous = selectedPhone;
      paragraph('已选择「' + previous.name + '」。重试时会再次核对设备和域名。');
      control('重新开启手机入口','phoneRetry', () => act('phone-open', previous.request), 'primary');
      control('改选设备','phoneRefresh', () => scanPhones());
      return;
    }
  }
  control(phase !== 'choose' && info.devices?.length ? '重新检查入口' : '重新查找设备',
    'phoneRefresh', () => scanPhones());
}

async function scanPhones(silent = false) {
  if (busy || scanning || !state?.enabled || state.phone.phase === 'on') return;
  scanning = true;
  if (!silent) showPhone({phase:'scanning'});
  const before = phonePanel;
  try {
    const info = await api('phone-list');
    if (phonePanel === before && state?.enabled && (!silent || info.phase !== 'waiting')) showPhone(info);
  } catch (error) {
    if (error.status === 401) lock('管理会话已失效，请重新进入。');
    else if (phonePanel === before) showPhone({phase:'unavailable'});
  } finally {
    scanAfter = Date.now() + 5000;
    scanning = false;
  }
}
el('phoneStart').onclick = () => scanPhones();
el('phoneCancel').onclick = () => showPhone(null);

function renderAccess() {
  const {enabled, pending, devices, readerUrl} = state;
  el('status').textContent = !enabled ? '已关闭' : state.phone.phase === 'on' ? '私网已开'
    : state.phone.phase === 'resuming' ? '恢复中' : state.phone.phase === 'preparing' ? '准备中' : '仅本机';
  el('status').classList.toggle('paused', !enabled);
  el('access').textContent = enabled ? '关闭全部移动访问' : '开启移动访问';
  el('access').classList.toggle('paused', !enabled);
  const localReader = /^http:\/\/qy-reader-[a-f0-9]{16}\.localhost:\d{1,5}\/?$/.test(readerUrl);
  if (enabled && localReader) el('readerLink').href = readerUrl;
  else el('readerLink').removeAttribute('href');
  el('readerLink').hidden = !enabled || !localReader;
  el('help').textContent = !enabled ? '重新开启后，每个浏览器都需要重新配对。'
    : pending.length ? '请核对两端的六位数字。只批准你刚刚发起的请求。'
      : resident ? '手机首次配对后直接打开固定网址。每个浏览器可单独撤销。' : '每个浏览器都需单独配对，申请会在这里显示。';
  syncRows(el('pending'), pending, pairRow);
  if(resident&&state.phones.length)phoneRows(state.phones,devices);
  else {
    if(el('devices').querySelector('.phoneGroup'))el('devices').replaceChildren();
    syncRows(el('devices'),devices,deviceRow);
  }
  if (!enabled) showPhone(null);
  else if (['on','preparing','resuming'].includes(state.phone.phase)) {
    if (phonePanel?.phase !== state.phone.phase || phonePanel.url !== state.phone.url ||
        phonePanel.name !== state.phone.name || phonePanel.reason !== state.phone.reason) {
      showPhone(state.phone);
    }
  } else if (['on','opening','preparing','resuming'].includes(phonePanel?.phase)) {
    showPhone(state.phone.reason ? {phase:state.phone.reason} : null);
  } else if (!phonePanel) el('phoneStart').hidden = false;
  if (!devices.length&&!state.phones?.length) el('devices').append(node('p','muted','还没有配对的浏览器'));
  el('deviceCount').textContent = devices.length;
}

el('access').onclick = () => {
  if (state.enabled) {
    ask('关闭全部移动访问？', '所有配对和待处理请求都会失效。已发布的书架保留，重新开启后需再次配对。',
      '确认关闭', () => act('access', {enabled:false}));
  } else act('access', {enabled:true});
};

function previewArticle(book) {
  const article = node('article');
  article.dataset.kind = book.kind;
  article.dataset.id = book.id;
  article.append(node('h2','',book.title), node('small','',book.label));
  book.blocks.forEach((block,index) => {
    article.append(node(block.type === 'h2' ? 'h3' : 'p','',block.text));
    for (const mark of book.marks.filter(m => m.index === index)) {
      const note = node('p','annotation', (mark.note ? '引用' : '划线') + ' · ' + mark.quote);
      if (mark.note) note.append(node('br'), '个人想法 · ' + mark.note);
      article.append(note);
    }
  });
  const pages = node('details');
  if (book.kind === 'pdf') pages.append(node('summary', '', '查看手机上的逐页预览'));
  for (const media of book.media) {
    const figure = node('figure');
    const asset = node(book.kind === 'pdf' && !media.page ? 'iframe' : 'img');
    asset.title = media.caption || book.title;
    if (asset.tagName === 'IMG') asset.alt = asset.title;
    asset.onerror = () => {
      if (article.isConnected) invalidate('预览资源无法读取，请返回重新预览。');
    };
    asset.src = media.url;
    figure.append(asset, node('figcaption','',media.caption));
    (media.page ? pages : article).append(figure);
  }
  if (pages.childElementCount > 1) article.append(pages);
  return article;
}

function invalidate(text) {
  ticket = null;
  el('publish').disabled = true;
  el('reviewHint').classList.add('warning');
  el('reviewHint').textContent = text;
}

function showReview(result) {
  const removed = state.items.filter(i => i.selected && !result.books.some(b => b.id === i.id));
  el('changes').textContent = '发布后共 ' + result.books.length + ' 份' +
    (removed.length ? '，将撤回 ' + removed.map(i => '《' + i.title + '》').join('、') : '');
  for (const book of result.books) {
    const article = previewArticle(book);
    el('pages').append(article);
    if (result.books.length > 1) {
      el('sections').append(button(book.title, '', () => article.scrollIntoView({block:'start'})));
    }
  }
  if (!result.books.length) el('pages').append(node('p','','所有配对浏览器将看到空书架。'));
  el('publish').disabled = !dirty();
  el('reviewHint').classList.remove('warning');
  el('reviewHint').textContent = dirty() ? '请核对正文、版本、图片及标注。' : '书架没有变化。';
  ticket = result.ticket;
  expiryTimer = setTimeout(() => {
    closeReview();
    notify('预览已过期，请重新预览。', true);
  }, 180000);
  review.showModal();
  el('pages').scrollTop = 0;
}

el('back').onclick = closeReview;
review.oncancel = event => {
  event.preventDefault();
  if (!busy) closeReview();
};
el('preview').onclick = () => act('preview', {selection:currentSelection(), revision:state.revision});
el('publish').onclick = () => { if (ticket) act('publish', {ticket}); };

// A different tab can change the published shelf. Never replay an old draft over that change.
async function refresh(action = '', body = {}) {
  const id = ++requestId;
  let latest;
  try {
    latest = await api('state');
  } catch (e) {
    if (id === requestId) throw e;
    return;
  }
  if (id !== requestId) return;
  const changed = state && JSON.stringify(state.items) !== JSON.stringify(latest.items);
  const hadDraft = state && dirty();
  const first = !state;
  if (review.open && (changed || state.revision !== latest.revision || state.enabled !== latest.enabled)) {
    closeReview();
    notify('书架或访问状态已变化，请重新预览。', true);
  }
  state = latest;
  if (first || action === 'publish') renderShelf();
  else if (action === 'withdraw' && !stale) renderShelf(currentSelection().filter(i => i.id !== body.id));
  else if (changed && hadDraft) {
    stale = true;
    refreshCounts();
  } else if (changed) renderShelf();
  renderAccess();
  window.folders?.render(latest.folders);
  window.starManager?.render(latest.stars);
  el('connectionError').hidden = true;
  gate.hidden = true;
  desk.hidden = false;
}

const messages = {
  ink:'划线和想法权限已更新',
  publish:'书架已发布', withdraw:'已从书架撤回', approve:'已批准配对',
  deny:'已拒绝请求', revoke:'已撤销配对', access:'移动访问设置已更新',
  'phone-add':'已添加，请在新手机的常用浏览器中申请配对',
  'phone-remove':'已移除此手机，已保存的划线和想法保留',
  'phone-close':'手机入口已关闭，已清除手机配对'
};
async function act(action, body) {
  if (busy) return;
  busy = true;
  requestId++;
  if (action === 'phone-open') showPhone({phase:'opening'});
  el('items').inert = el('reset').disabled = el('login').disabled = true;
  try {
    const data = await api(action, body);
    if (action === 'preview') {
      showReview(data);
      return;
    }
    if (action === 'publish') closeReview();
    if(['phone-add','phone-remove','phone-close'].includes(action))closeAdd();
    await refresh(action, body);
    if (messages[action]) notify(messages[action]);
  } catch (e) {
    if (e.status === 401) {
      lock(action === 'login' ? '管理码无效或已使用，请核对终端中的管理码。' : '管理会话已失效，请重新进入。');
    } else if (action === 'login') {
      lock(e.status === 429 ? '操作过于频繁，请稍后重试。' : '暂时无法进入，请检查本机试运行服务。');
    } else if (action === 'phone-add') {
      const info=e.json?await e.json().catch(()=>({})):{};
      notify(info.error==='limit'?'已达配对数量上限，请先移除不用的设备。':'未能确认新手机，请核对设备列表和私网连接。',true);
      addScanAt=0;
    } else if (action === 'phone-open') {
      const data = e.json ? await e.json().catch(() => ({})) : {};
      showPhone({phase:data.error || 'unavailable'});
    } else {
      if (review.open) closeReview();
      const message = ['deny','approve','revoke'].includes(action) ? '配对状态已变化，请核对最新列表。'
        : ['publish','preview','withdraw'].includes(action) ? '书架或资料状态已变化，请重新核对并预览。'
          : '移动访问状态未确认，请稍后重试。';
      notify(e.status ? message : '未能确认结果，请检查连接和最新状态。', true);
    }
  } finally {
    busy = false;
    el('items').inert = el('reset').disabled = el('login').disabled = false;
  }
}

el('code').oninput = event => { event.target.value = event.target.value.trim(); };
el('unlock').onsubmit = event => {
  event.preventDefault();
  const code = el('code').value.trim();
  el('code').value = '';
  act('login', {code});
};

async function poll() {
  if (busy || polling || !gate.hidden) return;
  polling = true;
  try {
    await refresh();
    if(!document.hidden&&!el('addChoices').hidden&&Date.now()>=addScanAt)candidates();
    if (phonePanel?.phase === 'waiting' && !document.hidden && Date.now() >= scanAfter) scanPhones(true);
  } catch (e) {
    if (busy) return;
    if (e.status === 401 || !state) lock(e.status === 401 ? (state ? '管理会话已失效，请重新进入。' : '') : '请确认本机试运行服务已启动。');
    else {
      window.folders?.close();
      closeReview();
      confirmAction.close();
      el('pending').replaceChildren();
      showPhone(null);
      el('phoneStart').hidden = true;
      el('readerLink').hidden = true;
      el('connectionError').hidden = false;
    }
  } finally {
    polling = false;
  }
}

poll();
setInterval(poll, 2000);
