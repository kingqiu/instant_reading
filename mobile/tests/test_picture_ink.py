"""R9.4. Generated images, two disposable vaults, no external connections."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent),
              str(Path(__file__).resolve().parents[2])]
from test_ink import Fixture, uid, target, HTML, ZH, ARTICLE
from catalog import _seascape
from storage import Storage, StoreError, PICTURE_ROOT
from library import Index
import annotations
import capture
import picture_notes as figures
from shelf_text import extract
from shelf_raster import Rasterizer
from ink_picture import identity, digest
from vault_source import SourceIssue

IMG='Science/海洋/map.jpg'
MD='# 海岸\n\n潮汐与云。\n\n![日出](map.jpg)\n\n午间。\n\n![[map.jpg|400]]\n\n夜晚。'
SVG='''<svg xmlns="http://www.w3.org/2000/svg" width="960" height="520" viewBox="0 0 960 520"
style="background:#f1f6fa;font-family:Arial"><rect x="40" y="80" width="840" height="160" fill="#cbe0dd"/>
<text x="80" y="150" font-size="40" fill="#165e4f">区域 甲</text>
<polyline points="40,270 520,270 600,400 900,400" fill="none" stroke="#275e9c" stroke-width="6"/>
<polygon points="880,380 920,400 880,420"/><circle cx="520" cy="270" r="12"/></svg>'''
WEB='<html><body><h1>图中旅程</h1>'+''.join('<p>第'+s+'步</p>'+SVG.replace('甲',s)+'<p>图注'+s+'</p>'
            for s in '甲乙丙丁')+'<p>结尾。</p></body></html>'

def jpeg(n):
    raster=Rasterizer()
    try:return list(raster.frames('gallery',_seascape(n)))[0]
    finally:raster.close()


def request(index,path,i=0):
    c=capture.context(index,path)
    return dict(path=path,sourceRev=c['sourceRev'],recordRev=c['recordRev'],recordPath=c['recordPath'],index=i)


def desktop(index,path,i=0,idea=''):
    a=request(index,path,i)
    a.update(picture=figures.dispatch(index,'/picture-open',a)['picture'],idea=idea)
    return figures.dispatch(index,'/picture-save',a)


class Desktop(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.vault=Path(t.name)/'private'
        self.vault.mkdir()
        (self.vault/IMG).parent.mkdir(parents=True)
        (self.vault/IMG).write_bytes(jpeg(0))
        (self.vault/ZH).write_text(MD)
        (self.vault/HTML).write_text(WEB)
        with patch.object(Index,'worker',lambda *_:None):
            self.idx=Index(Storage(self.vault,Path(t.name)/'b'))
        self.idx.scan()

    def op(self,action,**values):
        return figures.dispatch(self.idx,'/picture-'+action,values)

    def test_two_occurrences_and_replacement(self):
        a=request(self.idx,ZH)
        first=self.op('open',**a)
        self.assertTrue(first['image'].startswith('/9j'))
        self.assertFalse((self.vault/'Learning').exists())
        got=self.op('save',picture=first['picture'],**a)
        self.assertTrue(self.op('save',picture=first['picture'],**a)['duplicate'])
        other=desktop(self.idx,ZH,1,'图二想法')
        self.assertNotIn('undo',other)
        self.assertNotEqual(got['item']['picture']['picture'],other['item']['picture']['picture'])
        self.assertEqual(len(list((self.vault/PICTURE_ROOT).glob('*.jpg'))),1)
        self.idx.scan()
        self.assertFalse(any(s.startswith(PICTURE_ROOT) for s in self.idx.data[0]))
        with self.assertRaises(StoreError):capture.undo(self.idx,got)
        with self.assertRaises(StoreError):self.op('remove',**request(self.idx,ZH),id=other['item']['id'],
                            picture=other['item']['picture']['picture'])
        self.op('remove',**request(self.idx,ZH),id=got['item']['id'],picture=first['picture'])
        self.assertEqual(len(capture.context(self.idx,ZH)['items']),1)
        (self.vault/IMG).write_bytes(jpeg(1))
        with self.assertRaises(StoreError):self.op('save',**request(self.idx,ZH),picture=first['picture'])
        sid=other['item']['picture']['snapshot']
        self.assertEqual(digest(self.idx.store.picture(sid)),sid)
        new=self.op('list',**request(self.idx,ZH),locate=True)['figures']
        self.assertNotIn(other['item']['picture']['picture'],[x['picture'] for x in new])
        self.assertEqual((self.vault/ZH).read_text(),MD)

    def test_vector_undo_append(self):
        result=self.op('list',**request(self.idx,HTML),locate=True)['figures']
        self.assertEqual(len(result),4)
        self.assertEqual(len({e['picture'] for e in result}),4)
        one=desktop(self.idx,HTML)
        capture.undo(self.idx,one)
        self.assertFalse(capture.context(self.idx,HTML)['items'])
        two=desktop(self.idx,HTML,1)
        a=dict(two['item'],value='手机和电脑都读')
        annotations.submit(self.idx,{**a,**annotations.submit(self.idx,a,False)},True)
        with self.assertRaises(StoreError):capture.undo(self.idx,two)
        self.assertIn('手机和电脑都读',capture.context(self.idx,HTML)['items'][0]['idea'])
        self.assertEqual((self.vault/HTML).read_text(),WEB)

    def test_no_legacy_migration_or_script(self):
        raw='### ann_legacy\n- time: 2001\n- type: image-note\n- media_type: image\n> ![[old.jpg]]\n我的想法：旧\n'
        self.assertNotIn('picture',next(annotations.parse(raw)))
        for tag in ('<script>alert(1)</script>','<image href="file:///tmp/file"/>','<rect onclick="f()"/>',
                    '<foreignObject><p>P</p></foreignObject>','<path fill="url(https://invalid.test/)"/>',
                    '<text>file:///blocked</text>'):
            _,b=extract(HTML,'html',('<p>正文</p>'+SVG.replace('</svg>',tag+'</svg>')+'<p>图注</p>').encode())
            self.assertFalse(b['images'])
            self.assertEqual(len(b['blocks']),2)
        # A secret anywhere still excludes the entire article, including its images.
        with self.assertRaises(SourceIssue):extract(HTML,'html',('<p>password: not-real</p>'+SVG).encode())
        with self.assertRaises(StoreError):self.idx.store.picture('../map')
        other=self.vault.parent/'other'
        other.mkdir()
        folder=self.vault/PICTURE_ROOT
        folder.parent.mkdir(parents=True)
        folder.symlink_to(other,target_is_directory=True)
        with self.assertRaises(StoreError):desktop(self.idx,ZH)
        self.assertEqual(list(other.iterdir()),[])

from test_dual_reading import Pair
from test_stars import EDITED
from test_rehearsal import identity as address
from transport import Refusal
from concurrent.futures import ThreadPoolExecutor

class Handoff(unittest.TestCase):
    def start(self,html=False,folder=False,dual=False):
        r=self.r=Pair()
        self.addCleanup(r.close)
        r.connect()
        r.path=HTML if html else ZH
        r.put(IMG,jpeg(0))
        r.put(r.path,WEB if html else MD)
        r.attach()
        r.pc_star(HTML if html else ARTICLE)
        if folder:r.publish()
        r.grant()
        r.identity()
        if dual:r.two()
        return r

    def test_pinned_frame_survives_restart_and_replacement(self):
        r=self.start()
        self.assertEqual(len(r.book()['media']),2)
        pic=r.ink()['pictures'][0]
        new=r.ink('picture',picture=pic,event=uid())
        self.assertEqual(new['lines'][0]['picture'],pic)
        r.ink('append',**target(new['lines'][0]),value='只附在当时那张图上')
        r.start()
        r.refresh()
        r.identity()
        self.assertTrue(r.ink()['lines'][0]['hasIdea'])
        r.put(IMG,jpeg(2))
        r.refresh()
        r.identity()
        self.assertFalse(r.ink()['lines'])
        self.assertNotIn(pic,r.ink()['pictures'])
        r.ink('picture',status=409,picture=pic,event=uid())
        items=r.sync()
        self.assertEqual(len(items),1)
        self.assertIn('只附在当时那张图上',items[0]['idea'])
        self.assertEqual(items[0]['picture']['picture'],pic)
        self.assertFalse(r.ink()['lines'])
        self.assertFalse(list(r.server.store.ink.pins().root.iterdir()))
        self.assertEqual(len(list((r.pc/PICTURE_ROOT).iterdir())),1)
        self.assertFalse((r.v/PICTURE_ROOT).exists())

    def test_stars_folders_and_two_writers(self):
        r=self.start(html=True,folder=True,dual=True)
        self.assertEqual(len(r.book()['media']),4)
        self.assertEqual([x['after'] for x in r.book()['media']],[1,3,5,7])
        self.assertNotIn('pictures',str(r.book()))
        entry=next(x for x in r.books(folder=True) if x['title']=='图中旅程')
        args=r.credentials(r.android,entry)
        def android(op='list',**kw):return r.android.post('ink',op=op,**args,**kw)
        first=r.ink()
        self.assertEqual(first['pictures'],android()['pictures'])
        pic=first['pictures'][1]
        with ThreadPoolExecutor(2) as pool:
            result=list(pool.map(lambda method:method('picture',event=uid(),picture=pic),[r.ink,android]))
        self.assertEqual(sum(t['duplicate'] for t in result),1)
        row=android()['lines'][0]
        r.ink('append',**target(row),value='甲的想法')
        android('append',**target(row),event=uid(),value='乙的想法')
        self.assertEqual(len(android()['lines']),1)
        self.assertFalse(r.ink()['lines'][0]['remove'])
        r.ink('remove',**target(row),status=409)
        items=r.sync()
        self.assertEqual(len(items),1)
        self.assertTrue(all(s in items[0]['idea'] for s in ('甲的想法','乙的想法')))
        self.assertNotIn('甲的想法',str(android()))
        self.assertIn('乙的想法',android('idea',**target(android()['lines'][0]))['idea'])
        self.assertEqual(android()['lines'],r.ink()['lines'])
        self.assertFalse(r.desktop.ink_issue)
        r.grant(False,device=r.row['id'])
        r.android.post('ink',status=403,op='list',**args)
        self.assertNotIn('pictures',str(r.android.post('book',**address(entry))))
        self.assertTrue(r.ink()['lines'][0]['hasIdea'])

    def test_mixed_text_thumbnail_confirmation_and_alias(self):
        r=self.start()
        token=r.ink()['pictures'][1]
        r.ink('create',start=0,end=2)
        added=r.ink('picture',event=uid(),picture=token)
        r.ink('append',**target(added['lines'][1]),value='手机的补充')
        desktop(r.idx,ZH,1,'电脑的想法')
        items=r.sync()
        self.assertEqual(len(items),2)
        self.assertEqual(sum('picture' in i for i in items),1)
        line=next(i for i in items if i.get('picture'))
        self.assertIn('手机的补充',line['idea'])
        self.assertIn('电脑的想法',line['idea'])
        self.assertEqual(len(r.ink()['lines']),2)
        self.assertFalse(r.desktop.ink_issue)
        self.assertEqual(len({item['path'] for item in items}),1)

    def test_cancel_and_undo_guards(self):
        r=self.start(dual=True)
        args=r.credentials(r.android,r.books()[0])
        event=uid()
        pic=r.ink()['pictures'][0]
        added=r.ink('picture',event=event,picture=pic)
        self.assertFalse(r.ink('picture',event=event,picture=pic)['duplicate'])
        r.android.post('ink',status=409,op='undo',creation=event,event=uid(),**args)
        self.assertFalse(r.ink('undo',creation=event)['lines'])
        self.assertFalse(r.sync())
        self.assertEqual(len(list((r.pc/PICTURE_ROOT).iterdir())),1)
        self.assertFalse(r.ink('picture',event=event,picture=pic)['lines'])
        desktop(r.idx,ZH)
        r.sync()
        old=r.ink()['lines'][0]
        self.assertTrue(old['remove'])
        r.add_on_pc('电脑刚补写的内容')
        r.ink('remove',**target(old))
        items=r.sync()
        self.assertIn('电脑刚补写的内容',items[0]['idea'])
        self.assertTrue(r.ink()['lines'][0]['hasIdea'])
        self.assertFalse(r.desktop.ink_issue)

    def test_only_locatable_old_edition_selects_and_resume(self):
        r=self.start()
        desktop(r.idx,ZH)
        r.sync()
        self.assertEqual(len(r.ink()['lines']),1)
        r.put(EDITED,MD.replace('海岸','海岸修订'))
        r.refresh()
        r.identity()
        r.sync()
        primary=r.books()[0]
        self.assertEqual(primary['title'],'海岸修订')
        def choose(entry='star'):
            return r.phone.post('book',**address(primary),continuity=r.args['continuity'],
                        inkEpoch=r.args['epoch'],inkEntry=entry)
        self.assertEqual(choose()['book']['title'],'海岸')
        self.assertEqual(choose('resume')['book']['title'],'海岸修订')
        self.assertEqual(r.book()['title'],'海岸修订')
        desktop(r.idx,EDITED,1)
        r.sync()
        self.assertEqual(choose()['book']['title'],'海岸修订')
        self.assertEqual(len(choose()['underlines']['lines']),1)

    def test_only_paired_desktop_can_read_one_pending_frame(self):
        r=self.start()
        pic=r.ink()['pictures'][0]
        event=uid()
        r.ink('picture',picture=pic,event=event)
        shelf=r.server.store.ink
        task=next(t for t in shelf.tasks(shelf.vault) if t['op'])
        query=dict(code=task['code'],body=task['body'],ticket=task['ticket'],event=event,offset=0)
        self.assertTrue(shelf.frame(shelf.vault,query)['part'])
        for update in (dict(path='no'),dict(event=uid()),dict(ticket=uid()),dict(offset=-1),dict(offset=True)):
            with self.assertRaises(Refusal):shelf.frame(shelf.vault,dict(query,**update))
        def fail(*a,**kw):
            if kw['kind']=='ink':raise OSError('lost')
            return r.client_exchange(*a,**kw)
        with patch('star_client.exchange',fail):
            r.desktop.sync()
        self.assertTrue(r.desktop.ink_issue)
        self.assertEqual(len(r.sync()),1)
        self.assertEqual(len(r.sync()),1)
        self.assertFalse(r.desktop.ink_issue)
        with self.assertRaises(Refusal):shelf.frame(shelf.vault,query)
        self.assertFalse(list(shelf.pins().root.iterdir()))
