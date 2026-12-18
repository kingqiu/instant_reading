// Parent-owned controls for the sandboxed, script-free minutes preview.
window.MinutesPeople = function MinutesPeople(doc, model, changed) {
  const groups = ['参会', '会中称呼', '提及'];
  const pending = /^(?:待认领|待补姓名(?:（会中(?:自领|交办)）)?)$/;
  const owners = action => action.owner.split('、').map(s => s.trim());
  const original = model.actions.map(a => owners(a).find(n => pending.test(n)));
  const lists = [], fields = [];
  let dialog;

  function element(host, tag, cls, text) {
    const el = doc.createElement(tag);
    el.className = 'qmp-' + cls;
    if (text !== undefined) el.textContent = text;
    host.append(el);
    return el;
  }
  function button(host, cls, text, click) {
    const el = element(host, 'button', cls, text);
    el.type = 'button';
    el.addEventListener('click', click);
    return el;
  }
  const style = element(doc.head, 'style', 'styles', `
    .qmp-list,.qmp-dialog{font:14px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft Yahei",sans-serif;color:#1b2824;text-align:left}
    .qmp-list button,.qmp-dialog button,.qmp-owner,.qmp-status{cursor:pointer;box-sizing:border-box;font:inherit;color:inherit;border:1px solid #cddad4;border-radius:7px;background:white;padding:5px 10px}
    .qmp-list button:hover,.qmp-dialog button:hover,.qmp-owner:hover,.qmp-status:hover,.qmp-choice:hover{border-color:#74a590;background:#f2f8f5;color:#13533f}
    .qmp-list :focus-visible,.qmp-dialog :focus-visible,.qmp-owner:focus-visible,.qmp-status:focus-visible{outline:2px solid #17614e;outline-offset:2px}
    .qmp-row{display:grid;grid-template-columns:4.5em minmax(0,1fr);gap:8px;align-items:baseline;margin-block:6px}
    .qmp-tags,.qmp-chips,.qmp-controls{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
    .qmp-chip{display:inline-flex;align-items:center;max-width:100%;gap:3px;border-radius:6px;padding-left:9px;background:#eff4f1;overflow-wrap:anywhere}
    .qmp-list .qmp-remove{background:transparent;font-size:17px;color:#5b7067;border:none;padding:1px 7px}
    .qmp-list .qmp-remove:hover{color:#923d22}
    .qmp-list .qmp-add{padding:3px 9px;color:#17614e;border-style:dashed}
    .qmp-owner,.qmp-status{display:flex;align-items:center;justify-content:space-between;width:100%;min-width:0;gap:6px;white-space:normal;text-align:left;overflow-wrap:anywhere;padding:6px 8px;font-size:14px;line-height:1.45;color:#1b2824}
    .qmp-owner:after,.qmp-status:after{content:"";flex:none;width:5px;height:5px;border:solid #68776f;border-width:0 1.5px 1.5px 0;transform:translateY(-1px) rotate(45deg)}
    .qmp-status{font-size:13px;color:#805519}
    .qmp-status[data-state="已明确"]{color:#17614e;background:#eef7f1}
    .qmp-dialog{margin:auto;padding:0;width:min(420px,calc(100vw - 28px));max-height:calc(100dvh - 28px);border:1px solid #dce6e1;border-radius:14px;background:white;box-shadow:0 8px 42px #16291e26;color-scheme:light}
    .qmp-dialog[open]{display:flex;flex-direction:column}
    .qmp-dialog::backdrop{background:#10281f47}
    .qmp-title{padding:17px 20px 0;font-size:18px;font-weight:650}
    .qmp-body{overflow:auto;overscroll-behavior:contain;padding:6px 20px 16px;overflow-wrap:anywhere}
    .qmp-hint,.qmp-label,.qmp-field{display:block;font-size:13px;color:#53665e}
    .qmp-label,.qmp-field{margin:13px 0 5px}
    .qmp-choice,.qmp-check{display:inline-flex;align-items:center;gap:6px;margin:0;border:1px solid #dbe3df;border-radius:7px;padding:6px 9px;cursor:pointer;max-width:100%}
    .qmp-choice:has(:checked){color:#13533f;background:#e3f0e9;border-color:#8dbba8}
    .qmp-check{padding:0;border:none;margin-top:15px}
    .qmp-dialog input[type=checkbox]{accent-color:#17614e;margin:0;flex:none;width:15px;height:15px}
    .qmp-name,.qmp-missing{box-sizing:border-box;width:100%;margin-top:5px;border:1px solid #bccdc5;border-radius:7px;padding:8px 10px;background:white;color:#1b2824;font:inherit}
    .qmp-controls{justify-content:flex-end;border-top:1px solid #e0e5e2;padding:12px 20px;gap:9px}
    .qmp-dialog .qmp-confirm{background:#17614e;border-color:#17614e;color:white}
    .qmp-dialog .qmp-confirm:hover{background:#104837}
    .qmp-dialog button{padding:7px 15px}
    .qmp-dialog button:disabled{opacity:.48;cursor:default}
    .qmp-dialog [hidden]{display:none}
    .qmp-warning{font-size:13px;color:#8c3d1e}
    .qmp-warning:not(:empty){margin-top:6px}
  `);

  function close() {
    if (dialog) {
      dialog.close();
      dialog.remove();
      dialog = null;
    }
  }

  function picker(title, hint, setup) {
    close();
    dialog = element(doc.body, 'dialog', 'dialog');
    dialog.setAttribute('aria-label', title);
    element(dialog, 'div', 'title', title);
    const body = element(dialog, 'div', 'body');
    element(body, 'div', 'hint', hint);
    const footer = element(dialog, 'div', 'controls');
    button(footer, 'cancel', '取消', close);
    const confirm = button(footer, 'confirm', '确定', () => {
      const dirty = commit();
      if (dirty === undefined) return; // Keep validation errors visible.
      close();
      if (dirty) {
        refresh();
        changed();
      }
    });
    const commit = setup(body, confirm);
    dialog.addEventListener('cancel', e => { e.preventDefault(); close(); });
    dialog.addEventListener('keydown', e => {
      e.stopPropagation();
      if (e.key === 'Escape' && !e.isComposing) { e.preventDefault(); close(); }
    });
    dialog.showModal();
  }

  // Only offer an identity once, even when it is also an action contact.
  function choices(body, sections, selected, update) {
    const seen = new Set();
    for (const [title, values] of sections) {
      let chips;
      for (const name of values) {
        if (seen.has(name)) continue;
        seen.add(name);
        if (!chips) {
          element(body, 'div', 'label', title);
          chips = element(body, 'div', 'chips');
          chips.setAttribute('role', 'group');
          chips.setAttribute('aria-label', title);
        }
        const label = element(chips, 'label', 'choice');
        const box = element(label, 'input', 'option');
        box.type = 'checkbox';
        box.value = name;
        box.checked = selected.has(name);
        label.append(name);
        box.addEventListener('change', () => {
          if (box.checked) selected.add(name);
          else selected.delete(name);
          update();
        });
      }
    }
  }

  function add(group) {
    const others = groups.filter(g => g !== group).map(g => [g, model.people[g]]);
    picker('添加到「' + group + '」', '可多选，已在其他分组的人员会移到这里。', (body, confirm) => {
      const selected = new Set();
      choices(body, others, selected, update);
      const field = element(body, 'label', 'field', '手动添加');
      const input = element(field, 'input', 'name');
      input.placeholder = '姓名或称呼，多人用顿号分隔';
      input.autocomplete = 'off';
      const warning = element(body, 'div', 'warning');
      warning.setAttribute('role', 'alert');
      const names = () => [...new Set([...selected, ...input.value.split(/[、,，;；]/).map(n => n.trim()).filter(Boolean)])];
      function update() {
        warning.textContent = '';
        confirm.disabled = !names().length;
      }
      input.addEventListener('input', update);
      input.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); confirm.click(); }
      });
      update();
      return () => {
        const people = model.people;
        const additions = names().filter(n => !people[group].includes(n));
        if (!additions.length) {
          warning.textContent = '所选人员已在本组。';
          return;
        }
        if (additions.some(n => Array.from(n).length > 64 || /[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff<>\\|\[\]]/u.test(n) ||
            pending.test(n) || /^(?:已明确|部分认领|会中自领|会中交办|待定|待确认)$/.test(n))) {
          warning.textContent = '请填写姓名或称呼，每个不超过 64 个字，不能包含标记或认领状态。';
          return;
        }
        for (const [g] of others) people[g] = people[g].filter(n => !additions.includes(n));
        people[group].push(...additions);
        return true;
      };
    });
  }

  function drawRoster(list) {
    list.replaceChildren();
    const warning = element(list, 'div', 'warning');
    warning.setAttribute('role', 'alert');
    for (const group of groups) {
      const row = element(list, 'div', 'row');
      element(row, 'span', 'group', group);
      const tags = element(row, 'div', 'tags');
      for (const name of model.people[group]) {
        const chip = element(tags, 'span', 'chip', name);
        const remove = button(chip, 'remove', '×', () => {
          const action = model.actions.find(a => owners(a).includes(name));
          if (action) {
            warning.textContent = name + '仍负责「' + action.task + '」，请先调整负责人。';
            return;
          }
          model.people[group] = model.people[group].filter(n => n !== name);
          refresh();
          changed();
        });
        remove.dataset.person = name;
        remove.setAttribute('aria-label', '移除' + name);
      }
      const addButton = button(tags, 'add', '＋ 添加', () => add(group));
      addButton.dataset.group = group;
      addButton.setAttribute('aria-label', '添加' + group + '人员');
    }
  }

  function assign(index) {
    const action = model.actions[index];
    picker('选择认领人', action.task, body => {
      const current = owners(action);
      const selected = new Set(current.filter(n => !pending.test(n)));
      const sections = groups.map(g => [g, model.people[g]]);
      sections.push(['其他负责人', model.actionPeople], ['团队', model.teams]);
      choices(body, sections, selected, update);
      const label = element(body, 'label', 'check');
      const partial = element(label, 'input', 'partial');
      partial.type = 'checkbox';
      partial.checked = action.status === '部分认领';
      label.append('还有其他负责人待补（部分认领）');
      const field = element(body, 'label', 'field', '待补信息');
      const missing = element(field, 'select', 'missing');
      const options = new Set(['待认领', '待补姓名']);
      if (original[index]) options.add(original[index]);
      for (const name of options) element(missing, 'option', 'reason', name).value = name;
      missing.value = current.find(n => pending.test(n)) || '待认领';
      function update() {
        label.hidden = !selected.size;
        field.hidden = !!selected.size && !partial.checked;
      }
      partial.addEventListener('change', update);
      update();
      return () => {
        const names = [...selected];
        if (!names.length || partial.checked) names.push(missing.value);
        const status = selected.size ? (partial.checked ? '部分认领' : '已明确')
          : (missing.value === '待认领' ? '待认领' : '待补姓名');
        const owner = names.join('、');
        if (owner === action.owner && status === action.status) return false;
        Object.assign(action, { owner, status });
        return true;
      };
    });
  }

  function drawField({ el, index, asStatus }) {
    const action = model.actions[index];
    el.textContent = asStatus ? action.status : action.owner;
    el.dataset.state = action.status;
    el.dataset.action = action.id;
    el.setAttribute('aria-label', (asStatus ? '认领状态' : '负责人') + ' · ' + action.id + ' · ' + el.textContent);
    el.title = '选择认领人，可多选';
  }

  function owner(host, index, asStatus = false) {
    const el = button(host, asStatus ? 'status' : 'owner', '', () => assign(index));
    el.setAttribute('aria-haspopup', 'dialog');
    const field = { el, index, asStatus };
    fields.push(field);
    drawField(field);
  }
  function roster(host) {
    const list = element(host, 'div', 'list');
    lists.push(list);
    drawRoster(list);
  }
  function refresh() {
    close();
    lists.forEach(drawRoster);
    fields.forEach(drawField);
  }
  function destroy() {
    close();
    style.remove();
    for (const list of lists.splice(0)) list.remove();
    for (const { el } of fields.splice(0)) el.remove();
  }
  return { roster, owner, refresh, destroy };
};
