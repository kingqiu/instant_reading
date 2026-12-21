"""R8: isolated Mini, computer, registry, sandbox, phone and reading records."""
from pathlib import Path
import copy
import json
import os
import re
import secrets
import stat
import sys
import unittest
from unittest.mock import patch

BASE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(BASE),str(BASE/'tests'),str(BASE.parent)]
from test_stars import Rig, ARTICLE, ZH, identity, wait, wire
from test_rehearsal import fingerprint
from test_resident import Mobile
from ink_text import Text
from transport import Refusal
from library import Index
from storage import Storage
import capture
import annotations

HTML='Science/海洋/岩岸.html'
PARA=['日出🌄，一起去看潮水。','同一句在不同的地方。','只有清晨能看到的礁石。','同一句在不同的地方。','傍晚，渔船回来了。']
BODY='\n'.join(PARA)


def uid():
    return secrets.token_hex(16)


def selection(text,quote,last=False):
    a=(text.rindex if last else text.index)(quote)
    start=len(text[:a].encode('utf-16le'))//2
    return dict(start=start,end=start+len(quote.encode('utf-16le'))//2)


def target(row):
    return {k:row[k] for k in ('mark','seal')}


class Fixture(Rig):
    def prepare(self,*,html=False,folder=False,authorize=True):
        self.connect()
        self.path=HTML if html else ZH
        self.put(self.path,('<!doctype html><html><body><h1>岩岸</h1>'+
            ''.join('<p>'+t+'</p>' for t in PARA)+'</body></html>') if html else '# 岩岸\n\n'+BODY)
        self.attach()
        self.pc_star(HTML if html else ARTICLE)
        if folder:self.publish()
        self.starting=fingerprint(self.v)
        if authorize:self.grant()
        self.identity()

    def attach(self):
        with patch.object(Index,'worker',lambda *_:None):
            self.idx=Index(Storage(self.pc,self.root/'archive-settings'/'backups'))
        self.idx.scan()
        self.desktop.index=self.idx

    def grant(self,enabled=True,device=None):
        state=self.state()
        self.admin.admin('ink',id=device or state['devices'][0]['id'],enabled=enabled,fence=state['ink']['fence'])

    def identity(self,item=None):
        info=self.phone.post('status')
        self.args=dict(**identity(item or self.books()[0]),epoch=info.get('ink',''),continuity=info['continuity'])
        return self.args

    def ink(self,op='list',status=200,**values):
        if op in ('create','remove','append','undo'):
            values.setdefault('event',uid())
        return self.phone.post('ink',status=status,op=op,**{**self.args,**values})

    def create(self,quote,last=False,**values):
        return self.ink('create',**selection(BODY,quote,last),**values)

    def sync(self):
        self.idx.scan()
        self.desktop.sync()
        self.idx.scan()
        return capture.context(self.idx,self.path)['items']

    def old(self,quote,*,idea='',plugin=False):
        ctx=capture.context(self.idx,self.path)
        anchor=Text([dict(text=p) for p in PARA]).anchor(**selection(BODY,quote))
        result=capture.save(self.idx,dict(requestId=uid(),path=self.path,quote=quote,anchor=anchor,
                            sourceRev=ctx['sourceRev'],recordRev=ctx['recordRev'],idea=idea))
        if plugin:
            path=self.pc/result['path']
            raw=path.read_text().replace('capture_source: qingyue','capture_source: obsidian-plugin')
            raw='\n'.join(s for s in raw.split('\n') if not s.startswith('- qingyue_anchor:'))
            path.write_text(raw)
        self.idx.scan()
        return result

    def add_on_pc(self,idea):
        item=capture.context(self.idx,self.path)['items'][0]
        args=dict(item,value=idea)
        proof=annotations.submit(self.idx,args,False)
        annotations.submit(self.idx,dict(args,**proof),True)


class PhoneInks(unittest.TestCase):
    def setUp(self):
        self.r=Fixture()
        self.addCleanup(self.r.close)

    def test_reopen_before_and_after_archive(self):
        r=self.r
        r.prepare(folder=True)
        first=r.create(PARA[1],last=True)
        self.assertEqual(len(first['lines']),1)
        self.assertFalse(list(r.pc.rglob('.reading-index.json')))
        row=first['lines'][0]
        self.assertEqual(row['start'],selection(BODY,PARA[1],True)['start'])
        self.assertTrue(r.create(PARA[1],last=True)['duplicate'])
        r.identity(next(x for x in r.books(folder=True) if x['title']=='岩岸'))
        self.assertEqual(r.ink()['lines'],[row])
        r.start()
        r.refresh()
        r.identity()
        self.assertEqual(r.ink()['lines'],[row])
        records=r.sync()
        self.assertEqual(len(records),1)
        self.assertEqual(records[0]['quote'],PARA[1])
        self.assertEqual(records[0]['anchor']['start'],row['start'])
        self.assertEqual(len(r.sync()),1)
        self.assertEqual(r.ink()['lines'][0]['mark'],row['mark'])
        self.assertEqual(fingerprint(r.v),r.starting)

    def test_html_note_append_and_reopen(self):
        r=self.r
        r.prepare(html=True)
        row=r.create('清晨')['lines'][0]
        answer=r.ink('append',**target(row),value='先去灯塔')
        self.assertTrue(answer['lines'][0]['hasIdea'])
        self.assertNotIn('先去灯塔',str(answer))
        records=r.sync()
        self.assertEqual(len(records),1)
        self.assertIn('先去灯塔',records[0]['idea'])
        self.assertIn('html_anchor:',(r.pc/records[0]['path']).read_text())
        r.add_on_pc('再走海边')
        r.sync()
        line=r.ink()['lines'][0]
        self.assertFalse(line['remove'])
        thought=r.ink('idea',**target(line))['idea']
        self.assertIn('先去灯塔',thought)
        self.assertIn('再走海边',thought)
        r.ink('remove',409,**target(line))
        self.assertEqual(len(r.sync()),1)

    def test_archive_both_old_sources_then_cancel_one_only(self):
        r=self.r
        r.prepare()
        old=r.old('清晨',plugin=True)
        r.old('看潮水',idea='回忆一段')
        r.sync()
        lines=r.ink()['lines']
        self.assertEqual(len(lines),2)
        self.assertEqual([i['hasIdea'] for i in lines],[False,True])
        r.ink('remove',**target(lines[0]))
        result=r.sync()
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['idea'],'回忆一段')
        self.assertNotIn(old['id'],(r.pc/old['path']).read_text())
        self.assertEqual(json.loads(r.idx.store.capture_read_index()['text'])['sources'][ZH]['annotation_count'],1)
        self.assertEqual(len(r.ink()['lines']),1)

    def test_late_desktop_thought_protected_even_before_sync(self):
        r=self.r
        r.prepare()
        r.old('傍晚',plugin=True)
        r.sync()
        row=r.ink()['lines'][0]
        r.add_on_pc('最后一段的想法')
        original=fingerprint(r.pc)
        r.ink('remove',**target(row))
        result=r.sync()
        self.assertIn('最后一段的想法',result[0]['idea'])
        self.assertEqual(original,fingerprint(r.pc))
        fresh=r.ink()
        self.assertTrue(fresh['notice'])
        self.assertTrue(fresh['lines'][0]['hasIdea'])
        r.ink('dismiss',notice=fresh['notice'])
        self.assertFalse(r.ink()['notice'])
        r.ink('remove',409,**target(row))

    def test_multiblock_overlaps_repeats_and_duplicate(self):
        r=self.r
        r.prepare()
        for phrase,end in [('同一句',True),('同一句',False),('一句在',False),
                           ('不同的地方。\n只有清晨',False),('日出🌄',False)]:
            res=r.create(phrase,end)
            self.assertFalse(res['duplicate'])
        self.assertTrue(r.create('同一句')['duplicate'])
        r.ink('create',400,start=0,end=3)
        self.assertEqual(len(r.ink()['lines']),5)
        saved=r.sync()
        self.assertEqual(len(saved),5)
        self.assertIn('不同的地方。\n只有清晨',{m['quote'] for m in saved})
        self.assertEqual(len(r.ink()['lines']),5)
        self.assertEqual(fingerprint(r.v),r.starting)

    def test_opt_in_independent_browser_permissions_and_repair(self):
        r=self.r
        r.prepare(authorize=False)
        args=r.args
        self.assertNotIn('ink',r.phone.post('status'))
        r.ink(status=403)
        state=r.state()
        first=state['devices'][0]['id']
        r.grant()
        r.admin.admin('ink',status=409,id=first,enabled=False,fence=state['ink']['fence'])
        self.assertNotIn('ink',args)
        r.identity()
        previous=r.args.copy()
        old=r.old('傍晚',idea='仅给获准的浏览器')
        r.sync()
        r.ink('idea',404,**target(r.ink()['lines'][0]),id='0'*24)
        second=Mobile(r.server)
        pending=second.post('pair',name='第二个浏览器')
        ident=r.state()['pending'][0]['id']
        r.admin.admin('approve',id=ident,code=pending['code'])
        st=second.post('status')
        self.assertNotIn('ink',st)
        self.assertNotIn('仅给获准的浏览器',str(second.post('book',**identity(args))))
        second.post('ink',403,**dict(previous,op='list',continuity=st['continuity']))
        r.grant(device=ident)
        self.assertEqual(len(r.ink()['lines']),1)
        self.assertCountEqual(r.state()['ink']['selected'], [first,ident])
        new=second.post('status')
        self.assertEqual(len(second.post('ink',**dict(previous,op='list',epoch=new['ink'],
            continuity=new['continuity']))['lines']),1)
        r.admin.admin('revoke',id=ident)
        self.assertEqual(r.state()['ink']['selected'],[first])
        self.assertEqual(len(r.ink()['lines']),1)
        r.grant(False,first)
        self.assertFalse(r.state()['ink']['selected'])
        r.grant(device=first)
        r.ink(status=403)
        r.identity()
        self.assertNotEqual(r.args['epoch'],previous['epoch'])
        self.assertNotIn(old['path'],str(r.ink()))
        self.assertEqual(len(r.ink()['lines']),1)

    def test_forged_fields_origin_and_unsupported_books(self):
        r=self.r
        r.prepare()
        r.ink('list',400,path=ZH)
        r.ink('list',400,revision='0'*32)
        r.ink('create',400,start=0,end=4,quote='伪造内容')
        r.ink('create',400,start=-1,end=1)
        r.ink('create',400,start=False,end=1)
        r.ink('create',400,start=0,end=99999)
        r.ink('create',400,start=7,end=6)
        r.ink('create',403,start=0,end=1,continuity='0'*24)
        r.ink('list',404,version='0'*32)
        r.phone.request('/api/ink',dict(r.args,op='list'),403,headers={'Origin':'https://invalid.example'})
        r.phone.request('/api/admin/ink',{'enabled':True},404)
        r.admin.request('/api/ink',dict(r.args,op='list'),404)
        self.assertFalse(r.ink()['lines'])
        self.assertFalse(r.sync())
        self.assertEqual(fingerprint(r.v),r.starting)

    def test_active_writer_cannot_annotate_pdf_or_gallery(self):
        from catalog import _fixtures
        r=self.r
        r.prepare()
        files=_fixtures()
        r.put('观潮.pdf',files['精选/guide.pdf'])
        r.put('晨光.png',files['精选/dawn.png'])
        r.idx.scan()
        r.pc_star('观潮.pdf')
        r.pc_star('晨光.png')
        self.assertEqual({book['kind'] for book in r.books()},{'md','pdf','gallery'})
        for book in r.books():
            if book['kind']=='md':
                continue
            r.identity(book)
            r.ink(status=404)
            r.ink('create',404,start=0,end=2)
        self.assertFalse(r.sync())

    def test_only_approved_text_and_thought_structure(self):
        r=self.r
        r.prepare()
        old=r.old('清晨',idea='原有内容')
        path=r.pc/old['path']
        path.write_text(path.read_text().replace('原有内容','file:///Virtual/Location'))
        r.sync()
        self.assertFalse(r.ink()['lines'])
        line=r.create('渔船')['lines'][0]
        for message in ('### ann_illegal','临时\n- type: highlight','## 标注记录',
                        '> 另一条引文','   ','obsidian://ignored','x'*1601,'多行\n我的想法：',
                        '![附图](https://invalid.example/picture)','![[另一篇笔记]]','<img src="test">'):
            r.ink('append',400,**target(line),value=message)
        self.assertFalse(r.ink()['lines'][0]['hasIdea'])
        sent=[p for p in r.history if p['payload']['kind']=='ink']
        self.assertNotIn('file:///Virtual/Location',str(sent))
        self.assertNotIn('reading-notes',str(sent))
        self.assertEqual(stat.S_IMODE(r.server.store.ink.file.stat().st_mode),0o600)
        self.assertEqual(fingerprint(r.v),r.starting)

    def test_withdrawn_capability_even_if_other_entry_remains(self):
        r=self.r
        r.prepare(folder=True)
        r.create('潮水')
        r.sync()
        old=r.args.copy()
        folder=next(x for x in r.books(folder=True) if x['title']=='岩岸')
        r.pc_star(on=False)
        r.ink(status=404)
        r.identity(folder)
        self.assertEqual(len(r.ink()['lines']),1)
        r.admin.admin('folders-remove',id='all',revision=r.state()['revision'])
        self.assertEqual(len(r.books(folder=True)),0)
        r.ink(status=404)
        r.ink('list',404,**old)
        self.assertEqual(len(capture.context(r.idx,ZH)['items']),1)
        self.assertEqual(fingerprint(r.v),r.starting)

    def test_already_received_edits_archive_after_withdrawal_without_disclosing_other_notes(self):
        r=self.r
        r.prepare()
        r.old('清晨',idea='只留在电脑上的另一条')
        first=r.create('日出🌄')['lines'][0]
        r.ink('append',**target(first),value='先合盖再撤下')
        r.mini_star(ARTICLE,on=False)
        r.ink(status=404)
        self.assertFalse(r.books())
        r.history.clear()
        records=r.sync()
        self.assertEqual(len(records),2)
        self.assertIn('先合盖再撤下',records[-1]['idea'])
        self.assertNotIn('只留在电脑上的另一条',str(r.history))
        reports=[p['payload']['report'] for p in r.history if p['payload']['kind']=='ink']
        self.assertEqual([p['records'] for p in reports],[[],[]])
        self.assertFalse(r.server.store.ink.tasks(r.vid))
        r.ink(status=404)
        r.pc_star()
        r.identity()
        r.sync()
        self.assertEqual(len(r.ink()['lines']),2)

    def test_retired_handoff_requires_same_computer_and_active_consent(self):
        r=self.r
        r.prepare()
        r.create('渔船')
        r.mini_star(ARTICLE,on=False)
        shelf=r.server.store.ink
        self.assertTrue(shelf.tasks(r.vid)[0]['archiveOnly'])
        with patch.object(shelf,'peer',return_value=dict(secret=uid())):
            self.assertFalse(shelf.tasks(r.vid))
        r.grant(False)
        self.assertFalse(shelf.tasks(r.vid))
        self.assertFalse(r.sync())
        self.assertEqual(fingerprint(r.v),r.starting)

    def test_review_copy_if_text_changes_before_first_archive(self):
        r=self.r
        r.prepare()
        first=r.create('渔船')['lines'][0]
        r.ink('append',**target(first),value='没归档就改了原文')
        r.put(ZH,'# 岩岸\n\n'+BODY.replace('渔船','灯塔'))
        r.idx.scan()
        r.refresh()
        r.identity()
        self.assertFalse(r.sync())
        self.assertFalse(r.ink()['lines'])
        self.assertTrue(r.desktop.state()['inkDrafts'])
        draft,=r.desktop.review_folder.glob('*.txt')
        self.assertEqual(stat.S_IMODE(draft.stat().st_mode),0o600)
        self.assertIn('渔船',draft.read_text())
        self.assertIn('没归档就改了原文',draft.read_text())
        self.assertNotIn('没归档就改了原文',str(r.phone.post('status'))+str(r.ink()))
        self.assertFalse(list(r.pc.rglob('.reading-index.json')))

    def test_undo_races_and_no_resurrection(self):
        r=self.r
        r.prepare()
        creation=uid()
        self.assertFalse(r.ink('undo',creation=creation)['lines'])
        r.create('潮水',event=creation,status=409)
        self.assertFalse(r.ink()['lines'])
        creation=uid()
        first=r.create('傍晚',event=creation)
        self.assertEqual(r.create('傍晚',event=creation),first)
        r.create('清晨',event=creation,status=409)
        cancel=uid()
        r.ink('undo',creation=creation,event=cancel)
        self.assertFalse(r.create('傍晚',event=creation)['lines'])
        self.assertFalse(r.sync())
        self.assertFalse(r.ink('undo',creation=creation,event=cancel)['lines'])
        creation=uid()
        row=r.create('清晨',event=creation)['lines'][0]
        r.ink('append',**target(row),value='保留')
        r.ink('undo',409,creation=creation)
        self.assertIn('保留',r.sync()[0]['idea'])

    def test_ten_seconds_and_seal_must_still_match(self):
        r=self.r
        r.prepare()
        create=uid()
        r.create('清晨',event=create)
        r.sync()
        now=r.server.store.clock()
        with patch.object(r.server.store,'clock',return_value=now+11):
            r.ink('undo',409,creation=create)
        latest=r.ink()['lines'][0]
        r.add_on_pc('电脑已补写')
        r.sync()
        r.ink('undo',409,creation=create)
        r.ink('remove',409,**target(latest))
        self.assertEqual(len(r.sync()),1)

    def test_archive_while_phone_is_composing_is_not_a_conflict(self):
        r=self.r
        r.prepare()
        first=r.create('清晨')['lines'][0]
        r.sync()
        r.sync()
        second=r.ink('append',**target(first),value='写到一半电脑上线')['lines'][0]
        r.sync()
        r.ink('append',**target(second),value='再写一句')
        self.assertIn('再写一句',r.sync()[0]['idea'])
        before=r.ink()['lines'][0]
        r.add_on_pc('现在是其他端改过了')
        r.sync()
        r.ink('append',409,**target(before),value='保留旧稿')
        self.assertEqual(len(r.sync()),1)

    def test_late_duplicate_cannot_recreate_a_removed_line(self):
        r=self.r
        r.prepare()
        first=r.create('清晨')['lines'][0]
        again=uid()
        self.assertTrue(r.create('清晨',event=again)['duplicate'])
        r.ink('undo',409,creation=again)
        r.ink('remove',**target(first))
        self.assertFalse(r.create('清晨',event=again)['lines'])
        self.assertFalse(r.sync())

    def test_undo_does_not_cancel_changed_pure_record(self):
        r=self.r
        r.prepare()
        creation=uid()
        r.create('清晨',event=creation)
        item=r.sync()[0]
        path=r.pc/item['path']
        path.write_text(path.read_text().replace('capture_source: qingyue','capture_source: obsidian-plugin'))
        r.sync()
        r.ink('undo',409,creation=creation)
        self.assertEqual(len(r.sync()),1)

    def test_reading_notes_cannot_be_published_as_ordinary_books(self):
        from shelf_snapshot import project,Publication
        r=self.r
        r.prepare(authorize=False)
        message='绝不作为正文分发'
        hidden='Science/海洋/普通笔记.md'
        r.put(hidden,'---\ntype: reading-note\nsource_vault_path: X\n---\n## 标注记录\n### ann_1\n'+message)
        r.put('Science/reading-notes/档案.md',message)
        r.put('Science/海洋/草木.html','<head><meta name="private" content="true"></head><p>'+message+'</p>')
        r.publish()
        self.assertFalse(r.books(message,folder=True))
        # Simulate an approved R7.1 snapshot with stripped front matter.
        with patch('shelf_text.NOTE',re.compile('(?!)')):
            r.publish()
        folders=r.server.folders
        original=copy.deepcopy(folders.current)
        self.assertIn(hidden,original['rows'])
        for row in original['rows'].values():row.pop('screened',None)
        for automatic in (True,False):
            rules=copy.deepcopy(original['rules'])
            for entry in rules.values():entry['auto']=automatic
            checked,issues=project(folders.copies,original['vault'],rules,original,True,
                                     r.registry,lambda:False,lambda *_:None)
            self.assertIn(hidden,issues)
            self.assertNotIn(hidden,checked['rows'])
            self.assertEqual(checked['rows'][ZH]['id'],original['rows'][ZH]['id'])
            approved=Publication(checked,folders.copies)
            self.assertNotIn(message,str(approved.search))
            self.assertNotIn(message,str(approved.books))
        self.assertNotIn('ink',r.phone.post('status'))

    def test_signed_reply_lost_no_second_archive(self):
        r=self.r
        r.prepare()
        def lose(*args,**kw):
            if kw['kind']=='ink':
                raise OSError('test lost before delivery')
            return r.client_exchange(*args,**kw)
        r.create('傍晚')
        with patch('star_client.exchange',lose):
            r.desktop.sync()
        self.assertTrue(r.desktop.ink_issue)
        self.assertEqual(len(capture.context(r.idx,ZH)['items']),1)
        self.assertEqual(len(r.sync()),1)
        line=r.ink()['lines'][0]
        r.ink('append',**target(line),value='只保存一次')
        with patch('star_client.exchange',lose):
            r.desktop.sync()
        r.open_desktop()
        r.attach()
        self.assertEqual(r.sync()[0]['idea'].count('只保存一次'),1)
        self.assertEqual(len(r.ink()['lines']),1)

    def test_changed_paragraph_and_new_edition_do_not_inherit(self):
        r=self.r
        r.prepare()
        r.create('同一句',True)
        r.create('渔船')
        r.sync()
        first=r.ink()['lines']
        fresh='新增引言。\n'+BODY
        r.put(ZH,'# 岩岸\n\n'+fresh)
        r.idx.scan()
        r.refresh()
        r.identity()
        self.assertEqual(len(r.ink()['lines']),2)
        self.assertEqual(r.ink()['lines'][0]['start'],first[0]['start']+6)
        new=fresh.replace('渔船','灯塔').replace(PARA[1],'两处都改写了。')
        r.put(ZH,'# 岩岸\n\n'+new)
        r.idx.scan()
        r.refresh()
        r.identity()
        self.assertFalse(r.ink()['lines'])
        self.assertEqual(len(r.sync()),2)
        r.put('Science/海洋/article.zh-CN.edited.md','# 新修订\n\n'+BODY)
        r.idx.scan()
        r.refresh()
        r.identity()
        self.assertEqual(r.book()['title'],'新修订')
        self.assertFalse(r.ink()['lines'])
        self.assertEqual(len(capture.context(r.idx,ZH)['items']),2)

    def test_full_record_conflict_and_corruption_preserve_every_byte(self):
        r=self.r
        r.prepare()
        old=r.old('清晨',plugin=True)
        r.sync()
        r.ink('remove',**target(r.ink()['lines'][0]))
        path=r.pc/old['path']
        content=path.read_text()
        path.write_text(content.replace('## 创作灵感','### '+old['id']+'\n\n> 另一处\n\n## 创作灵感'))
        before=fingerprint(r.pc)
        r.desktop.sync()
        self.assertEqual(fingerprint(r.pc),before)
        self.assertTrue(r.desktop.ink_issue)
        path.write_text(content.replace('> 清晨','> 清晨\n\n我的想法：\n已有想法'))
        self.assertEqual(r.sync()[0]['idea'],'已有想法')
        self.assertTrue(r.ink()['lines'][0]['hasIdea'])
