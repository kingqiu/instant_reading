"""Per-login 4C process and a same-user local control socket. No browser control URL in logs."""
import os
from pathlib import Path
import signal
import socket
import stat
import threading

from mobile_store import private_dir
from private_link import NotReady, check_routes, idle, inspect_status, read_json
from resident import Resident
from transport import Refusal, receive_packet, send_packet

LABEL = "me.qingyue.mobile4c"


def directory():
    return Path.home() / "Library" / "Application Support" / "QingYue4C"


def request(root, action, **fields):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15 if action == "network" else 10)
        sock.connect(str(root / "control.sock"))
        send_packet(sock, {"action":action,**fields})
        return receive_packet(sock, 2048)


def network_checks(target=None):
    # Output categories only, even for malformed vendor CLI output.
    report = {}
    try:
        net = inspect_status(read_json("status", "--json"))
        report.update(private="ready", onlinePhones=len(net.devices))
    except NotReady as exc:
        report.update(private=str(exc))
    for service in ("serve", "funnel"):
        try:
            config = read_json(service, "status", "--json")
            check_routes(config, target)
            report[service] = "empty" if idle(config) else "other"
        except NotReady as exc:
            report[service] = "occupied" if str(exc) == "occupied" else "unknown"
    return report


def quick_pair(app, action, fields):
    """Same-user control socket only. Never choose a new vault or change phones."""
    with app.lock:
        record=app.stars.vault
        if not (record and app.enabled and app.store.data.get("bindings")):
            return {"error":"inactive"}
        if not app.stars.link.running():
            return {"error":"starting"}
        peer=app.stars.table["peer"]
    try:
        if action=="pair-choice" and not fields:
            choices=app.stars.link.list_devices()["devices"]
            if len(choices)!=1 or (peer and choices[0]["id"]!=peer["pin"][:24]):
                return {"error":"choose"}
            return dict(choices[0],vault=record["id"],library=Path(record["path"]).name,
                        replace=bool(peer))
        if (action=="pair-allow" and fields.keys()=={"id","vault","replace"}
                and fields["vault"]==record["id"] and type(fields["replace"]) is bool):
            app.stars.link.allow(fields["id"],record,local=True,replace=fields["replace"])
            return {"allowed":True}
    except (Refusal,NotReady,OSError,ValueError):
        return {"error":"unavailable"}
    return {"error":"invalid"}


def report(app, action, **fields):
    if action in ("pair-choice","pair-allow"):
        return quick_pair(app,action,fields)
    if fields:
        return {"error":"invalid"}
    if action == "network":
        return network_checks(app.phone.target)
    with app.lock:
        if action == "desktop":
            return app.desk.launch()
        if action == "open":
            return dict(url=app.admin_url, code=app.issue_code())
        if action == "status":
            app.command("state")
            active = app.phone.state()["phase"]
            if active == "off" and app.store.data["bindings"]:
                active = "resuming"
            return dict(service=LABEL, healthy=app.healthy(), enabled=app.enabled,
                        route=active, saved=len(app.store.data["records"]),
                        shelf=len(app.store.published.books) if app.store.published else len(app.grants),
                        isolated=app.checks, build=Path(__file__).resolve().parents[1].name)
    return {"error":"unknown"}


def serve(root=None):
    os.umask(0o077)
    root = private_dir(root or directory())
    finish = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: finish.set())
    path = root / "control.sock"
    with Resident(root) as app, socket.socket(socket.AF_UNIX) as manager:
        try:
            # Only replace our own orphan after acquiring the exclusive state lock.
            if path.exists() or path.is_symlink():
                info = path.lstat()
                if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                    raise ValueError("unsafe control socket")
                path.unlink()
            manager.bind(str(path))
            sock_stat = path.lstat()
            manager.listen(4)
            manager.settimeout(.4)
            while not finish.is_set():
                if not app.healthy():
                    raise RuntimeError("4C stopped")
                try:
                    client, _ = manager.accept()
                except socket.timeout:
                    continue
                with client:
                    client.settimeout(1.5)
                    try:
                        req = receive_packet(client, 128)
                        if type(req) is dict and type(req.get("action")) is str:
                            action=req.pop("action")
                            if not req or (action=="pair-allow" and req.keys()=={"id","vault","replace"}):
                                send_packet(client,report(app,action,**req))
                    except (OSError, EOFError, ValueError, AttributeError):
                        continue
        finally:
            if "sock_stat" in locals() and path.exists() and os.path.samestat(sock_stat, path.lstat()):
                path.unlink()
