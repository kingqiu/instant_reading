"""Exercise only synthetic index entries and temporary settings."""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import StoreError
from visibility import Visibility


DAY = 'Life/memory/2026-12-15.md'
REPORT = 'Life/memory/reports/report_2026-12-15.md'
TREND = 'Life/memory/sleep_trend.md'
SOURCE = 'Learning/podcasts/episode/index.md'
ARTICLE = 'Learning/podcasts/episode/article.md'
LOG = 'logs/sync_2026-12-15.md'
NEXT = 'logs/sync_2026-12-16.md'


class Rules(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'preferences' / 'a.json'
        self.v = Visibility(self.file)
        self.docs = {}
        self.add({
            DAY: '2026-12-15', REPORT: '📊 2026-12-15 每日智能报告', TREND: '睡眠趋势（Apple Watch 截图自动汇总）',
            SOURCE: '来源索引｜Gemini', ARTICLE: 'Gemini 的后训练',
            LOG: '文件同步简报 15', NEXT: '文件同步简报 16',
        })

    def add(self, titles):
        self.docs.update({p: dict(title=t) for p, t in titles.items()})

    def call(self, op, **kwargs):
        if op != 'list':
            kwargs.setdefault('revision', self.v.snapshot(self.docs)[1])
        return self.v.handle(self.docs, dict(op=op, **kwargs))

    def hidden(self):
        paths, _, warning = self.v.snapshot(self.docs)
        self.assertFalse(warning)
        return paths

    def test_confined_defaults_and_live_titles(self):
        self.add({
            TREND: 'sleep trend',  # The initial index has only a file label until its title is ready.
            'Life/memory/2026-12-16.md': '2026-12-16 旅途',
            'Life/memory/2026-12-17.md': '2026-12-15',
            'Life/memory/2026-02-29.md': '2026-02-29',
            'Life/memory/album/2026-12-15.md': '2026-12-15',
            'Life/memory/reports/report_2026-12-16.md': '另一份报告',
            'Life/memory/reports/report_2026-12-17_summary.md': '每日智能报告',
            'Life/memory/trips/index.md': '索引',
            'Learning/podcasts/another/index.md': '来源索引｜另一篇',
            'Learning/podcasts/third/index.md': '某篇文章',
            'Learning/podcasts/third/article.md': '正文',
            'Learning/reading-notes/2026-12-15.md': '2026-12-15',
            'other/sleep_trend.md': '睡眠趋势',
        })
        self.assertEqual(self.hidden(), {DAY, REPORT, TREND, SOURCE})
        self.assertFalse(self.file.parent.exists())
        self.docs[DAY]['title'] = '2026-12-15 重要记录'
        self.docs[SOURCE]['title'] = '来源清单｜Gemini'
        self.assertEqual(self.hidden(), {REPORT, TREND, SOURCE})
        del self.docs[ARTICLE]
        self.assertEqual(self.hidden(), {REPORT, TREND})

    def test_exception_undo_and_isolation(self):
        updated = self.call('set', path=DAY, value='show')
        self.assertNotIn(DAY, self.hidden())
        self.assertEqual(self.file.stat().st_mode & 0o077, 0)
        self.v = Visibility(self.file)
        self.assertEqual(updated, self.call('list'))
        self.assertIn(DAY, Visibility(self.file.with_name('b.json')).snapshot(self.docs)[0])
        self.call('set', path=DAY, value='')
        self.assertIn(DAY, self.hidden())
        self.call('set', path=ARTICLE, value='hide')
        self.assertIn(ARTICLE, self.hidden())
        del self.docs[ARTICLE]
        self.assertNotIn(ARTICLE, self.hidden())
        self.assertNotIn(ARTICLE, self.call('set', path=ARTICLE, value='')['overrides'])

    def test_confirm_preview_and_apply_future_files(self):
        self.add({'logs/sub/sync_2026-12-14.md': '', 'logs/sync_2026-12-18.html': '',
                  'logs/sync_2026-12-18_专题.md': '', 'logs/sync_2026-02-31.md': ''})
        self.call('set', path=LOG, value='hide')
        before = self.file.read_bytes()
        pre = self.call('preview', path=LOG)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(pre['paths'], [LOG, NEXT])
        self.assertNotIn(NEXT, self.hidden())
        data = self.call('apply', path=LOG, previewToken=pre['previewToken'])
        rule = data['rules'][-1]
        self.assertFalse(rule['builtin'])
        self.assertEqual(rule['paths'], pre['paths'])
        self.assertIn(NEXT, self.hidden())
        self.v = Visibility(self.file)
        future = 'logs/sync_2026-12-17.md'
        self.add({future: '文件同步简报 17'})
        self.assertIn(future, self.hidden())
        self.call('set', path=future, value='show')
        self.assertNotIn(future, self.hidden())
        self.call('toggle', id=rule['id'], enabled=False)
        self.assertNotIn(NEXT, self.hidden())
        self.assertIn(LOG, self.hidden())
        updated = self.call('apply', path=LOG, previewToken=self.call('preview', path=LOG)['previewToken'])
        self.assertEqual(len(updated['rules']), len(data['rules']))
        self.assertIn(NEXT, self.hidden())
        self.assertNotIn(future, self.hidden())

    def test_no_automatic_broadening_or_weak_suggestions(self):
        self.add({'abc/1.md': '', 'abc/2.md': '', 'abc/2026-12-15.md': '日记',
                  'abc/2026-12-16.md': '游记', 'abc/a/index.md': '目录', 'abc/b/index.md': '目录'})
        for path in ['abc/1.md', 'abc/2026-12-16.md', 'abc/a/index.md', DAY, REPORT]:
            with self.subTest(path=path):
                self.assertIn('unavailable', self.call('preview', path=path))
        self.assertFalse(self.file.exists())

    def test_same_parent_source_sidecars(self):
        first, second = 'notes/a/index.md', 'notes/b/index.md'
        self.add({first: '来源清单｜A', 'notes/a/article.md': 'A', second: '来源索引｜B', 'notes/b/article.md': 'B',
                  'notes/c/index.md': '目录', 'notes/c/article.md': 'C', 'notes/d/index.md': '来源索引｜D',
                  'notes/sub/e/index.md': '来源索引｜E', 'notes/sub/e/article.md': 'E'})
        pre = self.call('preview', path=first)
        self.assertEqual(pre['paths'], [first, second])
        self.call('apply', path=first, previewToken=pre['previewToken'])
        self.assertIn(second, self.hidden())
        del self.docs['notes/b/article.md']
        self.assertNotIn(second, self.hidden())

    def test_overlap_and_independent_exceptions(self):
        other = 'Life/memory/reports/report_2026-12-16.md'
        self.add({other: '其他报告'})
        pre = self.call('preview', path=other)
        new = self.call('apply', path=other, previewToken=pre['previewToken'])
        self.assertEqual(sum(REPORT in r['paths'] for r in new['rules']), 2)
        self.call('toggle', id='report', enabled=False)
        self.assertIn(REPORT, self.hidden())
        self.call('toggle', id=new['rules'][-1]['id'], enabled=False)
        self.assertNotIn(REPORT, self.hidden())
        self.call('toggle', id='report', enabled=True)
        self.assertIn(REPORT, self.hidden())

    def test_preview_requires_same_rule_target_members_and_revision(self):
        pre = self.call('preview', path=LOG)
        for params in [{}, {'previewToken': 'stale'}, {'path': NEXT, 'previewToken': pre['previewToken']}]:
            with self.assertRaises(StoreError):
                self.call('apply', **dict({'path': LOG}, **params))
        self.add({'logs/sync_2026-12-17.md': ''})
        with self.assertRaises(StoreError):
            self.call('apply', path=LOG, previewToken=pre['previewToken'])
        self.assertFalse(self.file.exists())
        pre = self.call('preview', path=LOG)
        self.call('set', path=NEXT, value='show')
        with self.assertRaises(StoreError):
            self.call('apply', path=LOG, previewToken=pre['previewToken'])

    def test_read_error_keeps_existing_bytes_and_fails_open(self):
        self.call('set', path=LOG, value='hide')
        initial = json.loads(self.file.read_bytes())
        bad = [b'', b'{', b'\xff', b'{"version":1,' + self.file.read_bytes()[1:]]
        for delta in ({'version': 2}, {'version': True}, {'disabled': ['missing']},
                      {'overrides': {'../personal': 'hide'}}, {'examples': ['arbitrary.md']}, {'more': True}):
            bad.append(json.dumps(dict(initial, **delta)).encode())
        for data in bad:
            self.file.write_bytes(data)
            paths, _, warning = self.v.snapshot(self.docs)
            self.assertTrue(warning)
            self.assertFalse(paths)
            self.assertTrue(self.call('list')['warning'])
            with self.assertRaises(StoreError):
                self.call('set', path=LOG, value='hide')
            self.assertEqual(self.file.read_bytes(), data)

    def test_reject_invalid_and_failed_writes(self):
        for args in [dict(op='set', path='../malformed', value='hide'), dict(op='set', path=LOG, value=None),
                     dict(op='toggle', id='date', enabled='false'), dict(op='toggle', id='unknown', enabled=True)]:
            with self.assertRaises(StoreError):
                self.call(**args)
        self.assertFalse(self.file.exists())
        self.call('set', path=LOG, value='hide')
        before = self.file.read_bytes()
        with patch('visibility.os.replace', side_effect=OSError):
            with self.assertRaises(StoreError):
                self.call('set', path=NEXT, value='hide')
        self.assertEqual(before, self.file.read_bytes())
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])

    def test_redirected_preference_folder_never_written(self):
        vault = self.file.parent.parent / 'sample-vault'
        vault.mkdir()
        self.file.parent.symlink_to(vault, target_is_directory=True)
        self.assertTrue(self.v.snapshot(self.docs)[2])
        with self.assertRaises(StoreError):
            self.call('set', path=LOG, value='hide')
        self.assertFalse(list(vault.iterdir()))

    def test_concurrent_edits_cannot_clobber(self):
        revision = self.call('list')['revision']
        def write(path):
            try:
                Visibility(self.file).handle(self.docs, dict(op='set', revision=revision, path=path, value='hide'))
                return 200
            except StoreError as e:
                return e.status
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(write, [LOG, NEXT])), [200, 409])
        self.assertEqual(len(self.hidden() & {LOG, NEXT}), 1)


if __name__ == '__main__':
    main()
