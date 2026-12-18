"""Browsing preferences, independent of the vault index and of reading records."""
import hashlib
import json
import os
import posixpath as pp
import re
import secrets
import stat
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from storage import StoreError, allowed


_DAY = r'[0-9]{4}-[0-9]{2}-[0-9]{2}'
_DATE = re.compile(r'(?<![0-9])(?:' + _DAY + r'|[0-9]{8})(?![0-9])')
_WARNING = '无法读取「平时不显示」设置，已暂时显示全部资料。原设置未改动。'
_STALE = '设置已在别处更改，请重新打开后再试。'
_CHANGED = '匹配的文件或条件已变化，请重新预览后再确认。'
_LOCK = threading.Lock()


def _valid_day(s):
    try:
        date.fromisoformat(s if len(s) == 10 else s[:4] + '-' + s[4:6] + '-' + s[6:])
        return True
    except ValueError:
        return False


def _source(path, title, docs):
    return title.startswith(('来源索引', '来源清单')) and pp.join(pp.dirname(path), 'article.md') in docs


def _report(path, title, _):
    match = re.fullmatch(r'Life/memory/reports/report_(' + _DAY + r')\.md', path)
    return bool(match and _valid_day(match[1]) and '每日智能报告' in title)


@dataclass(frozen=True)
class _Rule:
    id: str
    label: str
    scope: str
    condition: str
    prefix: str
    match: Callable

    def paths(self, docs):
        return [p for p, d in docs.items() if p.startswith(self.prefix)
                and self.match(p, d.get('title', '').strip(), docs)]


_SOURCE_CONDITION = '标题以「来源索引」或「来源清单」开头，且同目录有 article.md'
_BUILTINS = (
    _Rule('date', '纯日期记录', 'Life/memory/（不含子目录）',
          '文件名为 YYYY-MM-DD.md，标题只有同一天的日期', 'Life/memory/',
          lambda p, t, _: p == 'Life/memory/' + t + '.md' and re.fullmatch(_DAY, t) and _valid_day(t)),
    _Rule('report', '每日智能报告', 'Life/memory/reports/（不含子目录）',
          '文件名为 report_YYYY-MM-DD.md，标题含「每日智能报告」', 'Life/memory/reports/report_', _report),
    _Rule('sleep', '睡眠趋势', 'Life/memory/（不含子目录）',
          '仅 sleep_trend.md', 'Life/memory/sleep_trend.md',
          lambda p, t, _: p == 'Life/memory/sleep_trend.md'),
    _Rule('podcast', '播客来源资料', 'Learning/podcasts/（仅子目录，含下级）',
          '文件名为 index.md，' + _SOURCE_CONDITION, 'Learning/podcasts/',
          lambda p, t, docs: p.count('/') > 2 and p.endswith('/index.md') and _source(p, t, docs)),
)
_BUILTIN_IDS = {r.id for r in _BUILTINS}


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()


def _template(path):
    """Persist only a sample path. Neither the browser nor a settings file supplies regexes."""
    directory, name = pp.split(path)
    stem, ext = pp.splitext(name)
    if ext.lower() not in ('.md', '.html', '.htm'):
        return None
    parent = pp.dirname(directory)
    if parent and name in ('index.md', 'sources.md'):
        prefix = parent + '/'
        return _Rule(_digest(_encode(['source', prefix, name])), '随文来源资料',
                     prefix + '（仅下一级子目录）', '文件名为 ' + name + '，' + _SOURCE_CONDITION, prefix,
                     lambda p, t, docs: p.count('/') == prefix.count('/') + 1 and p.endswith('/' + name)
                     and _source(p, t, docs))

    dates = list(_DATE.finditer(stem))
    if len(dates) != 1 or not _valid_day(dates[0][0]):
        return None
    match = dates[0]
    prefix = directory + '/' if directory else ''
    left, right = stem[:match.start()], name[match.end():]
    bare = not (left + stem[match.end():]).strip(' -_.')
    pattern = 'YYYY-MM-DD' if '-' in match[0] else 'YYYYMMDD'
    label = left + pattern + right
    condition = '文件名为 ' + label + ('，标题只有同一天的日期' if bare else '，不限标题')
    filename = re.compile(re.escape(left) + '(' + (_DAY if '-' in match[0] else '[0-9]{8}') + ')' + re.escape(right))

    def dated(p, t, _):
        found = filename.fullmatch(p[len(prefix):])
        return found and _valid_day(found[1]) and (not bare or t == found[1])

    return _Rule(_digest(_encode(['dated', prefix, left, pattern, right])), label,
                 (prefix or '笔记库根目录') + '（不含子目录）', condition, prefix, dated)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _rules(settings):
    if not isinstance(settings, dict) or type(settings.get('version')) is not int:
        raise ValueError
    keys = {'version', 'disabled', 'examples', 'overrides'}
    if settings['version'] == 2:
        keys.add('folders')
        folders = settings.get('folders')
        if not isinstance(folders, dict):
            raise ValueError
        for path, rule in folders.items():
            if (not allowed(path) or not isinstance(rule, dict) or set(rule) != {'recursive', 'enabled'}
                    or not all(isinstance(value, bool) for value in rule.values())):
                raise ValueError
    elif settings['version'] != 1:
        raise ValueError
    if (set(settings) != keys
            or not isinstance(settings['examples'], list) or not isinstance(settings['disabled'], list)
            or not isinstance(settings['overrides'], dict)):
        raise ValueError
    rules = {r.id: r for r in _BUILTINS}
    for path in settings['examples']:
        rule = _template(path) if allowed(path) else None
        if not rule or rule.id in rules:
            raise ValueError
        rules[rule.id] = rule
    disabled = settings['disabled']
    if len(set(disabled)) != len(disabled) or not set(disabled) <= rules.keys():
        raise ValueError
    if any(not allowed(p) or v not in ('hide', 'show') for p, v in settings['overrides'].items()):
        raise ValueError
    return rules


def _folder_index(docs, scopes):
    """Count the indexed tree, collecting paths only for the requested scopes.

    Walk each distinct parent chain once. Never use display labels or access
    the filesystem to decide whether two directories are the same.
    """
    direct = {}
    for path in docs:
        direct.setdefault(pp.dirname(path), []).append(path)
    counts = {}
    matches = {path: [] for path in scopes}
    for parent, paths in direct.items():
        directory = parent
        while directory:
            counts[directory] = counts.get(directory, 0) + len(paths)
            if directory in scopes and (parent == directory or scopes[directory]):
                matches[directory].extend(paths)
            directory = pp.dirname(directory)
    return counts, matches


def _folder_scopes(settings, include_disabled=False):
    return {d: rule['recursive'] for d, rule in settings.get('folders', {}).items()
            if include_disabled or rule['enabled']}


def _hidden(docs, settings, rules):
    hidden = set()
    for rule in rules.values():
        if rule.id not in settings['disabled']:
            hidden.update(rule.paths(docs))
    scopes = _folder_scopes(settings)
    if scopes:
        _, members = _folder_index(docs, scopes)
        for paths in members.values():
            hidden.update(paths)
    # A per-file choice always wins, even under multiple overlapping rules.
    for path, value in settings['overrides'].items():
        if value == 'hide' and path in docs:
            hidden.add(path)
        else:
            hidden.discard(path)
    return hidden


def _listing(docs, settings, rules, revision):
    rows = [dict(id=r.id, label=r.label, scope=r.scope, condition=r.condition, builtin=r.id in _BUILTIN_IDS,
                 enabled=r.id not in settings['disabled'], paths=sorted(r.paths(docs))) for r in rules.values()]
    folders = []
    if settings.get('folders'):
        counts, members = _folder_index(docs, _folder_scopes(settings, include_disabled=True))
        folders = [dict(path=d, available=d in counts, paths=sorted(members[d]), **options)
                   for d, options in settings['folders'].items()]
    return dict(rules=rows, folders=folders, overrides=settings['overrides'], revision=revision, warning='')


def _preview_folders(docs, settings, rules, revision, scopes):
    if (not isinstance(scopes, dict) or not scopes
            or any(not allowed(d) or not isinstance(sub, bool) for d, sub in scopes.items())):
        raise StoreError(400, '请选择笔记库内的具体目录，并核对是否包含子目录。')
    counts, members = _folder_index(docs, scopes)
    if not scopes.keys() <= counts.keys():
        raise StoreError(409, '目录未找到或已没有可索引的文件，请重新选择。')
    updated = dict(settings.get('folders', {}))
    updated.update({d: dict(enabled=True, recursive=sub) for d, sub in scopes.items()})
    paths = set().union(*members.values())
    before = _hidden(docs, settings, rules)
    after = _hidden(docs, dict(settings, folders=updated), rules)
    files = []
    for p in sorted(paths):
        status = 'show' if p not in after else 'hidden' if p in before else 'new'
        files.append(dict(path=p, kind=docs[p].get('kind'), status=status))
    preview = dict(files=files, restored=sorted(before - after),
                   counts={d: len(items) for d, items in members.items()})
    # Recheck both the paths and the net change on save. A title change may
    # cause an existing rule to start matching without a path change.
    preview['previewToken'] = _digest(_encode([revision, scopes, preview]))
    return updated, preview


def _suggest(docs, path, settings, rules, revision):
    if path not in docs:
        raise StoreError(404, '资料已不在索引中，请刷新列表。')
    title = docs[path].get('title', '').strip()
    # Reuse a known rule, including a disabled one, rather than broadening it.
    rule = next((r for r in rules.values() if path.startswith(r.prefix) and r.match(path, title, docs)), None)
    if rule and rule.id not in settings['disabled']:
        return None, dict(unavailable='已有同类规则，可在「管理平时不显示」中查看。')
    if not rule:
        rule = _template(path)
    paths = sorted(rule.paths(docs)) if rule else []
    if path not in paths or len(paths) < 2:
        return None, dict(unavailable='未找到有可靠共同条件的其他文件，仅处理这一份。')
    token = _digest(_encode([revision, path, rule.id, rule.condition, paths]))
    return rule, dict(label=rule.label, scope=rule.scope, condition=rule.condition, paths=paths, previewToken=token)


class Visibility:
    def __init__(self, settings_file):
        self.file = Path(settings_file)
        self._undo = None

    def _read(self):
        try:
            if self.file.parent.is_symlink():
                raise ValueError
            try:
                fd = os.open(self.file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, 'rb') as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        raise ValueError
                    raw = f.read()
                settings = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
                revision = _digest(raw)
            except FileNotFoundError:
                settings = dict(version=1, disabled=[], examples=[], overrides={})
                revision = 'default'
            return settings, _rules(settings), revision
        except (OSError, ValueError, TypeError, RecursionError):
            return None, {}, ''

    def _publish(self, settings, revision):
        raw = _encode(settings)
        name = None
        try:
            self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.file.parent.is_symlink():
                raise StoreError(409, _WARNING)
            with tempfile.NamedTemporaryFile(dir=self.file.parent, delete=False) as tmp:
                name = tmp.name
                tmp.write(raw)
                tmp.flush()
                os.fsync(tmp.fileno())
            if self._read()[2] != revision:
                raise StoreError(409, _STALE)
            os.replace(name, self.file)
            name = None
            return _digest(raw)
        except OSError:
            raise StoreError(500, '无法保存轻阅的显示设置，原设置未改动。') from None
        finally:
            if name:
                Path(name).unlink(missing_ok=True)

    def snapshot(self, docs):
        # The index fills in titles while scanning. Never cache matches by dictionary identity.
        with _LOCK:
            settings, rules, revision = self._read()
        if not settings:
            return set(), '', _WARNING
        return _hidden(docs, settings, rules), revision, ''

    def _save_folders(self, docs, settings, rules, revision, folders, undo=False):
        # Leave v1 settings untouched until a folder is actually saved.
        previous = settings.get('folders', {})
        if folders:
            settings.update(version=2, folders=folders)
        else:
            settings.pop('folders', None)
            settings['version'] = 1
        _rules(settings)
        revision = self._publish(settings, revision)
        result = _listing(docs, settings, rules, revision)
        self._undo = None
        if not undo:
            result['undoToken'] = secrets.token_urlsafe(24)
            self._undo = (revision, result['undoToken'], previous)
        return result

    def handle(self, docs, a):
        op = a.get('op')
        path = a.get('path', '')
        if not isinstance(path, str):
            raise StoreError(400, '文件名无效。')
        with _LOCK:
            settings, rules, revision = self._read()
            if not settings:
                if op == 'list':
                    return dict(revision='', warning=_WARNING, rules=[], overrides={})
                raise StoreError(409, _WARNING)
            if op == 'list':
                return _listing(docs, settings, rules, revision)
            if (op != 'preview' or 'revision' in a) and a.get('revision') != revision:
                raise StoreError(409, _STALE)
            if op == 'folders':
                counts, _ = _folder_index(docs, {})
                return dict(counts=counts)
            if op in ('previewFolders', 'applyFolders'):
                updated, preview = _preview_folders(docs, settings, rules, revision, a.get('scopes'))
                if op == 'previewFolders':
                    return preview
                if a.get('previewToken') != preview['previewToken']:
                    raise StoreError(409, _CHANGED)
                return self._save_folders(docs, settings, rules, revision, updated)
            if op in ('disableFolder', 'removeFolder'):
                updated = dict(settings.get('folders', {}))
                if path not in updated:
                    raise StoreError(404, '未找到这条目录规则。')
                if op == 'disableFolder':
                    updated[path] = dict(updated[path], enabled=False)
                else:
                    del updated[path]
                return self._save_folders(docs, settings, rules, revision, updated)
            if op == 'undoFolders':
                if not self._undo or self._undo[:2] != (revision, a.get('undoToken')):
                    raise StoreError(409, '这次操作已无法撤销，请在「管理平时不显示」中核对。')
                return self._save_folders(docs, settings, rules, revision, self._undo[2], undo=True)
            if op == 'set':
                value = a.get('value')
                if value not in ('hide', 'show', ''):
                    raise StoreError(400, '显示方式无效。')
                if path not in docs and (value or path not in settings['overrides']):
                    raise StoreError(404, '资料已不在索引中，请刷新列表。')
                if value:
                    settings['overrides'][path] = value
                else:
                    settings['overrides'].pop(path, None)
            elif op == 'toggle':
                rid, enabled = a.get('id'), a.get('enabled')
                if not isinstance(rid, str) or rid not in rules or not isinstance(enabled, bool):
                    raise StoreError(400, '规则或启用状态无效。')
                disabled = set(settings['disabled'])
                if enabled:
                    disabled.discard(rid)
                else:
                    disabled.add(rid)
                settings['disabled'] = sorted(disabled)
            elif op in ('preview', 'apply'):
                rule, preview = _suggest(docs, path, settings, rules, revision)
                if op == 'preview':
                    return preview
                if not rule or a.get('previewToken') != preview['previewToken']:
                    raise StoreError(409, _CHANGED)
                if rule.id in settings['disabled']:
                    settings['disabled'].remove(rule.id)
                else:
                    settings['examples'].append(path)
            else:
                raise StoreError(400, '未知的显示设置操作。')
            rules = _rules(settings)
            revision = self._publish(settings, revision)
            self._undo = None
            return _listing(docs, settings, rules, revision)
