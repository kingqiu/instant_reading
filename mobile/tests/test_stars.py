"""R7 integration. Two private roots, real HTTP, real reader sandbox, simulated tailnet."""
import copy
from contextlib import ExitStack,contextmanager
import errno
import http.client
import json
import os
import secrets
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from catalog import _fixtures
from resident import Resident
from star_client import DesktopStars
from star_publication import MISSING_GRACE,Export
from star_source import sha,StarVault
from star_shelf import apply
import star_wire as wire
from test_folders import make_vault,rule
from test_private import DOMAIN,HOST,LOCAL,MOBILE,IsolatedCLI,others
from test_rehearsal import Client,identity,fingerprint
from test_resident import Mobile,wait
from transport import Refusal,encode
from private_link import PrivateLink
from vault_source import SourceIssue

LAPTOP=['100.100.9.3','fd7a:115c:a1e0::3']
MAC='second.virtual.ts.net'
ARTICLE='Science/海洋/article.md'
ZH='Science/海洋/article.zh-CN.md'
EDITED='Science/海洋/article.zh-CN.edited.md'
ENGLISH='# English edition\n\nHere we begin.\n\nWe tested North Alpha 2026\n\nWe tested South Beta 3030'
CHINESE='# 中文译稿\n\n引言\n增加一段\nNorth Alpha 2026 的实验\nSouth Beta 3030 的实验'


class Rig:
    """CLI fixtures are selected by connection role, never by real device names."""
    def __init__(self):
        self.stack=ExitStack()
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.registry,self.v=make_vault(self.root)
        self.pc=self.root/'laptop'/'Sample'
        self.pc.mkdir(parents=True)
        (self.pc/'.obsidian').mkdir()
        self.put('verify.md','# 虚拟样本\n同一个库核对资料')
        self.put(ARTICLE,ENGLISH)
        self.cli=IsolatedCLI(0)
        self.cli.current=others()
        self.cli.status['Self'].update(OS='macOS')
        self.cli.status['Peer']['c']=dict(UserID=12,ID='c',OS='macOS',Online=True,
                                        HostName='Localhost',DNSName=MAC+'.',TailscaleIPs=LAPTOP)
        self.cli.status['Peer']['d']=dict(self.cli.status['Peer']['c'],UserID=11,ID='d')
        self.cli.status['Peer']['e']=dict(self.cli.status['Peer']['c'],ID='e',ShareeNode=True)
        self.role=threading.local()
        self.online=True
        self.history=[]
        self.background=False
        self.server=None
        self.desktop=None
        self.stack.enter_context(patch('private_link.read_json',self.vendor))
        self.stack.enter_context(patch.object(PrivateLink,'spawn',lambda current:self.spawn(current)))
        self.stack.enter_context(patch('private_link.check_https',return_value=True))
        self.stack.enter_context(patch('private_link.qr',return_value=''))
        self.stack.enter_context(patch('rehearsal.qr',return_value=''))
        self.stack.enter_context(patch('star_wire.send_https',self.transfer))
        self.stack.enter_context(patch('star_client.exchange',self.client_exchange))
        import star_client
        discover=star_client.computers
        def laptop_choices(*args):
            self.role.laptop=True
            try:
                return discover(*args)
            finally:
                self.role.laptop=False
        self.stack.enter_context(patch('star_client.computers',laptop_choices))
        self.start()
        self.open_desktop()

    def put(self,path,body,side='both'):
        for root in [self.pc,self.v] if side=='both' else [self.pc if side=='pc' else self.v]:
            p=root/path
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_bytes(body.encode() if type(body) is str else body)
        if hasattr(self,'index'):
            self.reload_index()

    def reload_index(self):
        self.index.data=({str(p.relative_to(self.pc)):dict(size=p.stat().st_size,kind='md',
                          sig=(p.stat().st_size,p.stat().st_mtime_ns,p.stat().st_ino))
                          for p in self.pc.rglob('*') if p.is_file()},)

    def open_desktop(self):
        if self.desktop:
            self.desktop.close()
        self.index=SimpleNamespace()
        self.reload_index()
        # Tests explicitly drain the outbox to control race order.
        with patch.object(DesktopStars,'start',lambda desk:None):
            self.desktop=DesktopStars(self.pc,self.root/'settings',self.index)

    def vendor(self,*args):
        if args==('status','--json') and getattr(self.role,'laptop',False):
            cfg=copy.deepcopy(self.cli.status)
            cfg.update(Self=cfg['Peer']['c'],Peer={'a':cfg['Self']},CertDomains=[MAC])
            return cfg
        if args[:2]==('whois','--json') and args[2] in LOCAL+LAPTOP:
            addrs,node=(LOCAL,'a') if args[2] in LOCAL else (LAPTOP,'c')
            return dict(UserProfile=dict(ID=12),Node=dict(User=12,StableID=node,
                                    Addresses=[addrs[0]+'/32',addrs[1]+'/128']))
        return self.cli.read(*args)

    def spawn(self,current):
        self.cli.port=current.target
        return self.cli.start()

    def send(self,raw,src=LAPTOP[0],host=HOST):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.phone.target,timeout=6)
        try:
            conn.connect()
            conn.send(f'PROXY TCP4 {src} {LOCAL[0]} 33011 {conn.port}\r\n'.encode())
            conn.send((f'POST {wire.ENDPOINT} HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\n'
                       f'Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n').encode()+raw)
            r=http.client.HTTPResponse(conn.sock)
            r.begin()
            data=r.read()
            return r.status,json.loads(data)
        finally:
            conn.close()

    def transfer(self,device,domain,body):
        assert device.node=='a' and domain==DOMAIN
        self.history.append(json.loads(body))
        code,response=self.send(body)
        if code!=200:
            raise Refusal(code,'closed')
        return response

    def client_exchange(self,*args,**kw):
        if not self.online:
            raise OSError('synthetic offline')
        self.role.laptop=True
        try:
            return wire.exchange(*args,**kw)
        finally:
            self.role.laptop=False

    def start(self):
        jar=self.phone.jar if self.server else None
        if self.server:
            self.server.close()
        self.server=Resident(self.root/'mini',self.registry).__enter__()
        self.admin=Client(self.server.admin_url)
        self.admin.admin('login',code=self.server.code)
        self.phone=Mobile(self.server)
        if jar:
            self.phone.jar=jar
            self.server.reconnect()
        else:
            dev=self.admin.admin('phone-list')['devices'][0]
            self.admin.admin('phone-open',device=dev['id'],domain=DOMAIN,consent=True)
        wait(lambda:self.server.phone.active and self.server.phone.active.get('ready'))
        if not jar:
            pair=self.phone.post('pair',name='合成手机')
            entry=self.state()['pending'][0]
            self.admin.admin('approve',id=entry['id'],code=pair['code'])
        assert self.phone.post('status')['state']=='ready'

    def close(self):
        try:
            if self.desktop:self.desktop.close()
            self.server.close()
            assert self.cli.current==others()
        finally:
            self.stack.close()

    def state(self):
        return self.admin.admin('state')

    def enable(self):
        self.vid=self.admin.admin('folders-sources')['vaults'][0]['id']
        self.admin.admin('stars-enable',vault=self.vid)

    def allow(self,replace=False):
        devices=self.admin.admin('stars-devices')['devices']
        assert len(devices)==1 and devices[0]['name']=='second'
        return self.admin.admin('stars-allow',id=devices[0]['id'],replace=replace)

    def request(self,desktop=None):
        desktop=desktop or self.desktop
        with patch.object(desktop,'start',lambda:None):
            result=desktop.handle(dict(action='connect',target='',scope=desktop.scope))
        assert result.get('pairing')
        desktop.sync()
        return desktop.state()

    def connect(self):
        assert [d['name'] for d in self.admin.admin('stars-devices')['devices']]==['second']
        assert not self.server.stars.active
        self.enable()
        self.allow()
        self.request()
        assert self.state()['stars']['connected']

    def refresh(self):
        s=self.server.stars
        for _ in range(5):
            if s.worker:
                s.worker.join(12)
            with self.server.lock:
                if s.worker and s.worker.is_alive():
                    continue
                s.next_check=0
                s.tick()
                worker=s.worker
            worker.join(12)
            assert not worker.is_alive()
            if s.next_check:
                return
        raise AssertionError('stale refresh')

    def pc_star(self,path=ARTICLE,on=True):
        self.desktop.toggle([path],on)
        self.desktop.sync()
        self.refresh()
        self.desktop.sync()

    def mini_star(self,path,on=True):
        if on:
            row=next(i for i in self.admin.admin('stars-browse')['items'] if i['path']==path)
            self.admin.admin('stars-add',file=row['id'])
        else:
            row=next(i for i in self.admin.admin('stars-list')['items'] if i['path']==path)
            self.admin.admin('stars-remove',id=row['id'])
        self.refresh()

    def books(self,q='',folder=False):
        return [i for i in self.phone.post('library',q=q)['books'] if bool(i.get('section'))==folder]

    def book(self,item=None):
        return self.phone.post('book',**identity(item or self.books()[0]))['book']

    def publish(self):
        rows=self.admin.admin('folders-list',vault=self.vid,folder='')['rows']
        root=next(r for r in rows if r['path']=='Science')
        result=self.admin.admin('folders-preview',vault=self.vid,revision=self.state()['revision'],
                                rules=[rule(root,deep=True,auto=True)])
        def phase(target):
            wait(lambda:self.admin.admin('folders-job',**result)['phase']==target)
        phase('review')
        self.admin.admin('folders-publish',**result,exclude=[])
        phase('published')


class DirectConnection(unittest.TestCase):
    def setUp(self):
        self.r=r=Rig()
        self.addCleanup(r.close)

    def test_laptop_first_no_data_before_approval_admin_reopen(self):
        r=self.r
        with patch.object(StarVault,'read_star',side_effect=AssertionError('too early')):
            info=r.request()
            self.assertEqual(info['pairing']['phase'],'waiting')
            self.assertEqual(set(r.history[0]['payload']),{'kind','nonce','ts','pin','attempt'})
            self.assertNotIn(r.desktop.intent['secret'],str(r.history))
            r.enable()
            r.desktop.sync()
            self.assertFalse(r.state()['stars']['connected'])
        self.assertEqual(r.state()['stars']['requests'][0]['name'],'second')
        result=r.allow()
        self.assertEqual(result['allowed']['name'],'second')
        sensitive=[r.desktop.intent['secret'],r.server.stars.link.offer['secret'],
                   r.history[0]['payload']['attempt'],ARTICLE,'verify.md']
        for value in sensitive:
            self.assertNotIn(value,str([result,info,r.state()['stars']]))
        old=r.server.issue_code()
        r.admin.admin('state',401)
        r.admin.admin('login',code=old)
        self.assertTrue(r.state()['stars']['allowed'])
        r.desktop.sync()
        self.assertTrue(r.desktop.state()['connected'])
        self.assertIsNone(r.state()['stars']['allowed'])
        self.assertEqual(r.books(),[])
        self.assertNotIn(ARTICLE,str(r.history))

    def test_no_legacy_code_and_no_phone_or_anonymous_approval(self):
        r=self.r
        r.enable()
        uid=r.admin.admin('stars-devices')['devices'][0]['id']
        Client(r.server.admin_url).admin('stars-allow',401,id=uid,replace=False)
        r.phone.post('admin/stars-allow',404,id=uid,replace=False)
        r.phone.post('stars-allow',404,id=uid,replace=False)
        self.assertIsNone(r.server.stars.link.offer)
        with self.assertRaises(Refusal):r.desktop.handle(dict(action='join',code='retired'))
        r.admin.admin('stars-invite',400,id=uid)
        request=dict(payload=dict(kind='join',ts=int(time.time()),nonce=secrets.token_hex(16),
                                  client=secrets.token_urlsafe(32),samples=[]),proof=secrets.token_hex(32))
        self.assertEqual(r.send(encode(request))[0],403)
        self.assertFalse(r.state()['stars']['connected'])

    def test_lost_reply_restarts_both_services_and_recovers_without_approval(self):
        r=self.r
        r.enable()
        r.allow()
        def drop_reply(*args,**kwargs):
            result=r.client_exchange(*args,**kwargs)
            if kwargs['kind']=='connect':
                raise ConnectionResetError()
            return result
        with patch('star_client.exchange',drop_reply):
            state=r.request()
        self.assertTrue(r.state()['stars']['connected'])
        self.assertFalse(state['connected'])
        self.assertEqual(state['pairing']['phase'],'service')
        self.assertEqual(r.desktop.file.stat().st_mode&0o777,0o600)
        r.start()
        r.open_desktop()
        r.desktop.sync()
        self.assertTrue(r.desktop.state()['connected'])
        self.assertEqual([m['payload']['kind'] for m in r.history],['probe','connect','probe','sync'])
        r.pc_star()
        self.assertEqual(len(r.books()),1)

    def test_withdrawal_and_expiry_stop_enrollment(self):
        r=self.r
        r.enable()
        r.allow()
        r.server.stars.link.offer['until']=0
        self.assertEqual(r.request()['pairing']['phase'],'waiting')
        r.allow()
        r.admin.admin('stars-cancel')
        r.desktop.sync()
        self.assertFalse(r.desktop.state()['connected'])
        r.allow()
        r.desktop.intent['started']-=3600
        r.desktop.sync()
        self.assertEqual(r.desktop.state()['pairing']['phase'],'paused')
        r.desktop.handle(dict(action='cancel',scope=r.desktop.scope))
        self.assertFalse(r.desktop.file.exists())
        r.open_desktop()
        r.desktop.sync()
        self.assertFalse(r.state()['stars']['connected'])

    def test_only_same_account_non_shared_unexpired_mac(self):
        r=self.r
        r.enable()
        target=r.admin.admin('stars-devices')['devices'][0]
        candidate=r.cli.status['Peer']['c']
        for changes in ({'Online':False},{'MachineAuthorized':False},{'UserID':11},
                        {'Expired':True},{'Tags':['tag:test']},{'ShareeNode':True},{'OS':'iOS'}):
            with patch.dict(candidate,changes):
                self.assertEqual(r.admin.admin('stars-devices')['devices'],[])
                r.admin.admin('stars-allow',403,id=target['id'],replace=False)
        with patch.dict(candidate,{'ID':'replaced'}):
            r.admin.admin('stars-allow',403,id=target['id'],replace=False)
        self.assertFalse(r.state()['stars']['allowed'])
        with patch('star_client.computers',return_value=[]):
            self.assertEqual(r.desktop.begin(''),{'choices':[]})
        with patch('star_client.computers',return_value=[target,dict(id='f'*24,name='another')]):
            self.assertEqual(len(r.desktop.begin('')['choices']),2)
        self.assertFalse(r.desktop.file.exists() or r.history)

    def test_no_full_scan_and_unavailable_cloud_samples_recover(self):
        r=self.r
        r.enable()
        r.allow()
        with patch.object(StarVault,'walk',side_effect=AssertionError('full walk')), \
             patch.object(StarVault,'read_star',side_effect=OSError('cloud file busy')):
            self.assertEqual(r.request()['pairing']['phase'],'no-sample')
        normal=StarVault.read_star
        def not_ready(vault,path,spec):
            if Path(vault.record['path'])==r.v:
                raise OSError('not downloaded')
            return normal(vault,path,spec)
        with patch.object(StarVault,'read_star',not_ready):r.desktop.sync()
        self.assertEqual(r.desktop.state()['pairing']['phase'],'vault-wait')
        self.assertFalse(r.state()['stars']['connected'])
        r.put('Science/山间/never-open.md','# Unrelated','mini')
        original=StarVault.directory
        def bounded(vault,fd,path,*other):
            if '山间' in path:raise AssertionError('unrelated folder')
            return original(vault,fd,path,*other)
        with patch.object(StarVault,'directory',bounded), \
             patch.object(StarVault,'walk',side_effect=AssertionError('full walk')):
            r.desktop.sync()
        self.assertTrue(r.desktop.state()['connected'])
        self.assertEqual(r.books(),[])

    def test_revoke_while_verifying_samples_does_not_commit(self):
        r=self.r
        r.enable()
        r.allow()
        def revoke(*args):
            r.admin.admin('stars-cancel')
            return True
        with patch.object(wire,'verify_vault',revoke):
            self.assertFalse(r.request()['connected'])
        self.assertFalse(r.state()['stars']['connected'])
        self.assertNotIn('client',str(r.state()['stars']))

    def test_replacement_only_explicit_after_vault_identity_check(self):
        r=self.r
        r.connect()
        r.pc_star()
        original=r.desktop.data['secret']
        other=DesktopStars(r.pc,r.root/'alternate',r.index)
        self.addCleanup(other.close)
        self.assertEqual(r.request(other)['pairing']['phase'],'replace')
        uid=r.admin.admin('stars-devices')['devices'][0]['id']
        r.admin.admin('stars-allow',409,id=uid,replace=False)
        r.allow(replace=True)
        with patch.object(wire,'verify_vault',return_value=False):
            other.sync()
        self.assertEqual(original,r.server.stars.table['peer']['secret'])
        self.assertFalse(other.state()['connected'])
        other.sync()
        self.assertTrue(other.state()['connected'])
        self.assertNotEqual(original,r.server.stars.table['peer']['secret'])
        with self.assertRaises(Refusal):r.desktop.sync()
        self.assertEqual(len(r.books()),1)

    def test_cancel_and_request_again_requires_fresh_consent(self):
        r=self.r
        r.enable()
        r.request()
        r.allow()
        old=r.server.stars.link.offer
        r.desktop.handle(dict(action='cancel',scope=r.desktop.scope))
        info=r.request()
        self.assertEqual(info['pairing']['phase'],'renew')
        self.assertEqual(r.state()['stars']['allowed']['problem'],'renew')
        self.assertIs(r.server.stars.link.offer,old)
        self.assertFalse(r.state()['stars']['connected'])
        r.allow()
        self.assertNotEqual(old['attempt'],r.server.stars.link.offer['attempt'])
        self.assertNotEqual(old['secret'],r.server.stars.link.offer['secret'])
        r.desktop.sync()
        self.assertTrue(r.desktop.state()['connected'])

    def test_nonce_source_and_approved_device_are_bound(self):
        r=self.r
        r.enable()
        r.request()
        r.allow()
        packet=copy.deepcopy(r.history[-1])
        self.assertEqual(r.send(encode(packet))[0],403)
        packet['payload']['nonce']=secrets.token_hex(16)
        self.assertEqual(r.send(encode(packet),src='100.100.9.5')[0],403)
        self.assertEqual(r.send(encode(packet),host='unknown.virtual.ts.net:17849')[0],403)
        packet['payload']['attempt']=secrets.token_hex(32)
        status,reply=r.send(encode(packet))
        self.assertEqual(status,200)
        self.assertNotIn('challenge',reply)
        self.assertNotIn('items',reply)
        r.desktop.sync()
        self.assertTrue(r.desktop.state()['connected'])

    def test_existing_vault_installer_confirm_and_cancel(self):
        import service4c,install4c
        r=self.r
        self.assertEqual(service4c.report(r.server,'pair-choice'),{'error':'inactive'})
        r.enable()
        choice=service4c.report(r.server,'pair-choice')
        self.assertEqual(choice['name'],'second')
        self.assertFalse(choice['replace'])
        self.assertIn('error',service4c.report(r.server,'pair-allow',id=choice['id'],
                                              vault='0'*32,replace=False))
        tty=SimpleNamespace(isatty=lambda:True)
        def local(root,action,**fields):
            self.assertLessEqual(len(encode(dict(action=action,**fields))),128)
            return service4c.report(r.server,action,**fields)
        def confirm(argv,**kwargs):
            self.assertEqual(argv[0],'/usr/bin/osascript')
            self.assertNotIn('second',argv[2])
            self.assertIn('second',argv[-2])
            self.assertNotIn(str(r.v),str(argv))
            return SimpleNamespace(stdout=decision,returncode=0)
        with patch.object(install4c,'sys',SimpleNamespace(stdin=tty,stdout=tty)), \
             patch.object(install4c,'request',local), \
             patch.object(install4c,'subprocess',SimpleNamespace(run=confirm)),patch('builtins.print'):
            decision='暂不连接'
            self.assertTrue(install4c.quick_setup(r.root))
            self.assertFalse(r.state()['stars']['allowed'])
            decision='打开管理页'
            self.assertFalse(install4c.quick_setup(r.root))
            decision='允许连接'
            self.assertTrue(install4c.quick_setup(r.root))
        self.assertTrue(r.request()['connected'])


class StarTests(unittest.TestCase):
    def setUp(self):
        self.r=r=Rig()
        self.addCleanup(r.close)
        r.connect()

    def test_01_no_history_import_until_selected(self):
        r=self.r
        r.put('Another.md','# 我的旧星标\n旧稿。')
        self.assertEqual(r.books(),[])
        self.assertFalse(r.desktop.state()['items'])
        self.assertNotIn('article.md',str(r.history))
        r.pc_star('Another.md')
        self.assertEqual([b['title'] for b in r.books()],['我的旧星标'])
        self.assertEqual(r.desktop.file.stat().st_mode&0o777,0o600)
        self.assertNotIn('旧稿',str(r.history))
        self.assertNotIn('Another.md',r.server.store.path.read_text())

    def test_02_unopened_folder_chinese_and_unrelated(self):
        r=self.r
        for p in ('article.enriched.md','article.edited.md','other.zh-CN.md','translation.md','index.md',
                  'notes.md','transcript.md','article.zh-CN.enriched.md'):
            r.put('Science/海洋/'+p,'# 不应进入书架\nneverOnShelf')
        r.put(ZH,CHINESE)
        r.put(EDITED,'# 修订中译\n正式的修订中文稿。')
        before=fingerprint(r.v)
        r.pc_star()
        self.assertEqual(r.state()['folders']['rules'],[])
        self.assertEqual([b['title'] for b in r.books()],['修订中译'])
        self.assertEqual(r.books('neverOnShelf'),[])
        self.assertEqual(r.books('English'),[])
        self.assertNotIn('article',str(r.book()))
        self.assertEqual(before,fingerprint(r.v))
        self.assertTrue(r.desktop.state()['items'][0]['visible'])
        self.assertEqual(r.desktop.state()['items'][0]['path'],ARTICLE)

    def test_03_two_computers_and_independent_folder(self):
        r=self.r
        r.put(ZH,CHINESE)
        r.publish()
        items=r.books(folder=True)
        self.assertEqual(len(items),2)
        counts=[]
        r.pc_star()
        counts.append(len(r.books()))
        r.mini_star(ZH)
        counts.append(len(r.books()))
        r.desktop.sync()
        self.assertEqual({s['path'] for s in r.desktop.state()['items']},{ARTICLE,ZH})
        r.pc_star(ARTICLE,False)
        counts.append(len(r.books()))
        r.mini_star(ZH,False)
        counts.append(len(r.books()))
        self.assertEqual(counts,[1,1,1,0])
        self.assertEqual(r.books(folder=True),items)
        self.assertIn('blocks',r.book(items[0]))
        r.desktop.sync()
        self.assertEqual(r.desktop.state()['items'],[])

    def test_04_late_upgrade_tie_and_unreadable(self):
        r=self.r
        r.pc_star()
        old=r.books()[0]
        r.put(ZH,CHINESE)
        r.refresh()
        self.assertEqual(r.book()['title'],'中文译稿')
        self.assertEqual(r.book(old)['title'],'English edition')
        r.put(EDITED,'# 修订稿\n这是修订后的稿件。')
        r.refresh()
        self.assertEqual(r.book()['title'],'修订稿')
        r.put('Science/海洋/article.zh.edited.md','# 同级\n无法确定应该选择。')
        r.refresh()
        self.assertEqual(r.book()['title'],'修订稿')
        self.assertEqual(r.book(old)['title'],'English edition')
        self.assertEqual(r.books('English'),[])
        self.assertEqual(len(r.books()),1)

    def test_05_inline_images_direct_pdf_and_image_only(self):
        r=self.r
        f=_fixtures()
        r.put(ARTICLE,'# 海边手记\n海岸线\n![插图](images/chart.png)\n[[private note]]\n'
              '![[cards/cover.jpg]]\n![[../other.jpg]]\n%%不公开%%\n![[个人笔记.md]]')
        r.put('Science/海洋/images/chart.png',f['精选/dawn.png'])
        r.put('Science/海洋/cards/cover.jpg',f['精选/dawn.png'])
        r.put('Science/海洋/cards/other.png',f['精选/dawn.png'])
        r.put('Science/海洋/个人笔记.md','# 个人笔记\n不公开批注')
        r.put('fold.pdf',f['精选/guide.pdf'])
        r.pc_star()
        book=r.book()
        self.assertEqual(len(book['media']),1)
        self.assertNotIn('不公开',str(book))
        self.assertNotIn('images',str(book))
        self.assertTrue(r.phone.request(book['media'][0]['url']).startswith(b'\xff\xd8'))
        r.pc_star('Science/海洋/cards/cover.jpg')
        r.pc_star('fold.pdf')
        self.assertEqual([b['kind'] for b in r.books()],['pdf','gallery','md'])
        self.assertEqual(len(r.book()['media']),2)
        self.assertEqual(r.books('other'),[])
        for b in r.books():
            for m in r.book(b)['media']:
                self.assertTrue(r.phone.request(m['url']).startswith(b'\xff\xd8'))

    def test_06_restart_offline_readonly_and_no_manager(self):
        r=self.r
        r.online=False
        r.desktop.toggle([ARTICLE],True)
        with self.assertRaises(OSError):r.desktop.sync()
        self.assertFalse(r.books())
        r.open_desktop()
        self.assertEqual(r.desktop.state()['pending'],1)
        r.admin.cookie=''
        r.online=True
        r.desktop.sync()
        r.refresh()
        old=r.books()
        self.assertEqual(len(old),1)
        r.start()
        r.refresh()
        self.assertEqual(old,r.books())
        r.phone.post('admin/stars-list',404)
        r.phone.post('admin/stars-disable',404)
        r.phone.post('stars',404)
        r.phone.request('/stars.js',status=404)
        r.phone.request('/stars.css',status=404)
        r.phone.request(wire.ENDPOINT,{},403,headers={'Origin':'https://wrong.example'})
        r.mini_star(ARTICLE,False)
        r.desktop.sync()
        self.assertEqual(r.desktop.state()['items'],[])

    def test_07_never_list_pending_and_order_by_click(self):
        r=self.r
        path='New.md'
        r.put(path,'# 未同步文章\n只有文件到达才能阅读。','pc')
        r.pc_star(path)
        self.assertEqual(r.books(),[])
        self.assertEqual(r.books('未同步'),[])
        self.assertIsNone(r.phone.post('status')['progress'])
        self.assertNotEqual(r.desktop.state()['items'][0]['state'],'ready')
        r.pc_star()
        prior=r.books()[0]
        r.put(path,'# 未同步文章\n只有文件到达才能阅读。','mini')
        with patch.object(r.server.stars.copies,'render',side_effect=SourceIssue('space')):
            r.refresh()
            self.assertEqual(r.books(),[prior])
        r.refresh()
        self.assertEqual([b['title'] for b in r.books()],['English edition','未同步文章'])
        r.refresh()
        self.assertEqual(len(r.books()),2)
        r.desktop.sync()
        self.assertTrue(all(s['state']=='ready' for s in r.desktop.state()['items']))

    def test_cloud_parent_retries_only_selected_metadata(self):
        r=self.r
        a='Books/海边/03-译稿.edited.md'
        b='Books/海边/01-图解.md'
        image='Books/海边/images/chart.png'
        r.put(a,'# 译稿\n\n今天退潮。')
        r.put(b,'# 图解\n\n今天涨潮。\n![配图](images/chart.png)')
        r.put(image,_fixtures()['精选/dawn.png'])
        r.put('Books/海边/unrelated.md','# 旁边的资料\n无关内容')
        original=fingerprint(r.v),fingerprint(r.pc)
        parents=[(r.v/p).parent.stat() for p in (a,image)]
        stat_file,list_names=os.stat,os.listdir
        local=threading.local()
        seen,wide=[],[]
        @contextmanager
        def permit():
            local.allowed=True
            try:
                yield
            finally:
                local.allowed=False
        def lookup(name,*args,**kw):
            fd=kw.get('dir_fd')
            if fd is not None and name!='.obsidian' and any(
                    os.path.samestat(os.fstat(fd),parent) for parent in parents):
                if not getattr(local,'allowed',False):
                    raise OSError(errno.EDEADLK,'cloud parent')
                seen.append(name)
            return stat_file(name,*args,**kw)
        def listing(*args):
            if getattr(local,'allowed',False):
                wide.append('enumeration')
            return list_names(*args)
        with patch('star_publication.allow_materialize',permit), patch('vault_source.allow_materialize',permit), \
             patch('os.stat',lookup),patch('os.listdir',listing), \
             patch.object(StarVault,'walk',side_effect=AssertionError('unexpected walk')) as walk:
            r.pc_star(a)
            r.pc_star(b)
            self.assertEqual({i['title'] for i in r.books()},{'译稿','图解'})
            self.assertEqual(len(r.book(r.books('图解')[0])['media']),1)
            self.assertTrue(all(r.book(i)['blocks'] for i in r.books()))
            self.assertEqual(set(seen),{Path(p).name for p in (a,b,image)})
            self.assertFalse(wide)
            walk.assert_not_called()
            self.assertFalse(r.desktop.data['pending'])
        self.assertEqual(original,(fingerprint(r.v),fingerprint(r.pc)))

    def test_cloud_retry_does_not_override_denial_or_hash(self):
        r=self.r
        r.pc_star()
        path='Books/新稿.md'
        r.put(path,'# 同名\n\n原有版本')
        original=StarVault.spec
        attempts=[]
        def unavailable(v,p,**kw):
            if v.record['path']==str(r.v) and p==path:
                attempts.append(p)
                raise OSError(err,'unavailable')
            return original(v,p,**kw)
        with patch.object(StarVault,'spec',unavailable), \
             patch('star_publication.allow_materialize') as retry:
            err=errno.EACCES
            r.pc_star(path)
            retry.assert_not_called()
            attempts.clear()
            err=errno.EDEADLK
            r.refresh()
            self.assertEqual(len(attempts),2)
            retry.assert_called_once_with()
            self.assertEqual(len(r.books()),1)
            self.assertEqual(next(s for s in r.server.stars.status()['items']
                                  if s['path']==path)['state'],'pending')
        r.put(path,'# 同名\n\n不同的内容',side='mini')
        r.refresh()
        self.assertEqual(next(s for s in r.server.stars.status()['items']
                              if s['path']==path)['state'],'different')
        self.assertEqual(len(r.books()),1)
        r.pc_star(path,False)
        r.put(path,'# 同名\n\n原有版本',side='mini')
        r.refresh()
        self.assertEqual(len(r.books()),1)
        self.assertFalse(r.books('同名'))

    def test_08_follow_verified_move_wait_and_reject_new_file(self):
        r=self.r
        r.pc_star()
        original=r.v/ARTICLE
        moved=r.v/'Life/after.md'
        original.rename(moved)
        r.refresh()
        self.assertEqual(r.admin.admin('stars-list')['items'][0]['path'],'Life/after.md')
        self.assertEqual(r.book()['title'],'English edition')
        temp=r.root/'sync-limbo'
        moved.rename(temp)
        r.refresh()
        self.assertEqual(r.books(),[])
        self.assertEqual(len(r.admin.admin('stars-list')['items']),1)
        temp.rename(moved)
        r.refresh()
        self.assertEqual(len(r.books()),1)
        moved.unlink()
        r.put('Life/after.md','# Another document\nReplacement file.','mini')
        r.refresh()
        self.assertEqual(r.books(),[])
        r.server.stars.clock=lambda:time.time()+MISSING_GRACE+10
        r.refresh()
        self.assertEqual(r.admin.admin('stars-list')['items'],[])
        self.assertEqual(r.books(),[])

    def test_09_stale_offline_intent_cannot_resurrect(self):
        r=self.r
        r.desktop.toggle([ARTICLE],True)
        r.mini_star(ARTICLE)
        r.mini_star(ARTICLE,False)
        r.desktop.sync()
        r.refresh()
        self.assertEqual(r.books(),[])
        r.pc_star()
        self.assertEqual(len(r.books()),1)
        r.pc_star(ARTICLE,False)
        r.desktop.toggle([ARTICLE],True)
        r.desktop.toggle([ARTICLE],False)
        r.desktop.sync()
        r.refresh()
        self.assertEqual(r.books(),[])

    def test_10_resume_precise_and_original_fallback(self):
        r=self.r
        r.pc_star()
        orig=r.books()[0]
        r.phone.post('progress',**identity(orig),position=1,rev=0)
        r.put(ZH,CHINESE)
        r.refresh()
        translated=r.book()
        self.assertEqual(translated['start'],2)
        r.put(EDITED,'# 中文新版\n内容完全重排。\n没有相同的段落了。')
        r.refresh()
        edited=r.book()
        self.assertEqual(edited.get('start',0),0)
        self.assertEqual(edited['alternate']['label'],'继续读原文')
        self.assertEqual(r.book(edited['alternate'])['start'],1)
        r.start()
        r.refresh()
        self.assertEqual(r.book(edited['alternate'])['start'],1)
        r.mini_star(ZH)
        r.mini_star(ARTICLE,False)
        r.phone.post('book',404,**identity(orig))
        self.assertNotEqual(r.book().get('alternate',{}).get('label'),'继续读原文')

    def test_11_unpaired_different_vault_and_last_authority(self):
        r=self.r
        r.put(ARTICLE,'# 原始资料\n唯一词条星光\n![[img.png]]')
        r.put('Science/海洋/img.png',_fixtures()['精选/dawn.png'])
        r.publish()
        r.pc_star()
        b=r.books()[0]
        m=r.book()['media'][0]['url']
        folder=next(i for i in r.books(folder=True) if i['kind']=='md')
        fm=r.book(folder)['media'][0]['url']
        self.assertNotEqual(m,fm)
        stranger=Mobile(r.server)
        stranger.post('library',401,q='')
        stranger.request(m,status=401)
        r.mini_star(ARTICLE,False)
        r.phone.post('book',404,**identity(b))
        r.phone.request(m,status=404)
        self.assertTrue(r.phone.request(fm))
        r.admin.admin('folders-remove',revision=r.state()['revision'],id='all')
        self.assertEqual(r.phone.post('library',q='星光')['books'],[])
        r.phone.post('book',404,**identity(folder))
        r.phone.request(fm,status=404)
        r.put('temporary.md','## 临时内容','pc')
        r.put('temporary.md','## 同名的其他资料','mini')
        r.pc_star('temporary.md')
        self.assertEqual(r.books(),[])
        r.admin.admin('stars-unpair')
        renamed=r.pc.parent/'Other'
        r.pc.rename(renamed)
        (r.pc/'.obsidian').mkdir(parents=True)
        r.put(ARTICLE,'# 其他笔记库\n其他同名内容。','pc')
        with self.assertRaises(SourceIssue):r.desktop.sync()
        other=DesktopStars(r.pc,r.root/'other-settings',r.index)
        try:
            r.allow()
            failure=r.request(other)
            self.assertEqual(failure['pairing']['phase'],'different-vault')
            self.assertFalse(failure['connected'] or r.state()['stars']['connected'])
        finally:other.close()


class Boundaries(unittest.TestCase):
    """Extra invariant checks beyond the eleven product scenarios."""
    def setUp(self):
        self.r=r=Rig()
        self.addCleanup(r.close)
        r.connect()

    def test_delayed_body_rename_and_withdrawal_without_volume(self):
        r=self.r
        target='after-move.md'
        r.put('incoming.md','')
        r.desktop.toggle([ARTICLE,'incoming.md'],True)
        r.online=False
        with self.assertRaises(OSError):
            r.desktop.sync()
        for root in (r.pc,r.v):
            (root/ARTICLE).rename(root/target)
        r.put(ARTICLE,'# 同名新资料\n不能使用原有星标')
        r.open_desktop()
        r.online=True
        r.desktop.sync()
        r.refresh()
        self.assertEqual([b['title'] for b in r.books()],['English edition'])
        self.assertEqual(r.desktop.state()['pending'],1)
        r.put('incoming.md','# 迟到的文章\n正文后来才同步到本机。')
        r.desktop.sync()
        r.refresh()
        self.assertEqual(len(r.books()),2)
        self.assertEqual(r.books('不能使用原有星标'),[])
        r.pc.rename(r.root/'disconnected')
        r.desktop.toggle([target],False)
        r.desktop.sync()
        self.assertEqual([b['title'] for b in r.books()],['迟到的文章'])

    def test_pending_move_does_not_revive_cancelled_intent(self):
        r=self.r
        r.desktop.toggle([ARTICLE],True)
        r.mini_star(ARTICLE)
        r.mini_star(ARTICLE,False)
        for root in (r.pc,r.v):
            (root/ARTICLE).rename(root/'after-move.md')
        r.reload_index()
        r.desktop.sync()
        r.refresh()
        self.assertEqual(r.books(),[])
        self.assertEqual(r.desktop.state()['items'],[])
        r.pc_star('after-move.md')
        self.assertEqual(len(r.books()),1)

    def test_private_star_does_not_block_later_clicks(self):
        r=self.r
        for name,content in [('Restricted.md','---\npublish: false\n---\n# 仅本地\n限制文字'),
                             ('secret/local.md','# 没有公开\n个人资料')]:
            r.put(name,content)
            r.desktop.toggle([name],True)
            r.desktop.sync()
            self.assertEqual(r.books(),[])
            r.desktop.toggle([name],False)
            r.desktop.sync()
            self.assertNotIn(name,str(r.history))
        r.pc_star()
        self.assertEqual(len(r.books()),1)

    def test_changed_source_and_auto_attachment_cannot_reuse_name(self):
        r=self.r
        f=_fixtures()
        fig='Science/海洋/images/chart.png'
        r.put(fig,f['精选/dawn.png'])
        r.put(ZH,CHINESE+'\n![](images/chart.png)')
        r.pc_star()
        doc=r.book()
        url=doc['media'][0]['url']
        self.assertEqual(doc['title'],'中文译稿')
        (r.v/fig).rename(r.root/'old.png')
        r.refresh()
        r.put(fig,f['精选/dusk.png'],'mini')
        r.refresh()
        self.assertFalse(r.book()['media'])
        r.phone.request(url,status=404)
        (r.v/ZH).rename(r.root/'old.md')
        r.put(ZH,'# 同名新译稿\n不应借原授权传播。','mini')
        r.refresh()
        r.refresh()
        self.assertEqual(r.book()['title'],'English edition')
        self.assertEqual(r.books('借原授权'),[])
        (r.v/ARTICLE).write_text('---\nprivate: true\n---\n# New\n不可访问')
        r.refresh()
        self.assertEqual(r.books(),[])
        r.phone.post('book',404,**identity(doc))

    def test_renamed_removal_by_opaque_identity(self):
        r=self.r
        r.pc_star()
        r.online=False
        r.desktop.toggle([ARTICLE],False)
        (r.v/ARTICLE).rename(r.v/'new-name.md')
        r.refresh()
        self.assertEqual(len(r.books()),1)
        r.online=True
        r.desktop.sync()
        self.assertEqual(r.books(),[])

    def test_worker_result_cannot_reverse_revocation(self):
        r=self.r
        r.pc_star()
        before=r.books()[0]
        pause=threading.Event()
        resume=threading.Event()
        exporter=Export.run
        def late(export):
            exporter(export)
            pause.set()
            resume.wait(10)
        r.put(EDITED,'# 新的译文\n授权已经撤回')
        s=r.server.stars
        if s.worker:s.worker.join(5)
        with patch.object(Export,'run',late):
            with r.server.lock:
                s.next_check=0
                s.tick()
            self.assertTrue(pause.wait(6))
            try:
                r.desktop.toggle([ARTICLE],False)
                r.desktop.sync()
                self.assertEqual(r.books(),[])
                r.phone.post('book',404,**identity(before))
            finally:
                resume.set()
        r.refresh()
        self.assertEqual(r.books(),[])

    def test_replay_wrong_peer_and_retired_invitation(self):
        r=self.r
        import secrets
        import transport
        first=copy.deepcopy(r.history[0])
        self.assertEqual(r.send(transport.encode(first))[0],403)
        r.pc_star()
        packet=copy.deepcopy(r.history[-1])
        self.assertEqual(r.send(transport.encode(packet))[0],403)
        packet['payload']['nonce']=secrets.token_hex(16)
        self.assertEqual(r.send(transport.encode(packet))[0],403)
        packet['proof']=wire.signed(r.desktop.data['secret'],'request',packet['payload'])
        self.assertEqual(r.send(transport.encode(packet),src='100.100.9.4')[0],403)
        self.assertEqual(len(r.books()),1)
        r.admin.admin('stars-unpair')
        self.assertFalse(r.state()['stars']['connected'])
        with self.assertRaises((OSError,Refusal,http.client.HTTPException)):
            r.desktop.sync()
        self.assertEqual(len(r.books()),1)

    def test_local_shortcut_is_not_a_remote_role(self):
        r=self.r
        from service4c import report
        local=r.server.desk
        item=report(r.server,'desktop')
        with self.assertRaises(Refusal):local.post('/api/desk/list',{},'')
        _,session=local.post('/api/desk/enter',dict(key=item['ticket']),'')
        with self.assertRaises(Refusal):
            local.post('/api/desk/enter',dict(key=item['ticket']),'')
        with self.assertRaises(Refusal):
            local.post('/api/admin/state',{},session)
        with self.assertRaises(Refusal):
            local.post('/api/desk/disable',{},session)
        files,_=local.post('/api/desk/browse',{},session)
        row=next(s for s in files['items'] if s['path']==ARTICLE)
        book,_=local.post('/api/desk/read',dict(file=row['id']),session)
        self.assertEqual(book['title'],'English edition')
        self.assertEqual(r.books(),[])
        for path in ('/desk.js','/desk.css','/api/desk/list'):
            r.phone.request(path,status=404)
        r.phone.post('desk/list',404)
        r.admin.admin('stars-disable')
        with self.assertRaises(Refusal):local.post('/api/desk/list',{},session)

    def test_no_automatic_upgrade_of_non_chinese_or_ambiguous_translation(self):
        r=self.r
        r.put(ZH,'# 中文标题\nAll body paragraphs are in English.')
        r.pc_star()
        self.assertEqual(r.book()['title'],'English edition')
        r.put(ZH,CHINESE)
        r.put('Science/海洋/article.zh.md','# 无法区分\n另一份中译本。')
        r.refresh()
        self.assertEqual(r.book()['title'],'English edition')
        (r.v/'Science/海洋/article.zh.md').unlink()
        r.refresh()
        self.assertEqual(r.book()['title'],'中文译稿')
        r.put(ZH,'# 中文\nThe translation has been replaced with English.')
        r.refresh()
        self.assertEqual(r.book()['title'],'English edition')

    def test_broken_local_copy_is_rebuilt(self):
        r=self.r
        r.pc_star()
        s=r.server.stars
        blob=s.copies.root/s.table['rows'][ARTICLE]['copies'][0]
        blob.write_bytes(b'corrupt')
        r.refresh()
        self.assertEqual(r.book()['title'],'English edition')
        self.assertNotEqual(blob.read_bytes(),b'corrupt')

    def test_resume_waits_for_both_grants_on_restart(self):
        r=self.r
        r.publish()
        r.pc_star()
        star,folder=r.books()[0],r.books(folder=True)[0]
        for index,(book,delayed) in enumerate(((star,r.server.stars.__class__),
                                             (folder,r.server.folders.__class__))):
            saved=r.phone.post('progress',**identity(book),position=1,rev=index)['progress']
            # Hold one restore until the independent view has committed.
            with patch.object(delayed,'tick',lambda self:None):
                r.start()
                wait(lambda:bool(r.books(folder=not index)))
                self.assertIsNone(r.phone.post('status')['progress'])
            wait(lambda:bool(r.books()) and bool(r.books(folder=True)))
            self.assertEqual(r.phone.post('status')['progress'],saved)

    def test_shared_sample_alone_does_not_identify_vault(self):
        r=self.r
        r.admin.admin('stars-unpair')
        # Only verify.md is still common between these two vaults.
        r.put(ARTICLE,'# A different article\nThis belongs somewhere else.','pc')
        other=DesktopStars(r.pc,r.root/'new-settings',r.index)
        try:
            r.allow()
            result=r.request(other)
            self.assertEqual(result['pairing']['phase'],'different-vault')
            self.assertFalse(result['connected'] or r.state()['stars']['connected'])
        finally:
            other.close()
