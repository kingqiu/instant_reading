"""Build a deterministic, offline Mac installer without using the user's home or vault.

Example from the light reader source directory, using two wheel directories:
python3 -IB mobile/build4c.py OUT.zip WHEELS313 WHEELS314
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install4c import BASE, local_files

LAUNCH = "安装轻阅4C.command"
TESTS = ("test_rehearsal", "test_private", "test_resident", "test_multi_phone", "test_folders", "test_star_rules", "test_picture_reader", "test_reader_layout", "check_agent")
LABEL = "QingYue4C"


def build(destination, sources):
    content = local_files(BASE.parent)
    content[LAUNCH] = (BASE.parent / LAUNCH).read_bytes()
    for name in TESTS:
        content[f"mobile/tests/{name}.py"] = (BASE / "tests" / f"{name}.py").read_bytes()
    pinned = json.loads(content["mobile/runtime-wheels.json"])
    for name, expected in pinned.items():
        if Path(name).name != name or not name.endswith(".whl"):
            raise ValueError("unexpected wheel name")
        wheel = next((p/name for p in sources if (p/name).is_file()), None)
        if wheel is None or wheel.is_symlink():
            raise ValueError(f"missing wheel {name}")
        raw = wheel.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"wheel checksum mismatch {name}")
        content["wheels/" + name] = raw
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        path = Path(temp.name)
        try:
            with ZipFile(temp, "w") as archive:
                for name, data in sorted(content.items()):
                    entry = ZipInfo(LABEL + "/" + name)
                    entry.create_system = 3
                    mode = 0o700 if name == LAUNCH else 0o600
                    entry.external_attr = (stat.S_IFREG | mode) << 16
                    archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
            temp.flush()
            with ZipFile(path) as archive:
                if archive.testzip() or len(archive.infolist()) != len(content):
                    raise ValueError("archive verification failed")
            os.replace(path, destination)
        finally:
            if path.exists():
                path.unlink()
    print("Verified", len(content), "files. SHA-256", hashlib.sha256(destination.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("sources", type=Path, nargs="+")
    args = parser.parse_args()
    build(args.destination, args.sources)
