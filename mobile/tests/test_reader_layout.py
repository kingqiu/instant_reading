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
from transport import assets, encode
from vault_source import SourceIssue


class ReadingLayout(unittest.TestCase):
    def test_shelf_has_no_recent_card_in_preview_or_installed_reader(self):
        for permanent in (False, True):
            with self.subTest(permanent=permanent):
                files=assets("reader", permanent)
                page=files["/"][1].decode()
                self.assertRegex(page, r'id="sectionFilter"[^>]*></select>\s*<div class="shelf-heading">')
                self.assertIn('id="books"', page)
                self.assertNotIn("继续阅读", page)
                for path in ("/", "/reader.css", "/reader.js", "/offline.js"):
                    if path in files:
                        self.assertNotRegex(files[path][1].decode(),
                                            r"""id="resume"|#resume|resume-head|resumeTitle|savedAt|showResume|\$\(['"]resume['"]\)""")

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

    def features(self,kind,source):
        path='Demo/sample.'+kind
        raw=source.encode()
        hints={}
        old=extract(path,kind,raw)
        new=extract(path,kind,raw,formats=hints)
        self.assertEqual(encode(old),encode(new))
        self.assertEqual(Text(old[1]['blocks']).value,Text(new[1]['blocks']).value)
        return [b['text'] for b in new[1]['blocks']],hints

    def test_markdown_quote_lists_and_indented_code(self):
        blocks,h=self.features('md','# 演示\n> 摘录\n3. 第一项\n  - 子项\n    - 下一级\n4. 第二项\n'
                               '```text\n> literal\n\n    - not a list\n```\n结束')
        self.assertEqual([v['kind'] for v in h.values()],['quote']+['list']*4+['pre']*2)
        self.assertEqual(blocks[0][h[0]['skip']:],'摘录')
        self.assertEqual([h[i]['level'] for i in range(1,5)],[0,1,2,0])
        self.assertEqual(h[4]['number'],4)
        self.assertEqual(h[6]['lines'],[[0,4,1]])
        self.assertNotIn(7,h)

    def test_markdown_grid_utf16_and_empty_cells(self):
        blocks,h=self.features('md','# 记录\n|站点|水位|备注|\n|:---|---:|:---:|\n|🌊||平稳|\n'
                               '岸边 | 12 | 平稳\n普通 | 段落')
        self.assertEqual(h[0]['align'],[-1,1,2])
        self.assertEqual(h[1]['kind'],'rule')
        self.assertEqual(h[2]['cells'],[[1,3],[4,4],[5,7]])
        self.assertNotIn(4,h)
        self.assertNotIn('平稳',str(h))
        self.assertFalse(self.features('md','A | B\n---\nC | D')[1])
        self.assertFalse(self.features('md','```\n| A | B |\n| --- | --- |\n```')[1].get(0,{}).get('cells'))

    def test_html_lists_code_quote_and_utf16(self):
        blocks,h=self.features('html','<h1>演示</h1><blockquote><p>水面</p></blockquote>'
           '<ol start="7"><li>采样<ul><li>读数</li></ul></li><li>上传</li></ol>'
           '<p>📷用<code>timer</code>采样</p><pre><code>if true:\n\tcommit()\n\n  return</code></pre>')
        self.assertEqual([h[i]['kind'] for i in range(4)],['quote','list','list','list'])
        self.assertEqual([h[i]['number'] for i in range(1,4)],[7,None,8])
        self.assertEqual([h[i]['level'] for i in range(1,4)],[0,1,0])
        self.assertEqual(h[4]['inline'],[[3,8]])
        self.assertEqual(h[5]['lines'],[[0,0,0],[9,4,0],[18,2,1]])
        self.assertEqual(blocks[5],'if true: commit() return')

    def test_html_cells_do_not_expose_content_or_markup(self):
        blocks,h=self.features('html','<table data-detail="omit"><tr><th>站点</th><th>读数</th></tr>'
          '<tr><td><a href="https://example.invalid/omit">潮汐🌊</a></td><td>15</td></tr>'
          '<tr hidden><td>omit</td></tr></table><script>omit</script><pre hidden>omit</pre>')
        self.assertTrue(h[0]['head'])
        self.assertEqual(h[1]['cells'],[[0,4],[5,7]])
        self.assertEqual(blocks,['站点 读数','潮汐🌊 15'])
        self.assertNotIn('omit',str(h))
        self.assertNotIn('站点',str(h))
        self.assertNotIn('example',str(h))

    def test_hints_are_optional_and_never_become_a_media_page(self):
        from shelf_snapshot import frames_for
        row=self.copies.render(self.path,self.row['spec'],b'# Demo\n> example',None,lambda:False)
        rows={self.path:row}
        key=row['formatKey']
        self.assertTrue(key)
        self.assertEqual(list(frames_for(row)),[])
        self.assertNotIn(key,row['copies'])
        self.copies.collect('',rows)
        page=edition(rows,self.path,self.copies)
        self.assertEqual(page.pop('formats')['0']['kind'],'quote')
        self.assertNotIn(key,str(page))
        (self.copies.root/key).unlink()
        self.assertEqual(edition(rows,self.path,self.copies),page)
        fixed=self.copies.with_layout(self.path,row,lambda:b'# Demo\n> example')
        self.assertEqual(fixed,row)
        self.assertEqual(edition(rows,self.path,self.copies)['formats']['0']['kind'],'quote')

    def test_upgrade_from_a_preserves_copy_ink_keys_and_offline_body(self):
        raw=b'# Test\n> q\n1. first'
        current=self.copies.render(self.path,self.row['spec'],raw,None,lambda:False)
        old=dict(current)
        del old['formatKey']
        def projection(row):
            rows={self.path:row}
            page=edition(rows,self.path,self.copies)
            return SimpleNamespace(manifest={'rows':rows,'vault':{'id':'demo'}},
                                   lookup={row['id']:page},assets={}),page
        prior,first=projection(old)
        reused=detail(prior,first,[])['offline']
        self.assertIs(self.copies.with_layout(self.path,old,lambda:raw+b' changed'),old)
        migrated=self.copies.with_layout(self.path,old,lambda:raw)
        self.assertEqual(migrated,current)
        view,book=projection(migrated)
        info=detail(view,book,[reused['body']])
        self.assertEqual(info['offline'],reused)
        self.assertNotIn('blocks',info)
        self.assertIn('formats',info)
        source=reused['source']
        allowed=available(view,[source],{})['allowed'][source][0]
        self.assertTrue(allowed['formatted'])
        self.assertNotIn('formats',allowed)
        self.assertNotIn('formatKey',allowed)
        self.assertEqual(book['id'],first['id'])
        self.assertEqual(book['version'],first['version'])
        self.assertEqual(book['blocks'],first['blocks'])

    def test_private_sources_and_code_example_do_not_grant_access(self):
        raw=b'---\nprivate: true\n---\n# Test\n> example'
        hints={}
        with self.assertRaises(SourceIssue):
            extract(self.path,'md',raw,formats=hints)
        self.assertEqual(hints,{})
        raw=b'# Test\n```\n![example](hidden.jpg)\n```\n<div hidden><p>omit</p></div>'
        _,body=extract(self.path,'md',raw,formats=hints)
        self.assertEqual(body['images'],[])
        self.assertNotIn('omit',str(body))
        self.assertNotIn('hidden',str(hints))
        self.assertEqual(hints[0]['kind'],'pre')

    def test_fallback_limits_never_truncate_source(self):
        cells='|'.join(['值']*50)
        rule='|'.join(['---']*50)
        blocks,hints=self.features('md',cells+'\n'+rule+'\n'+cells)
        self.assertFalse(hints)
        self.assertEqual(len(blocks),3)
        self.assertEqual(self.copies.save_formats({i:dict(kind='list',level=1) for i in range(16000)}),'')
