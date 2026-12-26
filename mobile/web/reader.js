'use strict';

const $ = id => document.getElementById(id);
const permanent = document.documentElement.dataset.edition === '4C' && location.protocol === 'https:';
const keyAPI = permanent && !!window.PublicKeyCredential && !!navigator.credentials;
let keyBusy = false;
const format = { md: 'Markdown', html: 'HTML', gallery: '图集', pdf: 'PDF' };
const gates = {
  checking: ['正在核验访问权限', ''],
  offline: ['连接已中断', '已暂时遮住书架。连接恢复后将重新核验权限。'],
  unpaired: ['在这台 Mac 上预览', '配对只对当前浏览器有效。想在手机上阅读，请到 Mac 管理页点「用手机阅读」。'],
  pending: ['等待批准', '请核对 Mac 管理页显示的六位数字，确认两边一致后再批准。'],
  paused: ['移动访问已关闭', '请在 Mac 管理页重新开启移动访问，再申请配对。'],
  expired: ['访问已过期', '请重新申请配对。'],
  locked: ['书架已锁定', '用这台设备的通行密钥解锁。'],
  revoked: ['配对已撤销', '此浏览器已失去访问权限。如需阅读，请重新配对。'],
  denied: ['申请未通过', '请核对设备名称后重新申请。']
};
if (location.protocol === 'https:') {
  document.querySelector('.eyebrow').textContent = permanent?'手机私网 · 仅限已授权的设备':'手机私网 · 虚拟资料';
  $('deviceName').placeholder = '例如，OPPO 的 Chrome';
  gates.unpaired = ['配对这台设备', '给手机浏览器起个名字，申请后到 Mac 管理页核对六位数字。'];
  if (permanent) {
    gates.unpaired[1] = '请在平时阅读的浏览器中打开本页。扫码后若在应用内，请先切换浏览器。首次配对时在 Mac 核对六位数字。';
    gates.expired[1] = '未找到有效的浏览器授权。可使用已设置的通行密钥，或重新申请配对。';
  }
  gates.offline = ['私网连接已中断', '已遮住书架。请保持 Tailscale 连接和 Mac 运行，恢复后会自动核验。'];
} else {
  document.querySelector('.edition').textContent = '仅本机预览';
}
let session = new AbortController();
let pulseTimer, searchTimer, toastTimer;
let revision = null, restore = null, book = null, progress = null;
let continuity = null, writing = null;
let starShelf=false, directoryTab=false;
let readingTimer, movedByUser=false, manualPoint=false, savingPoint=null, canScrollUntil=0;
// Capture order at the gesture. Never re-date an action on retry or when a
// hidden page wakes up. Only the private reader has a controller clock.
const pageId=permanent?Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''):'';
let pageSeq=0, readingRev=0, sample=null, gesture=null, sharedReading=false;
let shelf = [], position = 0, openedRev = 0, conflict = null;
let listSeq = 0, bookSeq = 0;
let suspended = document.hidden;
const ink = permanent ? createInk() : null;
const offline = permanent && typeof createOffline==='function' ? createOffline() : null;
$('localManage').hidden=!offline;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function toast(text) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 2500);
}

function gate(state, data = {}) {
  $('gate').dataset.state = state;
  $('gateTitle').textContent = gates[state][0];
  $('hint').textContent = gates[state][1];
  $('request').hidden = !['unpaired', 'expired', 'revoked', 'denied'].includes(state);
  $('unlockKey').hidden = !keyAPI || !data.recover;
  if (state === 'locked' && $('unlockKey').hidden) {
    $('hint').textContent = '此浏览器无法验证通行密钥，请在 Mac 上撤销后重新配对。';
  }
  $('retry').hidden = state !== 'offline';
  $('pending').hidden = state !== 'pending';
  $('pairCode').textContent = data.code || '';
  $('expires').textContent = state === 'pending' ? data.expiresIn + ' 秒内有效' : '';
  $('pair').disabled = false;
  $('gate').hidden = false;
}

function closeBook() {
  offline?.close();
  ink?.close();
  clearTimeout(readingTimer);
  movedByUser=manualPoint=false;
  savingPoint=writing=gesture=null;
  scrolledTo=null;
  canScrollUntil=0;
  ++bookSeq;
  book = conflict = null;
  $('otherEdition').hidden=true;
  $('otherEdition').textContent='';
  $('reader').hidden = $('conflict').hidden = $('toast').hidden = true;
  $('welcome').hidden = false;
  $('content').replaceChildren();
  $('chapter').replaceChildren();
  $('page').value = '';
  $('page').removeAttribute('max');
  $('reader').removeAttribute('data-kind');
  for (const id of ['shortTitle','format','comparison','counter','pageCount']) $(id).textContent = '';
  document.body.classList.remove('reading');
  selectRow();
}

// 切到后台即清除正文和面板。只在内存中保留定位标识和待确认操作。
function seal(reason, remember = false) {
  offline?.conceal();
  ink?.seal(remember);
  session.abort();
  session = new AbortController();
  clearTimeout(pulseTimer);
  clearTimeout(searchTimer);
  clearTimeout(toastTimer);
  if (!remember) restore = null;
  else if (book) restore = {id:book.id, version:book.version, position, rev:openedRev, revision,
    continuity, dirty:movedByUser, gesture, writing, manual:manualPoint, conflict:conflict?.position};
  continuity = null;
  revision = progress = null;
  if (!remember) {directoryTab=false;sample=null;readingRev=0;sharedReading=false}
  starShelf=false;
  $('bookTabs').hidden=true;
  shelf = [];
  ++listSeq;
  $('library').hidden = $('logout').hidden = $('resume').hidden = true;
  $('pairOptions').hidden = $('pairedTip').hidden = true;
  $('trustSheet').close();
  closeBook();
  $('deviceName').value = $('search').value = '';
  $('books').replaceChildren();
  $('sectionFilter').replaceChildren();
  $('sectionFilter').hidden=true;
  for (const id of ['device','resumeTitle','savedAt','total','invitation','intro','begin','toast']) $(id).textContent = '';
  gate(reason);
  if (ink?.waiting && reason==='offline') $('hint').textContent+=' 标注或想法待保存，请勿关闭页面。';
}

function schedule(delay) {
  clearTimeout(pulseTimer);
  if (!suspended && !document.hidden && navigator.onLine) pulseTimer = setTimeout(check, delay);
}

async function post(endpoint, body = {}) {
  const scope = session;
  if (suspended || document.hidden) return null;
  if(offline?.local && endpoint==='ink')return {error:'retry'};
  if(continuity && (endpoint==='progress'||endpoint==='book'))body={...body,continuity};
  const sent=performance.now();
  const request = new AbortController();
  const abort = () => request.abort();
  const timeout = setTimeout(abort, 7000);
  scope.signal.addEventListener('abort', abort, {once:true});
  try {
    const response = await fetch('/api/' + endpoint, {
      method:'POST', credentials:'same-origin', cache:'no-store', redirect:'error',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
      signal:request.signal
    });
    if ([401,403].includes(response.status) && scope===session && offline?.active &&
        !['ink','unlock-start','unlock-finish','lock','logout'].includes(endpoint)) {
      seal('checking');
      await offline.reject('checking');
      schedule(500);
      return null;
    }
    const data = await response.json();
    if (scope !== session || document.hidden || suspended) return null;
    if (permanent && response.ok && Number.isSafeInteger(data.readingRev)) {
      // A shelf refresh can clear view state in the middle of a status
      // check. Restore the mode before rendering a freshly fetched book.
      sharedReading=true;
      readingRev=Math.max(readingRev,data.readingRev);
      if (endpoint==='status' && Number.isSafeInteger(data.serverTime)) {
        const now=performance.now();
        sample={now,wall:Date.now(),remote:data.serverTime,rtt:Math.ceil(now-sent)};
      }
    }
    if (endpoint==='ink' && !response.ok && response.status!==401) {
      return {error:response.status>=500||response.status===429?'retry':data.error||'failed'};
    }
    if (endpoint === 'status' && !response.ok) throw new Error();
    if ([401,403,404].includes(response.status)) {
      seal('checking');
      schedule(200);
      return null;
    }
    if (response.status >= 500) throw new Error();
    if (!response.ok) return {error:data.error || 'failed', progress:data.progress};
    if (data.revision != null && revision != null && data.revision !== revision && endpoint !== 'status' && endpoint !== 'offline') {
      if(starShelf){ schedule(0); return null; }
      seal('checking');
      schedule(0);
      return null;
    }
    return data;
  } catch {
    if (endpoint==='ink' && scope===session && !document.hidden && !suspended) return {error:'retry'};
    if (scope === session && !suspended) {
      if(offline) await offline.lost(endpoint==='status');
      else {seal('offline', true); schedule(4000)}
    }
    return null;
  } finally {
    clearTimeout(timeout);
    scope.signal.removeEventListener('abort', abort);
  }
}

let checking=null;
function check(){
  if(checking?.scope===session)return checking.promise;
  const run=checking={scope:session};
  run.promise=verify().catch(()=>{if(!suspended)schedule(2500)}).finally(()=>{if(checking===run)checking=null});
  return run.promise;
}
async function verify() {
  clearTimeout(pulseTimer);
  if(offline&&!await offline.beforeStatus())return;
  const data = await post('status');
  if (!data) return;
  if (data.state === 'ready') {
    if(offline&&!await offline.authorize(data)){schedule(2000);return}
    const identity=data.continuity??null;
    if(continuity!==identity && !$('library').hidden)seal('checking');
    continuity=identity;
    sharedReading=permanent&&Number.isSafeInteger(data.readingRev);
    if (permanent) {
      $('pairOptions').hidden = false;
      $('registerKey').hidden = $('addKey').hidden = !keyAPI || !data.enroll;
      $('lockNow').hidden = !keyAPI || !data.passkey;
      $('keyNote').textContent = data.passkey ? '已设置通行密钥。锁定后可使用这台手机的系统解锁方式继续阅读。'
        : data.enroll && keyAPI ? '可选。设置后，清除浏览器数据也能在这台设备上恢复配对。'
        : '请保留此浏览器的网站数据。清除后可能需要重新配对。';
      if (data.first) $('pairedTip').hidden = false;
    }
    if (data.revision!==revision && ((starShelf && data.stars)||
        (offline?.active && starShelf===!!data.stars)) && !$('library').hidden &&
        $('device').textContent===(data.device||'')) {
      // Update only the shelf. A still-authorized reader may finish this
      // edition without losing its current DOM, selection or scroll position.
      revision=data.revision;
      ++listSeq;
      ++bookSeq;
      progress=data.progress;
      const snapshot=await post('library',{q:''});
      if(!snapshot||!snapshot.books){schedule(500);return}
      shelf=snapshot.books;
      if(book){
        const current=findBook(book);
        const revised=!current&&(book.onlineReplacement&&findBook(book.onlineReplacement)?
          book.onlineReplacement:book.starred&&shelf.find(b=>b.starred&&b.id===book.id));
        if(revised){
          ink?.close(true);
          // Same verified file, updated in place. Keep the current rendering
          // but never apply an obsolete position to the replacement text.
          clearTimeout(readingTimer);
          movedByUser=false;
          gesture=null;
          dismissConflict();
          $('save').disabled=true;
          book.alternate={id:revised.id,version:revised.version,label:'阅读新版'};
          showAlternate()
        }
        else if(!current)closeBook();
        else if(book.starred){
          if(!same(current,book))book.alternate={id:current.id,version:current.version,label:'阅读新版'};
          else if(book.alternate&&!findBook(book.alternate))book.alternate=null;
          showAlternate()
        }
      }
      if(conflict&&(!progress||!findBook(progress)))dismissConflict();
      $('books').replaceChildren();
      $('total').textContent='';
      showResume();
      await list($('search').value.trim(),snapshot);
    } else if (data.revision !== revision || $('library').hidden || $('device').textContent !== (data.device || '')) {
      if (!$('library').hidden) seal('checking',!!book && book.directory===true);
      const resumePoint = restore?.continuity===identity ? restore : null;
      continuity=identity;
      revision = data.revision;
      starShelf=!!data.stars;
      if(!starShelf)directoryTab=false;
      $('bookTabs').hidden=!starShelf;
      $('device').textContent = data.device || '';
      $('gate').hidden = $('pending').hidden = true;
      $('pairCode').textContent = $('expires').textContent = '';
      $('library').hidden = false;
      $('logout').hidden = permanent;
      $('pairOptions').hidden = !permanent;
      const scope = session;
      await list('');
      if (scope !== session) return;
      if (resumePoint && (resumePoint.revision === revision || findBook(resumePoint)?.section ||
          findBook(resumePoint)?.starred)
          && findBook(resumePoint)) {
        ink?.authorize(data.ink||'');
        await openBook(resumePoint,{start:resumePoint.position,originalRev:resumePoint.rev,pending:resumePoint});
      } else restore=null;
      if(scope!==session)return;
    } else if (data.progress) {
      updateProgress(data.progress);
    }
    ink?.ready(data.ink||'');
    offline?.checked();
    schedule(5000);
    return;
  }
  if (revision !== null || restore) seal('checking');
  await offline?.reject(data.state);
  const state = Object.hasOwn(gates, data.state) ? data.state : 'offline';
  if (!(state === 'unpaired' && ['denied','expired','revoked'].includes($('gate').dataset.state))) gate(state, data);
  schedule(state === 'pending' ? 1200 : 5000);
}

async function wake() {
  suspended = document.hidden;
  offline?.invalidate();
  seal(navigator.onLine ? 'checking' : 'offline', true);
  const scope=session;
  try{await offline?.boot()}catch{gate('offline')}
  if(scope===session && !suspended && navigator.onLine)check();
}

function hide() {
  // seal() cancels requests in flight. Send the latest real gesture once
  // more with its original sequence, so a second delivery is harmless.
  const pendingMovement = (movedByUser && gesture) || writing?.event;
  if (!suspended && !offline?.local && continuity && book && pendingMovement) {
    fetch('/api/progress',{method:'POST',credentials:'same-origin',cache:'no-store',
      keepalive:true,redirect:'error',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:book.id,version:book.version,continuity,...pendingMovement})}).catch(()=>{});
  }
  suspended = true;
  offline?.invalidate();
  seal('checking', true);
}

window.addEventListener('offline', () => offline ? offline.lost() : seal('offline', true));
window.addEventListener('online', () => offline?.local ? check() : wake());
window.addEventListener('pagehide', hide);
window.addEventListener('pageshow', e => { if (e.persisted) wake(); });
document.addEventListener('visibilitychange', () => document.hidden ? hide() : wake());
document.addEventListener('freeze', hide);
document.addEventListener('resume', wake);
$('retry').onclick = wake;

$('request').onsubmit = async event => {
  event.preventDefault();
  const name = $('deviceName').value.trim();
  if (!name || $('pair').disabled) return;
  // 避免旧轮询结果覆盖刚刚发起的配对。
  seal('checking');
  const data = await post('pair', {name});
  if (!data) return;
  if (data.state === 'pending') gate('pending', data);
  else {
    gate('unpaired');
    $('hint').textContent = data.error === 'duplicate'
      ? '已有同名浏览器，请换一个容易区分的名称。'
      : '暂时无法申请，请检查设备名称或稍后重试。';
    $('deviceName').value = name;
    $('deviceName').select();
    schedule(5000);
    return;
  }
  schedule(1200);
};

$('logout').onclick = $('cancel').onclick = async () => {
  if(offline?.active){
    if(await offline.leave())return check();
    return;
  }
  seal('checking');
  const data = await post('logout');
  if(data)check();
};

$('dismissTip').onclick = () => { $('pairedTip').hidden = true; };
$('pairOptions').onclick = () => {
  $('forget').textContent = '退出配对';
  if(offline?.active)$('forgetNote').textContent='退出将清空本机副本'+
    (offline.count?'和 '+offline.count+' 条未送达或待核对的标注':'')+'，需在 Mac 上重新批准。';
  $('trustSheet').showModal();
};
$('done').onclick = () => $('trustSheet').close();
$('forget').onclick = () => {
  if ($('forget').textContent === '确认退出') $('logout').onclick();
  else $('forget').textContent = '确认退出';
};
$('lockNow').onclick = async () => {
  seal('checking');
  if(offline?.active){await offline.stop('lock');return check()}
  if (await post('lock')) check();
};

// Only standard WebAuthn data crosses the network. The OS handles user verification.
function decodeKey(s) {
  return Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0));
}
function encodeKey(buf) {
  return btoa(String.fromCharCode(...new Uint8Array(buf))).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
}
async function usePasskey(mode) {
  if (!keyAPI || keyBusy) return;
  keyBusy = true;
  $('trustSheet').close();
  const create = mode === 'register';
  const start = await post(mode + '-start');
  try {
    if (!start || !start.options) throw new Error();
    const publicKey = start.options;
    publicKey.challenge = decodeKey(publicKey.challenge);
    if (create) publicKey.user.id = decodeKey(publicKey.user.id);
    for (const option of publicKey.excludeCredentials || []) option.id = decodeKey(option.id);
    const key = create ? await navigator.credentials.create({publicKey})
      : await navigator.credentials.get({publicKey});
    const response = {};
    const fields = create ? ['attestationObject','clientDataJSON'] :
      ['authenticatorData','clientDataJSON','signature','userHandle'];
    for (const field of fields) if (key.response[field]) response[field] = encodeKey(key.response[field]);
    if (document.hidden || suspended) return;
    const result = await post(mode + '-finish', {ticket:start.ticket,
      response:{id:key.id, rawId:encodeKey(key.rawId), type:key.type, response, clientExtensionResults:{}}});
    if (!result?.ok) throw new Error();
    $('pairedTip').hidden = true;
    await check();
    if (create && !$('library').hidden) toast('通行密钥已设置');
  } catch {
    const text = create ? '未设置通行密钥。当前配对仍有效。' : '未完成身份验证，请重试。';
    if (!$('library').hidden) toast(text);
    else if ($('gate').dataset.state !== 'offline') $('hint').textContent = text;
  } finally {
    keyBusy = false;
  }
}
$('registerKey').onclick = $('addKey').onclick = () => usePasskey('register');
$('unlockKey').onclick = () => usePasskey('unlock');

function same(a, b) {
  return !!a && !!b && a.id === b.id && a.version === b.version;
}

function findBook(point) {
  return shelf.find(item => same(item, point)||item.editions?.some(e=>same(e,point)));
}

function belongs(item) {
  return !starShelf || (directoryTab ? !!item.section : !!item.starred);
}

function at(item, pos) {
  const unit = item.kind === 'pdf' ? '页' : item.kind === 'gallery' ? '张' : '段';
  return '第 ' + (pos + 1) + ' ' + unit;
}

function metadata(item, includeSection=true) {
  const details = [item.label || format[item.kind]];
  if (includeSection && item.section) details.unshift(item.section);
  if (item.kind === 'pdf') details.push(item.count + ' 页');
  if (item.kind === 'gallery') details.push(item.count + ' 张');
  return details.join(' · ');
}

function selectRow() {
  const reading=book&&(findBook(book)?.id||book.id);
  for (const row of $('books').children) {
    if (book && row.dataset.id === reading) row.setAttribute('aria-current','true');
    else row.removeAttribute('aria-current');
  }
}

function showResume() {
  const item = findBook(progress);
  $('resume').hidden = !item || (!sharedReading && !belongs(item)) || !!$('search').value.trim() ||
    !!(!sharedReading && item.section && $('sectionFilter').value && $('sectionFilter').value!==item.section);
  $('savedAt').textContent = item ? same(item,progress)?at(item, progress.position):'有新版' : '';
  $('resumeTitle').textContent = item ? item.title : '';
}

// 同一书架版本内修订号单调增加。心跳与搜索响应可能晚于手动保存返回。
function updateProgress(value) {
  if (value && (!progress || value.rev > progress.rev)) progress = value;
  showResume();
}

function image(src, alt) {
  const img = el('img');
  img.alt = alt;
  if (!alt) img.loading='lazy';
  img.onerror = () => {
    if (!img.isConnected) return;
    if (alt) img.replaceWith(el('span','empty','图片暂不可用'));
    else img.remove();
    schedule(0);
  };
  img.src = src;
  return img;
}

// A shelf row keeps its searchable text and full accessible name. Only the
// visual preview is clamped. Never assemble HTML from a query or a book.
function searchWords(query){
  return query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean).slice(0,10);
}
function searchHits(value,words,limit=80){
  const hits=[];
  if(!words.length||!limit)return hits;
  const lower=value.toLocaleLowerCase();
  // Lowercasing some Unicode characters changes the number of code units.
  if(lower.length!==value.length)return hits;
  let from=0;
  while(hits.length<limit){
    let start=value.length,size=0;
    for(const word of words){
      const i=lower.indexOf(word,from);
      if(i>=0&&i<start){start=i;size=word.length}
    }
    if(!size)break;
    from=start+size;
    hits.push([start,from]);
  }
  return hits;
}
function searchCopy(parent,value,hits,lo=0,hi=value.length){
  let from=lo;
  for(const [start,end] of hits){
    if(start>=hi)break;
    if(end<=lo)continue;
    const at=Math.max(lo,start);
    if(at>from)parent.append(value.slice(from,at));
    from=Math.min(hi,end);
    parent.append(el(parent.tagName==='MARK'?'span':'mark','shelf-hit',value.slice(at,from)));
  }
  if(from<hi)parent.append(value.slice(from,hi));
}

const rowBooks=new WeakMap();
function offlineBadges(){
  if(!$('books'))return;
  for(const badge of $('books').querySelectorAll('.reading-state')){
    const item=rowBooks.get(badge);
    if(!item)continue;
    const state=offline?.local ? item.localLabel : offline?.labelFor?.(item);
    if(badge.textContent!==(state||''))badge.textContent=state||'';
  }
}
function bookRow(item) {
  const row = el('button','book');
  row.dataset.kind = item.kind;
  row.dataset.id = item.id;
  const copy = el('span','copy'), title=el('strong');
  const words=searchWords($('search').value);
  searchCopy(title,item.title,searchHits(item.title,words));
  copy.append(title);
  let preview=(item.summary||'').trim();
  if(preview.startsWith(item.title))preview=preview.slice(item.title.length).replace(/^[\s·|：:—–-]+/,'');
  if(preview&&!item.title.includes(preview)){
    const summary=el('small','summary');
    searchCopy(summary,preview,searchHits(preview,words));
    copy.append(summary);
  }
  const meta=el('small','book-meta');
  const state=el('span','reading-state',item.localLabel||offline?.labelFor?.(item));
  rowBooks.set(state,item);
  meta.append(el('span','book-kind',metadata(item,false)));
  if(item.section)meta.append(el('span','book-section',item.section));
  meta.append(state);
  copy.append(meta);
  if (item.cover) row.append(image(item.cover, ''));
  row.append(copy);
  // A direct search hit must open the version that actually matched.
  row.onclick = () => openBook(item,{entry:words.length?null:'star',words});
  return row;
}

function renderRows(items) {
  const parent=$('books');
  parent.replaceChildren();
  let start=0;
  const more=el('button','','显示更多');
  more.id='moreBooks';
  function append() {
    more.remove();
    parent.append(...items.slice(start,start+60).map(bookRow));
    start+=60;
    if (start<items.length) parent.append(more);
    selectRow();
  }
  more.onclick=append;
  append();
}

async function list(q,snapshot=null) {
  const seq = ++listSeq;
  const data = (!q&&snapshot) || (offline?.local ? await offline.library(q) : await post('library',{q}));
  if (!data || seq !== listSeq || q !== $('search').value.trim()) return;
  if (data.error) {
    $('books').replaceChildren(el('p','empty','暂时无法加载书架，请刷新重试。'));
    return;
  }
  const filter=$('sectionFilter');
  if (!q||snapshot) {
    shelf = snapshot?.books||data.books;
    const choice=filter.value;
    const labels=[...new Set(shelf.map(b=>b.section).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
    filter.replaceChildren(new Option('全部目录',''),...labels.map(name=>new Option(name,name)));
    filter.hidden=!labels.length || (starShelf&&!directoryTab);
    if (labels.includes(choice)) filter.value=choice;
  }
  $('favorites').setAttribute('aria-pressed',String(!directoryTab));
  $('directories').setAttribute('aria-pressed',String(directoryTab));
  const items=data.books.filter(item=>belongs(item)&&(!item.section||!filter.value||item.section===filter.value));
  updateProgress(data.progress);
  $('shelfTitle').textContent = q ? '搜索结果' : offline?.local ? '本机离线' : starShelf ? directoryTab?'已开放目录':'我的星标' : '我的书架';
  $('total').textContent = items.length + ' 份';
  renderRows(items);
  $('books').scrollTop = 0;
  selectRow();
  const first = items[0];
  $('begin').hidden = !first;
  if (first) {
    $('invitation').textContent = '挑一篇，慢慢读';
    $('intro').textContent = '从左侧选择资料，或从「' + first.title + '」开始。';
    $('begin').textContent = '开始阅读';
  } else {
    const title = q ? '没有找到相关资料' : '书架还是空的';
    const empty=offline?.local?'连回书架后，打开的文章会自动保留在本机。':starShelf&&!directoryTab?'在电脑轻阅中点星，文章就会出现在这里。':'请先在 Mac 管理页发布资料。';
    $('books').append(el('p','empty',q ? '没有找到相关资料，换个词试试。' : empty));
    $('invitation').textContent = title;
    $('intro').textContent = q ? '试试其他标题或正文关键词。' : empty;
  }
}

$('begin').onclick = () => $('books').querySelector('.book')?.click();
$('sectionFilter').onchange=()=>list($('search').value.trim());
for(const id of ['favorites','directories'])$(id).onclick=()=>{
  directoryTab=id==='directories';
  clearTimeout(searchTimer);
  $('search').value='';
  $('books').replaceChildren();
  list('')
};
$('resume').onclick = () => {
  const item=findBook(progress);
  if (!item) return;
  if (sharedReading && starShelf && !belongs(item)) {
    directoryTab=!!item.section;
    $('sectionFilter').value='';
    list('');
  }
  // The detail response can be newer than the last heartbeat.
  openBook(item,{entry:'resume',start:!sharedReading&&same(item,progress)?progress.position:undefined});
};
$('search').oninput = event => {
  clearTimeout(searchTimer);
  ++listSeq;
  $('books').replaceChildren();
  $('total').textContent = '';
  $('resume').hidden = true;
  if (!event.isComposing) searchTimer = setTimeout(() => list($('search').value.trim()), 170);
};
$('refresh').onclick = () => offline?.local ? check() : list($('search').value.trim());
$('back').onclick = async () => {
  const last=book;
  await flushReading();
  if(!book||book!==last||conflict)return;
  closeBook();
  list($('search').value.trim());
};

function figure(media) {
  const frame = el('figure');
  if(media.hash&&offline)offline.draw(frame,media);
  else frame.append(image(media.url, media.caption || '配图'));
  if (media.caption) frame.append(el('figcaption','',media.caption));
  return frame;
}

// Only accept presentation codes. Old browsers/snapshots still have the
// same block types, text and [data-index] anchors.
function readingLayout(item) {
  return typeof item.layout==='string' && item.layout.length===item.count &&
    /^[0-6c]+$/.test(item.layout) ? item.layout : '';
}

// Keep short measurements together without substituting any characters.
// This runs after search/ink so text offsets, copying and stored quotes stay exact.
function keepMeasures(root) {
  const doc=root.ownerDocument, walker=doc.createTreeWalker(root,NodeFilter.SHOW_TEXT);
  const measure=/\d{1,6}(?:[.,]\d{1,3})?[ \u00a0\u202f]?(?:[KMGT]i?B(?:\/s)?|[kMG]?Hz|ms|kg|km|mm|cm|mL|[km]?W|[km]?g|[km]?m|s|h|毫秒|秒|分钟|小时|公里|厘米|毫米|千米|米|千克|公斤|[%℃]|°C)(?![a-zA-Z0-9_])/g;
  const nodes=[];
  for(let n; (n=walker.nextNode());) if(/\d/.test(n.data)&&!n.parentElement?.closest('code,.reading-syntax')) nodes.push(n);
  for(const n of nodes) {
    const frag=doc.createDocumentFragment();
    let start=0;
    for(const m of n.data.matchAll(measure)) {
      if(m.index && /[a-zA-Z0-9_./]/.test(n.data[m.index-1]))continue;
      const span=doc.createElement('span');
      span.className='reading-unit'; span.textContent=m[0];
      frag.append(n.data.slice(start,m.index),span);
      start=m.index+m[0].length;
    }
    if(start) {frag.append(n.data.slice(start)); n.replaceWith(frag)}
  }
}

// Rows and inline runs use offsets in the original [data-index] string.
// Repainting ink reuses this same renderer. Hidden punctuation remains in
// textContent, including pipe separators and the Markdown delimiter row.
const lineFormats=new WeakMap();
function lineFormat(block,index){
  const raw=book.formats?.[index], value=block.text;
  const spec=block.type==='p'&&raw&&typeof raw==='object'?{...raw}:{};
  if(!['quote','pre','list','table','rule'].includes(spec.kind))delete spec.kind;
  const valid=(pairs,limit)=>{
    let pos=0;
    return Array.isArray(pairs)&&pairs.length&&pairs.length<=limit&&pairs.every(pair=>{
      if(!Array.isArray(pair)||pair.length!==2)return false;
      const [left,right]=pair;
      if(!Number.isInteger(left)||!Number.isInteger(right)||left<pos||left>right||right>value.length)return false;
      pos=right;
      return true;
    });
  };
  if(spec.kind==='table'&&!valid(spec.cells,48))return {};
  if(spec.kind==='table'&&(!Array.isArray(spec.align)||spec.align.length!==spec.cells.length||
      !spec.align.every(n=>[-1,0,1,2].includes(n))))delete spec.align;
  if(spec.kind==='rule'&&!/^[\s|:-]+$/.test(value))return {};
  if(!valid(spec.inline,64))spec.inline=[];
  if(!Number.isInteger(spec.skip)||spec.skip<0||spec.skip>value.length)spec.skip=0;
  if(book.kind==='md'&&!spec.inline.length&&!['table','pre','rule'].includes(spec.kind)){
    for(const match of value.matchAll(/`([^`\n]+)`/g)){
      if(match.index<spec.skip||match.index&&value[match.index-1]==='\\')continue;
      spec.inline.push([match.index+1,match.index+match[0].length-1]);
      if(spec.inline.length===64)break;
    }
    spec.ticks=true;
  }
  return spec;
}

function readingRuns(node,value,runs=[]){
  const spec=lineFormats.get(node)||{};
  let cursor=0;
  const out=document.createDocumentFragment();
  // Hits belong only to this search result. They never enter the book,
  // its offline copy, or the annotation record. Repaint keeps both styles.
  function slice(target,start,end,run){
    if(start>=end)return;
    const dest=run?run.wrap(value.slice(start,end),end):target;
    if(spec.hits?.length){
      if(run)dest.replaceChildren();
      searchCopy(dest,value,spec.hits,start,end);
    }else if(!run)dest.append(value.slice(start,end));
    if(run)target.append(dest);
  }
  // Split runs at cell boundaries as well as ink boundaries so a tap on
  // either half of a cross-cell underline still opens the same record.
  function copy(target,lo,hi){
    if(lo>=hi)return;
    let p=lo;
    while(cursor<runs.length&&runs[cursor].end<=lo)cursor++;
    for(let i=cursor;i<runs.length&&runs[i].start<hi;i++){
      const r=runs[i],start=Math.max(p,r.start),end=Math.min(hi,r.end);
      slice(target,p,start);
      slice(target,start,end,r);
      p=end;
    }
    slice(target,p,hi);
  }
  function syntax(lo,hi){
    if(lo>=hi)return;
    const hidden=el('span','reading-syntax',value.slice(lo,hi));
    hidden.setAttribute('aria-hidden','true');
    out.append(hidden);
  }
  if(spec.kind==='table'){
    let pos=0;
    spec.cells.forEach(([left,right],i)=>{
      syntax(pos,left);
      const cell=el('span','reading-cell');
      cell.setAttribute('role',spec.head?'columnheader':'cell');
      if(spec.align?.[i]===1)cell.classList.add('numeric');
      if(spec.align?.[i]===2)cell.classList.add('center');
      copy(cell,left,right);
      out.append(cell);
      pos=right;
    });
    syntax(pos,value.length);
  }else if(spec.kind==='pre'){
    let prev=-1;
    const ok=Array.isArray(spec.lines)&&spec.lines.length&&spec.lines.length<=4096&&spec.lines.every((line,i)=>{
      if(!Array.isArray(line)||line.length!==3||!line.every(Number.isInteger))return false;
      const [p,indent,blank]=line;
      if(p<=prev||p>=value.length||(i===0?p!==0:value[p-1]!==' ')||indent<0||indent>80||blank<0||blank>4)return false;
      prev=p;return true;
    });
    if(ok)spec.lines.forEach(([start,indent,blank],i)=>{
      const line=el('span','reading-code-line');
      if(indent)line.style.paddingInlineStart=indent+'ch';
      if(blank)line.style.marginBlockStart=(blank*1.6)+'em';
      copy(line,start,spec.lines[i+1]?.[0]??value.length);
      out.append(line);
    });
    else copy(out,0,value.length);
  }else{
    let pos=spec.skip||0;
    syntax(0,pos);
    for(const [left,right] of spec.inline||[]){
      const tick=spec.ticks?1:0;
      if(left-tick<pos)continue;
      copy(out,pos,left-tick);
      syntax(left-tick,left);
      const code=el('code');
      copy(code,left,right);
      out.append(code);
      syntax(right,right+tick);
      pos=right+tick;
    }
    copy(out,pos,value.length);
  }
  node.replaceChildren(out);
  if(spec.kind!=='pre')keepMeasures(node);
}

function paragraph(block,index,marks,role,headingShift,spec){
  const depth=Math.min(6,Math.max(2,(Number(role)||0)+headingShift));
  const tag=block.type==='h2'?'h'+depth:spec.kind==='table'||spec.kind==='rule'?'div':'p';
  const line=el(tag);
  if(role==='c'&&block.type==='p'&&!spec.kind)line.className='figure-caption';
  line.dataset.index=index;
  lineFormats.set(line,spec);
  if(spec.kind==='table'){
    line.className='reading-row';
    line.setAttribute('role','row');
  }else if(spec.kind==='rule'){
    line.className='reading-rule';
  }else if(spec.kind==='list'){
    line.className='reading-item';
    const ordered=Number.isInteger(spec.number);
    const number=ordered?String(spec.number):'';
    const level=Number.isInteger(spec.level)?Math.min(5,Math.max(0,spec.level)):0;
    line.setAttribute('role','listitem');
    line.setAttribute('aria-level',level+1);
    line.dataset.bullet=ordered?number+'.':level?'◦':'•';
    line.style.marginInlineStart=level*1.05+'em';
    if(number.length>1)line.style.setProperty('--marker',(1+number.length*.6)+'em');
  }
  const ranges=marks.map(mark=>({start:block.text.indexOf(mark.quote),size:mark.quote.length}))
    .filter(m=>m.start>=0&&m.size).sort((a,b)=>a.start-b.start);
  const runs=[];
  for(const {start,size} of ranges){
    if(start<(runs[runs.length-1]?.end||0))continue;
    runs.push({start,end:start+size,wrap:value=>el('mark','',value)});
  }
  readingRuns(line,block.text,runs);
  if(!sharedReading)line.onclick=()=>{if(window.getSelection()?.isCollapsed){locate(index);rememberReading()}};
  return line;
}

function readingGroup(text,spec){
  const kind=spec.kind==='rule'?'table':spec.kind;
  if(!kind)return text;
  const prior=text.lastElementChild;
  if(prior?.dataset.group===kind&&!spec.start)
    return kind==='table'?prior.firstElementChild:prior;
  const group=el(kind==='quote'?'blockquote':'div','reading-'+kind);
  group.dataset.group=kind;
  text.append(group);
  if(kind==='list')group.setAttribute('role','list');
  if(kind==='table'||kind==='pre'){
    group.tabIndex=0;
    group.setAttribute('role','region');
    group.setAttribute('aria-label',kind==='table'?'数据表格':'代码块');
  }
  if(kind==='table'){
    const table=el('div','reading-grid');
    table.setAttribute('role','table');
    group.append(table);return table;
  }
  return group;
}

function alignNumbers(article){
  for(const grid of article.querySelectorAll('.reading-grid')){
    const rows=Array.from(grid.querySelectorAll('.reading-row'));
    if(!rows.length)continue;
    const first=lineFormats.get(rows[0]),align=[...(first.align||[])];
    const status=first.cells.map(()=>({seen:false,numeric:true}));
    for(const row of rows){
      const spec=lineFormats.get(row);
      spec.align=align;
      const cells=row.querySelectorAll('.reading-cell');
      if(cells.length!==status.length)break;
      if(spec.head)continue;
      cells.forEach((cell,i)=>{
        const value=cell.textContent.trim();
        if(!value||/^[-—–]$/.test(value))return;
        status[i].seen=true;
        if(value.length>48||!/^[-+−¥$€£]?\s*\d[\d,.，\u202f ]*(?:%|％|‰|℃|°C|[A-Za-z]{1,4}|[万亿元次人毫秒分钟小时千克米张个件笔]{1,3})?$/.test(value))
          status[i].numeric=false;
      });
    }
    status.forEach(({seen,numeric},i)=>{if(!align[i]&&seen&&numeric)align[i]=1});
    for(const row of rows)row.querySelectorAll('.reading-cell').forEach((cell,i)=>{
      cell.classList.toggle('numeric',align[i]===1);
      cell.classList.toggle('center',align[i]===2);
    });
  }
}

function article(words) {
  const text = el('article'), heading=el('h1');
  searchCopy(heading,book.title,searchHits(book.title,words));
  text.append(heading, el('div','byline',metadata(book) +
    (sharedReading||book.starred?' · 自动记住阅读位置':' · 点按段落可选择续读位置')));
  const inserts=new Map();
  for (const media of book.media) {
    const at=media.after??book.blocks.length;
    if (!inserts.has(at)) inserts.set(at,[]);
    inserts.get(at).push(media);
  }
  function insert(at) {
    for (const media of inserts.get(at)||[]) {
      const frame=figure(media);
      if(ink)frame.dataset.figure=String(book.media.indexOf(media));
      text.append(frame);
    }
    if(book.missingFigures?.includes(at))text.append(el('aside','mediaMissing','这处配图暂时无法安全显示。'));
  }
  insert(0);
  const layout=readingLayout(book);
  const offset=layout.includes('1')?1:0;
  let remaining=400;
  book.blocks.forEach((block,index) => {
    const marks = book.marks.filter(m => m.index === index);
    const role=layout[index];
    const spec=lineFormat(block,index);
    if(words.length&&remaining&&spec.kind!=='rule'){
      spec.hits=searchHits(block.text,words,Math.min(80,remaining));
      remaining-=spec.hits.length;
    }
    readingGroup(text,spec).append(paragraph(block,index,marks,role==='c'&&!inserts.has(index)?'0':role,offset,spec));
    for (const mark of marks) if (mark.note) text.append(el('div','note',mark.note));
    insert(index+1);
    const option = new Option(at(book,index) + (block.type === 'h2' ? ' · ' + block.text : ''), String(index));
    $('chapter').add(option);
  });
  alignNumbers(text);
  $('content').append(text);
}

let scrolledTo = null;
function usePageImages() {
  return book.kind === 'pdf' && ((book.media.length===book.count && book.media[0]?.page===1) ||
          (location.protocol === 'https:' && book.media.length === book.count+1));
}
function locate(index, jump = false) {
  if (!book || !Number.isInteger(index) || index < 0 || index >= book.count) return;
  if(jump)canScrollUntil=0;
  position = index;
  const panel = $('content');
  if (book.kind === 'gallery' || usePageImages()) {
    const page = usePageImages();
    panel.replaceChildren(figure(book.media[index + (page && book.media.length>book.count ? 1 : 0)]));
    panel.scrollTop = 0;
    $('prev').setAttribute('aria-label',page ? '上一页' : '上一张');
    $('next').setAttribute('aria-label',page ? '下一页' : '下一张');
    $('prev').disabled = !index;
    $('next').disabled = index === book.count - 1;
    $('counter').textContent = (index + 1) + ' / ' + book.count;
  } else if (book.kind === 'pdf') {
    $('page').value = index + 1;
    $('page').max = book.count;
    $('pageCount').textContent = '/ ' + book.count;
    if (jump) {
      const pdf = el('iframe');
      pdf.title = book.title;
      pdf.src = book.media[0].url + '#page=' + (index + 1);
      panel.replaceChildren(pdf);
    }
  } else {
    const current = panel.querySelector('[data-index="' + index + '"]');
    panel.querySelector('.current')?.classList.remove('current');
    current.classList.add('current');
    $('chapter').value = index;
    if (jump) {
      panel.scrollTop = index ? current.getBoundingClientRect().top - panel.getBoundingClientRect().top + panel.scrollTop - 20 : 0;
      scrolledTo = panel.scrollTop;
    }
  }
}

$('chapter').onchange = () => {locate(Number($('chapter').value), true);rememberReading()};
$('prev').onclick = () => {locate(position - 1);rememberReading()};
$('next').onclick = () => {locate(position + 1);rememberReading()};
$('page').onchange = () => {
  if ($('page').checkValidity()) {locate($('page').valueAsNumber - 1, true);rememberReading()}
};
function readingInput() {
  const selection=window.getSelection();
  return !suspended && !document.hidden && !document.querySelector('dialog[open]') &&
    (!selection||selection.isCollapsed) && !document.activeElement?.matches('input,textarea,[contenteditable="true"]');
}
function scrollIntent(event){
  if(event.type==='keydown'&&!['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '].includes(event.key))return;
  if(event.ctrlKey||event.metaKey||event.altKey||event.touches?.length>1)return;
  canScrollUntil=readingInput()?performance.now()+1200:0
}
for(const ev of ['wheel','touchmove','keydown']){
  $('content').addEventListener(ev,scrollIntent,{passive:true})
}
document.addEventListener('selectionchange',()=>{if(!window.getSelection()?.isCollapsed)canScrollUntil=0});
document.addEventListener('focusin',()=>{if(!readingInput())canScrollUntil=0});
window.addEventListener('resize',()=>{canScrollUntil=0});
$('content').onscroll = () => {
  if (!book || $('chapter').hidden || $('content').scrollTop === scrolledTo) return;
  scrolledTo = null;
  const inset = $('content').getBoundingClientRect().top + 38;
  let next=book.count-1;
  for (const node of $('content').querySelectorAll('[data-index]')) {
    if (node.getBoundingClientRect().bottom > inset) {
      next=Number(node.dataset.index);
      break;
    }
  }
  // Ignore image loads, selection handles, keyboard and other layout jumps.
  if(sharedReading && (performance.now()>=canScrollUntil||!readingInput()))return;
  locate(next);
  rememberReading();
};

function movement(pos) {
  let start=0,end=0;
  if(sample){
    const elapsed=performance.now()-sample.now;
    const skew=Math.abs(Date.now()-sample.wall-elapsed);
    if(elapsed>=0 && elapsed<60000 && skew<200 && sample.rtt<7000){
      const margin=Math.ceil(4+elapsed/1000+skew);
      start=Math.floor(sample.remote+elapsed-margin);
      end=Math.ceil(sample.remote+elapsed+sample.rtt+margin)
    }
  }
  return {position:pos,rev:readingRev,movement:{page:pageId,seq:++pageSeq,start,end}}
}

function rememberReading(){
  if(!book||(!sharedReading&&!book.starred)||manualPoint||conflict||suspended||
      ($('save').disabled&&!savingPoint))return;
  movedByUser=true;
  gesture=sharedReading?movement(position):null;
  if(gesture)offline?.remember(book,gesture);
  clearTimeout(readingTimer);
  readingTimer=setTimeout(flushReading,sharedReading?460:1300)
}

async function flushReading(){
  clearTimeout(readingTimer);
  const current=book;
  if(savingPoint)await savingPoint;
  if(!book||book!==current||!movedByUser||manualPoint||conflict||$('save').disabled)return;
  movedByUser=false;
  if(!gesture && same(progress,book)&&progress.position===position){openedRev=progress.rev;return}
  const event=gesture;
  gesture=null;
  await save(event?.position??position,event?.rev??openedRev,true,event)
}

function alternate(){
  const marked=ink?.markedEdition;
  if(marked&&findBook(book)?.editions?.some(e=>same(e,marked)))return {...marked,label:ink.priorPicture?'看标注版':'看划线版'};
  return book?.alternate;
}
function showAlternate(){
  const other=alternate();
  $('otherEdition').hidden=!other;
  $('otherEdition').textContent=other?.label||'';
}
$('otherEdition').onclick=()=>{const other=alternate();if(other)openBook(other)};

async function openBook(item,{start,originalRev,pending=null,entry=null,words=[]}={}) {
  const seq = ++bookSeq;
  if(book){
    await flushReading();
    if(seq!==bookSeq||!book||conflict)return
  }
  const inkEpoch=ink?.epoch;
  const chooseEdition=entry&&inkEpoch&&item.starred&&item.editions?.length;
  const args={id:item.id, version:item.version, ...(inkEpoch ? {inkEpoch} : {}),
    ...(chooseEdition ? {inkEntry:entry} : {})};
  const data=offline ? await offline.open(args,item) : await post('book',args);
  if (!data || seq !== bookSeq) return;
  if (data.error) {
    toast('这份资料暂时无法打开，请刷新书架。');
    return;
  }
  closeBook();
  restore=null;
  book = data.book;
  showAlternate();
  book.directory=!!findBook(book)?.section;
  updateProgress(data.progress);
  // 旧版预览仍使用打开时的进度修订号。
  openedRev = originalRev ?? data.progress?.rev ?? 0;
  selectRow();
  $('shortTitle').textContent = book.title;
  $('format').textContent = book.label || format[book.kind];
  $('reader').dataset.kind = book.kind;
  $('reader').hidden = $('save').disabled = false;
  $('welcome').hidden = true;
  $('pager').hidden = book.kind !== 'gallery' && !usePageImages();
  $('pdfPage').hidden = book.kind !== 'pdf' || usePageImages();
  $('chapter').hidden = !['md','html'].includes(book.kind);
  document.body.classList.add('reading');
  offline?.opened(data);
  if (!$('chapter').hidden) article(words);
  ink?.open(inkEpoch===ink.epoch ? data.underlines : null);
  $('content').focus({preventScroll:true});
  locate(start ?? book.start ?? 0, true);
  if(data.fromDisk&&!offline.local)ink?.refresh();
  // In-memory gestures still belong to their original online continuity.
  if(!pending||!same(pending,book)||pending.continuity!==continuity)return;
  if(sharedReading){
    const event=pending.gesture||pending.writing?.event;
    if(continuity&&event)await save(event.position,event.rev,true,event);
    return
  }
  manualPoint=pending.manual;
  if(!continuity||!book.starred)return;
  if(pending.writing && same(progress,book) && progress.position===pending.writing.pos)
    openedRev=progress.rev;
  const target=pending.dirty&&!manualPoint?position:pending.conflict??pending.writing?.pos;
  if(!Number.isInteger(target)||target<0||target>=book.count)return;
  if(same(progress,book)&&progress.position===target){openedRev=progress.rev;return}
  await save(target,openedRev,true)
}

function dismissConflict() {
  conflict = null;
  $('comparison').textContent = '';
  $('conflict').hidden = true;
  $('save').disabled = false;
}

async function save(pos, rev, automatic=false, event=null) {
  const pending=writing={pos,event};
  const request=savingPoint=writeProgress(pos,rev,automatic,event);
  try {await request}
  finally {if(writing===pending)writing=savingPoint=null}
}

async function writeProgress(pos, rev, automatic, event) {
  const active = book;
  if(offline?.local){
    if(!automatic)toast(offline.entryFor(book)?'已记住本机位置':'这份资料未存到本机');
    return;
  }
  $('save').disabled = true;
  const data = await post('progress', {id:book.id, version:book.version, position:pos, rev,...event});
  await offline?.acknowledge(active,event,data);
  if (active !== book) return;
  if(!data){$('save').disabled=false;return}
  if (!event && data.error === 'conflict') {
    updateProgress(data.progress);
    conflict = {position:pos, rev:progress?.rev ?? 0};
    const other = findBook(progress);
    const previous = other ? '「' + other.title + '」' + at(other,progress.position) : '无记录';
    $('comparison').textContent = '对方在' + previous + '，这里是「' + book.title + '」' + at(book,pos) + '。';
    $('conflict').hidden = false;
    return;
  }
  $('save').disabled = false;
  if (data.error) return toast('未能记住位置，请重试。');
  updateProgress(data.progress);
  openedRev = data.progress?.rev??0;
  if(!automatic)toast(data.accepted===false?'已保留刚刚确认的位置':'已记住续读位置');
}

$('save').onclick = () => {
  if (!book || $('save').disabled) return;
  if (book.kind === 'pdf' && !usePageImages()) {
    if (!$('page').reportValidity()) return;
    position = $('page').valueAsNumber - 1;
  }
  if(sharedReading){
    movedByUser=false;
    clearTimeout(readingTimer);
    gesture=null;
    const event=movement(position);
    offline?.remember(book,event);
    save(position,event.rev,false,event);
    return
  }
  if(book.starred){
    manualPoint=true;
    movedByUser=false;
    clearTimeout(readingTimer)
  }
  save(position, openedRev);
};
$('keep').onclick = () => {
  openedRev = conflict.rev;
  dismissConflict();
  toast('已保留对方的位置');
};
$('replace').onclick = () => {
  const choice = conflict;
  dismissConflict();
  save(choice.position, choice.rev);
};

wake();
