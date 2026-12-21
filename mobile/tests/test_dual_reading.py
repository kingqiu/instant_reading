"""Two independent mobile browsers, a controller, a laptop, and disposable notes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_ink import Fixture, BODY, selection, uid, target
from test_multi_phone import Android, add_peer, add_phone, enroll, lookup
from test_rehearsal import identity, fingerprint
from test_stars import ARTICLE, ZH, EDITED, wait


class Pair(Fixture):
    def vendor(self,*args):
        return lookup(self.cli,super().vendor)(*args)

    def two(self,ink=True):
        self.oppo=add_peer(self.cli)
        add_phone(self.admin)
        self.android=Android(self.server)
        self.row=enroll(self.admin,self.android,'常用浏览器',ink)

    def credentials(self,phone,book):
        info=phone.post('status')
        return dict(**identity(book),epoch=info.get('ink',''),continuity=info['continuity'])


class TwoReaders(unittest.TestCase):
    def setUp(self):
        r=self.r=Pair()
        self.addCleanup(r.close)
        r.put('Science/山间/另一篇.md','# 另一篇\n\n开头\n山里\n结尾')
        r.prepare(folder=True)
        r.two()
        self.a,self.b=r.phone,r.android
        self.star=r.books()[0]
        self.same=next(x for x in r.books(folder=True) if x['title']=='岩岸')
        self.other=next(x for x in r.books(folder=True) if x['title']=='另一篇')
        self.ios=r.credentials(self.a,self.star)
        self.android=r.credentials(self.b,self.same)
        self.clock=int(time.time()*1000)-50000
        self.pages={self.a:uid(),self.b:uid()}

    def go(self,phone,book,pos,seq,offset,rev=0,*,length=6,status=200):
        movement=dict(page=self.pages[phone],seq=seq,start=self.clock+offset if offset else 0,
                      end=self.clock+offset+length if offset else 0)
        identity_tag=(self.ios if phone is self.a else self.android)['continuity']
        return phone.post('progress',status=status,**identity(book),position=pos,rev=rev,
                          continuity=identity_tag,movement=movement)

    def detail(self,phone,book):
        return phone.post('book',**identity(book))['book']

    def test_last_active_movement_can_go_back_and_wake_never_writes(self):
        p=self.go(self.a,self.star,3,1,100)['progress']
        self.assertEqual(self.detail(self.b,self.same)['start'],3)
        for method,args in (('status',{}),('library',{'q':'岩岸'}),('book',identity(self.star))):
            self.b.post(method,**args)
        self.assertEqual(self.a.post('status')['progress'],p)
        # Browser B has not polled since gesture A. Its later backwards motion wins.
        self.assertTrue(self.go(self.b,self.same,1,1,220)['accepted'])
        self.assertEqual(self.detail(self.a,self.star)['start'],1)
        self.assertEqual(self.detail(self.b,self.same)['start'],1)
        self.assertFalse(self.go(self.b,self.same,1,1,220)['accepted'])
        self.assertFalse(self.go(self.a,self.star,2,2,150)['accepted'])
        self.assertEqual(self.a.post('status')['progress']['position'],1)
        self.assertTrue(self.go(self.a,self.star,4,3,300)['accepted'])
        self.assertEqual(self.detail(self.b,self.same)['start'],4)
        self.assertFalse(self.go(self.b,self.same,0,2,290,length=19)['accepted'])
        self.assertFalse(self.go(self.b,self.same,0,3,0)['accepted'])
        seen=self.b.post('status')['readingRev']
        self.assertTrue(self.go(self.b,self.same,2,4,0,seen)['accepted'])
        self.assertEqual(self.detail(self.a,self.star)['start'],2)
        self.assertEqual(fingerprint(self.r.v),self.r.starting)

    def test_two_articles_latest_phone_shortcut_does_not_replace_desktop_star(self):
        self.go(self.a,self.star,3,1,100)
        self.go(self.b,self.other,1,1,400)
        for phone in (self.a,self.b):
            self.assertEqual(phone.post('status')['progress']['id'],self.other['id'])
            self.assertEqual(self.detail(phone,self.other)['start'],1)
            self.assertEqual(self.detail(phone,self.star)['start'],3)
        self.r.desktop.sync()
        self.assertEqual(self.r.desktop.state()['phone']['position'],3)
        self.assertTrue(self.go(self.a,self.star,2,2,300)['accepted'])
        self.assertEqual(self.b.post('status')['progress']['id'],self.other['id'])
        self.assertEqual(self.detail(self.a,self.star)['start'],2)
        self.r.desktop.sync()
        self.assertEqual(self.r.desktop.state()['phone']['position'],2)
        self.r.start()
        self.r.refresh()
        self.b.app=self.r.server
        self.assertEqual(self.b.post('status')['state'],'ready')
        wait(lambda:len(self.r.books(folder=True))>=2)
        self.assertEqual(self.b.post('status')['progress']['id'],self.other['id'])
        self.assertEqual(self.detail(self.b,self.star)['start'],2)
        self.assertEqual(self.detail(self.b,self.other)['start'],1)
        self.r.mini_star(ARTICLE,False)
        self.r.desktop.sync()
        self.assertFalse(self.r.desktop.state().get('phone'))
        self.b.post('book',404,**identity(self.star))
        self.assertEqual(self.detail(self.b,self.same)['start'],2)

    def test_invalid_clock_and_wrong_continuity_cannot_change_position(self):
        self.go(self.a,self.star,3,1,100)
        self.go(self.b,self.same,1,1,600000,status=400)
        self.go(self.b,self.same,1,1,200,rev=100,status=400)
        self.go(self.b,self.same,1,1,200,length=-1,status=400)
        self.go(self.b,self.same,1,0,200,status=400)
        self.android['continuity']=self.ios['continuity']
        self.go(self.b,self.same,1,1,200,status=403)
        self.assertEqual(self.detail(self.b,self.same)['start'],3)
        self.assertTrue(self.r.server.healthy())

    def test_open_book_includes_this_edition_lines_but_not_thought_text(self):
        mark=target(self.r.create('潮水')['lines'][0])
        self.r.ink('append',**mark,value='单独读取的想法')
        self.r.create('清晨')
        self.r.create('傍晚')
        self.assertEqual(len(self.r.sync()),3)
        for phone,credentials in ((self.a,self.ios),(self.b,self.android)):
            expected=phone.post('ink',op='list',**credentials)
            request=dict(id=credentials['id'],version=credentials['version'],
                         continuity=credentials['continuity'])
            response=phone.post('book',inkEpoch=credentials['epoch'],**request)
            self.assertEqual(response['underlines'],expected)
            self.assertEqual(len(expected['lines']),3)
            self.assertEqual(sum(m['hasIdea'] for m in expected['lines']),1)
            self.assertNotIn('单独读取的想法',str(response))
            self.assertNotIn('underlines',response['book'])
            self.assertNotIn('underlines',phone.post('book',**request))
        other=self.b.post('book',**identity(self.other),continuity=self.android['continuity'],
                          inkEpoch=self.android['epoch'])
        self.assertEqual(other['underlines']['lines'],[])

    def add_revision(self):
        self.r.create('潮水')
        self.r.create('清晨')
        self.r.create('傍晚')
        self.assertEqual(len(self.r.sync()),3)
        self.r.put(EDITED,'# 修订本\n\n'+BODY.replace('潮水','海面').replace('傍晚','日落'))
        self.r.idx.scan()
        self.r.refresh()
        primary=self.r.books()[0]
        self.assertEqual(primary['title'],'修订本')
        self.assertIn(identity(self.star),primary['editions'])
        return primary

    def annotated_book(self,phone,book,entry='star'):
        credentials=self.r.credentials(phone,book)
        req=dict(**identity(book),inkEpoch=credentials['epoch'],continuity=credentials['continuity'])
        if entry:
            req['inkEntry']=entry
        return phone.post('book',**req)

    def test_marked_chinese_and_unmarked_revision_open_without_copying_ranges(self):
        primary=self.add_revision()
        previous=self.go(self.a,self.star,1,1,100)['progress']
        saved=self.go(self.b,primary,3,1,200,previous['rev'])['progress']
        for phone in (self.a,self.b):
            # Touching the single shelf row selects the marked edition.
            shown=self.annotated_book(phone,primary)
            self.assertEqual(identity(shown['book']),identity(self.star))
            self.assertEqual(shown['book']['start'],1)
            self.assertEqual(len(shown['underlines']['lines']),3)
            self.assertNotIn('selected',shown['underlines'])
            # Explicit navigation and the most recent gesture remain exact.
            for entry in (None,'resume'):
                new=self.annotated_book(phone,primary,entry)
                self.assertEqual(identity(new['book']),identity(primary))
                self.assertEqual(new['book']['start'],3)
                self.assertEqual(new['underlines']['lines'],[])
                self.assertEqual(new['underlines']['markedEdition'],identity(self.star))
            self.assertEqual(phone.post('status')['progress'],saved)
        self.assertEqual(len(self.r.books()),1)
        self.assertEqual(len(self.r.sync()),3)

    def test_revision_with_its_own_marks_and_per_edition_resume(self):
        primary=self.add_revision()
        req=self.r.credentials(self.b,primary)
        self.b.post('ink',op='create',event=uid(),start=0,end=2,**req)
        saved=self.go(self.b,self.star,2,1,100)['progress']
        shown=self.annotated_book(self.a,primary)
        self.assertEqual(identity(shown['book']),identity(primary))
        self.assertEqual(len(shown['underlines']['lines']),1)
        self.assertEqual(shown['underlines']['markedEdition'],identity(self.star))
        other=self.annotated_book(self.a,primary,'resume')
        self.assertEqual(identity(other['book']),identity(self.star))
        self.assertEqual(len(other['underlines']['lines']),3)
        self.assertEqual(other['book']['start'],2)
        self.assertEqual(self.a.post('status')['progress'],saved)

    def test_edition_choice_does_not_leak_to_readonly_or_non_star_entries(self):
        primary=self.add_revision()
        req=dict(**identity(primary),inkEpoch=self.android['epoch'],continuity=self.android['continuity'],inkEntry='star')
        self.b.post('book',400,**dict(req,inkEntry=['star']))
        self.b.post('book',404,**dict(req,version='0'*len(req['version'])))
        self.b.post('ink',400,op='shelf',entry='star',**self.r.credentials(self.b,primary))
        self.assertEqual(self.annotated_book(self.b,self.other)['underlines']['lines'],[])
        self.assertEqual(self.annotated_book(self.b,self.same)['book']['id'],self.same['id'])
        self.r.grant(False,self.r.row['id'])
        for result in (self.b.post('book',**req),self.b.post('book',**identity(primary)),
                       self.b.post('book',**dict(req,inkEpoch=self.ios['epoch']))):
            self.assertEqual(identity(result['book']),identity(primary))
            self.assertNotIn('underlines',result)
            self.assertNotIn('markedEdition',str(result))
        self.assertEqual(self.annotated_book(self.a,primary)['book']['id'],self.star['id'])
        self.assertNotIn('markedEdition',str(self.b.post('library',q='')))

    def test_cancel_last_line_clears_prior_hint_and_prefers_revision(self):
        primary=self.add_revision()
        self.assertEqual(self.annotated_book(self.b,primary)['book']['id'],self.star['id'])
        for row in self.r.ink()['lines']:
            self.r.ink('remove',**target(row))
        for p in (self.a,self.b):
            value=self.annotated_book(p,primary)
            self.assertEqual(value['book']['id'],primary['id'])
            self.assertNotIn('markedEdition',value['underlines'])
            self.assertFalse(value['underlines']['lines'])

    def test_book_lines_require_live_approval_for_the_requesting_browser(self):
        self.r.create('礁石')
        request=dict(**identity(self.same),inkEpoch=self.android['epoch'])
        self.b.post('book',403,**request)
        self.b.post('book',403,**request,continuity=self.ios['continuity'])
        request['continuity']=self.android['continuity']
        self.b.post('book',400,**dict(request,inkEpoch=[]))
        self.b.post('book',404,**dict(request,version='0'*len(self.same['version'])))
        self.assertNotIn('underlines',self.b.post('book',**dict(request,inkEpoch=self.ios['epoch'])))
        self.assertEqual(len(self.b.post('book',**request)['underlines']['lines']),1)
        self.r.grant(False,self.r.row['id'])
        reply=self.b.post('book',**request)
        self.assertNotIn('underlines',reply)
        self.assertEqual(reply['book']['title'],'岩岸')
        self.r.grant(True,self.r.row['id'])
        self.assertNotIn('underlines',self.b.post('book',**request))
        request['inkEpoch']=self.b.post('status')['ink']
        self.assertEqual(len(self.b.post('book',**request)['underlines']['lines']),1)
        self.assertEqual(len(self.r.ink()['lines']),1)

    def test_same_location_simultaneous_creation_and_thoughts_only_once(self):
        def write(phone,args,op,event,**kw):
            return phone.post('ink',**args,op=op,event=event,**kw)
        events=uid(),uid()
        with ThreadPoolExecutor(2) as pool:
            tasks=[pool.submit(write,p,c,'create',event,**selection(BODY,'清晨'))
                   for p,c,event in [(self.a,self.ios,events[0]),(self.b,self.android,events[1])]]
            results=[t.result() for t in tasks]
            self.assertEqual(sum(int(m['duplicate']) for m in results),1)
            self.assertEqual(results[0]['mark'],results[1]['mark'])
            mark=target(results[0]['lines'][0])
            one,two=uid(),uid()
            tasks=[pool.submit(write,p,c,'append',event,**mark,value=idea) for p,c,event,idea in
                   [(self.a,self.ios,one,'沿海散步'),(self.b,self.android,two,'留意天气')]]
            [t.result() for t in tasks]
        write(self.b,self.android,'append',two,**mark,value='留意天气')
        for _ in range(4):
            records=self.r.sync()
        self.assertEqual(len(records),1)
        for p,c in ((self.a,self.ios),(self.b,self.android)):
            row=p.post('ink',op='list',**c)['lines'][0]
            self.assertTrue(row['hasIdea'])
            idea=p.post('ink',op='idea',**target(row),**c)['idea']
            for text in ('沿海散步','留意天气'):
                self.assertEqual(idea.count(text),1)
                self.assertEqual(records[0]['idea'].count(text),1)
            p.post('ink',409,op='remove',event=uid(),**target(row),**c)
            p.post('ink',409,op='undo',event=uid(),creation=mark['mark'],**c)
        self.assertEqual(fingerprint(self.r.v),self.r.starting)

    def test_delayed_composer_follows_ack_but_not_deleted_line(self):
        mark=target(self.r.create('礁石')['lines'][0])
        self.r.ink('append',**mark,value='先写')
        for _ in range(3):
            self.r.sync()
        result=self.b.post('ink',op='append',event=uid(),**mark,value='后写',**self.android)
        self.assertTrue(result['lines'][0]['hasIdea'])
        self.assertIn('后写',self.r.sync()[0]['idea'])
        fresh=self.r.create('清晨')
        item=next(m for m in fresh['lines'] if m['mark']==fresh['mark'])
        self.b.post('ink',409,op='undo',event=uid(),creation=item['mark'],**self.android)
        self.r.ink('undo',creation=item['mark'])
        self.b.post('ink',409,op='append',event=uid(),value='草稿',**target(item),**self.android)
        self.assertEqual(len(self.r.ink()['lines']),1)

    def test_readonly_browser_and_permission_revoke_are_independent(self):
        third=Android(self.r.server)
        extra=enroll(self.r.admin,third,'只读浏览器')
        args=self.r.credentials(third,self.star)
        self.assertFalse(args['epoch'])
        mark=target(self.r.create('潮水')['lines'][0])
        self.r.ink('append',**mark,value='个人感想')
        third.post('ink',403,op='list',**dict(args,epoch=self.android['epoch']))
        reply=third.post('book',**identity(self.star),continuity=args['continuity'],inkEpoch=self.android['epoch'])
        self.assertNotIn('underlines',reply)
        self.assertNotIn('个人感想',str(reply))
        self.assertNotIn('个人感想',str(self.detail(third,self.star)))
        self.r.grant(False,self.r.row['id'])
        self.assertNotIn('ink',self.b.post('status'))
        self.b.post('ink',403,op='list',**self.android)
        self.assertEqual(len(self.r.ink()['lines']),1)
        self.assertEqual(self.detail(self.b,self.star)['title'],'岩岸')
        self.r.grant(True,self.r.row['id'])
        self.b.post('ink',403,op='list',**self.android)
        self.r.admin.admin('revoke',id=extra['id'])
        third.post('library',401,q='')
        self.assertIn('ink',self.b.post('status'))
        self.r.admin.admin('phone-remove',id=self.r.row['phoneId'])
        self.b.request('/',status=None)
        self.assertEqual(len(self.r.ink()['lines']),1)
        self.r.desktop.sync()
        self.assertTrue(self.r.state()['stars']['connected'])

    def test_retry_during_next_gesture_cannot_reorder_bookmarks(self):
        self.go(self.b,self.same,1,1,130)
        saved=self.go(self.b,self.same,3,3,430)['progress']
        self.assertFalse(self.go(self.b,self.same,2,2,350)['accepted'])
        self.assertFalse(self.go(self.b,self.same,3,3,430)['accepted'])
        self.assertEqual(self.a.post('status')['progress'],saved)
        # Authorisation is tied to the live browser, not only a saved position.
        self.r.admin.admin('phone-remove',id=self.r.row['phoneId'])
        add_phone(self.r.admin)
        enroll(self.r.admin,self.b,'同名浏览器',True)
        self.go(self.b,self.same,0,4,650,status=403)
        self.assertEqual(self.detail(self.a,self.star)['start'],3)
        self.assertEqual(self.a.post('status')['progress'],saved)
