"""Select an Obsidian vault without committing local paths or registration IDs."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile

STATE = Path.home() / 'Library/Application Support/轻阅'
REGISTRY = Path.home() / 'Library/Application Support/obsidian/obsidian.json'
SETTINGS = STATE / '本机设置.json'


def registered_vaults():
    entries = json.loads(REGISTRY.read_text(encoding='utf-8'))['vaults']
    if not isinstance(entries, dict):
        raise ValueError('无法识别 Obsidian 笔记库列表。')
    result = {}
    for key, item in entries.items():
        raw = item.get('path') if isinstance(item, dict) else None
        if (re.fullmatch(r'[a-zA-Z0-9_-]+', key) and isinstance(raw, str)
                and Path(raw).is_absolute()):
            result[key] = Path(raw)
    return result


def minutes_directory(value):
    if value is None:
        return None
    if (not isinstance(value, str) or '\\' in value or '\x00' in value
            or any(not part or part.startswith('.') for part in value.split('/'))):
        raise ValueError('会议纪要目录需要填写库内相对路径，例如 Work/会议纪要。')
    return Path(value)


def read_settings():
    try:
        raw = SETTINGS.read_text(encoding='utf-8')
    except FileNotFoundError:
        return '', None
    settings = json.loads(raw)
    key = settings.get('vault_id') if isinstance(settings, dict) else None
    if not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+', key):
        raise ValueError('请重新运行 python3 configure.py 选择笔记库。')
    return key, minutes_directory(settings.get('minutes_dir'))


def private_write(path, data):
    # Publish only complete, owner-only files. Never follow a stale session symlink.
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def configure(minutes_dir=None):
    vaults = list(registered_vaults().items())
    if not vaults:
        raise ValueError('请先在 Obsidian 中打开本机笔记库。')
    for i, (_, folder) in enumerate(vaults, 1):
        print(f'{i}. {folder}')
    choice = input('输入要连接的笔记库编号（回车取消）  ').strip()
    if not choice:
        print('已取消，设置未变。')
        return
    if not choice.isdecimal() or not 1 <= int(choice) <= len(vaults):
        raise ValueError('编号无效，设置未变。')
    key, root = vaults[int(choice) - 1]
    if root.is_symlink() or not (root / '.obsidian').is_dir():
        raise ValueError('笔记库目录未就绪，请检查本机同步状态及访问权限。')
    if STATE.resolve().is_relative_to(root.resolve()):
        raise ValueError('请把轻阅的设置和备份保留在笔记库之外。')
    data = {'vault_id': key}
    target = minutes_directory(minutes_dir)
    if target is not None:
        if not (root / target).is_dir() or (root / target).resolve() != root.resolve() / target:
            raise ValueError('请指定笔记库中已有的会议纪要目录，不支持符号链接。')
        data['minutes_dir'] = str(target)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if STATE.is_symlink() or STATE.stat().st_uid != os.getuid():
        raise ValueError('请检查轻阅本机设置目录。')
    private_write(SETTINGS, json.dumps(data, ensure_ascii=False).encode('utf-8'))
    print('本机设置已保存。请在轻阅下次启动时使用新设置。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='选择一个已在 Obsidian 登记的本机笔记库。')
    parser.add_argument('--minutes-dir', help='可选，配套纪要的库内相对目录。省略时关闭双文件编辑。')
    try:
        configure(parser.parse_args().minutes_dir)
    except (ValueError, TypeError, KeyError, OSError, EOFError) as err:
        if isinstance(err, ValueError) and not isinstance(err, json.JSONDecodeError):
            raise SystemExit(str(err)) from None
        raise SystemExit('无法读取或保存设置。请检查 Obsidian 注册信息和本机目录权限。') from None
else:
    # Use one configuration snapshot for source selection and all write checks.
    VAULT_ID, MINUTES_DIR = read_settings()
