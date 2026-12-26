"""Reading layout never becomes part of the text or an access capability."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ink_picture import identity
from ink_text import Text
from offline_access import detail, available
from shelf_snapshot import Copies, edition
from shelf_text import extract
from transport import encode
from vault_source import SourceIssue


class ReadingLayout(unittest.TestCase):
    def check_projection(self, kind, contents, codes):
        path='Demo/tide.'+kind
        raw=contents.encode()
        t, original=extract(path,kind,raw)
        title, projected=extract(path,kind,raw,typeset=True)
        self.assertEqual(t,title)
        layout=projected.pop('layout')
        self.assertEqual(layout,codes)
        self.assertEqual(len(layout),len(original['blocks']))
        self.assertEqual(encode(projected),encode(original))
        self.assertEqual(Text(original['blocks']).value, Text(projected['blocks']).value)
        for i in range(len(original['images'])):
            self.assertEqual(identity(path,original,i,'1'*64),identity(path,projected,i,'1'*64))

    def test_md_levels_code_block_and_caption(self):
        self.check_projection('md','# 海岸\n\n## 章\n### 节\n#### 要点\nAI模型与传感器。\n'
                              '![地图](a.jpg)\n图 1 采样点\n```\n## 示例\n```\n##### 参考\n###### 来源','2340c056')
        self.check_projection('md','## 标题\n\n# 另一章\n\n文字\n图 2 不跟在图后','100')
        self.check_projection('md','![图](a.jpg)','0')

    def test_html_does_not_add_alt_hidden_text_or_tags(self):
        raw=('<h1>海岸</h1><h2>观察</h2><h3>日出</h3><h4>潮位</h4><p>观测🌊</p>'
             '<div hidden><h3>blocked</h3></div><script>blocked</script>'
             '<figure><img src="a.jpg" alt="blocked"><figcaption>潮位<em>变化</em></figcaption></figure>'
             '<p>下一段</p><figure><img src="a.jpg"></figure><p>下一段</p>')
        self.check_projection('html',raw,'2340c00')
        self.assertNotIn('blocked',str(extract('Demo/tide.html','html',raw.encode(),typeset=True)))
        with self.assertRaises(SourceIssue):
            extract('Demo/tide.md','md',b'---\nprivate: true\n---\n# title',typeset=True)

    def setUp(self):
        target=tempfile.TemporaryDirectory()
        self.addCleanup(target.cleanup)
        self.copies=Copies(Path(target.name).resolve())
        self.path='Demo/tide.md'
        self.raw='# 观潮\n## 章\n### 细节\n观测数据'.encode()
        self.row=self.copies.render(self.path,dict(kind='md',identity='i'),self.raw,None,lambda:False)

    def test_legacy_refresh_keeps_digests_routes_progress_and_ink(self):
        prior=dict(self.row)
        del prior['layout']
        body=extract(self.path,'md',self.raw)[1]
        self.assertEqual(prior['copies'][0],hashlib.sha256(encode(body)).hexdigest())
        old=edition({self.path:prior},self.path,self.copies)
        current=self.copies.with_layout(self.path,prior,lambda:self.raw)
        self.assertEqual(current,self.row)
        book=edition({self.path:current},self.path,self.copies)
        self.assertEqual(book.pop('layout'),'230')
        self.assertEqual(book,old)
        self.assertIs(self.copies.with_layout(self.path,current,lambda:self.fail('reread')),current)

    def test_old_copy_never_substitutes_changed_or_unavailable_sources(self):
        prior=dict(self.row)
        del prior['layout']
        def unavailable(*args):
            raise OSError('pending')
        for read in (unavailable,lambda:self.raw+b' changed',lambda:b'---\nprivate: true\n---\n# title'):
            self.assertIs(self.copies.with_layout(self.path,prior,read),prior)
        prior['hash']='1'*64
        self.assertIs(self.copies.with_layout(self.path,prior,lambda:self.raw),prior)

    def test_known_blocks_reuse_while_layout_becomes_available(self):
        def view(row):
            rows={self.path:row}
            book=edition(rows,self.path,self.copies)
            return SimpleNamespace(manifest={'rows':rows,'vault':{'id':'demo'}},
                                   lookup={row['id']:book},assets={}),book
        old=dict(self.row)
        del old['layout']
        first,book=view(old)
        info=detail(first,book,[])['offline']
        second,book=view(self.row)
        reply=detail(second,book,[info['body']])
        self.assertNotIn('blocks',reply)
        self.assertEqual(reply['layout'],'230')
        self.assertEqual(reply['offline'],info)
        route=available(second,[info['source']],{})['allowed'][info['source']][0]
        self.assertTrue(route['typeset'])
        self.assertNotIn('layout',route)
        self.assertEqual(available(second,['f'*64],{})['allowed'],{})
