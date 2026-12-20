"""Check the unpacked 4C distribution under a disposable launchd job on this Mac.

Only the network status action talks to the installed Tailscale client. No routes
are enabled, and no real application directory, database or login item is used.
"""
from pathlib import Path
import os
import secrets
import subprocess
import sys
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from install4c import Installation, BASE, FILES, OPEN, STOP, DESK, wheel_list, atomic_write
from service4c import request, network_checks
from test_rehearsal import Client, choose


def check(distribution):
    assert all((distribution / name).read_bytes() == (BASE.parent / name).read_bytes()
               for name in FILES)
    original = network_checks()
    label = "me.qingyue.test4c." + secrets.token_hex(6)
    wheels = distribution / "wheels"
    with tempfile.TemporaryDirectory(prefix="qy-home-", dir="/private/tmp") as temp:
        home = Path(temp)
        root = home / "Library/Application Support/QingYue4C"
        agent = Installation(root, home / "Library/LaunchAgents", home / "Applications/轻阅4C", label)
        assert not agent.loaded()
        try:
            info = agent.install(distribution, wheels)
            build = root / "versions" / info["build"]
            assert info["isolated"] == dict(readDenied=2, writeDenied=2, outboundDenied=True)
            assert info["healthy"] and info["route"] == "off" and not info["saved"]
            assert (root / "control.sock").stat().st_mode & 0o077 == 0
            assert root.stat().st_mode & 0o777 == 0o700
            assert agent.plist.stat().st_mode & 0o777 == 0o600
            assert agent.own_plist() == agent.config(build)
            print("PASS distribution matches sources, empty shelf, local control and launchd file permissions",flush=True)
            shortcuts = agent.shortcuts(build)
            assert set(shortcuts) == {OPEN, STOP, DESK}
            assert request(root, "desktop")=={"error":"inactive"}
            for script in shortcuts.values():
                assert os.fsencode(home) not in script
                subprocess.run(["/bin/zsh", "-n"], input=script, check=True, timeout=3)
            print("PASS open/stop/desktop shell syntax and disabled-by-default local desk",flush=True)
            assert request(root, "network") == original
            assert original["private"] == "ready" and original["serve"] == original["funnel"] == "empty"
            print("PASS launchd process can read private status, Serve and Funnel empty",flush=True)
            item = request(root, "open")
            admin = Client(item["url"])
            admin.admin("login", code=item["code"])
            before = admin.admin("state")
            assert before["persistent"] and before["phone"]["phase"] == "off"
            view = admin.admin("phone-list")
            assert view["phase"] in {"choose", "waiting"}
            assert admin.admin("state")["phone"]["phase"] == "off"
            print("PASS discover iOS devices without activating a route or certificate",flush=True)
            ticket = admin.admin("preview", revision=before["revision"], selection=[choose("coast")])["ticket"]
            admin.admin("publish", ticket=ticket)
            damaged = home/"damaged"
            damaged.mkdir()
            for key in wheel_list():
                atomic_write(damaged / key, b"broken test data")
            try:
                agent.install(distribution, damaged)
            except ValueError as err:
                assert str(err) == "wheel verification failed"
            else:
                raise AssertionError("broken archive accepted")
            assert request(root, "status")["shelf"] == 1
            assert admin.admin("state")["persistent"]
            print("PASS invalid dependency refused before interruption, authorized shelf retained",flush=True)
            agent.stop()
            assert not agent.loaded() and not agent.plist.exists()
            assert (root / "state.json").exists()
            assert not (root / "control.sock").exists()
            again = agent.install(distribution, wheels)
            assert again["healthy"] and again["shelf"] == 1 and again["route"] == "off"
            print("PASS explicit stop disables login, reinstall restores only the same approved publication",flush=True)
        finally:
            agent.stop()
            assert not agent.loaded() and not agent.plist.exists()
            assert original == network_checks()
            print("PASS removed disposable launch item, no change to Serve or Funnel",flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    check(Path(sys.argv[1]).resolve())
