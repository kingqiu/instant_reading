"""Offline visibility regression tests. No service or personal vault needed."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Index, zone, label, extract
from retrieval import describe, find, fold, group


class SearchVisibility(unittest.TestCase):
    def setUp(self):
        self.docs = {}
        self.paths = {}
        self.hidden = set()
        self.index = SimpleNamespace(data=(self.docs, self.paths), full={}, fields={}, groups={},
                                     status=lambda: {}, public=Index.public)

    def add(self, path, title='', body='', hidden=False):
        # Insert newest first, like Index.scan.
        title = title or label(path)
        kind = 'image' if path.endswith('.png') else path.split('.')[-1]
        self.docs[path] = dict(path=path, kind=kind, time=10000-len(self.docs), title=title,
                               zone=zone(path), size=len(body), key=fold(title+' '+path))
        self.paths[fold(path)] = path
        self.index.groups[path] = group(path)
        if kind == 'md':
            self.index.fields[path] = describe(path, body)
        if kind in ('md', 'html'):
            self.index.full[path] = extract(body).encode()
        if hidden:
            self.hidden.add(path)
        return path

    def search(self, q='', **args):
        return find(self.index, dict(q=q, **args), self.hidden)

    def heads(self, *args, **kwargs):
        return [x['path'] for x in self.search(*args, **kwargs)['items']]

    def test_browse_before_grouping_order_and_first_page(self):
        root = 'Learning/web/articles/demo/'
        hidden = self.add(root+'index.md', '来源索引', hidden=True)
        newest = self.add('Work/demo.md')
        article = self.add(root+'article.md')
        translation = self.add(root+'article.zh-CN.html')
        for empty in ('', '  ', '\t\u3000', '""', '"   "'):
            self.assertEqual(self.heads(empty, limit=1), [newest])
            result = self.search(empty, onlyHidden=True, reveal=hidden)
            self.assertEqual((result['total'], result['hiddenCount']), (2, 0))
            self.assertEqual(result['items'][1]['path'], article)
            self.assertEqual([v['path'] for v in result['items'][1]['versions']], [translation])
        self.assertEqual(self.heads(area='网页收藏', kind='md', files=True), [article])
        self.assertEqual(self.heads(files=True), [newest, article, translation])
        self.assertEqual(find(self.index, {'files': True})['total'], 4)

    def test_mixed_group_and_narrowed_representative(self):
        root = 'Learning/web/articles/demo/'
        index = self.add(root+'index.md', '来源索引｜Gemini', hidden=True)
        transcript = self.add(root+'transcript.md', 'Gemini 逐字稿', hidden=True)
        article = self.add(root+'article.md', '主文', '这篇文章讲 Gemini')
        result = self.search('Gemini')
        self.assertEqual((result['total'], result['hiddenCount']), (1, 1))
        row = result['items'][0]
        self.assertEqual(row['path'], article)
        self.assertFalse(row.get('hidden'))
        self.assertEqual({v['path'] for v in row['versions'] if v['hidden']}, {index, transcript})
        self.assertEqual(self.heads('Gemini', onlyHidden=True, reveal=article), [index])
        self.assertEqual(self.heads('Gemini', onlyHidden=True, files=True), [index, transcript])
        self.assertEqual(self.search('Gemini', files=True)['hiddenCount'], 2)
        self.assertEqual(self.search('主文')['hiddenCount'], 0)

    def test_explicit_intent_and_order_overrides(self):
        aux = self.add('Learning/podcasts/demo/index.md', 'A 来源索引｜Gemini', hidden=True)
        main = self.add('Work/demo.md', 'Z Gemini 来源索引', 'A 来源索引｜Gemini index.md')
        self.assertEqual(self.heads('Gemini'), [main, aux])
        self.assertEqual(self.heads('Gemini', order='name'), [aux, main])
        for query in ('来源索引', '来源索引 gemini', '"A 来源索引｜Gemini"', 'INDEX.MD'):
            self.assertEqual(self.heads(query), [aux, main])
            self.assertEqual(self.heads(query, order='old'), [main, aux])
        for role in ('来源清单', '每日智能报告', '睡眠趋势'):
            self.add('Work/'+role+'.md', role)
            path = self.add('Life/'+role+'.md', '2026-12-16 '+role, hidden=True)
            self.assertEqual(self.heads(role)[0], path)
        title = '第 1 期 "Gemini" 文章的出处'
        exact = self.add('Life/exact.md', title, hidden=True)
        self.add('Work/reference.md', '引用'+title)
        self.assertEqual(self.heads(title)[0], exact)

    def test_full_count_and_fallback_with_filters(self):
        for i in range(43):
            self.add(f'Work/{i}.md', 'Gemini '+str(i))
        aux = self.add('Life/log.md', '日志', 'gemini onlyhere', hidden=True)
        result = self.search('gemini')
        self.assertEqual((result['total'], len(result['items']), result['hiddenCount']), (44, 30, 1))
        self.assertEqual(len(self.heads('gemini', reveal=aux)), 44)
        self.assertEqual(self.heads('gemini', onlyHidden=True), [aux])
        self.assertEqual(self.heads('onlyhere'), [aux])
        self.assertTrue(self.search('onlyhere')['items'][0]['hidden'])
        for args in (dict(area='工作与创作'), dict(names=True)):
            result = self.search('gemini', onlyHidden=True, **args)
            self.assertEqual((result['hiddenCount'], result['total']), (0, 43))
        self.assertEqual(self.search('gemini', kind='html', onlyHidden=True)['total'], 0)
        self.assertEqual(self.heads('gemini', channel='body'), [aux])

    def test_saved_lists_and_note_links(self):
        src = self.add('Work/article.md', '书摘', '原文')
        note = self.add('Learning/reading-notes/2026/12/summary.md', '阅读记录',
                        '---\ntype: reading-note\nsource_vault_path: '+src+
                        '\n---\n### ann_example\n> 原文\n我的想法：再读\n', hidden=True)
        self.assertEqual(self.heads(), [src])
        self.assertEqual(self.heads(saved=[note, src]), [note, src])
        self.assertEqual(self.heads(saved=[]), [])
        self.assertEqual(self.heads(saved=[note], q='原文', onlyHidden=True), [note])
        self.assertEqual(self.heads('原文'), [src])
        result = self.search('再读', channel='idea', onlyHidden=True)
        self.assertEqual(result['hiddenCount'], 1)
        row = result['items'][0]
        self.assertEqual((row['path'], row['origin'], row['anchor']), (note, src, 'ann_example'))
        self.hidden = {src}
        self.assertEqual(self.heads(), [note])
        self.assertEqual(self.heads('原文', onlyHidden=True), [src])

    def test_album_visibility_and_target(self):
        root = 'Learning/research/demo/cards/'
        first = self.add(root+'01_论文精读.png', hidden=True)
        second = self.add(root+'02_论文精读.png')
        third = self.add(root+'03_论文精读.png')
        row = self.search(albums=True)['items'][0]
        self.assertEqual(row['path'], second)
        self.assertEqual([x['path'] for x in row['album']], [second, third])
        result = self.search('论文精读', albums=True, onlyHidden=True)
        self.assertEqual((result['total'], result['hiddenCount']), (1, 1))
        row = result['items'][0]
        self.assertEqual((row['path'], row['hidden']), (first, True))
        self.assertEqual([x['path'] for x in row['album'] if x.get('hidden')], [first])
        self.assertEqual(self.heads('论文精读', albums=True), [second])
        self.hidden.add(second)
        self.assertNotIn('album', self.search(albums=True)['items'][0])
        self.assertEqual(self.search('论文精读', albums=True)['hiddenCount'], 1)
        self.assertEqual(self.search('论文精读', files=True)['hiddenCount'], 2)
        self.hidden.add(third)
        self.assertEqual(self.heads(albums=True), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
