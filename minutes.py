"""Scoped editing of existing minutes pairs. No client-supplied HTML or output paths."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from storage import StoreError, _MINUTES_DIR

_HERE = Path(__file__).resolve().parent
_SKILL = Path.home()/'.agents/skills/meeting-minutes/scripts/render_overview.py'


def eligible(docs, path, raw=None):
    if not isinstance(path, str) or not path.endswith('.html') or Path(path).parent != _MINUTES_DIR:
        return False
    if (docs.get(path, {}).get('kind') != 'html'
            or docs.get(path[:-5]+'.md', {}).get('kind') != 'md'):
        return False
    if raw is None:
        return True
    legacy = (b'class="meeting-info"', b'data-field="people"', b'id="follow-ups"', b'data-action-board')
    # Short records may have no actions, lessons or prior meetings. The worker verifies
    # the complete rendered pair before opening an editor or allowing a commit.
    compact = (b'<main data-minutes-revision="3.5">', b'<main data-minutes-revision="3.6">')
    return all(s in raw for s in legacy) or (
        any(s in raw for s in compact) and b'class="modes"' in raw and b'class="people"' in raw)


def _worker(request):
    # Keep the reader dependency-free. Use the same environment as the local minutes renderer.
    python = Path('/opt/anaconda3/bin/python')
    if not _SKILL.is_file():
        raise StoreError(503, '未找到会议纪要模板，原文件未改动。')
    try:
        result = subprocess.run(
            [str(python) if python.is_file() else sys.executable, '-I', '-B', str(_HERE/'minutes_worker.py')],
            input=json.dumps(request, ensure_ascii=False).encode(), cwd=_HERE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20, check=True)
        output = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise StoreError(503, '纪要渲染暂不可用，请检查本机会议纪要模板和 Python 环境。原件未修改。') from None
    if 'error' in output:
        raise StoreError(output.get('code', 422), output['error'])
    return output


def handle(idx, data, save):
    path = data.get('path')
    docs = idx.data[0]
    if not eligible(docs, path):
        raise StoreError(404, '未找到匹配的纪要 HTML 和同名 Markdown。')
    if save and not isinstance(data.get('model'), dict):
        raise StoreError(400, '缺少纪要编辑内容。')
    raw = idx.store.asset(path)[0]
    md = idx.store.read(path[:-5]+'.md')
    rev = hashlib.sha256(raw).hexdigest()
    if data.get('rev') != rev or (save and data.get('mdRev') != md['rev']):
        raise StoreError(409, 'HTML 或 Markdown 已在其他地方修改。请保留草稿，重新读取后核对。')
    if not eligible(docs, path, raw) or len(raw) > 8*1024**2 or len(md['text']) > 512*1024:
        raise StoreError(422, '这份文件不符合可编辑的纪要模板。')
    text = raw.decode('utf-8-sig').replace('\r\n', '\n')
    request = dict(name=Path(md['path']).name, source=md['text'],
                   expected=hashlib.sha256(text.encode()).hexdigest())
    if save:
        request['model'] = data['model']
    output = _worker(request)
    if not save:
        return dict(model=output['model'], rev=rev, mdRev=md['rev'])
    page = output['html']
    if b'\r\n' in raw:
        page = page.replace('\n', '\r\n')
    result = idx.store.minutes_commit(path, rev, page, md_rev=md['rev'], md=output['md'])
    idx.wake.set()
    return dict(**result, size=len(page.encode()))
