"""Install or manage only the dedicated per-login 4C application on this Mac."""
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

from mobile_store import atomic_write, private_dir, private_file
from service4c import LABEL, directory, network_checks, request
from transport import BASE

MODULES = ("catalog", "leaflet", "private_link", "qr_image", "reader_service", "rehearsal",
           "transport", "resident", "trusted_reader", "mobile_store", "passkeys", "service4c", "install4c",
           "vault_source", "shelf_snapshot", "shelf_text", "shelf_format", "shelf_raster", "folders",
           "star_source", "star_publication", "star_shelf", "star_wire", "star_desk",
           "mobile_ink", "ink_text", "ink_picture", "vector_render", "device_access", "reading_points", "offline_access")
FILES = (["mobile/" + m + ".py" for m in MODULES] +
         [f"mobile/web/{role}.{suffix}" for role in ("admin", "reader", "stars", "desk")
          for suffix in ("html", "css", "js")] +
         ["mobile/runtime-wheels.json","mobile/web/folders.html","mobile/web/folders.css",
          "mobile/web/folders.js","mobile/web/ink.js","mobile/web/offline.js","mobile/web/reader-sw.js","web/lake.svg"])
OPEN = "打开轻阅4C.command"
DESK = "打开电脑星标.command"
STOP = "停止轻阅4C.command"
SHELL_MARKER = "# 轻阅 4C • " + LABEL
RUN = ("import sys; from pathlib import Path; sys.path[:0]=['.', '../lib']; "
       "from service4c import serve; serve(Path(sys.argv[1]))")


def wheel_list():
    manifest = json.loads((BASE / "runtime-wheels.json").read_text())
    cp = "cp%d%d" % sys.version_info[:2]
    if platform.machine() != "arm64" or cp not in ("cp313", "cp314"):
        raise ValueError("requires arm64 Python 3.13 or 3.14")
    return {k:v for k,v in manifest.items() if not k.startswith("cffi-") or ("-"+cp+"-"+cp+"-") in k}


def write_wheel(target, archive):
    with zipfile.ZipFile(io.BytesIO(archive)) as wheel:
        for entry in wheel.infolist():
            path = PurePosixPath(entry.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in entry.filename
                    or stat.S_ISLNK(entry.external_attr >> 16) or ".data" in path.parts):
                raise ValueError("unexpected wheel path")
            if entry.is_dir():
                continue
            out = target / path
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with out.open("xb") as f:
                f.write(wheel.read(entry))


def local_files(source):
    return {name:(source/name).read_bytes() for name in FILES}


def stage(root, source, wheels):
    pinned = wheel_list()
    content = local_files(source)
    digest = hashlib.sha256()
    for name, raw in sorted(content.items()):
        digest.update(name.encode() + b"\0" + hashlib.sha256(raw).digest())
    digest.update(sys.executable.encode())
    digest.update(sys.implementation.cache_tag.encode())
    tag = digest.hexdigest()[:20]
    builds = private_dir(root / "versions")
    final = builds / tag
    with tempfile.TemporaryDirectory(dir=builds) as tmp:
        tree = Path(tmp)
        for name, data in content.items():
            out = tree / name
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            out.write_bytes(data)
        for name, expected in pinned.items():
            file = wheels / name
            if file.is_symlink() or file.stat().st_size > 10_000_000:
                raise ValueError("invalid wheel")
            blob = file.read_bytes()
            if hashlib.sha256(blob).hexdigest() != expected:
                raise ValueError("wheel verification failed")
            write_wheel(tree / "lib", blob)
        check = ("import sys; sys.path[:0]=['.', '../lib']; "
                 "from passkeys import Passkeys; from private_link import qr; "
                 "from service4c import Resident; "
                 "assert Passkeys('shelf.virtual.ts.net:17849').supported; "
                 "assert qr('https://shelf.virtual.ts.net:17849')")
        subprocess.run([sys.executable, "-IBS", "-c", check], cwd=tree/"mobile",
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15, check=True)
        if not final.exists():
            os.rename(tree, final)
        else:
            private_dir(final)
            def signature(folder):
                result = {}
                for f in folder.rglob("*"):
                    if f.is_symlink():
                        raise ValueError("unexpected link")
                    if f.is_file():
                        result[f.relative_to(folder)] = hashlib.sha256(f.read_bytes()).digest()
                return result
            if signature(final) != signature(tree):
                raise ValueError("installed files differ")
    return final


def launch(*args):
    return subprocess.run(["/bin/launchctl", *args], timeout=22, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


class Installation:
    def __init__(self, root, agents, applications, label=LABEL):
        self.label = label
        self.root = private_dir(root)
        self.apps = applications
        self.agents = agents
        self.plist = agents / (label + ".plist")
        self.domain = f"gui/{os.getuid()}"
        self.target = self.domain + "/" + self.label

    def config(self, build):
        args = [sys.executable, "-IBS", "-c", RUN, str(self.root)]
        return plistlib.dumps(dict(Label=self.label, ProgramArguments=args,
            WorkingDirectory=str(build/"mobile"), KeepAlive=True, RunAtLoad=True,
            LimitLoadToSessionType="Aqua", ProcessType="Background",
            EnvironmentVariables=dict(PATH="/usr/bin:/bin:/usr/sbin:/sbin", LANG="en_US.UTF-8"),
            StandardOutPath="/dev/null", StandardErrorPath="/dev/null",
            ThrottleInterval=10, ExitTimeOut=15, Umask=0o077))

    def own_plist(self):
        try:
            fd = private_file(self.plist, os.O_RDONLY)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as file:
            data = file.read(65536)
        config = plistlib.loads(data)
        folder = Path(config.get("WorkingDirectory", ""))
        if (config.get("Label") != self.label or folder.parent.parent != self.root/"versions"
                or folder.name != "mobile" or not re.fullmatch("[0-9a-f]{20}",folder.parent.name)
                or config.get("ProgramArguments", [])[1:] != ["-IBS", "-c", RUN, str(self.root)]):
            raise ValueError("foreign launch item")
        return data

    def loaded(self):
        status = launch("print", self.target)
        if status.returncode:
            return False
        if os.fsencode(self.plist) not in status.stdout:
            raise ValueError("different job with same label")
        return True

    def wait(self, build=None):
        for _ in range(75):
            try:
                info = request(self.root, "status")
                if (info.get("healthy") and info.get("service") == LABEL and
                        (not build or info.get("build") == build.name)):
                    return info
            except (OSError, ValueError, EOFError):
                pass
            time.sleep(.2)
        raise RuntimeError("4C did not start")

    def unload(self):
        if self.loaded():
            if launch("bootout", self.target).returncode:
                raise RuntimeError("could not unload")
            for _ in range(60):
                if not self.loaded():
                    return
                time.sleep(.2)
            raise RuntimeError("stop timed out")

    def shortcuts(self, build):
        # Only the dedicated app directory is used. Never replace a user's file.
        launcher = '#!/bin/zsh\n' + SHELL_MARKER + '\nset -eu\numask 077\n'
        launcher += 'cd "$HOME/Library/Application Support/QingYue4C/versions/' + build.name + '/mobile"\n'
        launcher += 'exec ' + shlex.quote(sys.executable)
        launcher += ''' -IBS -c 'import sys;sys.path[:0]=[".","../lib"];from install4c import main;main()' '''
        return {OPEN: (launcher+"open\n").encode(), STOP:(launcher+"stop\n").encode(),
                DESK: (launcher+"desktop\n").encode()}

    def install(self, source, wheels):
        self.agents.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.agents.is_symlink() or self.agents.stat().st_uid != os.getuid():
            raise ValueError("invalid LaunchAgents directory")
        previous = self.own_plist()
        loaded = self.loaded()
        if loaded and previous is None:
            raise RuntimeError("another service uses this name")
        build = stage(self.root, source, wheels)
        config = self.config(build)
        tools = self.shortcuts(build) if self.label == LABEL else {}
        if tools:
            private_dir(self.apps)
            for name in tools:
                path = self.apps / name
                if path.is_symlink() or (path.exists() and
                      not path.read_bytes().startswith(("#!/bin/zsh\n"+SHELL_MARKER+"\n").encode())):
                    raise ValueError("existing shortcut")
        if config != previous or not loaded:
            if loaded:
                self.unload()
            try:
                atomic_write(self.plist, config)
                if launch("bootstrap", self.domain, str(self.plist)).returncode:
                    raise RuntimeError("bootstrap failed")
                self.wait(build)
            except Exception:
                self.unload()
                if previous:
                    atomic_write(self.plist, previous)
                    if loaded:
                        launch("bootstrap", self.domain, str(self.plist))
                elif self.plist.exists() and self.own_plist() == config:
                    self.plist.unlink()
                raise
        for name, script in tools.items():
            atomic_write(self.apps / name, script, mode=0o700)
        return self.wait(build)

    def stop(self):
        if self.own_plist() is not None:
            self.unload()
            self.plist.unlink()

    def reopen(self):
        if not self.loaded():
            if not self.own_plist():
                build = BASE.parent
                if build.parent != self.root / "versions":
                    raise ValueError("no installed service")
                atomic_write(self.plist, self.config(build))
            if launch("bootstrap", self.domain, str(self.plist)).returncode:
                raise RuntimeError("start failed")
        return self.wait()


CONFIRM_MAC = """on run argv
    set promptText to item 1 of argv
    set allowText to item 2 of argv
    try
        set choice to display dialog promptText with title "轻阅 · 电脑星标" buttons {"暂不连接", "打开管理页", allowText} default button 1 cancel button 1
        return button returned of choice
    on error number -128
        return "暂不连接"
    end try
end run"""


def quick_setup(root):
    """Offer one local confirmation on upgrade. Only for an existing star vault."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        deadline=time.monotonic()+12
        while True:
            choice=request(root,"pair-choice")
            if choice.get("error")!="starting" or time.monotonic()>=deadline:
                break
            time.sleep(.4)
        if ("error" in choice or not choice["library"].isprintable() or
                not choice["name"].isprintable()):
            return False
        if choice["replace"]:
            print("已保留原有电脑连接。可在管理页「已配对」中为手机开启「划线和想法」。")
            return False
        label="允许连接"
        message=f'允许「{choice["name"]}」同步「{choice["library"]}」的星标吗？\n\n'
        message+="在另一台 Mac 点「我的星标 → 连接移动书架」即可。新星标会加入手机，旧星标由你选择导入。"
        result=subprocess.run(["/usr/bin/osascript","-e",CONFIRM_MAC,"--",message,label],
                              capture_output=True,text=True,check=False)
        if result.returncode or result.stdout.strip()=="打开管理页":
            return False
        if result.stdout.strip()!=label:
            print("已安装轻阅 4C R9.5B，保留原有设置。")
            return True
        reply=request(root,"pair-allow",id=choice["id"],vault=choice["vault"],replace=choice["replace"])
        if reply.get("allowed") is not True:
            return False
        print("已允许连接。请在另一台 Mac 的轻阅点「我的星标 → 连接移动书架」。")
        print("若已点过，等待自动完成即可。本次允许在 30 分钟内有效，可关闭此窗口。")
        return True
    except (OSError,EOFError,ValueError,KeyError,subprocess.SubprocessError):
        return False


def open_admin(root):
    if not sys.stdout.isatty():
        raise RuntimeError("a local terminal is required")
    item = request(root, "open")
    if not (re.fullmatch(r"http://qy-admin-[a-f0-9]{16}\.localhost:\d{1,5}", item["url"])
            and re.fullmatch("[0-9A-F]{12}", item["code"])):
        raise ValueError("unexpected local response")
    print("\n轻阅 4C R9.5B  ·  已在后台运行\n\n本机管理页   ", item["url"])
    print("一次性管理码 ", item["code"], " （10 分钟内有效）\n")
    print("首次配对后，手机直接打开保存的固定网址。关闭终端不影响阅读。")
    print("连接电脑后，本机双击「打开电脑星标」即可直接点星。")
    subprocess.run(["/usr/bin/open", item["url"]], check=False)
    if sys.stdin.isatty():
        try:
            input("登录后按回车关闭此窗口。")
        except (EOFError, KeyboardInterrupt):
            pass


def main():
    os.umask(0o077)
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise SystemExit("请使用普通 macOS 登录账户。")
    action = sys.argv[1] if len(sys.argv) == 2 else "install-open" if len(sys.argv) == 1 else ""
    if action == "network":
        try:
            info = request(directory(), "network")
        except (OSError, EOFError, ValueError):
            info = network_checks()
        print(json.dumps(info))
        return
    if action not in ("install", "install-open", "open", "stop", "status", "desktop"):
        raise SystemExit("未知操作。")
    try:
        manager = Installation(directory(), Path.home()/"Library/LaunchAgents",
                               Path.home()/"Applications/轻阅4C")
        fd = private_file(manager.root/"setup", os.O_CREAT | os.O_RDWR)
        with os.fdopen(fd,"r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if action == "stop":
                manager.stop()
                print("已停止轻阅 4C 并取消登录启动。配对和书架保留。")
                return
            if action == "status":
                print(json.dumps(request(manager.root, "status")))
                return
            if action.startswith("install"):
                info = manager.install(BASE.parent, BASE.parent/"wheels")
                if action == "install":
                    print(json.dumps(info))
                    return
                if quick_setup(manager.root):
                    return
            else:
                manager.reopen()
            if action=="desktop":
                item=request(manager.root,"desktop")
                if item.get("error")=="inactive":
                    print("首次使用请在管理页点「连接电脑」启用星标。")
                elif (re.fullmatch(r"http://qy-desk-[a-f0-9]{16}\.localhost:\d{1,5}", item.get("url",""))
                      and re.fullmatch("[A-Za-z0-9_-]{43}", item.get("ticket",""))):
                    subprocess.run(["/usr/bin/open",item["url"]+"/#"+item["ticket"]],check=True)
                    return
                else:
                    raise ValueError("unexpected local response")
            open_admin(manager.root)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, EOFError, plistlib.InvalidFileException):
        raise SystemExit("轻阅 4C 操作未完成。请检查安装包、登录项权限和本机运行环境。")
