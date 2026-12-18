"""Edit only the writable cells of a V3, V3.3, V3.5 or V3.6 meeting pair's Markdown source."""

import json
import re
from datetime import datetime

import yaml


_GROUPS = ("参会", "会中称呼", "提及")
_BOARD = ("事项", "负责人", "截止时间", "认领状态", "溯源")
_ACTIONS = ("优先级", "事项及交付物", "负责人", "截止时间", "认领状态")
_CITE = re.compile(r"\s+\[(?:\d+:\d\d|P\d+)\]\s*<!--\s*cite:.*?-->\s*$")
_STATS = re.compile(r"共 \d+ 项　7 天内到期(?: \d+ 项| ?待确认)　待补姓名或认领 \d+ 项")
_START = re.compile(r"^((?:\d{4}-)?\d\d-\d\d 启动，完成日)\s*")
_RANK = ("顺序", "待办", "负责人", "截止时间", "交付物")
_UNKNOWN = re.compile(r"待补姓名(?:（会中(?:自领|交办)）)?|待认领")
_TAG = re.compile(r"\s+<!-- action: (A[0-9]{2,}) -->$")
_SPLIT = re.compile(r"(?<!\\)\|")
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff<>\\\[\]]")


def _names(values, label):
    if not isinstance(values, list):
        raise ValueError(f"{label}须填写姓名列表。")
    names = []
    for value in values:
        if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 64
                or value.strip() in ("—", "会中自领", "会中交办", "已明确", "部分认领", "待定", "待确认")
                or _UNSAFE.search(value) or "、" in value or "|" in value or _UNKNOWN.fullmatch(value.strip())):
            raise ValueError(f"{label}中有无效的姓名或团队名。")
        names.append(value.strip())
    if len(set(names)) != len(names):
        raise ValueError(f"{label}中有重复姓名。")
    return names


def _people(groups):
    if not isinstance(groups, dict) or set(groups) - set(_GROUPS):
        raise ValueError("请按参会、会中称呼和提及分组。")
    people = {key: _names(groups.get(key, []), key) for key in _GROUPS}
    names = [name for group in people.values() for name in group]
    if len(names) != len(set(names)):
        raise ValueError("同一人只能放在一个人员分组中。")
    return people


def _headings(lines, start):
    fence = ""
    for n in range(start, len(lines)):
        line = lines[n].strip()
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token.startswith(fence) and not marker[2].strip():
                fence = ""
        elif not fence and line.startswith(("## ", "### ")):
            yield n, line


def _table(lines, start, end, headers):
    rows = []
    for n in range(start, end):
        line = lines[n].strip()
        if not line or (not rows and not line.startswith(("|", "~~~", "```"))):
            continue
        if not line.startswith("|") or not line.endswith("|"):
            raise ValueError("请先核对行动项或优先待办的表格结构。")
        values = tuple(s.strip().replace(r"\|", "|") for s in _SPLIT.split(line)[1:-1])
        rows.append((n, values))
    if (len(rows) < 2 or rows[0][1] not in headers
            or any(len(row) != len(rows[0][1]) for _, row in rows)
            or not all(re.fullmatch(r":?-{3,}:?", s) for s in rows[1][1])):
        raise ValueError("行动项或优先待办的列格式不符合纪要模板。")
    return rows[2:]


def _task(text, revised):
    tag = _TAG.search(text)
    task = text[:tag.start()] if tag else text
    if not task or "<!--" in task or bool(tag) != revised:
        raise ValueError("行动项或优先待办缺少正确的事项名称或编号。")
    return task, tag[1] if tag else None


def _compact_board(lines, headings):
    boards = [n for n, title in headings if title == "## 行动项"]
    if len(boards) > 1:
        raise ValueError("行动项章节重复。")
    if not boards:
        return [], {}
    start = boards[0]
    stop = next((n for n, _ in headings if n > start), len(lines))
    actions, board = [], {}
    for n, cells in _table(lines, start+1, stop, [_ACTIONS]):
        priority, title, owner, due, status = cells
        mark = _CITE.search(title)
        if not mark or priority not in ("P0", "P1", "P2") or not all(cells):
            raise ValueError("行动项优先级、溯源或字段不完整。")
        task, code = _task(title[:mark.start()], True)
        if code in board:
            raise ValueError("行动项编号重复。")
        board[code] = (n, cells)
        # The editor keeps an unambiguous representation of missing names and
        # assignments. Only the visible Markdown table uses the shorter wording.
        if status == "待补姓名" and owner in ("会中自领", "会中交办"):
            owner = f"待补姓名（{owner}）"
        elif status in ("待认领", "待补姓名") and owner == "—":
            owner = status
        actions.append(dict(id=code, task=task, owner=owner, due=due, status=status))
    return actions, board


def _read(source):
    if not isinstance(source, str):
        raise ValueError("请提供 Markdown 原文。")
    lines = source.splitlines(keepends=True)
    end = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), None)
    if not end or lines[0].lstrip("\ufeff").strip() != "---":
        raise ValueError("找不到纪要文件头。")
    try:
        meta = yaml.safe_load("".join(lines[1:end]))
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise ValueError("纪要文件头格式有误。") from exc
    if (not isinstance(meta, dict) or meta.get("format_version") != 3
            or ("minutes_revision" in meta and meta["minutes_revision"] not in ("3.3", "3.5", "3.6"))
            or meta.get("preview")):
        raise ValueError("只支持 V3、V3.3、V3.5 和 V3.6 正式格式的会议纪要。")
    revised = meta.get("minutes_revision") == "3.3"
    people = _people(meta.get("people"))
    teams = _names(meta.get("action_teams", []), "团队")
    external = _names(meta.get("action_people", []), "候选负责人")
    date = str(meta.get("date") or "")
    if date and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        raise ValueError("会议日期须为 YYYY-MM-DD。")

    headings = list(_headings(lines, end + 1))
    if meta.get("minutes_revision") in ("3.5", "3.6"):
        actions, board = _compact_board(lines, headings)
        model = dict(people=people, teams=teams, actionPeople=external, date=date,
                     actions=actions, ranked=[], compact=True)
        return model, lines, end, board, {}
    boards = [i for i, title in headings if title == "## 行动项看板"]
    ranks = []
    section_title = None
    for n, heading in headings:
        if heading.startswith("## "):
            section_title = heading
        if revised and heading == "## 优先待办":
            ranks.append(n)
        elif (not revised and section_title == "## 未决问题与待确认项"
              and re.fullmatch(r"### 优先(?:推进的\s*\d+\s*项)?待办", heading)):
            ranks.append(n)
    if len(boards) != 1 or len(ranks) > 1 or (revised and not ranks):
        raise ValueError("行动项看板或优先待办章节缺失或重复。")

    def section(start, headers):
        stop = next((n for n, _ in headings if n > start), len(lines))
        return _table(lines, start + 1, stop, headers)

    actions, board, ranked = [], {}, {}
    for n, cells in section(boards[0], [_BOARD]):
        title, owner, due, status, _ = cells
        if re.match(r"P[012] · ", title) and not any(cells[1:]):
            continue
        task, code = _task(title, revised)
        code = code or f"A{len(actions) + 1:02d}"
        if code in board or not all(cells):
            raise ValueError("行动项编号重复或字段不完整。")
        board[code] = (n, cells)
        actions.append(dict(id=code, task=task, owner=owner, due=due, status=status))

    if ranks:
        headers = [_RANK] if revised else [_RANK, ("优先级", *_RANK[1:]), ("顺序", "待办", "交付物")]
        for n, cells in section(ranks[0], headers):
            task, code = _task(cells[1], revised)
            matches = [a for a in actions if a["task"] == task and (not revised or a["id"] == code)]
            if len(matches) != 1 or matches[0]["id"] in ranked:
                raise ValueError(f"优先待办「{task}」无法唯一对应看板，请核对名称及编号。")
            code = matches[0]["id"]
            if len(cells) == 5 and cells[2:4] != board[code][1][1:3]:
                raise ValueError(f"优先待办「{task}」与看板的负责人或截止时间不一致。")
            ranked[code] = (n, cells)
    model = dict(people=people, teams=teams, actionPeople=external, date=date,
                 actions=actions, ranked=list(ranked))
    return model, lines, end, board, ranked


def extract(source: str) -> dict:
    return _read(source)[0]


def _owner(raw, original, candidates):
    if not isinstance(raw, str):
        raise ValueError("请从名单选择负责人。")
    names = [name.strip() for name in raw.split("、")]
    if not all(names) or len(set(names)) != len(names):
        raise ValueError("负责人为空或重复。")
    missing = []
    for name in names:
        if _UNKNOWN.fullmatch(name):
            if name not in ("待补姓名", "待认领") and name not in original.split("、"):
                raise ValueError("会中自领或交办仅能保留原文记录。")
            missing.append(name)
        elif name not in candidates:
            raise ValueError(f"负责人「{name}」不在名单中，请先添加人员或重新分配。")
    if len(missing) > 1:
        raise ValueError("每项只能保留一个待认领或待补姓名标记。")
    if not missing:
        status = "已明确"
    elif len(names) > 1:
        status = "部分认领"
    else:
        status = "待认领" if names[0] == "待认领" else "待补姓名"
    return "、".join(names), status


def _deadline(due):
    if due == "待定":
        return due
    if not isinstance(due, str) or not re.fullmatch(r"(?:[0-9]{4}-)?[0-9]{2}-[0-9]{2}(?: [0-9]{2}:[0-9]{2})?", due):
        raise ValueError("请选择截止日期或待定。")
    try:
        datetime.fromisoformat("2000-" + due if len(due.split()[0]) == 5 else due)
    except ValueError as exc:
        raise ValueError("请选择有效的截止日期。") from exc
    return due


def _write_cells(lines, row, offset, values):
    n, cells = row
    parts = _SPLIT.split(lines[n])
    for i, value in enumerate(values, offset):
        old = cells[i]
        if i == offset:
            tag = _TAG.search(_CITE.sub("", old))
            if tag:
                value += old[tag.start():]
        if old != value:
            raw = parts[i + 1]
            parts[i + 1] = raw.replace(raw.strip(), value.replace("|", r"\|"), 1)
    lines[n] = "|".join(parts)


def _completion(value):
    return _START.sub("", value).removesuffix(" 开测前")


def _compact_deadline(due, original, meeting):
    if not isinstance(due, str):
        raise ValueError("请核对截止时间。")
    date = _completion(due)
    start = _START.match(original)
    if start:
        expected = start[1] + ("待定" if date == "待定" else " " + date)
    else:
        expected = date + (" 开测前" if original.endswith(" 开测前") and date != "待定" else "")
    if due != original and due != expected:
        raise ValueError("请选择截止日期，不要修改原始排程条件。")
    if date == "待定":
        return date
    _deadline(date)
    if len(date.split()[0]) == 5:
        if meeting:
            _deadline(meeting[:5] + date)
    return date


def _compact_summary(lines, end, current, people, near, pending):
    end_intro = next((n for n, line in _headings(lines, end+1) if line.startswith("## ")), len(lines))
    if people != current["people"]:
        eol = "\r\n" if lines[0].endswith("\r\n") else "\n"
        # Match the metadata line, never a name or a mention in prose.
        stamp = next((n for n in range(end+1, end_intro)
                      if lines[n].startswith((current["date"] or '日期待确认')+"　")
                      and "关联项目 · " in lines[n]), None)
        if stamp is None or stamp+2 >= end_intro or lines[stamp+1].strip():
            raise ValueError("无法定位纪要首页人员行。")
        roster = "　".join(k+" · "+"、".join(v) for k, v in people.items() if v)
        lines[stamp+2] = roster + eol
    for n in range(end_intro, len(lines)):
        if _STATS.fullmatch(lines[n].strip()):
            recent = f"7 天内到期 {near} 项" if current["date"] else lines[n].split("　")[1]
            stats = f'共 {len(current["actions"])} 项　{recent}　待补姓名或认领 {pending} 项'
            lines[n] = _STATS.sub(stats, lines[n])


def _write_people(lines, end, people, compact=False):
    # Preserve unrelated YAML, original line endings and comments. Flow lists
    # can be replaced directly. Block lists become inline lists at the same indentation.
    text = "".join(lines[1:end])
    # A reference may point outside people or let this edit silently change other fields.
    if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text)):
        raise ValueError("文件头使用了 YAML 引用，请先展开引用后再修改人员。")
    nodes = [node for key, node in yaml.compose(text).value if key.value == "people"]
    if len(nodes) != 1:
        raise ValueError("人员字段重复或缺失。")
    node = nodes[0]
    groups = {k.value: v for k, v in node.value}
    if len(groups) != len(node.value) or set(groups) - set(_GROUPS):
        raise ValueError("人员分组重复或不符合模板。")
    changes = []
    if compact or any(key not in groups and values for key, values in people.items()):
        changes.append((node, people))
    else:
        for key, group in groups.items():
            if [item.value for item in group.value] != people[key]:
                changes.append((group, people[key]))
    edits = []
    for item, value in changes:
        start, stop = item.start_mark.index, item.end_mark.index
        stop = start + len(text[start:stop].rstrip())
        edits.append((start, stop, json.dumps(value, ensure_ascii=False)))
    for start, stop, encoded in sorted(edits, reverse=True):
        text = text[:start] + encoded + text[stop:]
    try:
        if _people(yaml.safe_load(text).get("people")) != people:
            raise ValueError("名单回读不一致。")
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise ValueError("无法保留当前文件头的人员格式，未修改。") from exc
    lines[1:end] = [text]


def apply(source: str, model: dict) -> str:
    current, lines, end, board, ranked = _read(source)
    if (not isinstance(model, dict) or not isinstance(model.get("actions"), list)
            or len(model["actions"]) != len(current["actions"])):
        raise ValueError("行动项数量已变化，请重新载入。")
    if not isinstance(model.get("people"), dict) or set(model["people"]) != set(_GROUPS):
        raise ValueError("人员分组不完整。")
    people = _people(model["people"])
    candidates = set(current["teams"] + current["actionPeople"]).union(*people.values())
    tasks = set()
    near = pending = 0
    for old, new in zip(current["actions"], model["actions"]):
        code = old["id"]
        if not isinstance(new, dict) or new.get("id") != code:
            raise ValueError("请保留行动项的原始编号和顺序。")
        task = new.get("task")
        if not isinstance(task, str) or not 1 <= len(task.strip()) <= 35 or _UNSAFE.search(task):
            raise ValueError("事项请填写 1 至 35 字单行纯文本，不能含标记。")
        task = task.strip()
        if task in tasks:
            raise ValueError("行动项名称重复，请先区分。")
        tasks.add(task)
        owner, state = _owner(new.get("owner"), old["owner"], candidates)
        if current.get("compact"):
            if "|" in task or "**" in task or chr(96) in task:
                raise ValueError("行动项须为纯文本。")
            due = new.get("due")
            date = _compact_deadline(due, old["due"], current["date"])
            if date != "待定" and current["date"]:
                day = date.split()[0]
                full = current["date"][:5] + day if len(day) == 5 else day
                near += 0 <= (datetime.fromisoformat(full)-datetime.fromisoformat(current["date"])).days < 7
            pending += state != "已明确"
            if state in ("待补姓名", "待认领"):
                owner = owner.split("（")[-1].rstrip("）") if "（" in owner else "—"
            _write_cells(lines, board[code], 1, [task, owner, due, state])
            continue
        due = _deadline(new.get("due"))
        _write_cells(lines, board[code], 0, [task, owner, due, state])
        if code in ranked:
            row = ranked[code]
            _write_cells(lines, row, 1, [task, owner, due] if len(row[1]) == 5 else [task])
    if current.get("compact"):
        _compact_summary(lines, end, current, people, near, pending)
    if people != current["people"]:
        _write_people(lines, end, people, current.get("compact", False))
    return "".join(lines)
