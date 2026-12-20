"""Use a disposable launchd label and isolated home for the resident-process test."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from install4c import Installation, BASE, launch
from service4c import request
from test_rehearsal import Client, choose


def test(wheels):
    label = "me.qingyue.test4c." + secrets.token_hex(6)
    with tempfile.TemporaryDirectory(prefix="qytest-", dir="/private/tmp") as temp:
        root = Path(temp)
        setup = Installation(root, root/"agents", root/"apps", label)
        assert not setup.loaded()
        try:
            info = setup.install(BASE.parent, wheels)
            assert setup.loaded() and info["healthy"] and info["shelf"] == 0
            assert info["route"] == "off" and not info["saved"]
            print("PASS new job, private control socket, empty shelf, no shared route",flush=True)
            assert setup.install(BASE.parent, wheels) == info
            assert (root/"state.json").stat().st_mode & 0o777 == 0o600
            first = request(root, "open")
            admin = Client(first["url"])
            admin.admin("login", code=first["code"])
            state = admin.admin("state")
            ticket = admin.admin("preview",revision=state["revision"],selection=[choose("coast")])["ticket"]
            admin.admin("publish",ticket=ticket)
            admin.admin("access",enabled=False)
            second = request(root, "open")
            assert first["code"] != second["code"]
            admin.admin("state",401)
            print("PASS idempotent install, approval, local one-time admin, durable disable",flush=True)
            assert launch("kill","SIGKILL",setup.target).returncode == 0
            for _ in range(100):
                try:
                    new = request(root,"open")
                    if new["url"] != first["url"]:
                        break
                except (ConnectionError, OSError, EOFError):
                    pass
                time.sleep(.25)
            else:
                raise AssertionError("KeepAlive restart did not finish")
            info = setup.wait()
            assert info["shelf"] == 1 and not info["enabled"] and info["route"] == "off"
            admin = Client(new["url"])
            admin.admin("login",401,code=first["code"])
            admin.admin("login",code=new["code"])
            print("PASS launchd KeepAlive recovery and old admin code refused",flush=True)
            setup.unload()
            assert not setup.loaded()
            again = setup.reopen()
            assert again["shelf"] == 1 and not again["enabled"] and again["healthy"]
            print("PASS bootstrap from the saved login item with the same publication and access state",flush=True)
        finally:
            setup.stop()
            assert not setup.loaded() and not setup.plist.exists()
            print("PASS temporary launch item removed",flush=True)


if __name__ == "__main__":
    test(Path(sys.argv[1]).resolve())
