"""Only project already-authorized editions. No path from the browser is accepted."""
import hashlib
import hmac
import json
import os
import unicodedata

from transport import encode, require


def digest(*values):
    return hashlib.sha256(encode(values)).hexdigest()


def browser_id(uid, row):
    # An equality label, never a login secret. A key rotation on unlock or a
    # fresh transport grant must not split the saved browser's offline queue.
    return digest("offline-browser-1", uid, row["pin"], row["created"])


def notice_key(store):
    """Private to this installation. A notice can never grant reader access."""
    from mobile_store import atomic_write, private_file
    path = store.root / "offline-notices"
    try:
        fd = private_file(path, os.O_RDONLY)
    except FileNotFoundError:
        key = os.urandom(32)
        atomic_write(path, key)
        return key
    with os.fdopen(fd, "rb") as stream:
        key = stream.read(33)
    if len(key) != 32:
        raise ValueError("invalid offline notice key")
    return key


def notice(store, scope):
    return hmac.digest(store.notice_key, b"withdraw-1:" + scope.encode("ascii"), "sha256").hex()


def withdrawn(store, ticket):
    """Positive denial only. Never answer a guess, lease loss or temporary outage."""
    from mobile_store import hex_id
    if not hex_id(ticket, 128):
        return False
    scope = ticket[:64]
    if not hmac.compare_digest(notice(store, scope), ticket[64:]):
        return False
    with store.lock:
        return (not store.failed.is_set() and
                all(browser_id(i, row) != scope for i, row in store.data["records"].items()))


def original_browsers(store):
    from mobile_store import atomic_write, private_file, hex_id
    path = store.root / "offline-original.json"
    try:
        fd = private_file(path, os.O_RDONLY)
    except FileNotFoundError:
        # Called under the lifetime instance lock before accepting new pairs.
        original = sorted(browser_id(i, r) for i, r in store.data["records"].items())
        atomic_write(path, encode(original))
        return frozenset(original)
    with os.fdopen(fd, "rb") as stream:
        raw = stream.read(4096)
    try:
        ids = json.loads(raw)
        if type(ids) is list and len(ids) <= 12 and all(hex_id(i, 64) for i in ids):
            return frozenset(ids)
    except (TypeError, ValueError):
        pass
    # Never enroll newer browsers if the migration record cannot be verified.
    return frozenset()


def catalog(view):
    """Index once per immutable publication, including approved older editions.
    The same article can be authorized by two independent sources. File identity
    and the vault separate a different file later put at the same path.
    """
    if hasattr(view, "_offline_sources"):
        return view._offline_sources
    by_source, by_id = {}, {}
    typeset = set()
    formatted = set()
    stars = getattr(view, "stars", None)
    folder = getattr(view, "directory", view)

    def add(vault, rows, lookup, assets):
        if not vault:
            return
        for path, row in rows.items():
            uid = row["id"]
            if uid not in lookup:
                continue
            spec = row["spec"]
            source = digest("offline-edition-1", vault["id"], spec["kind"], spec["identity"],
                            unicodedata.normalize("NFC", path))
            by_id[uid] = (source, assets)
            if row.get("layout"):
                typeset.add(uid)
            if row.get("formatKey"):
                formatted.add(uid)
            by_source.setdefault(source, []).append(uid)

    if stars:
        add(stars.vault, stars.rows, stars.lookup, stars.assets)
    if folder:
        add(folder.manifest["vault"], folder.manifest["rows"], folder.lookup, folder.assets)
    view._offline_typeset = typeset
    view._offline_formatted = formatted
    view._offline_sources = by_source, by_id
    return by_source, by_id


def available(view, sources, data):
    from mobile_store import hex_id
    require(type(sources) is list and 0 < len(sources) <= 64 and
            all(hex_id(item, 64) for item in sources))
    index, _ = catalog(view)
    allowed = {}
    for source in sources:
        routes = []
        for uid in index.get(source, ()):
            book = view.lookup[uid]
            route = dict(id=uid, version=book["version"], starred=bool(book.get("starred")))
            if uid in view._offline_typeset:
                route["typeset"] = True
            if uid in view._offline_formatted:
                route["formatted"] = True
            points = data.get("starPoints" if route["starred"] else "folderPoints", {})
            point = points.get(uid)
            if point and point["version"] == route["version"]:
                route.update(position=point["position"], rev=point["rev"])
            routes.append(route)
        if routes:
            allowed[source] = routes
    return dict(allowed=allowed)


def detail(view, book, known):
    from mobile_store import hex_id
    require(type(known) is list and len(known) <= 8 and all(hex_id(t, 64) for t in known))
    _, by_id = catalog(view)
    source, assets = by_id[book["id"]]
    # Only these fields participate in content reuse. Other per-reader state,
    # edition selection and image positions must always come from this request.
    body = digest("blocks-1", source, book["blocks"])
    images = [assets[m["url"]] for m in book["media"]]
    result = dict(book, offline=dict(source=source, body=body, images=images))
    if body in known:
        result.pop("blocks")
    return result
