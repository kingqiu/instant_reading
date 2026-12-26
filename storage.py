"""Local vault I/O. Reading records, their index and immutable marked images."""
from __future__ import annotations

import codecs
import errno
import hashlib
import os
import re
import secrets
import stat
import sys
import threading
import unicodedata
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from configure import MINUTES_DIR as _MINUTES_DIR

NOTE_LIMIT = 16 * 1024 * 1024
ASSET_LIMIT = 50 * 1024 * 1024
MIMES = {
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
    '.webp': 'image/webp', '.gif': 'image/gif', '.bmp': 'image/bmp',
    '.avif': 'image/avif', '.heic': 'image/heic', '.heif': 'image/heif',
    '.tif': 'image/tiff', '.tiff': 'image/tiff', '.svg': 'image/svg+xml',
    '.pdf': 'application/pdf', '.html': 'text/html', '.htm': 'text/html',
}
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_SKIP = {'snapshots', 'node_modules', '__pycache__'}
_INTERNAL = {'library-state', 'diagnostics', 'creation-projects', 'audio'}
_CONFLICT = '文件已在别处修改、移动或删除。请先保留你的草稿，再重新读取。'
PICTURE_ROOT = 'Learning/reading-notes/attachments/qingyue'


def picture_path(sha):
    if not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{64}',sha):
        raise StoreError(403, '配图标识无效。')
    return PICTURE_ROOT+'/'+sha+'.jpg'


_CAPTURE_INDEX = 'Learning/reading-notes/.reading-index.json'
_CAPTURE_NOTE = re.compile(r'Learning/reading-notes/[0-9]{4}/(?:0[1-9]|1[0-2])/[^/]+\.md')


class StoreError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@contextmanager
def allow_download():
    # macOS <sys/resource.h>. Never change the process policy: the indexer
    # must not download the entire vault when it scans for searchable text.
    import ctypes
    materialize, thread, on = 3, 1, 2
    unavailable = 'macOS 未允许轻阅下载此文件。请在访达中将它设为离线可用后重试。'
    try:
        libc = ctypes.CDLL(None)
        get_policy, set_policy = libc.getiopolicy_np, libc.setiopolicy_np
    except (AttributeError, OSError):
        raise StoreError(503, unavailable) from None
    previous = get_policy(materialize, thread)
    if previous < 0 or set_policy(materialize, thread, on) != 0:
        raise StoreError(503, unavailable)
    try:
        yield
    finally:
        set_policy(materialize, thread, previous)


def read_cause(exc):
    if isinstance(exc, StoreError):
        return exc.__context__ if exc.status == 500 else None
    return exc


def cloud_blocked(error):
    return sys.platform == 'darwin' and getattr(read_cause(error), 'errno', None) == errno.EDEADLK


def allowed(path: str) -> bool:
    """Check relative names, including directories called by the index walker."""
    if (not isinstance(path, str) or not path or '\\' in path or '\x00' in path
            or re.search(r'[\ud800-\udfff]', path)):
        return False
    parts = unicodedata.normalize('NFC', path).casefold().split('/')
    if any(not p or p.startswith('.') or p in _SKIP for p in parts):
        return False
    if parts[0] == '工作台' or parts[:2] == ['raw', 'macprovault']:
        return False
    if parts[0] == 'reading capture' and len(parts) > 1 and parts[1] in _INTERNAL:
        return False
    if parts[:3] == ['learning', 'web', '_skills']:
        return False
    # Not a standalone library item, or a candidate for basename resolution.
    if parts[:4] == PICTURE_ROOT.lower().split('/'):
        return False
    if parts[:3] == ['learning', 'reading-notes', 'topic-miner']:
        return len(parts) == 3 or parts[3] == 'reports'
    return True


def _check(path: str, extensions) -> None:
    if not allowed(path) or Path(path).suffix.casefold() not in extensions:
        raise StoreError(403, '该文件不在可访问范围内。')


def _visible(fd: int) -> os.stat_result:
    info = os.fstat(fd)
    if getattr(info, 'st_flags', 0) & getattr(stat, 'UF_HIDDEN', 0):
        raise StoreError(403, '不支持隐藏文件。')
    return info


def _open(parent: int, name: str) -> BinaryIO:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        info = _visible(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise StoreError(403, '只支持普通文件。')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def _limited(stream: BinaryIO, limit: int) -> bytes:
    if os.fstat(stream.fileno()).st_size <= limit:
        data = stream.read(limit + 1)
        if len(data) <= limit:
            return data
    raise StoreError(413, f'文件超过 {limit // 1024**2} MB。')


def _note(path: str, raw: bytes) -> dict:
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise StoreError(415, '只支持 UTF-8 编码的 Markdown。') from None
    if '\x00' in text:
        raise StoreError(415, '文件含二进制数据，无法作为笔记打开。')
    return {'path': path, 'text': text, 'rev': hashlib.sha256(raw).hexdigest()}


def _encode(text: str, old: str, bom: bool) -> bytes:
    # Browsers normalize textarea newlines to LF. Keep the existing line endings.
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    endings = re.findall(r'\r\n|\r|\n', old)
    if endings:
        if len(set(endings)) == 1:
            text = text.replace('\n', endings[0])
        else:
            sequence = iter(endings)
            text = re.sub(r'\n', lambda _: next(sequence, endings[0]), text)
    try:
        data = text.encode('utf-8-sig' if bom else 'utf-8')
    except UnicodeEncodeError:
        raise StoreError(400, '内容含无效字符。') from None
    if len(data) > NOTE_LIMIT:
        raise StoreError(413, '笔记超过 16 MB。')
    return data


def _publish_new(fd: int, tmp: str, name: str):
    """Publish a complete file without overwriting a concurrent creation."""
    if sys.platform == 'darwin':
        # Darwin's RENAME_EXCL works on File Provider locations without hard links.
        import ctypes
        rename = ctypes.CDLL(None, use_errno=True).renameatx_np
        if rename(fd, os.fsencode(tmp), fd, os.fsencode(name), 0x00000004):
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
    else:
        os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        os.unlink(tmp, dir_fd=fd)


class _CaptureTarget:
    """One staged transaction target. Parent fd lives in the caller."""

    def __init__(self, store, stack, path, rev, text, *, label='阅读记录或索引'):
        self.store, self.path = store, path
        self.fd, self.name = stack.enter_context(store._parent(path, saving=True, create=not rev))
        self.original, self.before = self.snapshot()
        if (hashlib.sha256(self.before).hexdigest() if self.original else '') != rev:
            raise StoreError(409, _CONFLICT)
        if self.original and (not self.original.st_mode & 0o222 or self.original.st_uid != os.getuid()):
            raise StoreError(403, f'{label}只读，未修改。')
        if not isinstance(text, str) or not text or '\x00' in text:
            raise StoreError(400, f'{label}内容无效。')
        try:
            self.data = text.encode('utf-8-sig' if self.before and self.before.startswith(codecs.BOM_UTF8) else 'utf-8')
        except UnicodeEncodeError:
            raise StoreError(400, '内容含无效字符。') from None
        if len(self.data) > NOTE_LIMIT:
            raise StoreError(413, f'{label}超过 16 MB。')
        if self.original:
            store._backup(path, self.before)
        self.tmp, self.written = self.stage(stack, self.data)

    def snapshot(self):
        try:
            with _open(self.fd, self.name) as f:
                return os.fstat(f.fileno()), _limited(f, NOTE_LIMIT)
        except FileNotFoundError:
            return None, None

    def stage(self, stack, data):
        tmp = '.reader-' + secrets.token_hex(12) + '.tmp'
        def cleanup():
            try:
                os.unlink(tmp, dir_fd=self.fd)
            except FileNotFoundError:
                pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=self.fd)
        stack.callback(cleanup)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            if self.original:
                if os.fstat(fd).st_gid != self.original.st_gid:
                    os.fchown(fd, -1, self.original.st_gid)
                os.fchmod(fd, self.original.st_mode & 0o777)
            os.fsync(fd)
            return tmp, os.fstat(fd)

    def verify(self, published=False):
        expected, data = (self.written, self.data) if published else (self.original, self.before)
        with self.store._parent(self.path, saving=True) as (live, _):
            current, raw = self.snapshot()
            if (not os.path.samestat(os.fstat(live), os.fstat(self.fd)) or raw != data
                    or expected and (not os.path.samestat(expected, current)
                                     or expected.st_mode != current.st_mode)):
                raise StoreError(409, _CONFLICT)

    def publish(self):
        self.verify()
        if self.original:
            os.replace(self.tmp, self.name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        else:
            try:
                _publish_new(self.fd, self.tmp, self.name)
            except FileExistsError:
                raise StoreError(409, _CONFLICT) from None

    def rollback(self):
        # Only undo our own unchanged write. Never overwrite a subsequent external edit.
        with ExitStack() as stack:
            if self.original:
                tmp, _ = self.stage(stack, self.before)
                self.verify(published=True)
                os.replace(tmp, self.name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
            else:
                self.verify(published=True)
                os.unlink(self.name, dir_fd=self.fd)


class Storage:
    def __init__(self, root: Path, backup: Path):
        self.root = Path(root).absolute()
        self.backup = Path(backup).absolute()
        if self.root.is_symlink() or not self.root.is_dir():
            raise StoreError(403, '笔记库目录不可用。')
        if self.backup.is_symlink() or self.backup.resolve().is_relative_to(self.root.resolve()):
            raise StoreError(403, '备份目录必须独立于笔记库。')
        self._lock = threading.Lock()

    @contextmanager
    def _parent(self, path: str, saving: bool = False, *, create=False):
        """Open each component separately. Never follow a link in the vault."""
        *parts, name = path.split('/')
        fd = None
        try:
            fd = os.open(self.root, _DIR)
            for part in parts:
                try:
                    child = os.open(part, _DIR, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                    child = os.open(part, _DIR, dir_fd=fd)
                os.close(fd)
                fd = child
                _visible(fd)
            yield fd, name
        except FileNotFoundError:
            if saving:
                raise StoreError(409, _CONFLICT) from None
            raise StoreError(404, '该文件不存在或已移动。') from None
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EPERM, errno.ELOOP, errno.ENOTDIR, errno.EISDIR,
                               errno.ENAMETOOLONG, errno.ENXIO, errno.EROFS}:
                raise StoreError(403, '文件不可访问，请检查路径和权限。') from None
            raise StoreError(500, '文件读写失败，请检查磁盘空间和同步状态。') from None
        finally:
            if fd is not None:
                os.close(fd)

    def entries(self, folder: str):
        """List one directory. Only promote metadata, never open the child files."""
        if folder and not allowed(folder):
            raise StoreError(403, '该目录不在可访问范围内。')
        prefix = folder + '/' if folder else ''

        def collect(retrying):
            rows = []
            failed = 0
            # The trailing slash lets _parent reopen every component without
            # following links, even if a folder was replaced between attempts.
            with self._parent(prefix) as (fd, _), os.scandir(fd) as items:
                for entry in items:
                    path = prefix + entry.name
                    if not allowed(path):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        if not retrying and cloud_blocked(exc):
                            raise
                        failed += 1
                        continue
                    if not getattr(info, 'st_flags', 0) & getattr(stat, 'UF_HIDDEN', 0):
                        rows.append((path, info))
            return rows, failed

        try:
            return collect(False)
        except (StoreError, OSError) as exc:
            if not cloud_blocked(exc):
                raise
        # scandir can fail on its first iteration or halfway through. Publish
        # one complete listing so a second attempt never duplicates siblings.
        with allow_download():
            return collect(True)

    def open_asset(self, path: str) -> tuple[BinaryIO, str]:
        """Caller must close the stream and isolate active HTML/SVG content."""
        _check(path, MIMES)
        with self._parent(path) as (fd, name):
            return _open(fd, name), MIMES[Path(path).suffix.casefold()]

    def asset(self, path: str) -> tuple[bytes, str]:
        stream, mime = self.open_asset(path)
        with stream:
            return _limited(stream, ASSET_LIMIT), mime

    def read(self, path: str, *, limit: int = NOTE_LIMIT) -> dict:
        _check(path, {'.md'})
        with self._parent(path) as (fd, name), _open(fd, name) as stream:
            return _note(path, _limited(stream, min(limit, NOTE_LIMIT)))

    def picture(self, sha):
        with self._parent(picture_path(sha)) as (fd,name), _open(fd,name) as stream:
            raw = _limited(stream, 6 << 20)
        if hashlib.sha256(raw).hexdigest() != sha:
            raise StoreError(409, '配图副本校验未通过。')
        return raw

    def save_picture(self, jpeg):
        """Only server-rendered static frames. A matching name never overwrites an existing file."""
        if not (0 < len(jpeg) <= 6 << 20 and jpeg.startswith(b'\xff\xd8\xff') and jpeg.endswith(b'\xff\xd9')):
            raise StoreError(409, '没有可保存的静态配图。')
        sha = hashlib.sha256(jpeg).hexdigest()
        with self._lock, self._parent(picture_path(sha),True,create=True) as (fd,name):
            try:
                with _open(fd,name):
                    pass
            except FileNotFoundError:
                tmp = '.picture-'+secrets.token_hex(16)
                out = os.open(tmp, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600, dir_fd=fd)
                try:
                    with os.fdopen(out,'wb') as stream:
                        stream.write(jpeg)
                        stream.flush()
                        os.fsync(stream.fileno())
                    try:
                        _publish_new(fd,tmp,name)
                    except FileExistsError:
                        pass
                finally:
                    try:
                        os.unlink(tmp,dir_fd=fd)
                    except FileNotFoundError:
                        pass
            self.picture(sha)
        return sha

    def capture_read_index(self):
        """The only hidden file readable by the capture service, never via read()."""
        try:
            with self._lock, self._parent(_CAPTURE_INDEX) as (fd, name), _open(fd, name) as stream:
                return _note(_CAPTURE_INDEX, _limited(stream, NOTE_LIMIT))
        except StoreError as exc:
            if exc.status != 404:
                raise
            return dict(path=_CAPTURE_INDEX, text='', rev='')

    def capture_commit(self, path, rev, text, indexRev, indexText):
        """Stage and back up both before publishing. Serialize with ordinary note saves."""
        _check(path, {'.md'})
        if not _CAPTURE_NOTE.fullmatch(path):
            raise StoreError(403, '只能在阅读记录的年月目录中保存标注。')
        if not all(isinstance(v, str) for v in (rev, indexRev)):
            raise StoreError(400, '缺少记录或索引版本。')
        with self._lock, ExitStack() as stack:
            index = _CaptureTarget(self, stack, _CAPTURE_INDEX, indexRev, indexText)
            record = _CaptureTarget(self, stack, path, rev, text)
            index.verify()
            record.publish()
            try:
                record.verify(published=True)
                index.publish()
            except (StoreError, OSError):
                try:
                    record.rollback()
                except (StoreError, OSError):
                    raise StoreError(409, '记录或索引已变化，无法安全回退。请先核对记录，勿重复追加。') from None
                raise
            index.verify(published=True)
            record.verify(published=True)
            return {**_note(path, record.data), 'indexRev': hashlib.sha256(index.data).hexdigest()}

    def minutes_commit(self, path, rev, html, *, md_rev, md):
        """Replace one existing, revision-bound minutes pair, never create either file."""
        _check(path, {'.html'})
        if Path(path).parent != _MINUTES_DIR:
            raise StoreError(403, '仅支持本机指定的会议纪要目录内的文件。')
        companion = str(Path(path).with_suffix('.md'))
        _check(companion, {'.md'})
        # Empty revisions would switch _CaptureTarget into create mode.
        if not all(isinstance(r, str) and re.fullmatch(r'[0-9a-f]{64}', r) for r in (rev, md_rev)):
            raise StoreError(400, '缺少 HTML 或 Markdown 的原始版本。')
        with self._lock, ExitStack() as stack:
            page = _CaptureTarget(self, stack, path, rev, html, label='纪要 HTML')
            note = _CaptureTarget(self, stack, companion, md_rev, md, label='纪要 Markdown')
            targets = (page, note)
            published = []
            try:
                for target in targets:
                    target.verify()
                for target in targets:
                    if target.data != target.before:
                        target.publish()
                        published.append(target)
                for target in targets:
                    target.verify(published=target in published)
            except (StoreError, OSError):
                incomplete = False
                for target in reversed(published):
                    try:
                        target.rollback()
                    except (StoreError, OSError):
                        incomplete = True
                if incomplete:
                    raise StoreError(409, '保存中断，无法安全恢复全部原件。请核对两份纪要和保存前备份。') from None
                raise
            return dict(rev=hashlib.sha256(page.data).hexdigest(), mdRev=hashlib.sha256(note.data).hexdigest())

    def _backup(self, path: str, raw: bytes):
        try:
            self.backup.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.backup.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or self.backup.resolve().is_relative_to(self.root.resolve())):
                raise StoreError(403, '备份目录不安全，未修改原文。')
            # A pre-existing parent may have a different user-selected mode.
            # Protect each snapshot independently without chmod'ing its ancestors.
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S-') + secrets.token_hex(5)
            folder = self.backup / stamp
            folder.mkdir(mode=0o700)
            target = folder / path
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
        except OSError:
            raise StoreError(507, '无法完成本地备份，未修改原文。') from None

    def save(self, path: str, text: str, rev: str, *, exact=False) -> dict:
        _check(path, {'.md'})
        if not isinstance(text, str) or '\x00' in text or not isinstance(rev, str) or not rev:
            raise StoreError(400, '缺少有效的正文或原始版本。')
        with self._lock, self._parent(path, saving=True) as (fd, name):
            with _open(fd, name) as source:
                original = os.fstat(source.fileno())
                raw = _limited(source, NOTE_LIMIT)
            old = _note(path, raw)
            if old['rev'] != rev:
                raise StoreError(409, _CONFLICT)
            if exact:
                data=text.encode('utf-8-sig' if raw.startswith(codecs.BOM_UTF8) else 'utf-8')
                if len(data)>NOTE_LIMIT:raise StoreError(413,'笔记超过 16 MB。')
            else:
                data = _encode(text, old['text'], raw.startswith(codecs.BOM_UTF8))
            if data == raw:
                return old
            if not original.st_mode & 0o222 or original.st_uid != os.getuid():
                raise StoreError(403, '文件只读或属于其他用户。')
            self._backup(path, raw)
            tmp = '.reader-' + secrets.token_hex(12) + '.tmp'
            temp_fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
            try:
                with os.fdopen(temp_fd, 'wb') as out:
                    out.write(data)
                    out.flush()
                    if os.fstat(out.fileno()).st_gid != original.st_gid:
                        os.fchown(out.fileno(), -1, original.st_gid)
                    os.fchmod(out.fileno(), original.st_mode & 0o777)
                    os.fsync(out.fileno())
                # Recheck both the directory and file after backup and temporary write.
                with self._parent(path, saving=True) as (current, leaf), _open(current, leaf) as live:
                    latest = os.fstat(live.fileno())
                    if (not os.path.samestat(os.fstat(fd), os.fstat(current))
                            or not os.path.samestat(original, latest)
                            or original.st_mode != latest.st_mode
                            or _limited(live, NOTE_LIMIT) != raw):
                        raise StoreError(409, _CONFLICT)
                    os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(tmp, dir_fd=fd)
                except FileNotFoundError:
                    pass
            return _note(path, data)
