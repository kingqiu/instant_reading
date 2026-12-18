"""Regenerate only trusted, matching meeting pairs using the existing local renderer."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parent),
                str(Path.home()/'.agents/skills/meeting-minutes/scripts')]
import minutes_actions
import render_overview as renderer


_CITE = re.compile(r'\[(?:\d+:\d\d|P\d+)\]\s*<!--\s*cite:.*?-->')
_PROTECTED = re.compile(r'<!--.*?-->|\[[^\]]*\]\([^)]+\)|```.*?```', re.S)
_COMPACT_SECTIONS = {'关键决策': 'decisions', '风险与应对': 'risks', '待确认': 'questions',
                     '议题详情': 'topics', '补充说明': 'topics', '方法与经验': 'methods'}
_STATUS = ('已拍板', '待核实', '拟试跑', '已否决')
_BAD = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff<>\\\[\]|`]|\*\*|^([#>]|\d+\. |[-*+] )')


def slots(lines, compact=False):
    """Only plain text may change. Locate it afresh on the server, never trust client offsets."""
    section = None
    legacy_rank = False
    fence = False
    lesson_context = False
    result = []

    def add(left, right, kind='text'):
        fragment = line[left:right]
        if kind == 'text' and fragment.count('**') >= 2:
            labels = list(re.finditer(r'\*\*[^*]+?\*\*', fragment))
            if labels:
                cursor = left
                for label in labels:
                    if line[cursor:left+label.start()].strip() not in ('', '-', '>'):
                        add(cursor, left+label.start())
                    cursor = left+label.end()
                add(cursor, right)
                return
        if kind == 'text':
            # Keep bold source labels, markdown punctuation and citations on the original line.
            prefix = re.match(r'^\s*(?:[-+>] )?', fragment)
            left += prefix.end()
            mark = _CITE.search(line, left, right)
            if mark:
                right = mark.start()
            if compact:
                link = line.find('<!--', left, right)
                if link >= 0:
                    right = link
        part = line[left:right]
        value = part.strip()
        if not value or (kind == 'text' and (_BAD.search(value) or value.isdigit())):
            return
        begin = left + len(part) - len(part.lstrip())
        result.append((n, begin, begin+len(value), dict(section=section, kind=kind, value=value)))

    for n, raw in enumerate(lines):
        line = raw.rstrip('\r\n')
        if line.startswith(('```', '~~~')):
            fence = not fence
            continue
        if fence or not line.strip():
            continue
        if line.startswith('# '):
            section = 'intro'
            add(2, len(line), 'title')
            continue
        if line.startswith('## '):
            section = (_COMPACT_SECTIONS if compact else renderer.ID_MAP).get(line[3:].strip())
            legacy_rank = False
            continue
        if section == 'methods':
            # Only permit the authored prose; never put a citation, source link or
            # practice status into the client-editable list.
            if line.startswith("### "):
                add(4, len(line), 'lessonTitle')
            elif line.startswith("**判断依据** "):
                add(len("**判断依据** "), len(line), 'lessonWhy')
            elif line.startswith("**") and "** · " in line:
                lesson_context = True
            elif lesson_context:
                add(0, len(line), 'lessonCase')
                lesson_context = False
            else:
                step = re.match(r'^[1-3]\. ', line)
                if step:
                    add(step.end(), len(line), 'lessonStep')
            continue
        if line.startswith('### ') and section == 'open-questions':
            legacy_rank = bool(re.fullmatch(r'### 优先(?:推进的\s*\d+\s*项)?待办', line))
        if section in (None, 'follow-ups', 'evidence', 'changes') or line.startswith('#'):
            continue
        if compact and section == 'intro' and not _CITE.search(line):
            continue  # Roster and time are derived from the YAML, never editable as free text.
        if compact and section == 'risks' and not line.startswith('|'):
            continue
        if section == 'decisions':
            m = re.match(r'^- \*\*\[([^\]]+)\]\s*(.+?)\*\*\s*(.*)', line)
            if m and m[1] in _STATUS:
                add(*m.span(1), 'status')
                add(*m.span(2), 'decision')
                add(*m.span(3))
        elif line.startswith('|'):
            if ((n+1 < len(lines) and re.match(r'\|\s*:?-{2,}', lines[n+1]))
                    or re.match(r'\|\s*:?-{2,}', line)):
                continue
            bars = [m.start() for m in re.finditer(r'(?<!\\)\|', line)]
            for i, (a, b) in enumerate(zip(bars, bars[1:])):
                if (section == 'priorities' or legacy_rank) and i != len(bars)-2:
                    continue
                if not compact and section == 'risks' and i == 0:
                    continue
                if compact and section == 'topics' and i == 0:
                    number = re.match(r'\s*\d+ ', line[a+1:b])
                    if number:
                        a += number.end()
                add(a+1, b)
        else:
            add(0, len(line))
    return result


def edit(source, original, requested, fields):
    edits = requested.get('fields')
    if not isinstance(edits, list) or len(edits) != len(fields):
        raise ValueError('正文结构已发生变化，请重新读取。')
    lines = source.splitlines(keepends=True)
    updated = []
    if original['people'] != requested.get('people'):
        updated.append('人员名单')
    if original['actions'] != requested.get('actions'):
        updated.append('行动项')
    # Apply from right to left so replacements never shift later field locations.
    for (n, a, b, field), item in reversed(list(zip(fields, edits))):
        if not isinstance(item, dict) or not isinstance(item.get('value'), str):
            raise ValueError('编辑内容须为纯文本。')
        value = item['value'].strip()
        if field['value'] == value:
            continue
        if not value or len(value) > 1000 or _BAD.search(value):
            raise ValueError('请输入非空单行文字，避免添加表格分隔符、链接或格式标记。')
        if field['kind'] == 'status' and value not in _STATUS:
            raise ValueError('请选择纪要中的决策状态。')
        if field['kind'] == 'lessonTitle' and value.endswith('。'):
            raise ValueError('方法标题末尾请去掉句号。')
        if field['kind'] == 'title':
            if original['date'] and not value.startswith(original['date'][5:]+' '):
                raise ValueError('请保留会议标题开头的月日。')
            pos = next(i for i in range(n) if lines[i].startswith('title:'))
            lines[pos] = 'title: '+json.dumps(value, ensure_ascii=False)+lines[pos][len(lines[pos].rstrip('\r\n')):]
        lines[n] = lines[n][:a]+value+lines[n][b:]
        if '正文' not in updated:
            updated.append('正文')
    changed = minutes_actions.apply(''.join(lines), requested)
    if changed != source and updated:
        # Keep the audit note compact and idempotent. Never change or duplicate the source references.
        marker = '## 原始资料与口径' if original.get('compact') else '### 来源与会议信息'
        label = '- 会后编辑已更新'
        result = changed.splitlines(keepends=True)
        index = next((i for i,l in enumerate(result) if l.rstrip() == marker), None)
        if index is not None:
            eol = '\r\n' if '\r\n' in changed else '\n'
            pos = next((i for i in range(index+1, len(result)) if result[i].startswith(label)), None)
            if pos is not None:
                updated = [s for s in ('人员名单', '行动项', '正文') if s in updated or s in result[pos]]
            else:
                pos = index+1
                if original.get('compact'):
                    pos = next(i+1 for i in range(pos, len(result)) if result[i].startswith('- '))
                else:
                    while pos < len(result) and not result[pos].strip():
                        pos += 1
                result.insert(pos, '')
            result[pos] = label+'、'.join(updated)+'。溯源对应原始讨论，修订内容以本版为准。'+eol
            changed = ''.join(result)
    if _PROTECTED.findall(changed) != _PROTECTED.findall(source) or _CITE.findall(changed) != _CITE.findall(source):
        raise ValueError('原始溯源或流程图发生变化，已停止保存。')
    minutes_actions.extract(changed)
    return changed


def legacy_v3(page):
    # Match the pre-3.3 renderer's stylesheet and duration label exactly. Never import CSS from a note.
    page = re.sub(r'@media screen and \(min-width: 691px\), print \{\n  #priorities .*?\n#changes a \{[^\n]+\}\n',
                  '', page, count=1, flags=re.S)
    return (page.replace('scroll-margin-top: 104px; overflow-wrap:', 'scroll-margin-top: 66px; overflow-wrap:', 1)
                .replace('.full-section { scroll-margin-top: 154px;', '.full-section { scroll-margin-top: 104px;', 1)
                .replace('<dt>录音时长</dt>', '<dt>会议时长</dt>', 1))


def discussion(page):
    # Some internal discussions have distinct, intentional labels. Retain them on every save.
    for old, new in (
        (' · 会议纪要</title>', ' · 内部讨论记录</title>'),
        ('<span>会议纪要</span>', '<span>内部讨论记录</span>'),
        ('aria-label="会议信息"', 'aria-label="讨论信息"'),
        ('<dt>会议日期</dt>', '<dt>讨论日期</dt>'),
        ('<dt>会议时间</dt>', '<dt>讨论时间</dt>'),
        ('<dt>参会及提及人员</dt>', '<dt>参与及提及人员</dt>'),
        ('<dt>参与及提及人员</dt><dd>参会（', '<dt>参与及提及人员</dt><dd>参与讨论（'),
    ):
        page = page.replace(old, new, 1)
    return page


def run(request):
    source = request['source']
    original = minutes_actions.extract(source)
    fields = slots(source.splitlines(keepends=True), original.get('compact', False))
    with tempfile.TemporaryDirectory(prefix='qingyue-minutes-') as folder:
        md = Path(folder)/Path(request['name']).name
        md.write_bytes(source.encode())
        before = renderer.render(md, structure_only=True)
        variant = next((adapt for adapt in (lambda page: page, discussion, legacy_v3)
                        if hashlib.sha256(adapt(before).encode()).hexdigest() == request['expected']), None)
        if variant is None:
            return dict(code=409, error='这两份纪要的内容或模板版本不一致。为避免覆盖已有更改，已保留原件。')
        if 'model' not in request:
            original['fields'] = [item[-1] for item in fields]
            return dict(model=original)
        changed = edit(source, original, request['model'], fields)
        md.write_bytes(changed.encode())
        return dict(md=changed, html=variant(renderer.render(md, structure_only=True)))


if __name__ == '__main__':
    try:
        out = run(json.load(sys.stdin))
    except ValueError as error:
        out = dict(error=str(error)[:240])
    except (KeyError, IndexError, AttributeError, TypeError, StopIteration):
        out = dict(error='无法核对纪要格式，请检查标题、人员和行动项。')
    print(json.dumps(out, ensure_ascii=False))
