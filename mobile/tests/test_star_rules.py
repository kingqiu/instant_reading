"""Pure synthetic rules, including the ZIP self-test. No files or network."""
import copy
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from star_shelf import apply,fresh
from star_source import work,illustration,paragraph_match,allow_text,sha,SourceIssue,chinese
from star_wire import ComputerLink,attempt_id,binder,signed,verify_vault
from transport import Refusal
from shelf_text import extract

def event(path,base=0,on=True,uid=''):
    return dict(path=path,base=base,on=on,at=100000,hash=sha(b'fixture'),id=uid)


class StarRules(unittest.TestCase):
    def test_family(self):
        key,_=work('web/demo/article.md')
        for name,level in [('article.en.md',0),('article.zh-CN.md',1),('article.zh-CN.edited.md',2),
                            ('article.zh-Hans.revised.html',2)]:
            self.assertEqual(work('web/demo/'+name),(key,level))
        for name in ('article.edited.md','index.md','article.enriched.zh.md','transcript.md',
                     'another.zh-CN.md','article.pdf','个人笔记.zh-CN.md','article.zh-CN.png'):
            self.assertNotEqual(work('web/demo/'+name)[0],key)
        self.assertNotEqual(work('web/other/article.md')[0],key)
        self.assertFalse(chinese(dict(blocks=[dict(type='p',text='This is still in English.')])))
        self.assertTrue(chinese(dict(blocks=[dict(type='p',text='这才是中文正文。')])))

    def test_image_limits(self):
        self.assertTrue(illustration('X/article.md','X/images.zh-CN/fig1.png'))
        for path in ('X/cards/p.jpg','X/../a.png','Y/images/a.png','X/images/.hidden.jpg','X/file.md'):
            self.assertFalse(illustration('X/article.md',path))
        _,data=extract('X/article.md','md',b'# Body\nwords\n`![](bad.png)`\n```\n![[bad.png]]\n```\n'
                        b'<!-- ![[bad.jpg]] -->\n![[a.png]]')
        self.assertEqual([x[0] for x in data['images']],['X/a.png'])
        _,data=extract('X/article.md','md',b'# Body\n<div hidden>![[hidden.png]]</div>\n'
                       b'<script>![](script.jpg)</script>\n<code>![[example.jpg]]</code>\n'
                       b'![](images/ok.png)\n<pre><img src="bad.png"></pre>')
        self.assertEqual([x[0] for x in data['images']],['X/images/ok.png'])

    def test_markers(self):
        for doc,kind in [(b'---\ntype: reading-note\n---\nA','md'),
                         (b'---\nmobile: false\n---\nA','md'),
                         (b'---\nprivate: true\n---\nA','md'),
                         (b'<meta name="publish" content="false"><p>A</p>','html')]:
            with self.assertRaises(SourceIssue):
                allow_text(doc,kind)

    def test_tombstones_even_if_replayed_with_fresh_signature(self):
        t=fresh(None)
        e=event('Folder/article.md')
        apply(t,[e],100)
        saved=copy.deepcopy(t)
        apply(t,[e],100)
        self.assertEqual(saved,t)
        apply(t,[event(e['path'],1,False,next(iter(t['stars'])))],100)
        apply(t,[dict(e,at=9999999999)],100)
        self.assertEqual(t['stars'],{})
        apply(t,[dict(e,base=t['rev'])],100)
        self.assertEqual(len(t['stars']),1)
        apply(t,[event(e['path'],1,False)],100)
        self.assertEqual(len(t['stars']),1)

    def test_first_match_revisions_cannot_replace_a_resolved_grant(self):
        t=fresh(None)
        e=event('Folder/paper.md')
        apply(t,[e],100)
        uid=next(iter(t['stars']))
        change=dict(e,id=uid,replace=t['rev'],hash=sha(b'edition two'))
        self.assertTrue(apply(t,[change],101))
        self.assertEqual(t['stars'][uid]['hash'],change['hash'])
        self.assertFalse(apply(t,[dict(change,hash=e['hash'])],102))
        t['stars'][uid]['identity']='established'
        again=dict(change,replace=t['rev'],hash=e['hash'])
        self.assertFalse(apply(t,[again],103))
        receipt=apply(t,[event(e['path'],t['rev'],False,uid)],104)
        self.assertEqual(next(iter(receipt.values()))['removed'],t['rev'])
        self.assertFalse(apply(t,[again],105))
        self.assertFalse(t['stars'])

    def test_later_other_removal_wins_over_own_receipt(self):
        t=fresh(None)
        e=event('Folder/paper.md')
        apply(t,[e],100)
        old=apply(t,[event(e['path'],t['rev'],False,next(iter(t['stars'])))],101)
        base=next(iter(old.values()))['removed']
        apply(t,[dict(e,base=base)],102)
        apply(t,[event(e['path'],t['rev'],False,next(iter(t['stars'])))],103)
        self.assertFalse(apply(t,[dict(e,base=base)],104))
        self.assertFalse(t['stars'])

    def test_anchor_evidence(self):
        def blocks(*values):
            return [dict(type='p',text=t) for t in values]
        left=blocks('Start','North Alpha 2026','South Beta 3030','Note')
        right=blocks('中','新增','North Alpha 2026 数据','South Beta 3030 测量','尾')
        self.assertEqual(paragraph_match(left,right,1),2)
        self.assertIsNone(paragraph_match(left,right,3))
        self.assertIsNone(paragraph_match(left,right[::-1],1))
        self.assertIsNone(paragraph_match(left,right+[right[2]],1))
        self.assertIsNone(paragraph_match(left,blocks('North Alpha 2026'),1))
        self.assertIsNone(paragraph_match(blocks('123 456 789','987 654 321'),
                                          blocks('123 456 789','987 654 321'),0))

    def test_vault_proofs_are_scoped(self):
        label='folder/我选的临时样本.md'
        one=binder('a',label,b'example')
        self.assertNotIn(label,str(one))
        self.assertNotEqual(one,binder('a',label,b'other'))
        self.assertNotEqual(one,binder('b',label,b'example'))
        self.assertNotEqual(signed('a','request',one),signed('a','reply',one))

    def test_new_request_and_local_views_are_redacted(self):
        link=ComputerLink(SimpleNamespace(app=None,table=None))
        pin='1'*64
        request=dict(nonce='b'*32,ts=int(time.time()),attempt=attempt_id('test',pin))
        reply=link.probe(request,pin,'Laptop')
        self.assertEqual(reply,dict(pin=pin,nonce=request['nonce'],state='waiting'))
        self.assertEqual(link.public_state(),dict(requests=[dict(id=pin[:24],name='Laptop')],allowed=None))
        link.offer=dict(pin=pin,name='Laptop',secret='fixture',attempt=None,until=time.monotonic()+120)
        self.assertEqual(link.probe(request,pin,'Laptop')['challenge'],'fixture')
        self.assertNotIn('challenge',link.probe(dict(request,attempt='c'*64),pin,'Laptop'))
        self.assertNotIn('fixture',str(link.public_state()))
        self.assertNotIn(request['attempt'],str(link.public_state()))
        link.offer['until']=0
        link.requests[pin]['until']=0
        self.assertEqual(link.public_state(),dict(requests=[],allowed=None))

    def test_resume_only_discloses_status(self):
        pin='1'*64
        table=dict(peer=dict(pin=pin,secret='test'),stars={'demo.md':{}})
        link=ComputerLink(SimpleNamespace(app=None,table=table))
        query=dict(nonce='a'*32,ts=int(time.time()),attempt=attempt_id('test',pin))
        for target,attempt,state in [(pin,query['attempt'],'resume'),(pin,'e'*64,'replace'),('3'*64,'f'*64,'occupied')]:
            reply=link.probe(dict(query,attempt=attempt),target,'Laptop')
            self.assertEqual(reply,dict(pin=target,nonce=query['nonce'],state=state))

    def test_ambiguous_sample_rejected_before_opening_a_vault(self):
        first=binder('test','a/café.md',b'one')
        again=binder('test','a/cafe\u0301.md',b'one')
        self.assertEqual(first,again)
        with self.assertRaises(Refusal):
            verify_vault(None,'test',[first,again],lambda:False)
