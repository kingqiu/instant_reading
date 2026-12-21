"""4C per-edition positions. Times refer to the gesture, never to its retry."""
import re

from transport import require


def valid_order(order):
    return (type(order) is dict and order.keys()=={"page","seq","start","end"}
            and type(order["page"]) is str and re.fullmatch("[0-9a-f]{32}",order["page"])
            and type(order["seq"]) is int and 0 < order["seq"] < 2**53
            and type(order["start"]) is int and type(order["end"]) is int
            and (order["start"]==order["end"]==0 or
                 0 < order["start"] <= order["end"] < 2**53
                 and order["end"]-order["start"] <= 30000))


def after(old, order, seen):
    """Same page, causal acknowledgement, or disjoint time intervals.

    Keep the confirmed point on ambiguity. A page id is random per load, not
    an identifier for the phone. Positions may intentionally go backwards.
    """
    if not old or order is None:
        return True
    other=old.get("order")
    if other and order["page"]==other["page"]:
        return order["seq"]>other["seq"]
    if seen>=old["rev"]:
        return True
    return bool(other and other["end"] and order["start"]>other["end"])


def peers(stars,directory):
    """Join only independently approved copies of the exact same source."""
    if not stars or not directory or stars.vault!=directory.manifest["vault"]:
        return {}
    result={}
    for path,a in stars.rows.items():
        b=directory.manifest["rows"].get(path)
        if (b and a["id"] in stars.lookup and b["id"] in directory.lookup
                and a["count"]==b["count"] and a["copies"]==b["copies"]
                and all(a["spec"][k]==b["spec"][k] for k in ("kind","identity","stamp"))):
            result[a["id"]]=b["id"]
            result[b["id"]]=a["id"]
    return result


def matches(books,uid,p):
    book=books.get(uid)
    return bool(book and p and book["version"]==p["version"] and p["position"]<book["count"])


def latest_star(data):
    points=data.get('starPoints',{})
    last=data.get('starLast')
    return last if last in points else max(points,key=lambda i:points[i]['rev'],default=None)


def refresh_points(data, updates, view, directory, stars, suspended):
    """Keep hidden points during separate restore jobs, never grant access via them."""
    lookup=view.lookup if view else {}
    old=data.get('progress')
    visible=old
    for field,permission,source,waiting in (
            ('starPoints','starTable',stars,suspended),
            ('folderPoints','publication',directory,not directory)):
        points=data.get(field,{})
        if not updates.get(permission,data.get(permission)):
            points={}
        elif source and not waiting:
            points={i:p for i,p in points.items() if matches(source.lookup,i,p)}
        updates[field]=points
    # A second route to a previously read file may have just become available.
    twins=getattr(view,'twins',{})
    for uid,other in twins.items():
        if uid not in stars.lookup:
            continue
        left,right=updates['starPoints'].get(uid),updates['folderPoints'].get(other)
        if left and (not right or left['rev']>right['rev']):
            updates['folderPoints'][other]=dict(left,version=lookup[other]['version'])
        elif right and (not left or right['rev']>left['rev']):
            updates['starPoints'][uid]=dict(right,version=lookup[uid]['version'])
    last=latest_star({**data,**updates})
    updates['starLast']=last
    if old and not matches(lookup,old["id"],old):
        visible=None
        if any(old['id'] in updates[f] for f in ('starPoints','folderPoints')):
            # Independent background restores may complete in either order.
            # Do not switch the shortcut until its original source is checked.
            updates['progress']=old
            return None
        # A distinct, still-approved route to the same position may survive
        # withdrawal. A revision is unique except for these exact twins.
        for field in ('starPoints','folderPoints'):
            twin=next((dict(id=i,version=p["version"],position=p["position"],rev=p["rev"])
                       for i,p in updates[field].items()
                       if p['rev']==old['rev'] and matches(lookup,i,p)),None)
            if twin:
                visible=twin
                break
    updates['progress']=visible
    return visible


def changes(data,view,point,order,seen,now):
    """Atomic update. A delayed second article can keep its own position
    without displacing either the shelf shortcut or the computer shortcut.
    """
    uid=point['id']
    if order is not None:
        require(valid_order(order) and type(seen) is int and 0<=seen<=data['counter'])
        require(order['start']<=now and order['end']<=now+30000)
        if order['end']:
            order=dict(order,end=min(now,order['end']))
    def previous(i):
        return data.get('starPoints',{}).get(i) or data.get('folderPoints',{}).get(i)
    prior=previous(uid)
    if not after(prior,order,seen):
        return {}
    current=data.get('progress')
    updates=dict(counter=point['rev'])
    if not current or after(previous(current['id']) or current,order,seen):
        updates['progress']=point
    value={k:v for k,v in point.items() if k!='id'}
    if order is not None:
        value['order']=order
    star=latest_star(data)
    for i in (uid,getattr(view,'twins',{}).get(uid)):
        if not i:
            continue
        book=view.lookup[i]
        is_star=book.get('starred')
        field='starPoints' if is_star else 'folderPoints'
        updates[field]={**data.get(field,{}),i:dict(value,version=book['version'])}
        if is_star and (not star or after(previous(star),order,seen)):
            updates['starLast']=i
    return updates
