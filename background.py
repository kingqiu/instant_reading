"""Manage only this user's Qingyue login item. launchd owns the actual server."""
import os
import plistlib
import socket
import subprocess
import sys
from pathlib import Path

from server import HERE, PORT, VAULT_ID, private_write

LABEL = 'local.qingyue.reader'
DOMAIN = 'gui/' + str(os.getuid())
JOB = DOMAIN + '/' + LABEL
PLIST = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')


def config():
    return {
        'Label': LABEL,
        'ProgramArguments': ['/opt/homebrew/bin/python3', '-B', '-E', '-s',
                             str(HERE / 'server.py'), '--resident'],
        'WorkingDirectory': str(HERE),
        'RunAtLoad': True,
        # A normal exit from the reader menu means "stop until next login".
        'KeepAlive': {'SuccessfulExit': False},
        'ThrottleInterval': 8,
        'Umask': 0o077,
    }


def ctl(*args, check=True):
    return subprocess.run(['/bin/launchctl', *args], check=check, timeout=20,
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def loaded():
    return ctl('print', JOB, check=False).returncode == 0


def verify():
    if (PLIST.is_symlink() or not PLIST.is_file() or PLIST.stat().st_uid != os.getuid()
            or plistlib.loads(PLIST.read_bytes()) != config()):
        raise SystemExit('轻阅后台配置与此安装位置不符，已保留原配置。')


def start():
    verify()
    if not loaded():
        ctl('bootstrap', DOMAIN, str(PLIST))
    else:
        ctl('kickstart', JOB)  # Never replace an already active process.


def enable():
    if PLIST.exists() or PLIST.is_symlink():
        verify()
    elif loaded():
        raise SystemExit('已有同名后台服务，未替换。')
    if not loaded():
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', PORT)) == 0:
                raise SystemExit('17839 端口仍在使用。若已手动打开轻阅，请先退出本地服务再启用常驻。')
    if not PLIST.exists():
        PLIST.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        private_write(PLIST, plistlib.dumps(config()))
    ctl('enable', JOB)
    start()


def disable():
    verify()
    if loaded():
        ctl('bootout', JOB)
    verify()
    PLIST.unlink()


if __name__ == '__main__':
    os.umask(0o077)
    try:
        if sys.argv[1:] == ['enable']:
            if not VAULT_ID:
                raise SystemExit('请先运行 python3 configure.py 选择 Obsidian 笔记库。')
            enable()
            print('已向 macOS 登记轻阅登录自启。')
        elif sys.argv[1:] == ['disable']:
            disable()
            print('已停止后台服务并取消登录自启。笔记与浏览偏好已保留。')
        else:
            print('登录自启已登记' if PLIST.is_file() else '未登记登录自启')
            print('系统已载入' if loaded() else '系统未载入')
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit('未能完成后台设置，请核对当前账户的登录项和轻阅目录。')
