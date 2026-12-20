"""Isolated fixtures for private connections. Unit tests never configure Tailscale."""
import copy
import http.client
import json
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from private_link import (PORT, NotReady, PrivateLink, check_routes, inspect_status, is_ours,
                          verify_device)
from reader_service import PHONE_LEASE, Reader
from rehearsal import Rehearsal
from test_rehearsal import Client, choose
from transport import Refusal, WORK

DOMAIN = 'shelf.virtual.ts.net'
LOCAL = ['100.100.9.1', 'fd7a:115c:a1e0::1']
MOBILE = ['100.100.9.2', 'fd7a:115c:a1e0::2']
HOST = f'{DOMAIN}:{PORT}'


def network():
    return dict(BackendState='Running', CertDomains=[DOMAIN],
                CurrentTailnet=dict(MagicDNSEnabled=True),
                Self=dict(UserID=12, ID='a', DNSName=DOMAIN+'.', Online=True, TailscaleIPs=LOCAL),
                Peer=dict(b=dict(UserID=12, ID='b', OS='iOS', HostName='示例 iPhone',
                                 TailscaleIPs=MOBILE, Online=True)))


def routes(port):
    rule = dict(TCPForward=f'127.0.0.1:{port}', ProxyProtocol=1, TerminateTLS=DOMAIN)
    return {'Foreground':{'temporary':{'TCP':{str(PORT):rule}}}}


def others():
    return {
        'TCP': {'443': {'HTTPS': True}},
        'Web': {DOMAIN+':443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:3128'}}}},
        'Services': {'svc:example': {'TCP': {'7443': {'TCPForward': '[::1]:3129'}}}},
        'Foreground': {'neighbor': {'TCP': {'9000': {'TCPForward': 'localhost:3130'}}}},
    }


def identity():
    return dict(Node=dict(User=12, StableID='b', Addresses=[MOBILE[0]+'/32', MOBILE[1]+'/128']),
                UserProfile=dict(ID=12))


class IsolatedCLI:
    def __init__(self, port):
        self.port = port
        self.status = network()
        self.current = {}
        self.who = identity()
        self.opened = 0
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.proc.stdin.close.side_effect = self.cleanup

    def cleanup(self):
        fg = self.current.get('Foreground', {})
        fg.pop('temporary', None)
        if not fg:
            self.current.pop('Foreground', None)

    def start(self):
        fg = self.current.setdefault('Foreground', {})
        assert 'temporary' not in fg
        fg.update(routes(self.port)['Foreground'])
        self.opened += 1
        return self.proc

    def read(self, *args):
        if args == ('status', '--json'):
            return self.status
        if args == ('serve', 'status', '--json'):
            return self.current
        if args[:2] == ('whois', '--json') and args[2] in MOBILE:
            return self.who
        raise AssertionError('unexpected command')


class SelectionTests(unittest.TestCase):
    def test_registered_machine_name_overrides_localhost_and_custom_hostname(self):
        cli = IsolatedCLI(50123)
        cli.current = others()
        peer = cli.status['Peer']['b']
        peer['DNSName'] = 'my-iphone.virtual.ts.net.'
        link = PrivateLink(cli.port)
        with patch('private_link.read_json',cli.read), patch.object(link,'spawn',cli.start):
            for host in ('Localhost', 'localhost.', '我的旧手机', '', None):
                peer['HostName'] = host
                listing = link.inspect()
                self.assertEqual(listing['phase'],'choose')
                self.assertEqual(listing['devices'],[{'id':inspect_status(network()).devices[0].uid,
                                                     'name':'my-iphone'}])
                self.assertNotIn('virtual.ts.net',str(listing['devices']))
            self.assertEqual(cli.opened,0)
            self.assertFalse(link.active)
            self.assertEqual(cli.current,others())

    def test_unusable_or_foreign_name_cannot_pass_as_registered_name(self):
        obj = network()
        peer = obj['Peer']['b']
        for dns in [None,'','localhost.virtual.ts.net.','localhost-3.virtual.ts.net.',
                    'not-mine.other.ts.net.','bogus.virtual.ts.net.example.',
                    'bad.name.virtual.ts.net.','<bad>.virtual.ts.net.', 'bad\nname.virtual.ts.net.',
                    'a'*64+'.virtual.ts.net.',False,{}]:
            with self.subTest(dns=dns):
                peer.update(DNSName=dns,HostName='演示手机')
                self.assertEqual(inspect_status(obj).devices[0].name,'演示手机')
        for host in ('',None,' LOCALHOST. ','Localhost.localdomain','localhost.local',
                     '127.0.0.1','::1','[::1]','\u202elocalhost','device.virtual.ts.net.',[]):
            peer.update(DNSName='',HostName=host)
            self.assertEqual(inspect_status(obj).devices[0].name,'iOS 设备')
        peer.update(OS='iPadOS',HostName='LOCALHOST')
        self.assertEqual(inspect_status(obj).devices[0].name,'iPadOS 设备')
        peer.update(DNSName='travel-ipad.VIRTUAL.ts.net')
        self.assertEqual(inspect_status(obj).devices[0].name,'travel-ipad')

    def test_duplicate_fallback_names_remain_distinct_and_private(self):
        cli = IsolatedCLI(50123)
        peer = cli.status['Peer']['b']
        peer.update(HostName='Localhost')
        cli.status['Peer']['c'] = {**peer,'ID':'c','TailscaleIPs':['100.100.9.3']}
        link = PrivateLink(cli.port)
        with patch('private_link.read_json',cli.read), patch.object(link,'spawn',cli.start):
            first, second = link.inspect()['devices']
            self.assertNotEqual(first['id'],second['id'])
            self.assertNotEqual(first['name'],second['name'])
            self.assertNotIn('100.100.',str([first, second]))
            self.assertNotIn('localhost',str([first, second]).lower())
            try:
                link.open(first['id'],DOMAIN)
                self.assertEqual(link.state()['name'],first['name'])
            finally:
                link.close()
            cli.status['Peer']['c']['TailscaleIPs']=['100.101.9.2']
            a, b = link.inspect()['devices']
            self.assertNotEqual(a['name'],b['name'])

    def test_rename_preserves_identity_but_name_reuse_never_grants_access(self):
        cli = IsolatedCLI(50123)
        peer = cli.status['Peer']['b']
        peer.update(HostName='Localhost',DNSName='phone-one.virtual.ts.net.')
        link = PrivateLink(cli.port)
        with patch('private_link.read_json',cli.read), patch.object(link,'spawn',cli.start):
            device = link.inspect()['devices'][0]
            try:
                link.open(device['id'],DOMAIN)
                self.assertEqual(link.state()['name'],'phone-one')
                peer.update(DNSName='phone-two.virtual.ts.net.')
                self.assertTrue(link.valid(link.active))
                self.assertEqual(link.state()['name'],'phone-two')
                peer['ID'] = 'replacement'
                self.assertFalse(link.valid(link.active))
            finally:
                link.close()
            with self.assertRaises(NotReady):
                link.open(device['id'],DOMAIN)
            self.assertEqual(cli.opened,1)

    def test_private_https_requires_connected_authorized_mac(self):
        for change in [dict(BackendState='Stopped'), dict(CertDomains=[]),
                       dict(CurrentTailnet={}), dict(Self={})]:
            with self.assertRaises(NotReady):
                inspect_status({**network(), **change})
        for host in ('bad.ts.net','other.virtual.ts.net.evil.org','x..ts.net','x/y.virtual.ts.net'):
            net = network()
            net['Self']['DNSName'] = host
            net['CertDomains'] = [host]
            with self.assertRaises(NotReady):
                inspect_status(net)

    def test_same_owner_ios_only_and_selected_addresses_are_pinned(self):
        selected = inspect_status(network()).devices[0]
        for change in [dict(UserID=34), dict(Online=False), dict(Expired=True), dict(ShareeNode=True),
                       dict(Tags=['tag:sample']),dict(OS='macOS'),dict(ID='a'),dict(ID=''),
                       dict(TailscaleIPs=['127.0.0.1','192.168.1.1','::1'])]:
            net = network()
            net['Peer']['b'].update(change)
            self.assertFalse(inspect_status(net).devices)
        net = network()
        net['Peer']['b'].update(OS='iPadOS', TailscaleIPs=['100.100.9.3'])
        updated = inspect_status(net)
        self.assertEqual(len(updated.devices), 1)
        with self.assertRaises(NotReady):
            updated.choose(selected.uid)

    def test_identity_checked_for_each_ip_and_for_owner(self):
        d = inspect_status(network()).devices[0]
        with patch('private_link.read_json', return_value=identity()) as read:
            verify_device(d)
            self.assertEqual([c.args[2] for c in read.call_args_list], MOBILE)
        for change in [dict(User=89), dict(StableID='other'), dict(MachineAuthorized=False),
                       dict(Expired=True), dict(Tags=['tag:other']), dict(Addresses=[MOBILE[0]+'/32'])]:
            who = identity()
            who['Node'].update(change)
            with patch('private_link.read_json', return_value=who), self.assertRaises(NotReady):
                verify_device(d)
        with patch('private_link.read_json', return_value={**identity(),'UserProfile':{'ID':45}}), self.assertRaises(NotReady):
            verify_device(d)

    def test_exclusive_foreground_tls_no_funnel(self):
        good = routes(50123)
        self.assertTrue(is_ours(good,50123,DOMAIN))
        self.assertFalse(is_ours(good,50122,DOMAIN))
        self.assertFalse(is_ours(good,50123,'other.virtual.ts.net'))
        self.assertFalse(is_ours({**good,'AllowFunnel':{'*':True}},50123,DOMAIN))
        for k in ['Web','AllowFunnel','Services','TCP']:
            cfg = copy.deepcopy(good)
            cfg['Foreground']['temporary'].setdefault(k,{})['extra'] = True
            self.assertFalse(is_ours(cfg,50123,DOMAIN))
        for bad in [dict(ProxyProtocol=0),dict(ProxyProtocol=True),dict(Extra=True),
                    dict(TerminateTLS=''),dict(TCPForward='127.0.0.1:17839')]:
            cfg = copy.deepcopy(good)
            cfg['Foreground']['temporary']['TCP'][str(PORT)].update(bad)
            self.assertFalse(is_ours(cfg,50123,DOMAIN))

    def test_disjoint_routes_and_strict_ownership(self):
        cfg = others()
        cfg['AllowFunnel'] = {DOMAIN+':443':True}
        before = copy.deepcopy(cfg)
        self.assertIsNone(check_routes(cfg,50123))
        self.assertEqual(cfg,before)
        self.assertFalse(is_ours(cfg,50123,DOMAIN))
        own = routes(50123)['Foreground']['temporary']
        cfg['Foreground']['new'] = own
        self.assertEqual(check_routes(cfg,50123,DOMAIN),'new')
        with self.assertRaises(NotReady):
            check_routes(cfg,50123)
        cfg['Foreground']['duplicate'] = own
        self.assertFalse(is_ours(cfg,50123,DOMAIN))
        del cfg['Foreground']['duplicate']
        cfg['AllowFunnel'][HOST] = True
        self.assertFalse(is_ours(cfg,50123,DOMAIN))

    def test_iphone_discovery_with_neighbors_conflict_and_retry(self):
        cli = IsolatedCLI(50123)
        cli.current = others()
        link = PrivateLink(cli.port)
        with patch('private_link.read_json',cli.read), patch.object(link,'spawn',cli.start), \
                patch('private_link.qr',return_value=''):
            cli.status['Peer']['b']['Online'] = False
            self.assertEqual(link.inspect()['phase'],'waiting')
            cli.status['Peer']['b']['Online'] = True
            listing = link.inspect()
            self.assertEqual(listing['phase'],'choose')
            device = listing['devices'][0]
            self.assertEqual(device['name'],'示例 iPhone')
            self.assertEqual(cli.opened,0)
            cli.current['TCP'][str(PORT)] = {'HTTPS':True}
            self.assertEqual(link.inspect(),{'phase':'occupied','devices':[device]})
            with self.assertRaises(NotReady):
                link.open(device['id'],DOMAIN)
            self.assertEqual(cli.opened,0)
            del cli.current['TCP'][str(PORT)]
            self.assertEqual(link.inspect(),listing)
            try:
                link.open(device['id'],DOMAIN)
                self.assertTrue(link.valid(link.active))
                cli.current['AllowFunnel'] = {HOST:True}
                self.assertFalse(link.valid(link.active))
            finally:
                link.close()
            self.assertEqual(cli.current,{**others(),'AllowFunnel':{HOST:True}})

    def test_reject_conflicts_and_ambiguous_state_in_every_scope(self):
        bad = [
            {'TCP':{str(PORT):{'HTTPS':True}}}, {'Web':{HOST:{'Handlers':{}}}},
            {'AllowFunnel':{HOST:True}}, {'AllowFunnel':{'*':True}},
            {'TCP':{'9000':{'TCPForward':'localhost:'+str(PORT)}}},
            {'TCP':{'9000':{'TCPForward':'[::1]:50123'}}},
            {'Services':{'svc:test':{'TCP':{str(PORT):{'HTTP':True}}}}},
            {'Services':{'svc:test':{'Tun':True}}},
            {'TCP':{'bogus':{}}}, {'Web':{'broken':{}}}, {'Web':[]},
            {'AllowFunnel':{'bad':False}}, {'Other':{'TCP':{}}}, {'TCP':None},
        ]
        for proxy in ['17849','http://localhost:50123/test','[::1]:17849','https+insecure://host:17849/',
                      'http://localhost:bad',None]:
            bad.append({'Web':{DOMAIN+':443':{'Handlers':{'/a':{'Proxy':proxy}}}}})
        for single in bad:
            for cfg in [single, {'Foreground':{'else':single}}]:
                with self.subTest(cfg=cfg), self.assertRaises(NotReady):
                    check_routes(cfg,50123)
                combined = copy.deepcopy(cfg)
                combined.setdefault('Foreground',{}).update(routes(50123)['Foreground'])
                self.assertFalse(is_ours(combined,50123,DOMAIN))
        for badfg in [None, [], {'':{}}, {'unknown':{'Foreground':{}}}]:
            self.assertFalse(is_ours({'Foreground':badfg},50123,DOMAIN))

    def test_probe_is_one_shot_expires_and_never_grants_http(self):
        now = [100]
        reader = Reader(lambda:now[0])
        for ip in LOCAL:
            arm = dict(op='phone_probe', address=ip)
            self.assertFalse(reader.take_probe(ip))
            reader.control(arm)
            self.assertIsNone(reader.match_phone(ip, ip))
            self.assertIsNone(reader.match_phone(MOBILE[0], LOCAL[0]))
            self.assertFalse(reader.take_probe(MOBILE[0]))
            self.assertTrue(reader.take_probe(ip))
            self.assertFalse(reader.take_probe(ip))
            reader.control(arm)
            now[0] += 10
            self.assertFalse(reader.take_probe(ip))
            reader.control(arm)
            reader.control(dict(op='phone_close'))
            self.assertFalse(reader.take_probe(ip))
            reader.control(arm)
            reader.control(dict(op='phone_open',link=dict(grant='a',sources=MOBILE,destinations=LOCAL)))
            self.assertFalse(reader.take_probe(ip))
            with self.assertRaises(Refusal):
                reader.control(arm)
            reader.control(dict(op='phone_close'))
            reader.control(arm)
            reader.control(dict(op='access',enabled=False))
            self.assertFalse(reader.take_probe(ip))
            with self.assertRaises(Refusal):
                reader.control(arm)
            reader.control(dict(op='access',enabled=True))
            self.assertFalse(reader.take_probe(ip))

    def test_lease_expiry_removes_phone_only_and_fails_closed(self):
        now = [100]
        reader = Reader(lambda:now[0])
        old = dict(grant='first', sources=MOBILE, destinations=LOCAL, host=HOST)
        reader.control(dict(op='phone_open',link=old))
        reader.post('/api/pair',{'name':'Mac'},'')
        reader.post('/api/pair',{'name':'Phone'},'',link=old)
        self.assertIs(reader.match_phone(MOBILE[1],LOCAL[1]),old)
        now[0] += PHONE_LEASE
        self.assertIsNone(reader.match_phone(MOBILE[0],LOCAL[0]))
        self.assertEqual([d['phone'] for d in reader.control({'op':'state'})['pending']], [False])
        with self.assertRaises(Refusal):
            reader.control(dict(op='phone_refresh',grant='first'))
        reader.control(dict(op='phone_open',link={**old,'grant':'second'}))
        with self.assertRaises(Refusal):
            reader.post('/api/status',{},'',link=old)

    def test_foreground_helper_exits_with_controller_and_protects_desktop(self):
        # Exercise the real supervisor and pipes, replacing only the vendor CLI.
        # Never point this automated test at the system Tailscale daemon.
        WORK.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix='watch-',dir=WORK) as tmp:
            stub = Path(tmp)/'mock-cli'
            log = Path(tmp)/'flags.json'
            finished = Path(tmp)/'finished'
            stub.write_text(f"""#!{sys.executable}
import json,signal,sys,time
from pathlib import Path
signal.signal(signal.SIGINT,signal.default_int_handler)
try:
    Path({str(log)!r}).write_text(json.dumps(sys.argv[1:]))
    time.sleep(8)
except KeyboardInterrupt:
    Path({str(finished)!r}).touch()
""")
            stub.chmod(0o700)
            script = ("import sys;sys.path.insert(0,'.');import private_link as p;"
                      "p.CLI=sys.argv[1];sys.exit(p.foreground(int(sys.argv[2])))")
            def start(port):
                return subprocess.Popen([sys.executable,'-IBS','-c',script,str(stub),str(port)],
                                        cwd=Path(__file__).resolve().parents[1],
                                        stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,start_new_session=True)
            for blocked in [17839,PORT,0,65536]:
                with start(blocked) as proc:
                    self.assertEqual(proc.wait(4),1)
            self.assertFalse(log.exists())
            with start(50438) as proc:
                try:
                    end=time.monotonic()+4
                    while time.monotonic()<end and not log.exists():
                        time.sleep(.025)
                    self.assertTrue(log.exists())
                finally:
                    # Includes the case of a dead controller: the last writer is gone.
                    proc.stdin.close()
                self.assertEqual(proc.wait(4),0)
            self.assertTrue(finished.exists())
            self.assertEqual(json.loads(log.read_text()),['serve','--bg=false','--proxy-protocol=1',
                             f'--tls-terminated-tcp={PORT}','tcp://127.0.0.1:50438'])


class PrivateTests(unittest.TestCase):
    def setUp(self):
        self.app = Rehearsal().__enter__()
        self.cli = IsolatedCLI(self.app.phone.target)
        for p in (patch('private_link.read_json',self.cli.read), patch('rehearsal.qr',return_value=''),
                  patch('private_link.qr',return_value=''),patch('private_link.check_https',return_value=True),
                  patch.object(PrivateLink,'spawn',self.cli.start)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.app.close)
        self.admin = Client(self.app.admin_url)
        self.admin.admin('login',code=self.app.code)
        self.local = Client(self.app.reader_url)
        self.args = dict(device=inspect_status(network()).devices[0].uid,domain=DOMAIN,consent=True)
        self.cookie = ''

    def open(self):
        response = self.admin.admin('phone-open',**self.args)
        self.assertEqual(response['phase'],'preparing')
        self.assertNotIn('url',response)
        response = self.admin.admin('state')['phone']
        until = time.monotonic()+2
        while response['phase']=='preparing' and time.monotonic()<until:
            time.sleep(.02)
            response = self.admin.admin('state')['phone']
        self.assertEqual(response['url'],'https://'+HOST)
        self.assertEqual(response['phase'],'on')

    def request(self, path='/', body=None, *, source=MOBILE[0], dest=LOCAL[0], host=HOST,
                headers=None, status=200, prefix=None):
        target = self.app.phone.target
        conn = http.client.HTTPConnection('127.0.0.1', target, timeout=3)
        try:
            conn.connect()
            if prefix is None:
                kind = 'TCP6' if ':' in source else 'TCP4'
                prefix = f'PROXY {kind} {source} {dest} 32123 {target}\r\n'.encode()
            conn.send(prefix)
            conn.request('GET' if body is None else 'POST',path,
                         None if body is None else json.dumps(body).encode(),
                         {'Host':host,'Origin':'https://'+host,'Content-Type':'application/json',
                          'Cookie':self.cookie,**(headers or {})})
            res = conn.getresponse()
            self.assertEqual(res.status,status)
            self.assertIn('no-store',res.getheader('Cache-Control'))
            data = res.read()
            cookie = res.getheader('Set-Cookie')
            if cookie:
                self.assertTrue(cookie.startswith('__Host-qy-phone='))
                for flag in ('Secure','HttpOnly','SameSite=Strict','Path=/'):
                    self.assertIn(flag,cookie)
                self.cookie = cookie.split(';')[0]
            return json.loads(data) if res.getheader('Content-Type').startswith('application/json') else data
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            if status is not None:
                raise
        finally:
            conn.close()

    def approve(self, phone):
        name = '同名浏览器'
        result = self.request('/api/pair',dict(name=name)) if phone else self.local.post('pair',name=name)
        rows = self.admin.admin('state')['pending']
        entry = next(r for r in rows if r['code'] == result['code'])
        self.assertIs(entry['phone'],phone)
        self.admin.admin('approve',id=entry['id'],code=result['code'])
        s = self.request('/api/status',{}) if phone else self.local.post('status')
        self.assertEqual(s['state'],'ready')
        return entry['id']

    def test_authenticated_explicit_start_and_unchanged_conflicting_route(self):
        self.request(status=None)
        for action in ('phone-list','phone-open','phone-close'):
            Client(self.app.admin_url).admin(action,401)
        self.assertEqual(self.admin.admin('phone-list')['phase'],'choose')
        self.admin.admin('phone-open',400,**{**self.args,'consent':False})
        self.admin.admin('phone-open',409,**{**self.args,'domain':'another.virtual.ts.net'})
        self.cli.current = {'TCP':{str(PORT):{'HTTPS':True}}}
        result = self.admin.admin('phone-list')
        self.assertEqual(result['phase'],'occupied')
        self.assertEqual(result['devices'][0]['id'],self.args['device'])
        self.assertNotIn('domain',result)
        self.admin.admin('phone-open',409,**self.args)
        self.assertTrue(self.cli.current['TCP'][str(PORT)]['HTTPS'])
        self.assertEqual(self.cli.opened,0)

    def test_other_services_survive_refresh_pair_and_close(self):
        self.cli.current = others()
        for _ in range(2):
            listing = self.admin.admin('phone-list')
            self.assertEqual(listing['phase'],'choose')
            self.assertEqual(listing['devices'][0]['name'],'示例 iPhone')
        self.assertEqual(self.cli.current,others())
        self.open()
        self.assertTrue(self.app.phone.valid(self.app.phone.active))
        self.approve(True)
        self.assertEqual(self.request('/api/status',{})['state'],'ready')
        self.admin.admin('phone-close')
        self.assertEqual(self.cli.current,others())

    def test_revalidate_before_open_and_during_session(self):
        self.cli.current = others()
        self.assertEqual(self.admin.admin('phone-list')['phase'],'choose')
        self.cli.current['AllowFunnel'] = {HOST:True}
        self.admin.admin('phone-open',409,**self.args)
        self.assertEqual(self.cli.opened,0)
        del self.cli.current['AllowFunnel']
        self.open()
        fg = self.cli.current['Foreground']
        fg['another'] = {'TCP':{'9443':{'HTTPS':True}}}
        self.assertTrue(self.app.phone.valid(self.app.phone.active))
        fg['substitute'] = fg.pop('temporary')
        self.assertFalse(self.app.phone.valid(self.app.phone.active))
        self.admin.admin('phone-close')
        self.assertIn('substitute',fg)
        self.assertEqual(self.admin.admin('phone-list')['phase'],'occupied')

    def test_existing_session_cannot_be_claimed_after_start(self):
        self.cli.current = others()
        def swapped():
            proc = self.cli.start()
            fg = self.cli.current['Foreground']
            fg['neighbor'] = fg.pop('temporary')
            return proc
        with patch.object(PrivateLink,'spawn',side_effect=swapped):
            self.admin.admin('phone-open',409,**self.args)
        self.assertIsNone(self.app.phone.active)
        self.assertIn('neighbor',self.cli.current['Foreground'])

    def test_source_host_origin_and_protocol_checks(self):
        self.open()
        self.assertIn('移动书架'.encode(),self.request())
        self.assertEqual(self.request('/api/status',{},source=MOBILE[1],dest=LOCAL[1])['state'],'unpaired')
        for addr in ['100.100.9.5',LOCAL[0],'127.0.0.1','192.168.10.4','203.0.113.6']:
            self.request(source=addr,status=None)
        self.request(dest=MOBILE[0],status=None)
        for prefix in [b'',b'PROXY UNKNOWN\r\n',b'PROXY TCP4 x y 42 22\r\n', b'X'*140+b'\r\n',
                       f'PROXY TCP4 {MOBILE[0]} {LOCAL[0]} 32000 17839\r\n'.encode()]:
            self.request(prefix=prefix,status=None)
        self.request(host='localhost:17839',status=403)
        self.request('/api/status',{},headers={'Origin':self.app.admin_url},status=403)
        self.request(headers={'X-Forwarded-For':MOBILE[0]},status=403)
        self.request('/api/library',dict(q=''),status=401)
        self.request('/api/admin/state',{},status=401)

    def test_proxy_header_before_handshake_waits_without_exposing_http(self):
        waiting, release = threading.Event(), threading.Event()
        def hold(*args):
            waiting.set()
            return release.wait(6)
        port = self.app.phone.target
        with patch('private_link.check_https', side_effect=hold):
            self.admin.admin('phone-open', **self.args)
            try:
                self.assertTrue(waiting.wait(2))
                self.assertEqual(self.admin.admin('state')['phone']['phase'], 'preparing')
                self.request(status=None)
                self.request(source=MOBILE[0],dest=MOBILE[0],status=None)
                with socket.create_connection(('127.0.0.1', port),timeout=2) as probe:
                    probe.sendall(f'PROXY TCP4 {LOCAL[0]} {LOCAL[0]} 50001 {port}\r\n'.encode())
                    probe.settimeout(.25)
                    with self.assertRaises(socket.timeout):
                        probe.recv(1)
                    self.request(source=LOCAL[0],status=None)
                    release.set()
                    until = time.monotonic() + 2
                    while self.admin.admin('state')['phone']['phase'] == 'preparing' and time.monotonic() < until:
                        time.sleep(.025)
                    self.assertEqual(self.admin.admin('state')['phone']['phase'], 'on')
                    probe.settimeout(2)
                    probe.sendall(f'GET / HTTP/1.1\r\nHost: {HOST}\r\n\r\n'.encode())
                    try:
                        self.assertEqual(probe.recv(32),b'')
                    except ConnectionResetError:
                        pass
                self.request(source=LOCAL[0],status=None)
                self.assertIn('移动书架'.encode(),self.request())
                self.request('/api/library',dict(q=''),status=401)
            finally:
                release.set()

    def test_handshake_errors_are_distinct_and_retry_checks_identity(self):
        self.cli.current = others()
        for error, reason in [(ssl.SSLEOFError(), 'tls'),
                              (ssl.SSLCertVerificationError(), 'certificate'),
                              (socket.timeout(), 'tls_timeout'),
                              (ConnectionRefusedError(), 'listening')]:
            with self.subTest(reason=reason), patch('private_link.check_https',side_effect=error):
                self.admin.admin('phone-open',**self.args)
                until = time.monotonic()+2
                while self.app.phone.active and time.monotonic()<until:
                    time.sleep(.025)
                self.assertEqual(self.admin.admin('state')['phone'],{'phase':'off','reason':reason})
                self.assertEqual(self.cli.current,others())
                self.request(status=None)
        self.cli.status['Peer']['b']['ID'] = 'different'
        self.admin.admin('phone-open',409,**self.args)
        self.assertEqual(self.cli.opened,4)
        self.cli.status['Peer']['b']['ID'] = 'b'
        self.open()
        self.assertEqual(self.cli.opened,5)

    def test_certificate_failure_or_cancel_never_opens_reader(self):
        with patch('private_link.check_https',side_effect=OSError()):
            self.assertEqual(self.admin.admin('phone-open',**self.args)['phase'],'preparing')
            until = time.monotonic()+2
            while self.app.phone.active and time.monotonic()<until:
                time.sleep(.02)
            self.assertEqual(self.admin.admin('state')['phone'],{'phase':'off','reason':'tls'})
            self.assertFalse(self.cli.current)
            self.request(status=None)
        release = threading.Event()
        waiting = threading.Event()
        def delay(*args):
            waiting.set()
            return release.wait(3)
        with patch('private_link.check_https',side_effect=delay):
            self.admin.admin('phone-open',**self.args)
            self.assertTrue(waiting.wait(2))
            self.assertNotIn('url',self.admin.admin('state')['phone'])
            self.request(status=None)
            self.admin.admin('phone-close')
            release.set()
            self.assertFalse(self.cli.current)
        self.open()
        self.assertEqual(self.request('/api/status',{})['state'],'unpaired')

    def test_offline_while_roaming_cannot_enroll_but_keeps_bound_device(self):
        self.open()
        self.approve(True)
        self.cli.status['Peer']['b']['Online'] = False
        self.assertFalse(inspect_status(self.cli.status).devices)
        self.assertTrue(self.app.phone.valid(self.app.phone.active))
        self.cli.status['Peer']['b']['Online'] = True
        self.assertEqual(self.request('/api/status',{})['state'],'ready')
        self.cli.status['Peer']['b']['ID'] = 'replacement'
        self.assertFalse(self.app.phone.valid(self.app.phone.active))

    def test_channel_separation_publish_media_revocation_and_reopen(self):
        self.approve(False)
        self.open()
        self.approve(True)
        sample = self.admin.admin('preview',selection=[choose('gallery','dawn'),choose('guide')],
                                   revision=self.admin.admin('state')['revision'])
        self.admin.admin('publish',ticket=sample['ticket'])
        books = self.request('/api/library',dict(q=''))['books']
        self.assertEqual(len(books),2)
        cover = next(b['cover'] for b in books if b['kind']=='gallery')
        self.assertTrue(self.request(cover))
        pdf = next(b for b in books if b['kind']=='pdf')
        media = self.request('/api/book',{'id':pdf['id'],'version':pdf['version']})['book']['media'][0]['url']
        self.assertEqual(self.request(media,headers={'Range':'bytes=0-3'},status=206),b'%PDF')
        self.request('/api/admin/state',{},status=404)
        self.request('/api/library',dict(q=''),headers={'Cookie':self.local.cookie.replace('qy-reader','qy-phone')},status=401)
        self.local.request('/api/library',dict(q=''),401,{'Cookie':self.cookie.replace('qy-phone','qy-reader')})
        self.request(cover,source='100.100.9.6',status=None)
        self.admin.admin('phone-close')
        self.request(cover,status=None)
        self.assertEqual(self.local.post('status')['state'],'ready')
        self.assertFalse(self.cli.current)
        self.open()
        self.request(cover,status=401)
        self.request(media,status=401)
        self.approve(True)
        self.admin.admin('access',enabled=False)
        self.assertFalse(self.cli.current)
        self.assertEqual(self.local.post('status')['state'],'paused')
        self.admin.admin('phone-open',409,**self.args)
        self.admin.admin('access',enabled=True)
        self.request(status=None)
        self.assertEqual(self.admin.admin('state')['phone']['phase'],'off')

    def test_disconnect_when_device_ownership_changes(self):
        self.open()
        self.approve(True)
        self.cli.who['Node']['User'] = 56
        self.app.phone.next_check = 0
        end = time.monotonic() + 4
        while time.monotonic() < end and self.app.phone.active:
            time.sleep(.025)
        status = self.admin.admin('state')
        self.assertEqual(status['phone']['reason'],'lost')
        self.assertEqual(status['devices'],[])
        self.request(status=None)
        self.assertFalse(self.cli.current)

    def test_abort_if_foreground_fails_or_is_not_ours(self):
        self.cli.proc.poll.return_value = 1
        self.admin.admin('phone-open',409,**self.args)
        self.assertFalse(self.cli.current)
        self.cli.proc.poll.return_value = None
        self.cli.port += 1
        self.admin.admin('phone-open',409,**self.args)
        self.request(status=None)
        self.assertFalse(self.cli.current)


if __name__ == '__main__':
    unittest.main()
