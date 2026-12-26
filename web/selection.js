/* The visible quote keeps paragraph breaks. Reading Capture's offsets instead
   count UTF-16 units in concatenated text nodes, including literal whitespace. */
(() => {
 'use strict';
 const hashes=new WeakMap(),painted=new WeakMap(),indices=new WeakMap(),originals=new WeakMap();
 const blocks='[data-quick-line],p,h1,h2,h3,h4,h5,h6,li,td,th,dd,dt,blockquote,pre,div,section,article,figure,figcaption,summary,aside,header,footer,main';
 const plain=root=>root.classList.contains('plainMarks');
 const norm=text=>text.replace(/\s+/g,' ').trim();

 function index(root){
  // Reuse one walk for the whole list of marks. Invalidate even before an
  // observer's next callback when a re-render and lookup share a task.
  const previousIndex=indices.get(root);
  if(previousIndex&&!previousIndex.observer.takeRecords().length)return previousIndex;
  previousIndex?.observer.disconnect();
  const doc=root.ownerDocument,html=root===doc.body;
  const skip='script,style,noscript,template,[hidden],[data-rc-ui]'+(html?'':',.frontmatter,.repeat-title,.image-placeholder');
  const walker=doc.createTreeWalker(root,5,{acceptNode(n){
   if(n.nodeType===3)return 1;
   return n.matches(skip)?2:n.localName==='br'?1:3
  }});
  const nodes=[];
  let text='',br=false,previous;
  for(let node=walker.nextNode();node;node=walker.nextNode()){
   if(node.nodeType===1){br=true;continue}
   if(!node.length)continue;
   const block=node.parentElement.closest(blocks);
   const host=block&&root.contains(block)?block:root;
   nodes.push({node,host,start:text.length,end:text.length+node.length,br:br||host!==previous});
   previous=host;br=false;text+=node.data
  }
  const observer=new MutationObserver(()=>{observer.disconnect();indices.delete(root)});
  observer.observe(root,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden','data-rc-ui','class']});
  const result={root,doc,nodes,text,observer};
  indices.set(root,result);
  return result
 }
 async function digest(map){
  const cached=hashes.get(map.root);
  if(cached?.text===map.text)return cached.hash;
  const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(map.text));
  const hash=Array.from(new Uint8Array(bytes),x=>x.toString(16).padStart(2,'0')).join('');
  hashes.set(map.root,{text:map.text,hash});
  return hash
 }
 async function prepare(root,canonicalRoot){
  if(plain(root)&&canonicalRoot){
   originals.set(root,canonicalRoot);
   await digest(index(canonicalRoot))
  }else originals.delete(root);
  await digest(index(root))
 }

 function offsets(map,range){
  if(!range||range.collapsed||!map.root.contains(range.startContainer)||!map.root.contains(range.endContainer))return null;
  let start,end;
  for(const {node,start:base} of map.nodes){
   if(!range.intersectsNode(node))continue;
   const left=range.startContainer===node?range.startOffset:0;
   const right=range.endContainer===node?range.endOffset:node.length;
   if(left>=right)continue;
   if(start===undefined)start=base+left;
   end=base+right
  }
  if(start===undefined)return null;
  const value=map.text.slice(start,end);
  if(!value.trim())return null;
  return {start:start+value.length-value.trimStart().length,end:end-value.length+value.trimEnd().length}
 }
 function asRange(map,pos){
  if(!pos)return null;
  const a=map.nodes.find(x=>x.end>pos.start),b=map.nodes.find(x=>x.end>=pos.end);
  if(!a||!b)return null;
  const range=map.doc.createRange();
  range.setStart(a.node,pos.start-a.start);range.setEnd(b.node,pos.end-b.start);
  return range
 }
 function quoteOf(map,pos){
  let quote='';
  for(const x of map.nodes){
   if(x.start>=pos.end)break;
   if(x.end<=pos.start)continue;
   if(x.br&&quote&&!quote.endsWith('\n'))quote+='\n';
   quote+=map.text.slice(Math.max(x.start,pos.start),Math.min(x.end,pos.end))
  }
  return quote.split('\n').map(line=>line.trim()).filter(Boolean).join('\n')
 }

 // Maps whitespace-normalized visible text (including implicit block breaks)
 // back to actual node offsets. Built lazily only when exact matching fails.
 function normalized(map){
  if(map.normalized)return map.normalized;
  const at=[];
  let text='',space=false;
  for(const x of map.nodes){
   if(x.br)space=true;
   for(let i=x.start;i<x.end;i++){
    if(/\s/.test(map.text[i])){space=true;continue}
    if(space&&text){text+=' ';at.push(i)}
    space=false;text+=map.text[i];at.push(i)
   }
  }
  return map.normalized={text,at}
 }
 function matchPosition(map,quote,anchor){
  if(anchor?.kind&&anchor.kind!=='text')return null;
  if(anchor&&['exact','prefix','suffix'].some(k=>anchor[k]!=null&&typeof anchor[k]!=='string'))return null;
  const {text}=map;
  if(anchor?.exact&&Number.isInteger(anchor.start)&&Number.isInteger(anchor.end)&&anchor.start>=0&&anchor.end<=text.length){
   const cached=hashes.get(map.root);
   if(cached?.text===text&&cached.hash===anchor.documentHash&&text.slice(anchor.start,anchor.end)===anchor.exact)
    return {start:anchor.start,end:anchor.end}
  }
  function find(haystack,needle,at){
   if(!needle?.trim())return null;
   let count=0,contexts=0,last,matched;
   for(let i=haystack.indexOf(needle);i>=0;i=haystack.indexOf(needle,i+1)){
    const end=i+needle.length;
    last=at?{start:at[i],end:at[end-1]+1}:{start:i,end};
    count++;
    if(!anchor){if(count>1)return null;continue}
    const pre=anchor.prefix||'',post=anchor.suffix||'';
    const before=text.slice(Math.max(0,last.start-pre.length-64),last.start);
    const after=text.slice(last.end,last.end+post.length+64);
    // The mobile projection inserts a break between visible paragraphs.
    // Adjacent HTML blocks need not include one in their raw text nodes.
    const contextual=(left,right)=>
     (!pre||norm(left).endsWith(norm(pre)))&&(!post||norm(right).startsWith(norm(post)));
    if((pre||post)&&(((!pre||before.endsWith(pre))&&(!post||after.startsWith(post)))||
       at&&(contextual(before,after)||contextual(haystack.slice(Math.max(0,i-pre.length-64),i),
          haystack.slice(end,end+post.length+64))))){
     matched=last;
     if(++contexts>1)return null
    }
   }
   if(count===1&&!(anchor?.occurrences>1))return last;
   return contexts===1?matched:null
  }
  if(anchor?.exact){
   const raw=find(text,anchor.exact);
   if(raw)return raw
  }
  const needle=norm(quote||anchor?.exact||'');
  if(!needle)return null;
  const view=normalized(map);
  return find(view.text,needle,view.at)
 }
 // Transfer offsets only inside matching text. Extra image descriptions in
 // the plain view need not invalidate an unchanged prefix or suffix.
 function occurrences(text,needle){
  if(!needle)return 0;
  let count=0;
  for(let i=text.indexOf(needle);i>=0;i=text.indexOf(needle,i+1))count++;
  return count
 }
 function project(from,to,pos){
  if(!pos)return null;
  const a=normalized(from),b=normalized(to);
  let first=a.at.indexOf(pos.start),last=a.at.lastIndexOf(pos.end-1);
  if(first<0||last<0)return null;
  while(a.text[first]===' ')first++;
  if(a.text!==b.text){
   const needle=a.text.slice(first,last+1);
   if(!needle||occurrences(a.text,needle)!==occurrences(b.text,needle))return null;
   const prefix=b.text.startsWith(a.text.slice(0,last+1));
   const suffix=b.text.endsWith(a.text.slice(first));
   if(!prefix&&!suffix||prefix&&suffix&&a.text.length!==b.text.length)return null;
   if(!prefix){const delta=b.text.length-a.text.length;first+=delta;last+=delta}
  }
  return {start:b.at[first],end:b.at[last]+1}
 }
 function position(map,m){
  if(!m||m.unlocated)return null;
  const source=plain(map.root)&&originals.get(map.root);
  if(source&&m.anchor){
   const original=index(source);
   const projected=project(original,map,matchPosition(original,m.quote,m.anchor));
   if(projected)return projected
  }
  return matchPosition(map,m.quote,m.anchor)
 }
 function locate(root,m){
  const map=index(root);
  return asRange(map,position(map,m))
 }
 function same(root,m,range){
  const map=index(root),a=position(map,m),b=offsets(map,range);
  return !!(a&&b&&a.start===b.start&&a.end===b.end)
 }
 function context(text,{start,end}){
  return {prefix:text.slice(Math.max(0,start-64),start).replace(/^[\uDC00-\uDFFF]/,''),
          suffix:text.slice(end,end+64).replace(/[\uD800-\uDBFF]$/,'')}
 }
 async function read(root,selection,kind,canonicalRoot){
  if(!selection||selection.rangeCount!==1||selection.isCollapsed)return null;
  let map=index(root),pos=offsets(map,selection.getRangeAt(0));
  if(!pos)return null;
  const range=asRange(map,pos),quote=quoteOf(map,pos);
  if(kind==='html'&&(canonicalRoot||plain(root))){
   const canonical=canonicalRoot||originals.get(root);
   const projected=canonical&&index(canonical);
   if(canonical)originals.set(root,canonical);
   const needle=norm(quote);
   // Plain text can introduce a second copy of a sentence as image alt text.
   // Never bind it to the only matching paragraph in the original.
   if(!projected||occurrences(normalized(map).text,needle)!==occurrences(normalized(projected).text,needle))
    return {quote,range,anchor:null,unlocated:true};
   pos=project(map,projected,pos)||matchPosition(projected,quote,context(map.text,pos));
   if(!pos)return {quote,range,anchor:null,unlocated:true};
   map=projected
  }
  const exact=map.text.slice(pos.start,pos.end);
  const anchor={version:1,kind:'text',exact,...pos,...context(map.text,pos),
   occurrences:occurrences(map.text,exact),documentHash:await digest(map)};
  return {quote,range,anchor,unlocated:false}
 }

 function paint(root,marks,onClick){
  const old=painted.get(root);
  if(!old&&!marks.length)return;
  // Marks can arrive while the reader is already dragging a selection.
  // Rewrapping text nodes should not collapse or reverse that selection.
  const selection=root.ownerDocument.getSelection();
  const active=selection?.rangeCount===1&&!selection.isCollapsed&&selection.getRangeAt(0);
  const selected=active&&offsets(index(root),active);
  const backward=selected&&selection.anchorNode===active.endContainer&&selection.anchorOffset===active.endOffset;
  function restore(){
   if(!selected)return;
   const range=asRange(index(root),selected);
   if(!range)return;
   const a=[range.startContainer,range.startOffset],b=[range.endContainer,range.endOffset];
   selection.setBaseAndExtent(...(backward?[...b,...a]:[...a,...b]))
  }
  if(old){
   root.removeEventListener('click',old.click);
   for(const button of old.buttons)button.remove();
   for(const span of old.spans)span.replaceWith(...span.childNodes);
   for(const host of old.hosts.keys())host.classList.remove('markedPassage');
   for(const parent of old.parents)parent.normalize();
   painted.delete(root)
  }
  if(!marks.length)return restore();
  const map=index(root),spans=[],buttons=[],hosts=new Map(),parents=new Set(),parts=new Map();
  marks.forEach((m,i)=>{
   const pos=position(map,m);
   if(!pos)return;
   let host,lastRun;
   for(const x of map.nodes){
    if(x.end<=pos.start)continue;
    if(x.start>=pos.end)break;
    const start=Math.max(0,pos.start-x.start),end=Math.min(x.node.length,pos.end-x.start);
    if(!x.node.data.slice(start,end).trim())continue;
    if(!parts.has(x.node))parts.set(x.node,[]);
    lastRun={start,end,i};
    parts.get(x.node).push(lastRun);
    host=x.host;
    if(host!==root&&!hosts.has(host))hosts.set(host,m)
   }
   if(!host)return;
   const button=map.doc.createElement('button');
   button.type='button';button.className='mineTool';button.dataset.rcUi='true';
   const idea=m.idea?.trim().replace(/\s+/g,' ')||'';
   button.dataset.label=idea?'我的想法':'我的划线';
   if(idea){button.dataset.preview=idea.slice(0,180);lastRun.ideaEnd=true}
   button.setAttribute('aria-label',button.dataset.label+'，查看标注：'+(idea||m.quote||'').slice(0,100));
   button.onclick=()=>onClick(m);
   buttons.push(button);host.append(button)
  });
  // Split overlapping highlights at their boundaries rather than nesting spans.
  // The latest covering passage takes the click; every mark keeps its own button.
  for(const [node,hits] of parts){
   parents.add(node.parentNode);
   const edges=[...new Set(hits.flatMap(h=>[h.start,h.end]))].sort((a,b)=>a-b);
   for(let i=edges.length-1;i>0;i--){
    const start=edges[i-1],end=edges[i];
    const match=hits.findLast(h=>h.start<=start&&h.end>=end);
    if(!match)continue;
    if(end<node.length)node.splitText(end);
    const part=start?node.splitText(start):node;
    const span=map.doc.createElement('span');
    span.className='mineQuote';span.dataset.mine=match.i;
    // Only the final nonempty run gets a dot, even across inline code or search hits.
    if(hits.some(h=>h.ideaEnd&&h.end===end))span.classList.add('withIdea');
    part.replaceWith(span);span.append(part);spans.push(span)
   }
  }
  for(const host of hosts.keys())host.classList.add('markedPassage');
  function click(e){
   if(e.target.closest('a,img,button')||map.doc.getSelection()?.toString())return;
   const span=e.target.closest('.mineQuote');
   const mark=span&&spans.includes(span)?marks[span.dataset.mine]:hosts.get(e.target.closest('.markedPassage'));
   if(mark)onClick(mark)
  }
  root.addEventListener('click',click);
  painted.set(root,{buttons,spans,hosts,parents,click});
  restore()
 }
 window.SelectionMap={read,prepare,locate,same,paint};
})();
