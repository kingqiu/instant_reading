"""Read-only synthetic vault. Only disposable tests contact the loopback app."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from catalog import _fixtures
from resident import Resident
from shelf_snapshot import Copies
from shelf_text import extract, reference
from test_rehearsal import Client, identity, choose, fingerprint
from test_resident import wait
from transport import Refusal
from vault_source import SourceIssue, Vault, owner, parts, vault_record


def rule(item,deep=True,auto=False,include=True):
    return dict(id=item['id'],deep=include and deep,auto=include and auto,include=include)


def make_vault(root):
    vault=root/'Sample'
    for directory in ('.obsidian','Science/海洋/地图','Science/海洋/例外','Science/山间','Life','Science-2'):
        (vault/directory).mkdir(parents=True)
    registry=root/'obsidian.json'
    registry.write_text(json.dumps(dict(vaults={'demo':dict(path=str(vault))})))
    return registry,vault


class SelectionSafety(unittest.TestCase):
    def test_scope_boundaries(self):
        scopes={'Study':dict(include=True,deep=True),
                'Study/Local':dict(include=True,deep=False),
                'Study/Omit':dict(include=False,deep=False)}
        for p in ('Study2/a.md','Study/Omit/a.md','Study/Local/sub/a.md','Other/Study/b.md'):
            self.assertIsNone(owner(scopes,p))
        self.assertEqual(owner(scopes,'Study/a.md'),'Study')
        self.assertEqual(owner(scopes,'Study/Local/a.md'),'Study/Local')
        self.assertEqual(owner(scopes,'Study/Localised/a.md'),'Study')
        for p in ('','./a','/a','a//b','a/../b','a/.secrets','a/..','a/~$1','a\\b',
                  'a/.obsidian','a/credentials','a/草稿','a/\u202efoo','a/backup','a/\x00b'):
            with self.assertRaises(SourceIssue):
                parts(p)

    def test_projection(self):
        title,body=extract('A/one.md','md',b'---\nauthor: never-share\n---\n# Title\n'
                           b'[ok](https://invalid.example/never-share)\n%%never-share%%\n'
                           b'[[never-share]]\n![[never-share.md]]\n![[sub/a.png|30]]\n'
                           b'<!--never-share-->\n![title](../never-share.png)\n')
        self.assertEqual(title,'Title')
        self.assertNotIn('never-share',str(body))
        self.assertEqual(body['images'],[('A/sub/a.png',1)])
        for link in ('%2e%2e/private.png','file:///blocked.png','//host/a.png','https://host/a.jpg','n.md'):
            self.assertEqual(reference('A/a.md',link),'')
        for data in (b'---\nprivate: true\n---\nwords', b'---\npublish: false\n---\nwords',
                     b'---\nnot closed\n', b'password: '+'nothing-useful'.encode()):
            with self.assertRaises(SourceIssue):
                extract('A/a.md','md',data)

    def test_html_inert(self):
        raw=(b'<head><title>sentinel</title></head><body><h1>Hello</h1>'
             b'<script>sentinel</script><style>sentinel</style><template>sentinel</template>'
             b'<div hidden>sentinel</div><div style="display: none">sentinel</div>'
             b'<p>world</p><img src="https://sentinel.invalid/abc.png" alt="sentinel">'
             b'<a href="file:///sentinel">plain</a></body>')
        title,body=extract('A/a.html','html',raw)
        self.assertNotIn('sentinel',str(body))
        self.assertEqual(title,'Hello')
        self.assertEqual([b['text'] for b in body['blocks']],['world','plain'])
        self.assertEqual(body['images'],[])


class FolderTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.registry,self.vault=make_vault(self.root)
        self.put('Science/海洋/潮汐.md','# 潮汐\n\n积雨云与星空\n\n我们的海岸。')
        self.put('Science/海洋/地图/海图.md','# 海图\n\n远方礁石')
        self.put('Science/海洋/例外/记录.md','# 例外\n\n专属测试词')
        self.put('Science/山间/石头.md','# 石头\n\n林间小河')
        self.put('Life/健康.md','# 健康\n不可出现词条')
        self.put('Science-2/另一个.md','其他目录')
        self.app=None
        self.addCleanup(self.stop)
        self.start()

    def put(self,path,data):
        p=self.vault/path
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data,str) else data)
        return p

    def stop(self):
        if self.app:
            self.app.close()
            self.app=None

    def start(self):
        self.app=Resident(self.root/'app',self.registry).__enter__()
        self.a=Client(self.app.admin_url)
        self.b=Client(self.app.reader_url)
        self.a.admin('login',code=self.app.code)
        pair=self.b.post('pair',name='移动试读')
        row=self.state()['pending'][0]
        self.a.admin('approve',id=row['id'],code=pair['code'])
        self.assertEqual(self.b.post('status')['state'],'ready')

    def state(self):
        return self.a.admin('state')

    def roots(self):
        self.vid=self.a.admin('folders-sources')['vaults'][0]['id']
        self.dirs={}
        for p in ('','Science','Science/海洋'):
            rows=self.a.admin('folders-list',vault=self.vid,folder=self.dirs[p]['id'] if p else '')['rows']
            self.dirs.update({row['path']:row for row in rows})
        self.ocean=self.dirs['Science/海洋']
        self.stone=self.dirs['Science/山间']
        self.maps=self.dirs['Science/海洋/地图']
        self.omit=self.dirs['Science/海洋/例外']

    def job(self,expected):
        def finished():
            self.last=self.a.admin('folders-job',**self.job_id)
            return self.last['phase'] in ('published','error','review')
        wait(finished,16)
        self.assertEqual(self.last['phase'],expected,self.last.get('error'))
        return self.last

    def review(self,*entries,expected='review'):
        self.job_id=self.a.admin('folders-preview',vault=self.vid,revision=self.state()['revision'],
                                 rules=list(entries))
        return self.job(expected)

    def release(self,*exceptions,expected='published'):
        self.a.admin('folders-publish',**self.job_id,exclude=list(exceptions))
        return self.job(expected)

    def library(self,q=''):
        return self.b.post('library',q=q)['books']

    def titles(self,q=''):
        return {b['title'] for b in self.library(q)}

    def remove(self,uid):
        self.a.admin('folders-remove',revision=self.state()['revision'],id=uid)

    def refresh(self):
        wait(lambda:not self.app.folders.running)
        self.a.admin('folders-sync',revision=self.state()['revision'])
        wait(lambda:not self.app.folders.running,15)

    def test_empty_and_local_only(self):
        self.assertEqual(self.state()['folders']['rules'],[])
        self.assertEqual(self.library(),[])
        self.assertFalse(self.app.folders.active)
        Client(self.app.admin_url).admin('folders-sources',401)
        self.b.admin('folders-sources',404)
        self.b.request('/folders.js',status=404)
        self.a.admin('folders-list',409,vault=str(self.vault),folder='')
        self.roots()
        self.a.admin('folders-list',409,vault=self.vid,folder='Science')
        self.a.admin('folders-preview',400,revision=self.app.revision,vault=self.vid,rules=[])
        for bad,status in ((dict(id=self.ocean['id'],include=True),400),
                           (dict(rule(self.ocean),auto='true'),400),
                           (dict(rule(self.ocean),path='../Life'),400),
                           (dict(rule(self.ocean),id='../Life'),409)):
            self.a.admin('folders-preview',status,vault=self.vid,revision=self.app.revision,rules=[bad])
        self.assertFalse(self.state()['folders']['active'])
        self.assertEqual(self.library(),[])

    def test_explicit_native_book_and_cross_vault_ids(self):
        self.roots()
        other=self.root/'Other'
        (other/'.obsidian').mkdir(parents=True)
        (other/'Copies').mkdir()
        with patch('folders.pick_vault',return_value=vault_record(other)):
            vid=self.a.admin('folders-pick')['chosen']
        self.assertNotEqual(self.vid,vid)
        self.a.admin('folders-preview',409,vault=vid,revision=self.app.revision,rules=[rule(self.ocean)])
        self.assertEqual(self.a.admin('folders-list',vault=vid,folder='')['rows'][0]['path'],'Copies')

    def test_preview_does_not_publish_or_mutate(self):
        self.roots()
        before=fingerprint(self.vault)
        with patch.object(Vault,'read',autospec=True,side_effect=Vault.read) as spy:
            result=self.review(rule(self.ocean,False))
            self.assertEqual([r['title'] for r in result['items']],['潮汐'])
            self.assertEqual([args[0][1] for args in spy.call_args_list],['Science/海洋/潮汐.md'])
        self.assertEqual(self.library(),[])
        self.a.admin('folders-cancel',**self.job_id)
        self.a.admin('folders-publish',409,**self.job_id,exclude=[])
        wait(lambda:not list(self.app.folders.copies.root.iterdir()))
        self.review(rule(self.ocean),rule(self.omit,include=False))
        self.release()
        self.assertEqual(self.titles(),{'海图','潮汐'})
        self.assertEqual(self.library('专属测试词'),[])
        self.assertEqual(self.library('不可出现词条'),[])
        self.assertEqual(self.titles('积雨云 星空'),{'潮汐'})
        self.assertEqual(fingerprint(self.vault),before)
        self.assertNotIn('Science',str(self.library()))
        self.assertNotIn(str(self.root),self.app.store.path.read_text())
        self.assertNotIn('潮汐',self.app.store.path.read_text())
        self.assertTrue(all(p.stat().st_mode&0o777==0o600 for p in self.app.folders.copies.root.iterdir()))

    def test_negative_rules_and_single_file_exclusions_survive_refresh(self):
        self.roots()
        args=[rule(self.ocean,auto=True),rule(self.omit,include=False)]
        review=self.review(*args)
        uid=next(r['id'] for r in review['items'] if r['title']=='海图')
        self.release(uid)
        self.put('Science/海洋/地图/海图.md','图稿新版本')
        self.put('Science/海洋/地图/灯塔.md','# 灯塔')
        self.put('Science/海洋/例外/不发布.md','# 不能上架')
        self.refresh()
        self.assertEqual(self.titles(),{'潮汐','灯塔'})
        result=self.review(*args)
        self.assertEqual([r['path'] for r in result['items'] if not r['selected']],['Science/海洋/地图/海图.md'])
        self.release()
        self.assertEqual(self.titles(),{'潮汐','灯塔','海图'})

    def test_renames_do_not_bypass_an_exclusion(self):
        self.roots()
        choices=[rule(self.ocean,auto=True),rule(self.omit,include=False)]
        result=self.review(*choices)
        uid=next(r['id'] for r in result['items'] if r['title']=='海图')
        self.release(uid)
        base=self.vault/'Science/海洋'
        (base/'例外').rename(base/'其他名称')
        (base/'地图/海图.md').rename(base/'改名的海图.md')
        self.put('Science/海洋/例外/新的.md','新建同名分支')
        self.put('Science/海洋/地图/海图.md','新建同名文件')
        self.refresh()
        self.assertEqual(self.titles(),{'潮汐'})
        review=self.review(*choices)
        self.assertEqual({r['title'] for r in review['items'] if r['selected']},{'潮汐'})
        self.release(*(r['id'] for r in review['items'] if not r['selected']))
        self.assertEqual(self.titles(),{'潮汐'})

    def test_pending_preview_does_not_delay_withdrawal(self):
        self.roots()
        self.review(rule(self.ocean,False))
        self.release()
        self.review(rule(self.stone))
        (self.vault/'Science/海洋/潮汐.md').unlink()
        with self.app.lock:
            self.app.folders.next_check=0
            self.app.folders.tick()
        wait(lambda:not self.library())
        self.a.admin('folders-publish',409,**self.job_id,exclude=[])
        self.assertNotIn('石头',self.titles())

    def test_nested_vault_and_normal_chinese_names(self):
        self.put('Science/海洋/专题：风向.md','# 风向\n新内容')
        self.put('Science/海洋/旁库/.obsidian/settings.json','{}')
        self.put('Science/海洋/旁库/素材.md','# 不得进入')
        self.roots()
        self.assertNotIn('Science/海洋/旁库',self.dirs)
        result=self.review(rule(self.ocean))
        self.assertIn('nested',{i['reason'] for i in result['issues']})
        self.release()
        self.assertIn('风向',self.titles())
        self.assertNotIn('不得进入',self.titles())

    def test_automatic_per_directory_narrower_rule_and_revoke(self):
        self.roots()
        self.review(rule(self.dirs['Science'],auto=True),rule(self.ocean,deep=False),
                    rule(self.maps,auto=True))
        self.release()
        self.assertEqual(self.titles(),{'潮汐','石头','海图'})
        self.put('Science/海洋/新内容.md','# 手动保留')
        self.put('Science/海洋/地图/新内容.md','# 自动上架')
        self.put('Science/山间/新内容.md','# 另一篇')
        self.put('Science/山间/石头.md','# 更新后的石头')
        self.refresh()
        self.assertEqual(self.titles(),{'潮汐','更新后的石头','海图','自动上架','另一篇'})
        old=next(b for b in self.library() if b['title']=='海图')
        self.b.post('progress',**identity(old),position=0,rev=0)
        self.remove(self.ocean['id'])
        self.refresh()
        self.b.post('book',404,**identity(old))
        self.assertIsNone(self.b.post('status')['progress'])
        self.assertEqual(self.titles(),{'更新后的石头','另一篇'})
        self.assertTrue(any(not r['include'] for r in self.state()['folders']['rules']))
        self.remove('all')
        self.assertFalse(self.state()['folders']['active'])
        self.assertFalse(self.library())
        wait(lambda:not list(self.app.folders.copies.root.iterdir()))
        self.assertTrue((self.vault/'Science/山间/新内容.md').is_file())

    def test_no_links_hidden_files_secrets_and_internal_notes(self):
        p='Science/海洋/'
        self.put(p+'.hidden.md','隐藏测试词')
        self.put(p+'配置文件.md','隐藏测试词')
        self.put(p+'秘密.md','---\nprivate: true\n---\n隐藏测试词')
        self.put(p+'工作台/内部.md','隐藏测试词')
        (self.vault/p/'link.md').symlink_to(self.vault/'Life/健康.md')
        (self.vault/p/'elsewhere').symlink_to(self.vault/'Life',target_is_directory=True)
        os.link(self.vault/'Life/健康.md',self.vault/p/'hard.md')
        os.mkfifo(self.vault/p/'pipe.md')
        self.roots()
        seen=self.review(rule(self.ocean,False))
        self.assertEqual(len(seen['items']),1)
        self.assertIn('private',{i['reason'] for i in seen['issues']})
        self.release()
        self.assertEqual(self.titles(),{'潮汐'})

    def test_sources_and_siblings_change_between_preview_and_commit(self):
        self.roots()
        self.review(rule(self.stone))
        self.release()
        self.review(rule(self.ocean))
        self.put('Science/海洋/潮汐.md','# 改写\n未获准的新正文')
        error=self.release(expected='error')
        self.assertEqual(error['error'],'stale')
        self.assertEqual(self.titles(),{'石头'})
        self.review(rule(self.ocean))
        self.put('Science/海洋/另一份.md','# 不应自动上架')
        self.release()
        self.refresh()
        self.assertNotIn('不应自动上架',self.titles())
        self.put('Science/海洋/潮汐.md','# 再次改写')
        (self.vault/'Science/海洋/例外/记录.md').unlink()
        self.refresh()
        self.assertEqual(self.titles(),{'海图'})

    def test_disabled_nested_auto_cannot_return_via_parent(self):
        self.roots()
        self.review(rule(self.ocean,auto=True),rule(self.maps,auto=False))
        self.release()
        self.put('Science/海洋/地图/候选.md','# 手动文件')
        self.put('Science/海洋/潮汐.md','# 新海岸')
        with patch.object(Vault,'read',autospec=True,side_effect=Vault.read) as spy:
            self.refresh()
            self.assertEqual([args[0][1] for args in spy.call_args_list],['Science/海洋/潮汐.md'])
        self.assertEqual(self.titles(),{'新海岸','海图','例外'})
        self.remove(self.maps['id'])
        self.refresh()
        self.assertEqual(self.titles(),{'新海岸','例外'})

    def test_inert_media_and_pdf_old_addresses_removed(self):
        f=_fixtures()
        self.put('Science/海洋/潮汐.md','# 潮汐\n正文\n![[地图/dawn.png]]\n![[../../Life/test.png]]\n后记')
        self.put('Science/海洋/地图/dawn.png',f['精选/dawn.png'])
        self.put('Science/海洋/折页.pdf',f['精选/guide.pdf'])
        self.put('Science/海洋/报告.html','<h1>报告</h1><p>科学观察</p><script>不能读到</script>')
        self.put('Science/海洋/坏.jpg',b'bad-image')
        self.roots()
        branches=[rule(self.ocean),rule(self.maps)]
        result=self.review(*branches)
        self.assertIn('format',{r['reason'] for r in result['issues']})
        chosen=next(r for r in result['items'] if r['title']=='潮汐')
        draft=self.a.admin('folders-book',id=chosen['id'],**self.job_id)['book']
        self.assertEqual(len(draft['media']),1)
        local=draft['media'][0]['url']
        self.assertTrue(self.a.request(local).startswith(b'\xff\xd8'))
        Client(self.app.admin_url).request(local,status=401)
        self.b.request(local,status=404)
        self.release()
        self.a.request(local,status=404)
        self.assertEqual(self.titles('科学观察'),{'报告'})
        self.assertEqual(self.titles('不能读到'),set())
        def book(title):
            short=next(r for r in self.library() if r['title']==title)
            return self.b.post('book',**identity(short))['book']
        article=book('潮汐')
        address=article['media'][0]['url']
        self.assertTrue(self.b.request(address).startswith(b'\xff\xd8'))
        Client(self.app.reader_url).request(address,status=401)
        pdf=book('折页')
        self.assertEqual(len(pdf['media']),2)
        for i,m in enumerate(pdf['media'],1):
            self.assertEqual(m['page'],i)
            raw=self.b.request(m['url'])
            self.assertTrue(raw.startswith(b'\xff\xd8') and b'%PDF' not in raw)
        self.remove(self.maps['id'])
        self.b.request(address,status=404)
        self.b.post('book',404,**identity(article))
        self.assertEqual(book('潮汐')['media'],[])
        self.remove('all')
        self.b.request(pdf['media'][0]['url'],status=404)

    def test_saved_progress_and_registration_fail_closed(self):
        self.roots()
        self.review(rule(self.ocean,False),rule(self.stone,auto=True))
        self.release()
        book=next(b for b in self.library() if b['title']=='潮汐')
        point=self.b.post('progress',**identity(book),position=1,rev=0)['progress']
        self.stop()
        self.put('Science/海洋/新增.md','# 手动新增')
        self.put('Science/山间/新增.md','# 自动新增')
        self.start()
        wait(lambda:bool(self.library()))
        self.assertEqual(self.titles(),{'潮汐','石头','自动新增'})
        self.assertEqual(self.b.post('status')['progress'],point)
        saved=self.registry.read_bytes()
        self.registry.write_text('{}')
        self.refresh()
        self.assertEqual(self.library(),[])
        self.b.post('book',404,**identity(book))
        self.assertIsNone(self.b.post('status')['progress'])
        self.assertTrue(self.state()['folders']['problem'])
        self.remove(self.stone['id'])
        self.assertFalse(self.library())
        self.registry.write_bytes(saved)
        self.refresh()
        self.assertEqual(self.titles(),{'潮汐'})

    def test_same_path_replacement_requires_new_selection(self):
        self.roots()
        self.review(rule(self.stone,auto=True))
        self.release()
        target=self.vault/'Science/山间'
        target.rename(self.vault/'changed')
        self.put('Science/山间/石头.md','# 未经确认的同名目录')
        self.refresh()
        self.assertFalse(self.library())
        self.assertTrue(self.state()['folders']['problem'])
        self.assertEqual(self.review(rule(self.stone),expected='error')['error'],'moved')
        self.roots()
        self.review(rule(self.stone,auto=True))
        self.release()
        self.assertEqual(self.titles(),{'未经确认的同名目录'})

    def test_revoke_during_background_export(self):
        self.roots()
        self.review(rule(self.stone,auto=True))
        self.release()
        self.put('Science/山间/新内容.md','# 撤回过程')
        ready=threading.Event()
        go=threading.Event()
        real=Copies.convert
        def slow(*args):
            ready.set()
            go.wait(3)
            return real(*args)
        with patch.object(Copies,'convert',slow):
            self.a.admin('folders-sync',revision=self.app.revision)
            try:
                self.assertTrue(ready.wait(3))
                self.remove('all')
                self.assertFalse(self.library())
            finally:
                go.set()
            wait(lambda:not self.app.folders.running)
        self.assertFalse(self.library())
        self.assertFalse(self.state()['folders']['active'])
        wait(lambda:not list(self.app.folders.copies.root.iterdir()))

    def test_ticket_expiry_admin_rotation_and_demo_isolation(self):
        self.roots()
        self.review(rule(self.stone))
        self.app.folders.job['expires']=time.time()-1
        self.a.admin('folders-publish',409,exclude=[],**self.job_id)
        self.review(rule(self.stone))
        code=self.app.issue_code()
        self.a.admin('folders-publish',401,exclude=[],**self.job_id)
        self.a.admin('login',code=code)
        self.a.admin('folders-publish',409,exclude=[],**self.job_id)
        old=self.a.admin('preview',revision=self.app.revision,selection=[choose('coast')])
        self.a.admin('publish',ticket=old['ticket'])
        before=self.app.revision
        self.roots()
        self.review(rule(self.stone))
        self.release()
        self.assertEqual(self.titles(),{'石头'})
        self.a.admin('folders-remove',409,id='all',revision=before)
        self.a.admin('preview',409,revision=self.app.revision,selection=[choose('coast')])
        self.assertEqual(self.titles(),{'石头'})


if __name__=='__main__':
    unittest.main()
