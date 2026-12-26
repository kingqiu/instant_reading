"""R9.4 packaged checks. Only in-memory documents and disposable copies."""
import base64
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from ink_picture import identity
from mobile_ink import InkShelf
from shelf_raster import Rasterizer
from shelf_snapshot import Copies, edition, frames_for, page_id, check_limits, MAX_TEXT
from shelf_text import extract
from vault_source import SourceIssue


PATH='Samples/shore.html'
DIAGRAM=('<svg viewBox="0 0 960 500"><rect x="20" y="20" width="880" height="420" '
         'fill="#e6f4ef"/><text x="120" y="180" fill="#167557" font-size="50">图例</text></svg>')


class InlineImages(unittest.TestCase):
    def fixture(self,html):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        copies=Copies(Path(folder.name).resolve())
        raster=Rasterizer()
        self.addCleanup(raster.close)
        row=copies.render(PATH,dict(kind='html'),html.encode(),raster,lambda:False)
        marks={}
        book=edition({PATH:row},PATH,copies,marks)
        return copies,row,book,marks.get(row['id'],[])

    def test_four_diagrams_only_inert_media(self):
        html='<h1>观潮</h1>'+''.join('<p>方向</p>'+DIAGRAM.replace('图例',v)+'<p>图注</p>' for v in '东南西北')
        copies,row,book,marks=self.fixture(html)
        self.assertEqual([m['after'] for m in book['media']],[1,3,5,7])
        self.assertEqual(len(set(marks)),4)
        self.assertNotIn('pictures',book)
        self.assertNotIn('<svg',str(book))
        frames=dict(frames_for(row))
        self.assertEqual(len(frames),4)
        self.assertNotIn(page_id(row,0),frames)
        for m in book['media']:
            self.assertTrue(copies.load(frames[m['url'][7:]]).startswith(b'\xff\xd8\xff'))

    def test_invalid_static_material_preserves_article(self):
        bad=base64.b64encode(b'\xff\xd8\xffinvalid').decode()
        html=('<p>开始。</p><img src="data:image/jpeg;base64,'+bad+'">'+
              '<div hidden>'+DIAGRAM+'</div><img src="https://example.invalid/image.jpg">'+
              DIAGRAM.replace('图例','<script>void(0)</script>')+
              DIAGRAM.replace('图例','<image href="local.png"/>')+
              DIAGRAM.replace('图例','<a href="#local">abc</a>')+
              DIAGRAM.replace('图例','<foreignObject>hidden</foreignObject>')+
              DIAGRAM.replace('图例','<animate/>')+
              DIAGRAM.replace('fill="#e6f4ef"','style="fill:url(#a)"')+
              '<p>仍可阅读。</p>')
        _,row,book,marks=self.fixture(html)
        self.assertEqual([b['text'] for b in book['blocks']],['开始。','仍可阅读。'])
        self.assertFalse(book['media'] or marks)
        self.assertEqual(len(row['copies']),1)
        self.assertEqual(book['missingFigures'],[1])

    def test_scope_and_reordered_repeats(self):
        def body(parts):
            return extract(PATH,'html',''.join('<p>'+i+'</p><img src="a.jpg"><p>结束</p>' for i in parts).encode())[1]
        first,other=body('甲乙'),body('乙甲')
        hit=identity(PATH,first,0,'a'*64)
        self.assertEqual(hit,identity(PATH,other,1,'a'*64))
        self.assertNotEqual(hit,identity(PATH,other,0,'a'*64))
        self.assertNotEqual(hit,identity('Samples/other.html',first,0,'a'*64))
        self.assertNotEqual(hit,identity(PATH,first,0,'b'*64))
        self.assertNotEqual(hit,identity(PATH,body('甲'),0,'a'*64))
        ambiguous=body('甲甲')
        self.assertNotEqual(identity(PATH,ambiguous,0,'a'*64),identity(PATH,ambiguous,1,'a'*64))
        self.assertNotEqual(identity(PATH,ambiguous,0,'a'*64),identity(PATH,body('甲甲乙'),0,'a'*64))

    def test_archive_and_capacity_boundaries(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(SourceIssue):
                Copies(Path(t).resolve()).render('Learning/reading-notes/attachments/qingyue/a.jpg',
                                       {'kind':'gallery'},b'',None,lambda:False)
        item={'spec':{'kind':'html'},'textBytes':2048,'bytes':MAX_TEXT//2+1}
        check_limits({'a':item,'b':item})
        item['textBytes']=MAX_TEXT
        with self.assertRaises(SourceIssue):check_limits({'a':item,'b':item})

    def test_rotating_handoff_does_not_skip_pictures(self):
        agent=InkShelf(SimpleNamespace(lock=threading.RLock()))
        agent.load=lambda:None
        agent.access=lambda:True
        agent.vault='demo'
        agent.allowed={(str(i),'body'):i for i in range(3)}
        agent.task=lambda k,b:dict(ticket=k,body=b,pictures=['a'*32]*128)
        for i in range(4):self.assertEqual(len(agent.tasks('demo')),3)
        agent.allowed={(str(i),'body'):i for i in range(512)}
        visited=set()
        for i in range(3):
            page=agent.tasks('demo')
            self.assertLess(len(page),256)
            visited.update(x['ticket'] for x in page)
        self.assertEqual(len(visited),512)


if __name__=='__main__':
    unittest.main()
