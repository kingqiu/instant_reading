"""Directory visibility tests. All data and preferences are disposable."""
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP))
from visibility import Visibility
from storage import StoreError

D = 'Life/memory'
CHILD = D + '/reports'
DIARY = D + '/2026-03-31.md'
OTHER = D + '/2026-03-30.md'
OLD = D + '/2026-03-29.md'
PHOTO = D + '/图片/01.png'
DEEP = CHILD + '/2026/12/report.md'
AUTO = CHILD + '/report_2026-12-17.md'
REPORT = CHILD + '/复盘.pdf'
TREE = {DIARY, OTHER, OLD, PHOTO, DEEP, AUTO, REPORT}
BOTH = {OLD, AUTO}


class DirectoryRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'prefs' / 'test.json'
        self.v = Visibility(self.file)
        self.docs = {p:dict(title='资料',kind='md') for p in TREE | {
            'Work/memory/2026-03-31.md', 'Life/memory-old/旅行.md','根目录.md',
            'Life/相册/2026-03-31.md', 'Learning/a/memory/article.html', 'Life/memory2/b.md',
            'Work/模板/周报_2026-03-31.md','Work/模板/周报_2026-04-01.md'}}
        self.docs[OLD]['title'] = '2026-03-29'
        self.docs[DIARY]['title'] = '2026-03-31 日记'
        self.docs[OTHER]['title'] = '2026-03-30 Daily Notes'
        self.docs[AUTO]['title'] = '每日智能报告'
        self.docs[PHOTO]['kind'] = 'image'
        self.docs[REPORT]['kind'] = 'pdf'

    def call(self,op,**kw):
        kw.setdefault('revision',self.v.snapshot(self.docs)[1])
        return self.v.handle(self.docs,dict(op=op,**kw))

    def hidden(self):
        paths,_,warning=self.v.snapshot(self.docs)
        self.assertFalse(warning)
        return paths

    def preview(self,scopes):
        return self.call('previewFolders',scopes=scopes)

    def apply(self,scopes):
        token=self.preview(scopes)['previewToken']
        return self.call('applyFolders',scopes=scopes,previewToken=token)

    def test_catalog_includes_all_ancestors_no_root_and_no_writes(self):
        counts=self.call('folders')['counts']
        self.assertEqual([counts[p] for p in (D,CHILD,CHILD+'/2026',D+'/图片','Work/memory')],[7,3,1,1,1])
        self.assertNotIn('',counts)
        self.assertNotIn('根目录.md',counts)
        self.assertEqual(self.hidden(),BOTH)
        self.assertEqual(self.call('list')['folders'],[])
        preview=self.preview({D:True})
        self.assertEqual({e['path'] for e in preview['files'] if e['status']=='new'},TREE-BOTH)
        self.assertFalse(self.file.exists())

    def test_recursion_manual_new_and_moves(self):
        self.apply({D:False})
        self.assertEqual(self.hidden(),{DIARY,OTHER}|BOTH)
        new=D+'/新图.svg'
        self.docs[new]={'kind':'image'}
        self.docs[D+'/别处/新图.svg']={'kind':'image'}
        self.assertIn(new,self.hidden())
        self.assertNotIn(D+'/别处/新图.svg',self.hidden())
        self.apply({D:True})
        self.assertEqual(self.hidden(),TREE|{new,D+'/别处/新图.svg'})
        self.docs['Work/memory/新图.svg']=self.docs.pop(new)
        self.assertEqual(self.hidden(),TREE|{D+'/别处/新图.svg'})
        self.docs[D+'/新目录/新文.html']={'kind':'html'}
        self.assertIn(D+'/新目录/新文.html',self.hidden())
        self.assertEqual(Visibility(self.file).snapshot(self.docs)[0],self.hidden())

    def test_overlap_scope_edit_restoration_exceptions_and_standalone(self):
        self.call('set',path=DIARY,value='show')
        self.call('set',path=PHOTO,value='hide')
        scopes={D:True,CHILD:True,'Work/memory':True}
        pre=self.preview(scopes)
        self.assertEqual(sum(pre['counts'].values()),11)
        self.assertEqual(len(pre['files']),8)
        self.assertEqual(sorted(f['status'] for f in pre['files']),['hidden']*3+['new']*4+['show'])
        self.apply(scopes)
        self.assertEqual(self.hidden(),(TREE-{DIARY})|{'Work/memory/2026-03-31.md'})
        self.call('set',path=DIARY,value='')
        self.assertIn(DIARY,self.hidden())
        self.assertEqual(self.preview({D:False})['restored'],[])
        self.call('disableFolder',path=CHILD)
        self.assertIn(REPORT,self.hidden())
        self.assertEqual(set(self.preview({D:False})['restored']),{REPORT,DEEP})
        self.apply({D:False})
        self.assertNotIn(REPORT,self.hidden())
        self.call('removeFolder',path=D)
        self.assertEqual(self.hidden(),BOTH|{PHOTO,'Work/memory/2026-03-31.md'})
        self.assertIn(REPORT,self.apply({CHILD:True})['folders'][0]['paths'])

    def test_undo_one_batch_preserves_previous_rules_and_disabled_state(self):
        self.apply({CHILD:False})
        self.call('disableFolder',path=CHILD)
        before=self.file.read_bytes()
        result=self.apply({CHILD:True,D:True,'Work/memory':False})
        with self.assertRaises(StoreError):
            self.call('undoFolders',undoToken='not-a-real-undo')
        self.call('undoFolders',undoToken=result['undoToken'])
        self.assertEqual(self.file.read_bytes(),before)
        self.assertEqual(self.hidden(),BOTH)
        with self.assertRaises(StoreError):
            self.call('undoFolders',undoToken=result['undoToken'])
        result=self.call('removeFolder',path=CHILD)
        self.assertEqual(self.call('list')['folders'],[])
        self.call('undoFolders',undoToken=result['undoToken'])
        self.assertEqual(self.file.read_bytes(),before)

    def test_other_browser_after_preview_or_after_apply(self):
        pre=self.preview({D:True})
        saved=self.call('list')['revision']
        self.call('set',path=PHOTO,value='show')
        with self.assertRaises(StoreError):
            self.call('applyFolders',scopes={D:True},revision=saved,previewToken=pre['previewToken'])
        result=self.apply({D:True})
        self.call('set',path=DIARY,value='show')
        before=self.file.read_bytes()
        with self.assertRaises(StoreError):
            self.call('undoFolders',revision=result['revision'],undoToken=result['undoToken'])
        self.assertEqual(self.file.read_bytes(),before)

    def test_changed_members_title_scope_and_incomplete_preview(self):
        pre=self.preview({D:True})
        for params in ({}, {'previewToken':'x'},{'previewToken':pre['previewToken'],'scopes':{D:False}}):
            with self.assertRaises(StoreError):
                self.call('applyFolders',**dict({'scopes':{D:True}},**params))
        self.docs[OLD]['title']='有主题的日记'
        with self.assertRaises(StoreError):
            self.call('applyFolders',scopes={D:True},previewToken=pre['previewToken'])
        pre=self.preview({D:True})
        self.docs[D+'/新加.md']={}
        with self.assertRaises(StoreError):
            self.call('applyFolders',scopes={D:True},previewToken=pre['previewToken'])
        self.assertFalse(self.file.exists())

    def test_invalid_requests_and_moved_folder(self):
        for scopes in [None,1,[],{}, {'':True},{'..':True},{'Life/../Work':True},{'/':True},
                       {'Life/':True},{'Life//memory':True},{'Life/.obsidian':True},
                       {'Life/memory':1},{D:'false'},{DIARY:True},{D:True,'unknown':True}]:
            with self.assertRaises(StoreError):
                self.preview(scopes)
        self.assertFalse(self.file.exists())
        self.apply({D:True})
        self.docs={p.replace(D+'/', 'New/memory/'):doc for p,doc in self.docs.items()}
        self.assertFalse(self.call('list')['folders'][0]['available'])
        self.assertEqual(self.hidden(),set())
        self.call('removeFolder',path=D)
        self.assertEqual(self.call('list')['folders'],[])

    def test_migration_no_loss_legacy_scopes_and_overrides(self):
        example='Work/模板/周报_2026-03-31.md'
        prefs=dict(version=1,overrides={DIARY:'show',OTHER:'hide'},examples=[example],disabled=['date'])
        self.file.parent.mkdir()
        self.file.write_text(json.dumps(prefs,ensure_ascii=False))
        before=self.file.read_bytes()
        self.assertFalse(self.call('list')['folders'])
        self.preview({D:True})
        self.assertEqual(before,self.file.read_bytes())
        self.apply({D:True})
        after=json.loads(self.file.read_bytes())
        self.assertEqual(after['version'],2)
        for key in ('examples','disabled','overrides'):
            self.assertEqual(prefs[key],after[key])
        self.assertIn('Work/模板/周报_2026-04-01.md',self.hidden())
        self.assertNotIn(DIARY,self.hidden())
        self.call('set',path=REPORT,value='show')
        self.assertNotIn(REPORT,self.hidden())
        self.call('removeFolder',path=D)
        self.assertNotIn(OLD,self.hidden())
        self.assertIn(OTHER,self.hidden())
        self.assertIn(AUTO,self.hidden())
        self.assertEqual(json.loads(self.file.read_bytes())['version'],1)

    def test_bad_settings_and_disk_failure(self):
        self.apply({D:True})
        before=self.file.read_bytes()
        with patch('visibility.os.replace',side_effect=OSError):
            with self.assertRaises(StoreError):
                self.apply({D:False})
        self.assertEqual(before,self.file.read_bytes())
        for bad in [None,[],{'..':{'enabled':True,'recursive':True}},{D:[]},
                    {D:{'enabled':True,'recursive':1}},{D:{'enabled':True,'recursive':True,'more':1}}]:
            raw=json.dumps(dict(json.loads(before),folders=bad)).encode()
            self.file.write_bytes(raw)
            self.assertTrue(self.call('list')['warning'])
            self.assertEqual(self.v.snapshot(self.docs)[0],set())
            with self.assertRaises(StoreError):
                self.call('removeFolder',path=D)
            self.assertEqual(raw,self.file.read_bytes())

    def test_deterministic_reference_model(self):
        for i in range(130):
            self.docs[f'Learning/{i%7}/memory/{i%3}/item{i}.md']={'kind':'md'}
        self.call('set',path=DIARY,value='show')
        self.call('set',path=PHOTO,value='hide')
        rng=random.Random(28)
        catalog=list(self.call('folders')['counts'])
        model={}
        for turn in range(90):
            if model and turn%3==2:
                path=rng.choice(list(model))
                self.call('removeFolder',path=path)
                del model[path]
            else:
                scopes={key:bool(rng.getrandbits(1)) for key in rng.sample(catalog,rng.randint(1,5))}
                self.apply(scopes)
                model.update(scopes)
            reference=BOTH|{PHOTO}|{p for p in self.docs if any(
                p.startswith(path+'/') and (deep or '/' not in p[len(path)+1:]) for path,deep in model.items())}
            self.assertEqual(self.hidden(),reference-{DIARY})

if __name__=='__main__':
    print('Reader:',APP.name,sys.version.split()[0])
    unittest.main(argv=[sys.argv[0]],verbosity=2)
