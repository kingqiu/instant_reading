"""The original private HTTPS address, two independent roles.

The Mac client never receives a phone cookie, an admin session, document bytes,
a list of vault contents, or a folder operation. A separate opt-in permits
personal annotations for readable editions, on the same signed connection.
The Mini grants a single enrollment to one verified
Mac. Only the two services ever handle enrollment credentials.
"""
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import select
import socket
import socketserver
import ssl
import threading
import time

import private_link as ts
from star_source import nfc
from transport import LOOPBACK,Refusal,encode,parse_body,require
from vault_source import MAX_VISITS,parts,public_name

ENDPOINT='/computer/stars/v1'
MAX_INPUT=512*1024
MAX_REPLY=8<<20
PROOF=re.compile(r'[0-9a-f]{64}')
SKEW=90
ALLOW_FOR=1800
SAMPLE_COUNT=8


def signed(secret,label,item):
    msg=json.dumps([label,item],sort_keys=True,ensure_ascii=False,separators=(',',':'),
                   allow_nan=False).encode()
    return hmac.digest(secret.encode('ascii'),msg,'sha256').hex()


def binder(secret,path,raw):
    labels=[]
    parent=''
    for name in parts(path):
        parent=signed(secret,'component',[parent,nfc(name)])
        labels.append(parent)
    return [labels,signed(secret,'file',[parent,hashlib.sha256(raw).hexdigest()])]


def verify_vault(vault,secret,samples,stop):
    """Match only candidate paths. An unrelated cloud folder can be unreadable.
    No directory dump, filename, raw file hash or sample text crosses the wire.
    """
    require(type(samples) is list and 1<=len(samples)<=SAMPLE_COUNT)
    wanted={}
    leaves=set()
    for s in samples:
        require(type(s) is list and len(s)==2 and type(s[0]) is list and 1<=len(s[0])<=48
                and all(type(k) is str and PROOF.fullmatch(k) for k in s[0]+[s[1]]))
        require(s[0][-1] not in leaves)
        leaves.add(s[0][-1])
        parent=''
        for label in s[0]:
            wanted.setdefault(parent,set()).add(label)
            parent=label
    cache={}
    matched=visits=readable=0
    with vault.root() as root:
        for labels,proof in samples:
            path=parent=''
            try:
                for label in labels:
                    require(not stop(),409,'cancelled')
                    if parent not in cache:
                        names={}
                        with vault.directory(root,path) as (fd,_),os.scandir(fd) as entries:
                            for entry in entries:
                                visits+=1
                                require(visits<=MAX_VISITS and (visits%128 or not stop()),409,'cancelled')
                                name=entry.name
                                if not public_name(name):
                                    continue
                                tag=signed(secret,'component',[parent,nfc(name)])
                                if tag in wanted[parent]:
                                    names[tag]=name if tag not in names else None
                        cache[parent]=names
                    name=cache[parent].get(label)
                    if not name:
                        break
                    path=path+'/'+name if path else name
                    parent=label
                else:
                    spec=vault.spec(path,local_only=True)
                    if spec['size']>4<<20:
                        continue
                    match=binder(secret,path,vault.read_star(path,spec))[1]
                    readable+=1
                    if hmac.compare_digest(match,proof):
                        matched+=1
                    if matched>=min(2,len(samples)):
                        return True
            except (OSError,ValueError):
                continue
    return False if readable>=min(2,len(samples)) else None


def peers(*,client=False):
    status=ts.read_json('status','--json')
    net=ts.inspect_status(status)
    owner=status['Self']['UserID']
    for d in (status.get('Peer') or {}).values():
        node=d.get('ID')
        if (not node or node==net.controller or d.get('UserID')!=owner or not d.get('Online')
                or d.get('OS','').lower() not in ('macos','darwin') or d.get('Tags')
                or d.get('Expired') or d.get('ShareeNode') or d.get('MachineAuthorized') is False
                or not ts.addresses(d)):
            continue
        domain=d.get('DNSName','').rstrip('.').lower()
        if not ts.DNS.fullmatch(domain) or domain.partition('.')[2]!=net.domain.partition('.')[2]:
            continue
        mac,mini,host=(net.controller,node,domain) if client else (node,net.controller,net.domain)
        pin=hashlib.sha256(encode(['qy6',owner,mac,mini,host,ts.PORT])).hexdigest()
        yield pin,ts.Device(pin[:24],ts.device_name(d,net.domain),ts.addresses(d),owner,node),host,net


def devices(*,client=False):
    choices=[d for _,d,_,_ in peers(client=client)]
    return [dict(id=d.uid,name=d.name+(' · '+d.uid[:6] if sum(p.name.casefold()==d.name.casefold()
                 for p in choices)>1 else '')) for d in choices]


def select_mac(uid,*,client=False,source=None):
    found=[p for p in peers(client=client) if p[0][:24]==uid]
    require(len(found)==1,403,'changed')
    require(source is None or source in found[0][1].ips,403,'unknown')
    ts.verify_device(found[0][1])
    return found[0]


def attempt_id(client,pin):
    return signed(client,'enrollment',pin)


class ComputerLink:
    def __init__(self,shelf):
        self.shelf=shelf
        self.app=shelf.app
        self.offer=None
        self.requests={}
        self.used={}
        self.limit=threading.BoundedSemaphore(2)

    def clear(self):
        self.offer=None
        self.requests.clear()

    def running(self):
        active=self.app.phone and self.app.phone.active
        return (self.app.enabled and not self.app.stop.is_set() and not self.app.store.failed.is_set()
                and active and active.get('ready') and self.app.store.data.get('bindings')
                and time.monotonic()<self.app.phone.next_check+12)

    def prune(self):
        now=time.monotonic()
        if self.offer and self.offer['until']<=now:
            self.offer=None
        self.requests={k:r for k,r in self.requests.items() if r['until']>now}

    def public_state(self):
        # Local management UI only. Never expose attempt IDs, keys or paths.
        self.prune()
        pending=[dict(id=p[:24],name=r['name']) for p,r in self.requests.items()]
        allowed=None
        if self.offer:
            allowed=dict(name=self.offer['name'],id=self.offer['pin'][:24],
                         problem=self.offer.get('problem',''))
        return dict(requests=pending,allowed=allowed)

    def list_devices(self):
        require(self.running(),409,'phone-first')
        try:
            return dict(devices=devices())
        except ts.NotReady:
            raise Refusal(409,'offline') from None

    def allow(self,uid,record,*,token=None,local=False,replace=False):
        require(type(uid) is str and re.fullmatch('[a-f0-9]{24}',uid) and type(replace) is bool)
        try:
            pin,device,_,net=select_mac(uid)
        except ts.NotReady:
            raise Refusal(409,'offline') from None
        with self.app.lock:
            require(local or (type(token) is str and self.app.authorized(token)),401,'unauthorized')
            require(record and self.running() and self.shelf.vault==record,409,'stale')
            require(self.app.phone.active['network'].controller==net.controller,409,'changed')
            previous=self.shelf.table['peer']
            require((not replace and not previous) or
                    (replace and previous and previous['pin']==pin),409,'already-linked')
            self.prune()
            request=self.requests.get(pin)
            self.offer=dict(pin=pin,name=device.name,secret=secrets.token_urlsafe(32),
                            attempt=request['attempt'] if request else None,
                            until=time.monotonic()+ALLOW_FOR)
            return self.public_state()

    def exchange(self,packet,source,destination,host):
        require(self.limit.acquire(False),429,'busy')
        try:
            return self._exchange(packet,source,destination,host)
        finally:
            self.limit.release()

    def _exchange(self,packet,source,destination,host):
        require(type(packet) is dict and type(packet.get('payload')) is dict)
        payload=packet['payload']
        kind=payload.get('kind')
        require(kind in ('probe','connect','sync','ink','ink-frame'))
        fields={'probe':{'pin','attempt'},'connect':{'samples','client'},'sync':{'seq','ops'},
                'ink':{'report'},'ink-frame':{'query'}}
        require(payload.keys()=={'kind','nonce','ts'}|fields[kind] and
                type(payload['nonce']) is str and re.fullmatch('[a-f0-9]{32}',payload['nonce'])
                and type(payload['ts']) is int)
        if kind=='probe':
            # Discovery is authenticated by both Tailscale nodes and HTTPS.
            # The random attempt identifier alone cannot sign a sync request.
            require(packet.keys()=={'payload'} and all(type(payload[k]) is str and
                    PROOF.fullmatch(payload[k]) for k in ('pin','attempt')))
        else:
            require(packet.keys()=={'payload','proof'} and type(packet['proof']) is str
                    and PROOF.fullmatch(packet['proof']) and abs(time.time()-payload['ts'])<=SKEW)
        with self.app.lock:
            self.prune()
            table=self.shelf.table
            require(self.running(),403,'offline')
            current=self.app.phone.active
            require(host==current['link']['host'] and destination in current['link']['destinations']
                    and source not in current.get('sources',current['link']['sources']),403,'unknown')
            if kind=='probe':
                expected=payload['pin']
            else:
                peer=self.offer if kind=='connect' else table and table['peer']
                require(peer and table,403,'closed')
                expected=peer['pin']
                secret=peer['secret']
                require(hmac.compare_digest(signed(secret,'request',payload),packet['proof']),403,'unknown')
                if kind=='connect':
                    client=payload['client']
                    require(type(client) is str and re.fullmatch(r'[A-Za-z0-9_-]{43}',client)
                            and peer['attempt']==attempt_id(client,expected),403,'unknown')
        pin,device,domain,net=select_mac(expected[:24],source=source)
        require(pin==expected and destination in net.local and host==domain+':'+str(ts.PORT)
                and net.controller==current['network'].controller,403,'unknown')
        with self.app.lock:
            require(self.running() and self.app.phone.active is current,403,'changed')
            self.prune()
            now=time.monotonic()
            self.used={k:t for k,t in self.used.items() if t>=now}
            require(payload['nonce'] not in self.used and len(self.used)<512,403,'closed')
            self.used[payload['nonce']]=now+2*SKEW+2
            if kind=='probe':
                return self.probe(payload,pin,device.name)
            if kind=='connect':
                require(self.offer is peer,409,'closed')
        if kind=='connect':
            try:
                matched=verify_vault(self.shelf.source(table['vault']),secret,payload['samples'],
                                     lambda:self.app.stop.is_set() or self.offer is not peer)
            except (OSError,ValueError):
                matched=None
        with self.app.lock:
            live=self.shelf.table
            require(live and live['vault']==table['vault'] and self.running() and
                    self.app.phone.active is current,403,'changed')
            if kind=='connect':
                self.prune()
                require(peer is self.offer,409,'closed')
                if not matched:
                    peer['problem']='vault-wait' if matched is None else 'different-vault'
                    return self.response(secret,payload,dict(pin=pin,error=peer['problem']))
                self.shelf.save(dict(live,peer=dict(pin=pin,secret=client,seq=0)))
                self.clear()
            else:
                current_peer=live['peer']
                if kind in ('ink','ink-frame'):
                    require(current_peer and current_peer['secret']==secret and current_peer['pin']==pin,
                            403,'closed')
                    if kind=='ink-frame':
                        chunk=self.app.store.ink.frame(live['vault']['id'],payload['query'])
                        return self.response(secret,payload,dict(pin=pin,**chunk))
                    following=self.app.store.ink.accept(live['vault']['id'],payload['report'])
                    return self.response(secret,payload,dict(pin=pin,following=following))
                seq=payload['seq']
                require(current_peer and current_peer['secret']==secret and current_peer['pin']==pin
                        and type(seq) is int and 0<=seq<=2**53 and type(payload['ops']) is list)
                # A recovery poll fences off a delayed packet which had not
                # reached the Mini. It must not acknowledge an unapplied edit.
                if payload['ops'] and seq>max(current_peer['seq'],current_peer.get('floor',0)):
                    self.shelf.change(payload['ops'],peer=dict(current_peer,seq=seq))
                elif not payload['ops'] and seq>max(current_peer['seq'],current_peer.get('floor',0)):
                    self.shelf.save(dict(live,peer=dict(current_peer,floor=seq)))
            status=self.shelf.status()
            saved=self.shelf.table['peer']
            status.update(pin=pin,ack=saved['seq'],receipt=saved.get('receipt',{}))
            if kind=='sync':
                status['inkVersion']=1
                status['reading']=self.shelf.phone_position()
                try:
                    tasks=self.app.store.ink.tasks(live['vault']['id'])
                    if tasks:
                        status['ink']=tasks
                except (OSError,ValueError,Refusal):
                    pass  # An unavailable private ledger must not stall a withdrawal.
            return self.response(secret,payload,status)

    def probe(self,payload,pin,name):
        """No vault or star metadata. Approval can precede or follow the request."""
        reply=dict(pin=pin,nonce=payload['nonce'])
        if abs(time.time()-payload['ts'])>SKEW:
            return dict(reply,state='clock')
        table=self.shelf.table
        paired=table and table['peer']
        attempt=payload['attempt']
        if paired:
            if paired['pin']!=pin:
                return dict(reply,state='occupied')
            if hmac.compare_digest(attempt,attempt_id(paired['secret'],pin)):
                # No data here. Only a signed sync can recover a lost reply.
                return dict(reply,state='resume')
        offer=self.offer
        state='replace' if paired else 'waiting'
        if offer and offer['pin']==pin:
            if offer['attempt'] is None:
                offer['attempt']=attempt
            if hmac.compare_digest(attempt,offer['attempt']):
                if offer.get('problem')=='renew':
                    offer.pop('problem')
                    self.requests.pop(pin,None)
                return dict(reply,state='ready',challenge=offer['secret'])
            # A cancelled and restarted request cannot inherit a prior grant.
            # Let both sides offer an explicit renewal instead of waiting 30 min.
            state=offer['problem']='renew'
        if len(self.requests)<16 or pin in self.requests:
            self.requests[pin]=dict(attempt=attempt,name=name,until=time.monotonic()+90)
        return dict(reply,state=state)

    @staticmethod
    def response(secret,payload,status):
        return dict(result=status,proof=signed(secret,'reply',[payload['nonce'],status]))


def exchange(peer,secret,**fields):
    pin,device,domain,_=select_mac(peer[:24],client=True)
    require(pin==peer,403,'unknown')
    data=dict(fields,nonce=secrets.token_hex(16),ts=int(time.time()))
    if fields['kind']=='probe':
        data.update(pin=pin,attempt=attempt_id(secret,pin))
        response=send_https(device,domain,encode(dict(payload=data)))
        require(type(response) is dict and response.get('pin')==pin and response.get('nonce')==data['nonce']
                and response.get('state') in ('waiting','ready','resume','replace','renew','occupied','clock'),403,'unknown')
        if response['state']=='ready':
            require(type(response.get('challenge')) is str and
                    re.fullmatch(r'[A-Za-z0-9_-]{43}',response['challenge']),403,'unknown')
        return response
    body=encode(dict(payload=data,proof=signed(secret,'request',data)))
    require(len(body)<=MAX_INPUT,413,'size')
    response=send_https(device,domain,body)
    require(type(response) is dict and response.keys()=={'result','proof'}
            and type(response['proof']) is str and PROOF.fullmatch(response['proof'])
            and hmac.compare_digest(signed(secret,'reply',[data['nonce'],response['result']]),response['proof']))
    result=response['result']
    require(result.get('pin')==pin,403,'unknown')
    return result


def send_https(device,domain,body):
    """No system proxy, user-provided address, redirect, URL credential or cookie."""
    context=ssl.create_default_context()
    for ip in device.ips:
        try:
            conn=socket.create_connection((ip,ts.PORT),timeout=4)
            break
        except OSError:
            continue
    else:
        raise ts.NotReady('offline')
    with conn:
        conn.settimeout(15)
        with context.wrap_socket(conn,server_hostname=domain) as stream:
            headers=(f'POST {ENDPOINT} HTTP/1.1\r\nHost: {domain}:{ts.PORT}\r\n'
                     f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n')
            stream.sendall(headers.encode('ascii')+body)
            with http.client.HTTPResponse(stream) as reply:
                reply.begin()
                require(reply.status==200 and reply.getheader('Content-Type')=='application/json',403,'closed')
                size=int(reply.getheader('Content-Length','0'))
                require(0<size<=MAX_REPLY)
                raw=reply.read(size)
                require(len(raw)==size)
                return parse_body(raw)


class Incoming(socketserver.BaseRequestHandler):
    """Read only the bounded PROXY line for phone traffic. The sandbox still
    validates the full source, destination and phone session for every request.
    """
    def handle(self):
        sock=self.request
        link=self.server.link
        sock.settimeout(5)
        with sock.makefile('rb',buffering=0) as f:
            line=f.readline(109)
            if len(line)>108 or not line.endswith(b'\r\n'):
                return
            marker,kind,src,dst,sport,port=line[:-2].decode('ascii').split(' ')
            source,destination=ipaddress.ip_address(src),ipaddress.ip_address(dst)
            if (marker!='PROXY' or kind!=f'TCP{source.version}' or destination.version!=source.version or
                    not 0<int(sport)<=65535 or port!=str(self.server.server_address[1])):
                return
            current=link.app.phone.active
            if source==destination or (current and str(source) in current.get('sources',current['link']['sources'])):
                port=self.server.phone
                first=f'PROXY {kind} {src} {dst} {sport} {port}\r\n'.encode('ascii')
                return self.forward(first,port)
            # A removed phone cannot reach the reader. It can only collect a
            # positive erasure notice for its own previously issued receipt.
            # No cookies, resource paths, reader methods or desktop fallback.
            request = f.readline(128)
            if request == b'POST /offline-withdrawal HTTP/1.1\r\n':
                if current and str(destination) in current["link"]["destinations"]:
                    self.withdrawal(f, link.app, current)
                return
            if not link.running():
                return
            if request!=f'POST {ENDPOINT} HTTP/1.1\r\n'.encode('ascii'):
                return
            fields={}
            for _ in range(5):
                raw=f.readline(512)
                if raw==b'\r\n':
                    break
                if not raw.endswith(b'\r\n'):
                    return
                name,value=raw[:-2].decode('ascii').split(': ',1)
                if name in fields:
                    return
                fields[name]=value
            else:
                return
            if (fields.keys()!={'Host','Content-Length','Content-Type','Connection'} or
                    fields['Content-Type']!='application/json' or fields['Connection']!='close' or
                    not re.fullmatch('[0-9]{1,6}',fields['Content-Length'])):
                return
            length=int(fields['Content-Length'])
            if not 0<length<=MAX_INPUT:
                return
            packet=bytearray()
            while len(packet)<length:
                block=f.read(length-len(packet))
                if not block:
                    return
                packet.extend(block)
            try:
                result=encode(link.exchange(parse_body(packet),str(source),str(destination),fields['Host']))
                require(len(result)<=MAX_REPLY)
                code='200 OK'
            except (ValueError,TypeError,OSError,KeyError,Refusal,ts.NotReady,RecursionError):
                code,result='403 Forbidden',b'{}'
            sock.sendall((f'HTTP/1.1 {code}\r\nContent-Type: application/json\r\n'
                          f'Content-Length: {len(result)}\r\nCache-Control: no-store\r\n'
                          'Connection: close\r\n\r\n').encode('ascii')+result)

    def withdrawal(self, stream, app, current):
        from offline_access import withdrawn
        host = current["link"]["host"]
        fields = {}
        # Strictly bounded, same-origin, no body. All invalid, unrecognized or
        # still-authorized requests close silently, like other denied traffic.
        for _ in range(32):
            raw = stream.readline(512)
            if raw == b'\r\n':
                break
            if not raw.endswith(b'\r\n'):
                return
            name, sep, value = raw[:-2].decode('ascii').partition(': ')
            name = name.lower()
            if (not sep or not re.fullmatch('[a-z0-9-]+', name) or name in fields or
                    name in ('cookie', 'authorization', 'transfer-encoding', 'forwarded') or
                    name.startswith('x-forwarded-')):
                return
            fields[name] = value
        else:
            return
        if (fields.get('host') != host or fields.get('origin') != 'https://' + host or
                fields.get('content-length') != '0' or app.phone.active is not current or
                not withdrawn(app.store, fields.get('x-qy-notice'))):
            return
        self.request.sendall(b'HTTP/1.1 410 Gone\r\nContent-Length: 0\r\nCache-Control: no-store\r\n'
                             b'X-QY-Withdrawn: 1\r\nConnection: close\r\n\r\n')

    def forward(self,first,port):
        with socket.create_connection((LOOPBACK,port),timeout=5) as reader:
            reader.sendall(first)
            # A certificate self-check may legitimately send no HTTP for 65 s.
            sockets=[reader,self.request]
            while not self.server.link.app.stop.is_set():
                ready,_,_=select.select(sockets,[],[],72)
                if not ready:
                    return
                for src in ready:
                    block=src.recv(65536)
                    if not block:
                        return
                    (reader if src is self.request else self.request).sendall(block)


class Ingress(socketserver.ThreadingTCPServer):
    """One disposable loopback target for the *existing* foreground Serve route."""
    daemon_threads=True
    request_queue_size=32

    def __init__(self,link,phone):
        self.link,self.phone=link,phone
        self.slots=threading.BoundedSemaphore(32)
        super().__init__((LOOPBACK,0),Incoming)
        self.runner=threading.Thread(target=self.serve_forever,args=(.1,),daemon=True)
        self.runner.start()

    def process_request(self,request,client_address):
        if client_address[0]!=LOOPBACK or not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        super().process_request(request,client_address)

    def process_request_thread(self,*args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self,*args):
        pass

    def finish(self):
        self.shutdown()
        self.server_close()
        self.runner.join(timeout=2)
