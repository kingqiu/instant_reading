"""On-demand reads and scoped macOS policies. Synthetic files only."""
import ctypes
import threading
import errno
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_backend as base
import server
import storage
from storage import StoreError


def run_read(operation):
    return server.cloud_read(type("Fixture", (), {"root": Path("/fake")})(), "sample.md", operation)


@unittest.skipUnless(sys.platform == "darwin", "macOS File Provider")
class Materialization(unittest.TestCase):
    def setUp(self):
        self.lib = ctypes.CDLL(None)
        self.original = self.lib.getiopolicy_np(3, 1)
        self.process = self.lib.getiopolicy_np(3, 0)
        self.assertEqual(0, self.lib.setiopolicy_np(3, 1, 1))
        self.addCleanup(self.lib.setiopolicy_np, 3, 1, self.original)
        self.seen = []

    def check_restored(self):
        self.assertEqual(self.lib.getiopolicy_np(3, 1), 1)
        self.assertEqual(self.lib.getiopolicy_np(3, 0), self.process)

    def materialize(self):
        current = self.lib.getiopolicy_np(3, 1)
        self.seen.append(current)
        if current != 2:
            raise OSError(errno.EDEADLK, "synthetic placeholder")
        return b"ready"

    def test_raw_pread(self):
        self.assertEqual(run_read(self.materialize), b"ready")
        self.assertEqual(self.seen, [1, 2])
        self.check_restored()

    def test_storage_wrapper(self):
        def read():
            try:
                return self.materialize()
            except OSError:
                raise StoreError(500, "generic") from None

        self.assertEqual(run_read(read), b"ready")
        self.assertEqual(self.seen, [1, 2])
        self.check_restored()

    def test_network_wait_after_download_enabled(self):
        def read():
            data = self.materialize()
            if len(self.seen) == 2:
                raise OSError(errno.EAGAIN, "wait")
            return data

        with patch.object(server, "_RETRY_DELAYS", (0,)):
            self.assertEqual(run_read(read), b"ready")
        self.assertEqual(self.seen, [1, 2, 2])
        self.check_restored()

    def test_repeated_denial(self):
        def read():
            self.seen.append(self.lib.getiopolicy_np(3, 1))
            raise OSError(errno.EDEADLK, "synthetic placeholder")

        with self.assertRaises(StoreError) as result:
            run_read(read)
        self.assertEqual(result.exception.status, 503)
        self.assertEqual(self.seen, [1, 2])
        self.check_restored()

    def test_no_change_for_local_or_forbidden(self):
        self.assertEqual(run_read(lambda: self.lib.getiopolicy_np(3, 1)), 1)
        with patch.object(server, "_allow_download", side_effect=AssertionError):
            for code in (errno.ENOENT, errno.EACCES, errno.ENOSPC, errno.EIO):
                with self.assertRaises(OSError):
                    run_read(lambda: (_ for _ in ()).throw(OSError(code, "unavailable")))
        self.check_restored()


class CloudReads(unittest.TestCase):
    setUp = base.TestBackend.setUp
    close_service = base.TestBackend.close_service
    wait_for = base.TestBackend.wait_for
    request = base.TestBackend.request
    post = base.TestBackend.post
    media = base.TestBackend.media

    def test_delayed(self):
        orig = storage._open
        for path in (base.NOTE, base.HTML, base.PHOTO, base.DOC):
            calls = []

            def flaky(fd, name):
                if (
                    name == Path(path).name
                    and threading.current_thread() is not self.srv.index.thread
                ):
                    calls.append(name)
                    if len(calls) < 3:
                        raise BlockingIOError(errno.EAGAIN, "wait")
                return orig(fd, name)

            with patch.object(storage, "_open", flaky), patch.object(
                server, "_RETRY_DELAYS", (0, 0)
            ):
                if path in (base.PHOTO, base.DOC):
                    self.media(path)
                else:
                    self.post("/read", path=path)
                self.assertEqual(len(calls), 3)

    def test_permanent(self):
        for code in (errno.EACCES, errno.ENOSPC, errno.ENOENT):
            with patch.object(self.srv.index, "detail", side_effect=OSError(code, "fail")) as f:
                self.request("/read", {"path": base.NOTE}, expected=500)
                self.assertEqual(f.call_count, 1)

    def test_placeholder(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        store = Mock(root=Path("/fake"))
        with patch.object(
            Path, "lstat", return_value=SimpleNamespace(st_flags=0x40000000)
        ), patch.object(server, "_RETRY_DELAYS", (0, 0, 0, 0)):
            op = Mock(side_effect=OSError(errno.EIO, "io"))
            with self.assertRaises(storage.StoreError) as e:
                server.cloud_read(store, "test.md", op)
            self.assertEqual((e.exception.status, op.call_count), (503, 5))

    def test_metadata_without_cover(self):
        with patch.object(server, "ready_asset", side_effect=StoreError(403, "no access")):
            self.assertEqual(self.post("/read", path=base.PHOTO, album=True)["kind"], "image")
            self.request("/read", {"path": base.PHOTO}, expected=403)
            self.request("/read", {"path": base.DOC, "album": True}, expected=403)
        self.request("/read", {"path": "not-in-index.png", "album": True}, expected=404)
