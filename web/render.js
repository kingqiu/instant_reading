/* Marked supplies only a token tree. No note content is parsed as HTML. */
(() => {
  'use strict';
  const lexer = new window.marked.Marked({gfm: true}, {extensions: [
    {
      name: 'wiki', level: 'inline',
      start: text => text.search(/!?\[\[/),
      tokenizer(text) {
        const m = /^(!?)\[\[([^\[\]\n]+)\]\]/.exec(text);
        if (m) return {type: 'wiki', raw: m[0], embed: !!m[1], text: m[2]};
      }
    }, {
      name: 'highlight', level: 'inline',
      start: text => text.indexOf('=='),
      tokenizer(text) {
        const m = /^==([^\n]+?)==/.exec(text);
        if (m) return {type: 'highlight', raw: m[0], tokens: this.lexer.inlineTokens(m[1])};
      }
    }
  ]});

  const entities = {amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0',
    mdash: '—', ndash: '–', hellip: '…', copy: '©', middot: '·'};
  const decode = s => s.replace(/&(#[xX][a-fA-F0-9]{1,6}|#\d{1,7}|[a-z]+);/g, (match, name) => {
    if (name[0] !== '#') return Object.hasOwn(entities, name) ? entities[name] : match;
    const n = /^#x/i.test(name) ? parseInt(name.slice(2), 16) : Number(name.slice(1));
    return n > 0 && n <= 0x10ffff && !(n >= 0xd800 && n <= 0xdfff) ? String.fromCodePoint(n) : '�';
  });
  function add(root, tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text != null) el.textContent = text;
    root.append(el);
    return el;
  }
  function local(target) {
    return target && !/^(?:[a-z][a-z0-9+.-]*:|\/\/)|[\x00-\x1f\\]/i.test(target);
  }
  function scrollNoteToHeading(container, heading) {
    let key = (heading || '').replace(/^#/, '').trim();
    try { key = decodeURIComponent(key); } catch {}
    if (!key) return false;
    const norm = text => text.normalize('NFC').trim().toLowerCase().replace(/\s+/g, '-');
    const list = Array.from(container.querySelectorAll('[data-note-anchor]'));
    const item = list.find(el => el.dataset.noteAnchor === key)
        || list.find(el => norm(el.dataset.noteAnchor) === norm(key));
    if (!item) return false;
    item.scrollIntoView({block: 'start'});
    return true;
  }
  // Only a failed, same-origin note image gets a retry. Removed notes and
  // external placeholders have no pending timer or durable URL.
  const pendingImages = new WeakMap();
  function retryNoteImages(container, changed) {
    for (const el of container.querySelectorAll('.image-placeholder')) {
      pendingImages.get(el)?.(changed);
    }
  }
  function renderNote(container, markdown, path, {openLink, assetUrl} = {}) {
    const root = document.createDocumentFragment(), ids = new Set();
    let body = String(markdown || '').replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
    const meta = /^---[ \t]*\n([\s\S]*?)^(?:---|\.\.\.)[ \t]*(?:\n|$)/m.exec(body);
    if (meta && meta.index === 0) {
      const box = add(root, 'details', 'frontmatter');
      add(box, 'summary', null, '笔记属性');
      add(box, 'pre', null, meta[1].trimEnd());
      body = body.slice(meta[0].length);
    }
    function anchor(el, title) {
      if (!title) return;
      let key = title, count = 1;
      while (ids.has(key)) key = title + '-' + count++;
      ids.add(key);
      el.dataset.noteAnchor = key;
      el.id = 'note-h-' + key;
    }
    function link(parent, target, label, title) {
      let anchor;
      target = target.trim();
      if (/^https?:\/\//i.test(target)) {
        try {
          const url = new URL(target);
          if (['https:', 'http:'].includes(url.protocol)) {
            anchor = add(parent, 'a', 'external-link');
            anchor.href = url.href;
            anchor.target = '_blank';
            anchor.rel = 'noopener noreferrer';
            anchor.referrerPolicy = 'no-referrer';
          }
        } catch {}
      } else if (local(target)) {
        anchor = add(parent, 'a', 'internal-link');
        // Internal navigation never launches an OS protocol or fetches raw text.
        anchor.href = '#';
        anchor.addEventListener('click', event => {
          event.preventDefault();
          if (target.startsWith('#') && scrollNoteToHeading(container, target)) return;
          openLink?.(target);
        });
      }
      if (!anchor) anchor = add(parent, 'span', 'inactive-link');
      anchor.title = title || target;
      if (Array.isArray(label) && label.length) draw(anchor, label);
      else anchor.textContent = typeof label === 'string' && label || target;
    }
    function image(parent, target, alt, size) {
      const missing = () => {
        const text = local(target) ? '图片不可用' : '未加载外部图片';
        const span = document.createElement('span');
        span.className = 'image-placeholder';
        span.textContent = alt ? text + ' · ' + alt : text;
        return span;
      };
      function source() {
        if (!local(target) || target.startsWith('#')) return;
        try {
          const src = assetUrl?.(target);
          if (src) {
            const u = new URL(src, location.href);
            if (u.origin === location.origin && /^https?:$/.test(u.protocol)) return u.href;
          }
        } catch {}
      }
      const url = source();
      if (!url) { parent.append(missing()); return; }
      const img = add(parent, 'img', 'note-image');
      img.alt = alt;
      img.loading = 'lazy';
      img.decoding = 'async';
      img.referrerPolicy = 'no-referrer';
      if (size) {
        img.width = Math.min(4096, +size[1]);
        if (size[2]) img.height = Math.min(4096, +size[2]);
      }
      let placeholder, delay = 5000;
      img.addEventListener('error', () => {
        if (!placeholder) {
          placeholder = missing();
          img.replaceWith(placeholder);
        }
        const after = Date.now() + delay;
        delay = Math.min(delay * 2, 300000);
        pendingImages.set(placeholder, changed => {
          if (!changed && Date.now() < after) return;
          const next = source();
          if (!next) return;
          pendingImages.delete(placeholder);
          img.loading = 'eager'; // A detached lazy image cannot enter the viewport.
          img.src = next;
        });
      });
      img.addEventListener('load', () => {
        if (!placeholder || !container.contains(placeholder)) return;
        const box = placeholder.closest('#scrollPage');
        const above = box && placeholder.getBoundingClientRect().bottom < box.getBoundingClientRect().top;
        const height = above && box.scrollHeight;
        placeholder.replaceWith(img);
        if (height) box.scrollTop += box.scrollHeight - height;
        placeholder = null;
      });
      img.src = url;
    }
    function wiki(parent, t) {
      const [dest, ...rest] = t.text.split('|');
      const target = dest.trim(), alias = rest.join('|').trim();
      const name = target.split('/').pop().replace(/\.md$/i, '');
      if (t.embed && /\.(?:avif|bmp|gif|jpe?g|png|svg|webp)(?:[?#].*)?$/i.test(target)) {
        const size = /^(\d{1,4})(?:x(\d{1,4}))?$/.exec(alias);
        image(parent, target, size ? name : alias || name, size);
      } else link(parent, target, alias || name);
    }
    function row(group, cells, type) {
      const tr = add(group, 'tr');
      for (const cell of cells) {
        const td = add(tr, type);
        if (cell.align) td.setAttribute('align', cell.align);
        draw(td, cell.tokens);
      }
    }
    function draw(parent, tokens) {
      for (const t of tokens || []) {
        switch (t.type) {
          case 'space': break;
          case 'text':
            if (t.tokens) draw(parent, t.tokens);
            else parent.append(decode(t.text));
            break;
          case 'html': case 'escape': parent.append(t.text || t.raw); break;
          case 'heading': {
            const h = add(parent, 'h' + t.depth);
            draw(h, t.tokens);
            anchor(h, h.textContent.trim());
            break;
          }
          case 'paragraph': {
            const p = add(parent, 'p');
            draw(p, t.tokens);
            const text = p.lastChild;
            if (text?.nodeType === Node.TEXT_NODE) {
              const ref = /(?:^|\s)(\^[a-z0-9-]+)$/i.exec(text.data);
              if (ref) {
                text.data = text.data.slice(0, ref.index);
                anchor(p, ref[1]);
              }
            }
            break;
          }
          case 'hr': case 'br': add(parent, t.type); break;
          case 'codespan': add(parent, 'code', null, t.text); break;
          case 'code': {
            const pre = add(parent, 'pre');
            if (t.lang) pre.dataset.language = t.lang.split(/\s/)[0];
            add(pre, 'code', null, t.text);
            break;
          }
          case 'list': {
            const list = add(parent, t.ordered ? 'ol' : 'ul');
            if (t.ordered) list.start = t.start;
            for (const item of t.items) draw(add(list, 'li', item.task ? 'task-list-item' : ''), item.tokens);
            break;
          }
          case 'checkbox': {
            const input = add(parent, 'input');
            input.type = 'checkbox';
            input.disabled = true;
            input.checked = t.checked;
            parent.append(' ');
            break;
          }
          case 'blockquote': case 'strong': case 'em': case 'del':
            draw(add(parent, t.type), t.tokens);
            break;
          case 'highlight': draw(add(parent, 'mark'), t.tokens); break;
          case 'table': {
            const table = add(add(parent, 'div', 'table-scroll'), 'table');
            row(add(table, 'thead'), t.header, 'th');
            const tbody = add(table, 'tbody');
            for (const cells of t.rows) row(tbody, cells, 'td');
            break;
          }
          case 'wiki': wiki(parent, t); break;
          case 'link': link(parent, decode(t.href), t.tokens, t.title); break;
          case 'image': image(parent, decode(t.href), decode(t.text)); break;
          default: parent.append(t.raw || '');
        }
      }
    }
    try {
      draw(root, lexer.lexer(body));
      // No extra text nodes or wrappers. Selections and the parallel reader
      // rely on the original top-level paragraphs and their exact text.
      for (const p of root.children) {
        if (p.tagName !== 'P' || p.textContent.trim() || p.childElementCount !== 1 ||
            !p.querySelector(':scope > img.note-image, :scope > a > img.note-image:only-child')) continue;
        p.classList.add('reading-plate');
        const next = p.nextElementSibling;
        if (!next || next.tagName !== 'P' || next.querySelector('img,br')) continue;
        const label = next.textContent.trim();
        if (label && label.length <= 120 && (/^(?:图\s*[一二三四五六七八九十百〇\d]+|图[说注示][:：]|fig(?:ure)?\.?\s*\d+)/i.test(label) ||
            (next.childElementCount === 1 && next.firstElementChild.tagName === 'EM' &&
             next.firstElementChild.textContent.trim() === label))) next.classList.add('reading-caption');
      }
    } catch {
      root.replaceChildren();
      add(root, 'pre', 'render-fallback', markdown);
    }
    container.replaceChildren(root);
  }
  window.renderNote = renderNote;
  window.retryNoteImages = retryNoteImages;
  window.scrollNoteToHeading = scrollNoteToHeading;
})();
