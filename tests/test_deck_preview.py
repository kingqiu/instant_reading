"""Synthetic first-open checks. No vault, browser credentials or desktop service."""
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import htmlpreview

STAGE = '<main><div id="stage"></div></main>'


def slides():
    return [
        dict(i='intro', h='新封面', l='封面导语', t='cover', g='预览组',
             rows=[['封面内容']], foot=[]),
        dict(i='test', h='标题二', l='第二页导语', t='table', g='表格组',
             rows=[['列一', '列二'], ['甲', '单元格乙']], foot=['页脚', '补充说明']),
    ]


def document(payload, main=STAGE):
    data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return (f'<!doctype html><html><body>{main}'
            f'<script type="application/json" id="data">{data}</script>'
            '<script>window.exampleRunning = true</script></body></html>').encode()


class Contents(HTMLParser):
    """Inspect real article text so a matching toolbar or CSS cannot pass."""
    def __init__(self, raw, **options):
        super().__init__()
        self.tags = []
        self.articles = []
        self.inside = False
        self.data = []
        self.feed(htmlpreview.preview(raw, lambda *_: '', **options).decode())
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == 'article':
            self.inside = True
            self.articles.append('')

    def handle_endtag(self, tag):
        if tag == 'article':
            self.inside = False

    def handle_data(self, value):
        self.data.append(value)
        if self.inside:
            self.articles[-1] += value

    def has_deck(self):
        return any(tag == 'body' and 'data-qy-deck' in attrs for tag, attrs in self.tags)


class DeckPreview(unittest.TestCase):
    def assert_static(self, view):
        self.assertNotIn('exampleRunning', ''.join(view.data))
        for tag, attrs in view.tags:
            self.assertNotIn(tag, ('script', 'iframe', 'object', 'embed', 'form'))
            self.assertFalse(any(key.startswith('on') for key in attrs), attrs)

    def test_first_open_readable_without_running_page(self):
        view = Contents(document({'slides': slides()}))
        self.assert_static(view)
        self.assertTrue(view.has_deck())
        self.assertEqual(len(view.articles), 2)
        for value in ('新封面', '封面导语', '封面内容'):
            self.assertIn(value, view.articles[0])
        for value in ('标题二', '第二页导语', '列一', '列二', '单元格乙', '页脚', '补充说明'):
            self.assertIn(value, view.articles[1])

    def test_text_mode_and_search_hit(self):
        raw = document({'slides': slides()})
        text = htmlpreview.plain_text(raw)
        view = Contents(raw, text_only=True, hit='单元格乙')
        self.assert_static(view)
        for value in ('新封面', '封面导语', '标题二', '单元格乙'):
            self.assertIn(value, text)
            self.assertIn(value, ''.join(view.data))
        self.assertTrue(any(tag == 'mark' and a.get('id') == 'match' for tag, a in view.tags))
        self.assertNotIn('exampleRunning', text)

    def test_text_fields_are_escaped(self):
        items = slides()
        items[0]['h'] = 'A & B <em>文字</em>'
        items[1]['rows'][1][1] = '<img src="x" onerror="example()">'
        raw = document({'slides': items})
        for plain in (False, True):
            with self.subTest(plain=plain):
                view = Contents(raw, text_only=plain)
                self.assert_static(view)
                text = ''.join(view.data)
                self.assertIn(items[0]['h'], text)
                self.assertIn(items[1]['rows'][1][1], text)

    def test_ordinary_html_preserved(self):
        main = '<main><h1>普通文章</h1><p>保留这段正文</p></main>'
        for payload in ({'count': 42}, {'slides': slides()}):
            raw = document(payload, main)
            view = Contents(raw)
            self.assert_static(view)
            self.assertFalse(view.has_deck())
            for text in (''.join(view.data), htmlpreview.plain_text(raw)):
                self.assertIn('保留这段正文', text)
                self.assertNotIn('新封面', text)

    def test_existing_stage_contents_take_precedence(self):
        raw = document({'slides': slides()}, '<div id="stage">原有正文</div>')
        view = Contents(raw)
        self.assertFalse(view.has_deck())
        self.assertIn('原有正文', ''.join(view.data))
        self.assertEqual('原有正文', htmlpreview.plain_text(raw))

    def test_broken_data_explains_how_to_read(self):
        view = Contents(document('{"slides": ['))
        self.assert_static(view)
        self.assertFalse(view.has_deck())
        self.assertIn('交互阅读', ''.join(view.data))

    def test_unexpected_types_do_not_break_preview(self):
        for payload in ([], {'slides': None}, {'slides': [None]}, {'slides': [{}]},
                        {'slides': [dict(slides()[0], rows=[None], h={}, foot=42)]}):
            with self.subTest(payload=payload):
                raw = document(payload)
                self.assert_static(Contents(raw))
                self.assertIsInstance(htmlpreview.plain_text(raw), str)


if __name__ == '__main__':
    unittest.main()
