"""Two disposable vaults. Exercise the real desktop ledger, resident and reader."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_stars import Rig,ARTICLE,ENGLISH,CHINESE,ZH,identity,Refusal,StarVault


class Reliability(unittest.TestCase):
    def setUp(self):
        self.r=r=Rig()
        self.addCleanup(r.close)
        r.connect()

    def settle(self,n=3):
        r=self.r
        for _ in range(n):
            r.desktop.sync()
            r.refresh()
        r.desktop.sync()

    def interrupt(self,first,clicks,lost=True):
        r=self.r
        r.desktop.toggle([ARTICLE],first)
        def interrupt(*a,**kw):
            result=r.client_exchange(*a,**kw)
            if kw.get('ops'):
                for value in clicks:
                    r.desktop.toggle([ARTICLE],value)
                if lost:
                    raise OSError('synthetic lost reply')
            return result
        with patch('star_client.exchange',interrupt):
            if lost:
                with self.assertRaises(OSError):
                    r.desktop.sync()
            else:
                r.desktop.sync()
        if lost:
            r.start()
            r.open_desktop()

    def test_c4_final_withdrawal_before_response(self):
        r=self.r
        for lost in (False,True):
            self.interrupt(True,[False,True,False],lost)
            self.settle()
            self.assertFalse(r.books())
            self.assertFalse(r.desktop.state()['items'])
            self.assertFalse(r.desktop.state()['pending'])

    def test_c5_lost_remove_reply_and_new_intent(self):
        r=self.r
        r.pc_star()
        self.interrupt(False,[True])
        self.settle()
        self.assertEqual(len(r.books()),1)
        self.assertFalse(r.desktop.state()['pending'])

    def test_c5_other_mac_cancel_has_priority(self):
        r=self.r
        r.pc_star()
        self.interrupt(False,[True])
        r.mini_star(ARTICLE)
        r.mini_star(ARTICLE,False)
        self.settle()
        self.assertFalse(r.books())
        self.assertFalse(r.desktop.state()['items'])
        self.assertIn(ARTICLE,r.desktop.state()['superseded'])

    def test_c8_unconfirmed_send_does_not_prevent_pull(self):
        r=self.r
        r.desktop.toggle([ARTICLE],True)
        r.online=False
        with self.assertRaises(OSError):
            r.desktop.sync()
        r.online=True
        r.put(ARTICLE,'','pc')
        r.mini_star('verify.md')
        r.desktop.sync()
        self.assertIn('verify.md',[i['path'] for i in r.desktop.state()['items']])
        self.assertEqual(r.desktop.state()['pending'],1)
        r.put(ARTICLE,ENGLISH,'pc')
        self.settle()
        self.assertEqual(len(r.books()),2)

    def test_d2_d3_revision_and_rename_before_first_arrival(self):
        r=self.r
        early='early.md'
        late='renamed.md'
        r.put(early,'# 初稿\n\n有新修改','pc')
        r.put('waiting.md','# 未到\n\n还有新修改','pc')
        r.desktop.toggle([early,'waiting.md'],True)
        self.settle()
        self.assertFalse(r.books())
        r.open_desktop()
        (r.pc/early).rename(r.pc/late)
        r.put(early,'# 同名新文件\n\n无权发送')
        r.put(late,'# 初稿\n\n有新修改','mini')
        r.put('waiting.md','# 已修订\n\n同一文件的新版本')
        self.settle()
        self.assertEqual({b['title'] for b in r.books()},{'初稿','已修订'})
        self.assertEqual({i['path'] for i in r.desktop.state()['items'] if i['visible']},{late,'waiting.md'})

    def test_acknowledgements_and_independent_grants(self):
        r=self.r
        r.put(ZH,CHINESE)
        r.publish()
        r.pc_star()
        r.mini_star(ZH)
        r.desktop.sync()
        r.desktop.toggle([ARTICLE],False)
        state=r.desktop.state()
        self.assertEqual(state['withdrawing'],[ARTICLE])
        self.assertFalse(state['withdrawn'])
        self.settle()
        state=r.desktop.state()
        self.assertFalse(state['withdrawing'])
        self.assertEqual(state['withdrawn'],[dict(path=ARTICLE,directory=True,sibling=True)])
        self.assertEqual(len(r.books()),1)
        r.pc_star(ZH,False)
        self.assertFalse(r.books())
        self.assertEqual(len(r.books(folder=True)),2)
        self.assertEqual(r.desktop.state()['withdrawn'][-1],dict(path=ZH,directory=True,sibling=False))

    def test_offline_unsent_replacement_requires_review(self):
        r=self.r
        path='offline.md'
        r.put(path,'# 已选\n先收藏')
        r.desktop.toggle([path],True)
        (r.pc/path).rename(r.root/'not-in-library')
        r.put(path,'# 另一份\n同名替换')
        self.settle()
        item=r.desktop.state()['items'][0]
        self.assertTrue(item['review'])
        self.assertFalse(item['visible'])
        self.assertFalse(r.books())
        self.assertNotIn(path,str(r.history))
        preview=dict(action='review',scope=r.desktop.scope,path=path,target=path)
        def confirm(t):
            return r.desktop.handle(dict(action='confirm',scope=r.desktop.scope,ticket=t))
        ticket=r.desktop.handle(preview)['ticket']
        r.put(path,'# 修订本\n内容再次改变')
        with self.assertRaises(Refusal):
            confirm(ticket)
        self.settle()
        self.assertFalse(r.books())
        confirm(r.desktop.handle(preview)['ticket'])
        self.settle()
        self.assertEqual([i['title'] for i in r.books()],['修订本'])

    def test_phone_progress_must_still_belong_to_same_pairing(self):
        r=self.r
        r.pc_star()
        args=identity(r.books()[0])
        mark=r.phone.post('progress',**args,position=0,rev=0)['progress']
        r.phone.post('progress',403,**args,position=1,rev=mark['rev'],continuity='invalid')
        r.phone.post('book',403,**args,continuity='invalid')
        self.assertEqual(r.phone.post('status')['progress'],mark)

    def test_review_same_name_needs_explicit_verified_version(self):
        r=self.r
        path='delay.md'
        def review():
            return r.desktop.handle(dict(action='review',scope=r.desktop.scope,path=path,target=path))
        def confirm(v):
            return r.desktop.handle(dict(action='confirm',scope=r.desktop.scope,ticket=v['ticket']))
        r.put(path,'# 老稿\n\n原来的文档','pc')
        r.pc_star(path)
        (r.pc/path).rename(r.root/'out-of-vault')
        r.put(path,'# 新稿\n\n不能直接上架')
        self.settle()
        self.assertFalse(r.books())
        self.assertTrue(r.desktop.state()['items'][0]['review'])
        before=len(r.history)
        v=review()
        self.assertEqual(len(r.history),before)
        r.put(path,'# 新版本\n\n实际需要上架')
        with self.assertRaises(Refusal):
            confirm(v)
        self.settle()
        self.assertFalse(r.books())
        v=review()
        confirm(v)
        with self.assertRaises(Refusal):
            confirm(v)
        self.settle()
        self.assertEqual([i['title'] for i in r.books()],['新版本'])

    def test_review_fails_closed_if_private_or_withdrawn(self):
        r=self.r
        path='different.md'
        r.put(path,'# Earlier\nA first draft','pc')
        r.put(path,'# Other\nOn mini','mini')
        r.pc_star(path)
        def check(t):
            return r.desktop.handle(dict(action='review',scope=r.desktop.scope,path=path,target=t))
        r.put('draft-only.md','---\nprivate: true\n---\n# 未批准\n测试')
        with self.assertRaises(Refusal):
            check('draft-only.md')
        new=check(path)
        r.mini_star(path,False)
        r.desktop.handle(dict(action='confirm',scope=r.desktop.scope,ticket=new['ticket']))
        self.settle()
        self.assertFalse(r.books())
        self.assertFalse(r.desktop.state()['items'])
        self.assertNotIn('draft-only.md',str(r.history))

    def test_change_after_confirmation_before_upload_requires_another_preview(self):
        r=self.r
        p='earlier.md'
        r.put(p,'# 正稿\n等待确认','pc')
        r.put(p,'# 另一份\n不应显示','mini')
        r.pc_star(p)
        def confirm():
            detail=r.desktop.handle(dict(action='review',scope=r.desktop.scope,path=p,target=p))
            r.desktop.handle(dict(action='confirm',scope=r.desktop.scope,ticket=detail['ticket']))
        confirm()
        r.put(p,'# 再修订\n确认之后发生变化')
        self.settle()
        self.assertFalse(r.books())
        self.assertTrue(r.desktop.state()['items'][0]['review'])
        confirm()
        self.settle()
        self.assertEqual([i['title'] for i in r.books()],['再修订'])

    def test_fenced_packet_arrives_late(self):
        r=self.r
        held=[]
        def park(*args,**kw):
            held.append((args,kw))
            raise OSError('synthetic delay')
        r.desktop.toggle([ARTICLE],True)
        with patch('star_client.exchange',park),self.assertRaises(OSError):
            r.desktop.sync()
        r.put(ARTICLE,'','pc')
        r.desktop.sync()
        r.desktop.toggle([ARTICLE],False)
        args,kw=held[0]
        r.client_exchange(*args,**kw)
        self.settle()
        self.assertFalse(r.books())

    def test_other_mac_cancels_while_previewed_file_changes(self):
        r=self.r
        p='cross-cancel.md'
        r.put(p,'# 甲\n确认前的文件','pc')
        r.put(p,'# 乙\n另外的文件','mini')
        r.pc_star(p)
        detail=r.desktop.handle(dict(action='review',scope=r.desktop.scope,path=p,target=p))
        r.desktop.handle(dict(action='confirm',scope=r.desktop.scope,ticket=detail['ticket']))
        r.put(p,'# 丙\n发生修改','pc')
        r.mini_star(p,False)
        self.settle()
        self.assertFalse(r.books())
        self.assertFalse(r.desktop.state()['pending'])
        self.assertFalse(r.desktop.state()['items'])

    def test_phone_marker_only_for_current_verified_star(self):
        r=self.r
        r.put(ZH,CHINESE)
        r.pc_star()
        def resume():
            return r.desktop.handle(dict(action='resume',scope=r.desktop.scope,rev=1))
        self.assertIsNone(r.desktop.state().get('phone'))
        book=r.books()[0]
        r.phone.post('progress',**identity(book),position=2,rev=0)
        r.desktop.sync()
        self.assertEqual(r.desktop.state()['phone']['position'],2)
        point=resume()
        self.assertEqual(point['path'],ZH)
        self.assertIn('North Alpha',point['quote'])
        self.assertNotIn('North Alpha',str(r.desktop.state()))
        self.assertNotIn('North Alpha',str(r.history))
        r.put(ZH,'# 同名新稿\n\n需要核对手机版本','pc')
        with self.assertRaises(Refusal):
            resume()
        r.put(ZH,CHINESE,'pc')
        r.mini_star(ARTICLE,False)
        with self.assertRaises(Refusal):
            resume()
        r.desktop.sync()
        self.assertIsNone(r.desktop.state().get('phone'))
        r.publish()
        folder=r.books(folder=True)[0]
        r.phone.post('progress',**identity(folder),position=0,rev=0)
        r.desktop.sync()
        self.assertIsNone(r.desktop.state().get('phone'))

    def test_private_stays_local_and_does_not_repeat_reads(self):
        r=self.r
        path='restricted.md'
        r.put(path,'---\npublish: false\n---\n# Private\nConfidential.')
        calls=[]
        original=StarVault.read_star
        def watch(v,p,spec):
            if p==path:
                calls.append(True)
            return original(v,p,spec)
        with patch.object(StarVault,'read_star',watch):
            r.desktop.toggle([path,ARTICLE],True)
            self.settle()
            r.open_desktop()
            self.settle()
        self.assertEqual(len(calls),1)
        self.assertNotIn(path,str(r.history))
        self.assertEqual(len(r.books()),1)
        r.desktop.toggle([path],False)
        self.settle()
        self.assertNotIn(path,str(r.history))


if __name__=='__main__':
    unittest.main()
