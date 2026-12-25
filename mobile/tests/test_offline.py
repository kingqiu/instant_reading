"""Offline projection boundaries. Synthetic private HTTPS client, disposable roots."""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mobile_store import Cabinet, atomic_write
from offline_access import browser_id
from test_dual_reading import Pair
from test_ink import selection, BODY
from test_rehearsal import identity
from test_stars import ARTICLE, ZH
from test_multi_phone import enroll, ANDROID, THIRD
from test_private import HOST, LOCAL
from test_resident import Mobile
from transport import assets


class FirstRun(unittest.TestCase):
    def test_enrollment_is_once_per_browser_not_display_name(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve()
            pair = secrets.token_hex(12)
            row = dict(name='手机', pin=secrets.token_hex(32), created=1234,
                       seen=1234, locked=False, key=None, verified=1234, digest=secrets.token_hex(32))
            marker = path/'offline-original.json'
            # Model a previous version without an enrollment snapshot.
            db = Cabinet(path)
            db.commit(bindings=[row['pin']],records={pair:row})
            db.close()
            marker.unlink()
            db = Cabinet(path)
            self.assertEqual(db.original_browsers,{browser_id(pair,row)})
            second = secrets.token_hex(12)
            db.commit(records={pair:row,second:dict(row,digest=secrets.token_hex(32))})
            db.close()
            db = Cabinet(path)
            self.assertNotIn(browser_id(second,row),db.original_browsers)
            self.assertIn(browser_id(pair,dict(row,digest='changed')),db.original_browsers)
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode),0o600)
            for value in [row['name'], pair, row['digest'], row['pin']]:
                self.assertNotIn(value,marker.read_text())
            db.close()
            atomic_write(marker,b'{}')
            db = Cabinet(path)
            self.assertFalse(db.original_browsers)
            db.close()

    def test_only_reader_shell_contains_worker_and_exact_static_hashes(self):
        files = assets('reader',True)
        for role,permanent in [('reader',False),('admin',True),('admin',False)]:
            alternate = assets(role,permanent)
            self.assertNotIn('/reader-sw.js',alternate)
            self.assertNotIn('/offline.js',alternate)
        script = files.pop('/reader-sw.js')[1]
        self.assertEqual(set(files),{'/','/lake.svg','/reader.css','/reader.js','/ink.js','/offline.js'})
        for _, data in files.values():
            self.assertIn(hashlib.sha256(data).hexdigest().encode(),script)
        self.assertNotIn(b'/*QY_HEADERS*/',script)
        table=json.loads(script.split(b'const files = ',1)[1].split(b';\n',1)[0])
        self.assertEqual(set(table),set(files))
        for path, attrs in table.items():
            self.assertEqual(base64.b64decode(attrs['data']),files[path][1])
            self.assertEqual(attrs['mime'],files[path][0])
        self.assertNotIn(b'/api/',script)
        self.assertNotIn(b'/media/',script)


class Projection(unittest.TestCase):
    def setUp(self):
        r=self.r=Pair()
        self.addCleanup(r.close)
        r.prepare(folder=True)
        self.status=r.phone.post('status')
        self.star=r.books()[0]
        self.folder=next(i for i in r.books(folder=True) if i['title']=='岩岸')

    def book(self,item,known=None):
        return self.r.phone.post('book',**identity(item),continuity=self.status['continuity'],
                                 knownBlocks=known or [])['book']

    def scope(self,sources,status=200):
        return self.r.phone.post('offline',status=status,sources=sources,continuity=self.status['continuity'])

    def test_one_folder_plus_star_then_last_route_removed(self):
        a=self.book(self.star)
        b=self.book(self.folder)
        self.assertNotEqual(a['id'],b['id'])
        self.assertEqual(a['offline'],b['offline'])
        src=a['offline']['source']
        allowed=self.scope([src])['allowed']
        self.assertEqual({x['id'] for x in allowed[src]},{a['id'],b['id']})
        self.r.pc_star(ARTICLE,False)
        allowed=self.scope([src])['allowed']
        self.assertEqual([x['id'] for x in allowed[src]],[b['id']])
        self.r.admin.admin('folders-remove',id='all',revision=self.r.state()['revision'])
        self.assertFalse(self.scope([src])['allowed'])

    def test_default_only_legacy_and_scope_stable_through_restart(self):
        r=self.r
        a=self.status['offline']
        self.assertFalse(a['default'])
        other=Mobile(r.server)
        enroll(r.admin,other,'另一个浏览器')
        b=other.post('status')['offline']
        self.assertFalse(b['default'])
        self.assertNotEqual(a['scope'],b['scope'])
        r.start()
        r.refresh()
        self.assertEqual(r.phone.post('status')['offline']['scope'],a['scope'])

    def test_conditional_blocks_and_no_media_or_personal_scope_in_manifest(self):
        item=self.book(self.star)
        meta=item['offline']
        self.assertTrue(item['blocks'])
        self.assertNotIn('blocks',self.book(self.star,[meta['body']]))
        self.assertIn('blocks',self.book(self.star,['0'*64]))
        result=self.scope([meta['source'],'0'*64])
        self.assertNotIn('0'*64,result['allowed'])
        raw=json.dumps(result,ensure_ascii=False)
        for part in (ZH,'Science','岩岸','/media/',self.status['ink'],self.status['continuity']):
            self.assertNotIn(part,raw)

    def test_reject_other_browser_invalid_ids_and_stale_open(self):
        item=self.book(self.star)
        self.scope(['secret.md'],400)
        self.scope(['0'*64]*65,400)
        self.r.phone.post('offline',status=403,sources=[item['offline']['source']],continuity='x')
        self.r.phone.post('book',status=403,knownBlocks=[],**identity(item))
        self.r.phone.post('book',status=400,knownBlocks=['x'],continuity=self.status['continuity'],**identity(item))
        self.r.pc_star(ARTICLE,False)
        self.r.phone.post('book',status=404,knownBlocks=[],continuity=self.status['continuity'],**identity(item))

    def test_closed_phone_only_gets_its_confirmed_negative_receipt(self):
        r=self.r
        r.two()
        saved=r.android.post('status')['offline']
        ticket=saved['scope']+saved['notice']
        other=self.status['offline']
        def probe(notice,source=ANDROID[0],origin='https://'+HOST,host=HOST,extras=None):
            port=r.server.phone.target
            conn=http.client.HTTPConnection('127.0.0.1',port,timeout=3)
            try:
                conn.connect()
                conn.send(f'PROXY TCP4 {source} {LOCAL[0]} 30001 {port}\r\n'.encode())
                conn.request('POST','/offline-withdrawal',headers={'Host':host,'Origin':origin,
                             'X-QY-Notice':notice,**(extras or {})})
                reply=conn.getresponse()
                self.assertEqual(reply.getheader('X-QY-Withdrawn'),'1')
                self.assertEqual(reply.getheader('Cache-Control'),'no-store')
                self.assertFalse(reply.getheader('Set-Cookie'))
                self.assertEqual(reply.read(),b'')
                return reply.status
            except (http.client.RemoteDisconnected,ConnectionResetError,BrokenPipeError):
                return None
            finally:
                conn.close()
        # A temporary source change without an actual revocation must stay silent.
        self.assertIsNone(probe(ticket,source=THIRD[0]))
        r.admin.admin('phone-remove',id=r.row['phoneId'])
        r.android.request('/',status=None)
        self.assertIsNone(probe(other['scope']+other['notice']))
        self.assertIsNone(probe('0'*128))
        self.assertIsNone(probe(ticket,origin='https://other.invalid'))
        self.assertIsNone(probe(ticket,host='other.invalid'))
        self.assertIsNone(probe(ticket,extras={'Cookie':'test=disabled'}))
        self.assertEqual(probe(ticket),410)
        self.assertEqual(r.phone.post('status')['state'],'ready')
        r.start();r.refresh()
        self.assertEqual(probe(ticket),410)
        self.assertEqual(r.phone.post('status')['state'],'ready')

    def test_temporarily_missing_publication_is_not_an_empty_permission_list(self):
        r=self.r
        with r.server.lock:
            r.server.display(None,None)
        status=r.phone.post('status')
        self.assertTrue(status['offline']['pending'])
        self.assertEqual(status['offline']['scope'],self.status['offline']['scope'])
        self.assertFalse(status['offline']['published'])
        self.assertEqual(status['offline']['writer'],self.status['ink'])
        with r.server.lock:
            r.server.display(r.server.folders.published,r.server.stars.published)
        status=r.phone.post('status')
        self.assertFalse(status['offline']['pending'])
        self.assertEqual(status['ink'],self.status['ink'])
        self.assertEqual(status['offline']['writer'],'')

    def test_receipt_owned_by_creator_never_includes_thought(self):
        r=self.r
        r.two()
        event=secrets.token_hex(16)
        self.assertFalse(r.ink('receipt',event=event)['received'])
        args=dict(event=event,**selection(BODY,'退潮' if '退潮' in BODY else '礁石'))
        m,=r.ink('create',**args)['lines']
        r.ink('append',mark=m['mark'],seal=m['seal'],value='不会落盘的想法')
        result=r.ink('receipt',event=event)
        self.assertTrue(result['received'])
        self.assertNotIn('不会落盘的想法',str(result))
        other=r.credentials(r.android,self.star)
        self.assertFalse(r.android.post('ink',op='receipt',event=event,**other)['received'])
        r.grant(False,device=next(d['id'] for d in r.state()['devices'] if d['id']!=r.row['id']))
        r.ink('receipt',status=403,event=event)
