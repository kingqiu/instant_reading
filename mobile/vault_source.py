"""Read capability for a user-chosen Obsidian vault. Controller only."""
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import unicodedata

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
TYPES = {'.md':'md', '.markdown':'md', '.html':'html', '.htm':'html', '.pdf':'pdf',
         **{'.'+x:'gallery' for x in ('jpg','jpeg','png','gif','bmp','tif','tiff',
                                       'heic','heif','avif','webp')}}
LIMIT = {'md': 4 << 20, 'html': 8 << 20, 'pdf': 80 << 20, 'gallery': 40 << 20}
SKIP = {'node_modules','__pycache__','snapshots','snapshot','工作台','library-state',
        'diagnostics','creation-projects','_skills','_templates','trash','templates',
        'config','configuration','private','secret','secrets','credentials','passwords',
        'logs','log','backup','backups','drafts','draft','temp','tmp','cache','lost+found'}
SENSITIVE = re.compile(r'(?:^|[\W_])(credentials?|secrets?|passwords?|api[-_ ]?key|tokens?|'
                       r'backups?|private|drafts?|log|config|id_rsa|id_ed25519|conflicted copy)'
                       r'(?:$|[\W_])|密钥|密码库|备份|草稿|同步冲突|私密|配置文件|访问令牌', re.I)
MAX_VISITS = 100_000


class SourceIssue(ValueError):
    """Safe reason codes for local UI. Never echo OS paths or text."""
    def __init__(self, reason='unavailable'):
        self.reason = reason
        super().__init__(reason)


def key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(',',':')).encode()).hexdigest()[:32]


def normalized(s):
    return unicodedata.normalize('NFKC', s).casefold().strip()


def public_name(name):
    if not isinstance(name, str) or not name.isprintable() or not name.strip():
        return False
    n = normalized(name)
    return (not n.startswith(('.', '~$', '._')) and not n.endswith(('~', '.bak', '.tmp'))
            and not any(c in n for c in ('/','\\')) and ':' not in name and n not in SKIP
            and not SENSITIVE.search(n))


def parts(path):
    if not isinstance(path, str) or not path or len(path) > 3000:
        raise SourceIssue("unsafe")
    result = path.split('/')
    if len(result) > 48 or not all(map(public_name, result)):
        raise SourceIssue("unsafe")
    return result


def hidden(info):
    return bool(getattr(info, 'st_flags', 0) & getattr(stat, 'UF_HIDDEN', 0x8000))


def nested_vault(fd):
    # A nested vault has its own privacy boundary even if its parent is recursive.
    try:
        os.stat('.obsidian',dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def anchor(info):
    return key(info.st_dev, info.st_ino, getattr(info,'st_birthtime_ns',int(getattr(info,'st_birthtime',0)*1e9)))


def fingerprint(info):
    return key(anchor(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def opened(parent, name, flags=DIR):
    fd = os.open(name, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def absolute(path):
    """Walk without following *any* symlink, including ancestors of the root."""
    root = Path(path)
    if not root.is_absolute() or root.parent == root or '..' in root.parts:
        raise SourceIssue('unsafe')
    fd = os.open('/', DIR)
    try:
        for segment in root.parts[1:]:
            nxt = os.open(segment, DIR, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


def vault_record(path, registration=''):
    path = str(Path(path))
    with absolute(path) as fd, opened(fd, '.obsidian') as config:
        token = key(path, registration, anchor(os.fstat(fd)), anchor(os.fstat(config)))
    return dict(path=path, registration=registration, id=token)


def registry_path():
    return Path.home()/'Library/Application Support/obsidian/obsidian.json'


def registrations(registry):
    try:
        with opened(None, registry, READ) as fd:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > (1<<20):
                return {}
            with os.fdopen(fd, 'rb', closefd=False) as handle:
                data = json.loads(handle.read((1<<20)+1))
        return {k:v["path"] for k,v in data['vaults'].items()
                if isinstance(v,dict) and isinstance(v.get("path"),str) and k}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}


def discover(registry):
    result = {}
    for registration, path in registrations(registry).items():
        try:
            record = vault_record(path, registration)
            result[record["id"]] = record
        except (ValueError, OSError):
            continue
    return result


def pick_vault():
    # Explicitly opened by a local admin. No browser-supplied file path.
    try:
        result = subprocess.run(['/usr/bin/osascript','-e',
            'POSIX path of (choose folder with prompt "选择 Obsidian 笔记库根目录。稍后在轻阅中勾选要发布的子目录。")'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=90, check=True)
    except (subprocess.SubprocessError, OSError):
        raise SourceIssue("cancelled") from None
    try:
        return vault_record(result.stdout.decode().rstrip('\r\n'))
    except (ValueError, OSError):
        raise SourceIssue("notvault") from None


@contextmanager
def allow_materialize():
    # Match the desktop reader's thread-scoped File Provider policy. Called
    # only on EDEADLK for a selected file, never when listing or searching.
    if sys.platform != 'darwin':
        raise SourceIssue()
    libc = ctypes.CDLL(None)
    get = getattr(libc,'getiopolicy_np',None)
    put = getattr(libc,'setiopolicy_np',None)
    if not get or not put:
        raise SourceIssue()
    before = get(3,1)
    if before < 0 or put(3,1,2) != 0:
        raise SourceIssue()
    try:
        yield
    finally:
        put(3,1,before)


def verify_regular(info, kind, *, allow_empty=False):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or hidden(info):
        raise SourceIssue('unsafe')
    if info.st_size < 1 and not allow_empty:
        raise SourceIssue('empty')
    if info.st_size > LIMIT[kind]:
        raise SourceIssue('large')


def owner(rules, path):
    """The nearest explicit directory decides, including exclusions."""
    here = path.rpartition('/')[0]
    exact = here
    while here:
        if here in rules:
            r = rules[here]
            if r['include'] and (r['deep'] or exact == here):
                return here
            return None
        here = here.rpartition('/')[0]
    return None


class Vault:
    def __init__(self, record, registry):
        self.record, self.registry = record, registry

    @contextmanager
    def root(self):
        rec = self.record
        if rec['registration'] and registrations(self.registry).get(rec['registration']) != rec['path']:
            raise SourceIssue('moved')
        with absolute(rec['path']) as fd, opened(fd,'.obsidian') as config:
            actual = key(rec['path'],rec['registration'],anchor(os.fstat(fd)),anchor(os.fstat(config)))
            if actual != rec['id']:
                raise SourceIssue('moved')
            yield fd

    @contextmanager
    def directory(self, root, path, expected=None):
        fd = os.dup(root)
        try:
            for name in parts(path) if path else ():
                nxt = os.open(name,DIR,dir_fd=fd)
                os.close(fd)
                fd = nxt
                if hidden(os.fstat(fd)) or nested_vault(fd):
                    raise SourceIssue('unsafe')
            uid = key(self.record['id'],path,anchor(os.fstat(fd)))
            if expected is not None and uid != expected:
                raise SourceIssue('moved')
            yield fd, uid
        finally:
            os.close(fd)

    def folders(self, path='', expected=None):
        rows = []
        with self.root() as root, self.directory(root,path,expected) as (fd,_):
            for name in os.listdir(fd):
                if not public_name(name):
                    continue
                try:
                    info = os.stat(name,dir_fd=fd,follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode) and not hidden(info):
                        with opened(fd,name) as selected:
                            if nested_vault(selected) or not os.path.samestat(info,os.fstat(selected)):
                                continue
                        sub = (path+'/' if path else '') + name
                        parts(sub)
                        rows.append(dict(path=sub,id=key(self.record['id'],sub,anchor(info))))
                except (OSError, SourceIssue):
                    continue
        return sorted(rows, key=lambda r:normalized(r['path']))

    def boundaries(self,rules,previous):
        """Also pin explicit exclusions by directory identity across renames."""
        pins={}
        with self.root() as root:
            for path,r in rules.items():
                saved=previous.get('pins',{}).get(path)
                if saved and previous['rules'][path]['id']==r['id']:
                    pins[path]=saved
                else:
                    with self.directory(root,path,r['id']) as (fd,_):
                        pins[path]=anchor(os.fstat(fd))
        return pins

    def inventory(self, rules, stop=lambda:False, automatic=False, pins=()):
        """Return only supported regular files reachable under explicit rules.
        Manual folders never discover new descendants during a background scan.
        """
        rows, issues = {}, {}
        visited = 0
        reserved=set(pins)
        boundaries={normalized(path) for path in rules}
        def walk(fd, path, deep):
            nonlocal visited
            if stop():
                raise SourceIssue('cancelled')
            if len(path.split('/')) >= 48 or len(path)>2700:
                raise SourceIssue('large')
            stamp = anchor(os.fstat(fd))
            for name in os.listdir(fd):
                visited += 1
                if visited > MAX_VISITS:
                    raise SourceIssue('large')
                if not public_name(name):
                    continue
                sub = path+'/'+name
                if normalized(sub) in boundaries:
                    continue
                try:
                    info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                    if hidden(info) or stat.S_ISLNK(info.st_mode):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if deep and anchor(info) not in reserved:
                            with opened(fd,name) as nested:
                                if not os.path.samestat(info,os.fstat(nested)):
                                    raise SourceIssue('moved')
                                if nested_vault(nested):
                                    issues[sub]='nested'
                                    continue
                                walk(nested,sub,deep)
                        continue
                    kind = TYPES.get(Path(name).suffix.lower())
                    if kind:
                        verify_regular(info,kind)
                        rows[sub]=dict(stamp=fingerprint(info),identity=anchor(info),parent=stamp,kind=kind,size=info.st_size,
                                       modified=info.st_mtime_ns)
                except SourceIssue as exc:
                    if exc.reason in ('cancelled','moved') or visited>MAX_VISITS:
                        raise
                    issues[sub]=exc.reason
                except OSError:
                    issues[sub]='unavailable'
        with self.root() as root:
            for path,rule in rules.items():
                if not rule['include'] or (automatic and not rule['auto']):
                    continue
                with self.directory(root,path,rule['id']) as (fd,_):
                    walk(fd,path,rule['deep'])
        return rows, issues

    def check(self, path, spec, root, rule, expected, load=False):
        # Re-open below the pinned root and selected folder for every read.
        if rule and not path.startswith(rule+'/'):
            raise SourceIssue('unsafe')
        segments = parts(path)
        name = segments.pop()
        kind = TYPES.get(Path(name).suffix.lower())
        if not kind or kind != spec['kind']:
            raise SourceIssue('unsafe')
        with self.directory(root,rule,expected) as (folder,_):
            inner='/'.join(segments[len(rule.split('/')):] if rule else segments)
            with self.directory(folder,inner) as (fd,_):
                if anchor(os.fstat(fd)) != spec['parent']:
                    raise SourceIssue('moved')
                def verify(info):
                    verify_regular(info,kind)
                    if fingerprint(info)!=spec['stamp']:
                        raise SourceIssue('stale')
                verify(os.stat(name,dir_fd=fd,follow_symlinks=False))
                if not load:
                    return
                with opened(fd,name,READ) as file:
                    verify(os.fstat(file))
                    with os.fdopen(file,'rb',closefd=False) as handle:
                        data = handle.read(spec['size']+1)
                    verify(os.fstat(file))
                    if len(data)!=spec['size']:
                        raise SourceIssue('stale')
                    return data

    def read(self, path, spec, rules):
        rule = owner(rules,path)
        if not rule:
            raise SourceIssue('unsafe')
        return self.read_checked(path,spec,rule,rules[rule]['id'])

    def read_checked(self, path, spec, rule, expected):
        def once():
            with self.root() as root:
                return self.check(path,spec,root,rule,expected,True)
        for delay in (.25, .75, None):
            try:
                return once()
            except OSError as exc:
                if exc.errno==errno.EDEADLK:
                    with allow_materialize():
                        return once()
                if delay is None or exc.errno not in (errno.EBUSY,errno.EAGAIN,errno.ETIMEDOUT,errno.EIO):
                    raise
                time.sleep(delay)

    def verify(self, rows, rules, stop=lambda:False):
        with self.root() as root:
            for path,r in rules.items():
                if r['include']:
                    with self.directory(root,path,r['id']):
                        pass
            for path,row in rows.items():
                if stop():
                    raise SourceIssue('cancelled')
                rule = owner(rules,path)
                if not rule:
                    raise SourceIssue('unsafe')
                self.check(path,row['spec'],root,rule,rules[rule]['id'])
