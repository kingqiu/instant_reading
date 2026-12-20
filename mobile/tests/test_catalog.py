"""只在 4B 工作目录中生成一次性虚拟资料。测试不发现真实笔记库。"""
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

MOBILE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOBILE))
from catalog import Catalog
from transport import WORK


def select(key, *options):
    return {"id": key, "options": list(options)}


ALL = [select("coast", "highlight", "thought"), select("coast-en"), select("sky"),
       select("gallery", "dawn", "noon", "dusk"), select("guide")]


def snapshot(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).digest()
            for p in root.rglob("*") if p.is_file()}


class CatalogTests(unittest.TestCase):
    def setUp(self):
        WORK.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "source"
        self.root.mkdir()
        self.catalog = Catalog(self.root)
        self.sample = self.root / "精选"

    def test_empty_by_default_and_no_reuse_of_existing_directory(self):
        before = snapshot(self.root)
        with self.assertRaises(ValueError):
            Catalog(self.root)
        self.assertEqual(self.catalog.preview([]), ([], {}))
        items = self.catalog.items([])
        self.assertEqual([i["id"] for i in items], [i["id"] for i in ALL])
        self.assertFalse(any(i["selected"] for i in items))
        self.assertFalse(any(o["selected"] for i in items for o in i["options"]))
        self.assertEqual(before, snapshot(self.root))

    def test_export_omits_private_sources_and_never_changes_files(self):
        (self.sample / "新增.md").write_text("新增的樱桃", encoding="utf-8")
        before = snapshot(self.root)
        self.assertIsNone(self.catalog.verify(ALL))
        books, media = self.catalog.preview(ALL)
        self.assertEqual([b["id"] for b in books], [i["id"] for i in ALL])
        self.assertEqual([b["count"] for b in books], [15, 15, 6, 3, 2])
        self.assertEqual(len(media), 6)  # Three gallery images, the PDF and both rendered pages.
        public = json.dumps([books, self.catalog.items(ALL)], ensure_ascii=False).encode()
        public += b"".join(data for _, data in media.values())
        for term in ("铜铃日记", "山鸢的秘密", "灰兔草稿", "橡木清单", "红陶底片", "烛台暗号", "新增的樱桃",
                     "example.invalid", "<script", "<img", "<style", "https://", "coast.md", str(self.root)):
            self.assertNotIn(term.encode(), public)
        self.assertIn("北极星".encode(), public)
        self.assertIn("退潮线".encode(), public)
        self.assertIn(b"intertidal", public)
        self.assertEqual(before, snapshot(self.root))

    def test_translation_highlight_and_thought_independent(self):
        versions = set()
        for options in ([], ["highlight"], ["thought"], ["highlight", "thought"]):
            selection = [select("coast", *options)]
            (book,), media = self.catalog.preview(selection)
            self.assertEqual(book["id"], "coast")
            self.assertNotIn("intertidal", json.dumps(book))
            self.assertFalse(media)
            self.assertEqual([m["index"] for m in book["marks"]],
                             [i for k, i in (("highlight", 1), ("thought", 4)) if k in options])
            for mark in book["marks"]:
                self.assertIn(mark["quote"], book["blocks"][mark["index"]]["text"])
                self.assertLessEqual(set(mark), {"index", "quote", "note"})
            self.assertEqual("蓝色书签" in json.dumps(book, ensure_ascii=False), "thought" in options)
            self.assertEqual(self.catalog.preview([select("coast", *reversed(options))]), ([book], {}))
            versions.add(book["version"])
        self.assertEqual(len(versions), 4)

    def test_authorized_gallery_has_only_selected_images_in_order(self):
        (book,), media = self.catalog.preview([select("gallery", "dusk", "noon")])
        self.assertEqual([pic["caption"] for pic in book["media"]], ["正午", "暮色"])
        self.assertEqual(book["cover"], book["media"][0]["url"])
        self.assertNotIn("晨雾", json.dumps(book, ensure_ascii=False))
        self.assertEqual(book["count"], len(media))
        self.assertEqual(set("/media/" + k for k in media), {p["url"] for p in book["media"]})
        for typ, data in media.values():
            self.assertEqual(typ, "image/png")
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            pos, tags = 8, []
            while pos < len(data):
                size, tag = struct.unpack_from(">I4s", data, pos)
                chunk = data[pos + 8:pos + 8 + size]
                crc, = struct.unpack_from(">I", data, pos + 8 + size)
                self.assertEqual(zlib.crc32(tag + chunk), crc)
                if tag == b"IDAT":
                    self.assertEqual(len(zlib.decompress(chunk)), 600 * (1 + 3 * 800))
                tags.append(tag)
                pos += 12 + size
            self.assertEqual(tags, [b"IHDR", b"IDAT", b"IEND"])

    def test_pdf_is_fixed_two_page_sample(self):
        (book,), media = self.catalog.preview([select("guide")])
        self.assertEqual(len(media), 3)
        pages = book["media"][1:]
        self.assertEqual([m["page"] for m in pages],[1,2])
        self.assertNotEqual(pages[0]["url"],pages[1]["url"])
        for m in pages:
            mime,png = media[m["url"].removeprefix("/media/")]
            self.assertEqual(mime,"image/png")
            self.assertTrue(png.startswith(b"\x89PNG"))
            self.assertEqual(struct.unpack(">II",png[16:24]),(1200,1650))
        typ, pdf = media[book["media"][0]["url"].removeprefix("/media/")]
        self.assertEqual(typ, "application/pdf")
        self.assertEqual(pdf.count(b"/Type /Page "), book["count"])
        for term in (b"/URI", b"/JavaScript", b"/OpenAction", b"/EmbeddedFile", b"/Metadata"):
            self.assertNotIn(term, pdf)
        xref = int(pdf.split(b"startxref\n")[1].splitlines()[0])
        self.assertEqual(pdf[xref:xref + 4], b"xref")
        for n, line in enumerate(pdf[xref:].splitlines()[3:10], 1):
            self.assertTrue(pdf[int(line[:10]):].startswith(f"{n} 0 obj\n".encode()))

    def test_closed_input_schema(self):
        for invalid in (None, {}, ["coast"], [{"id": "coast"}], [dict(select("coast"), path="x")],
                        [select("coast"), select("coast")], [select("../coast.md")], [select(1)],
                        [select("gallery")], [select("gallery", "noon", "noon")],
                        [select("coast", "coast-en")], [select("sky", {})], [select("coast", ["thought"])],
                        [select("coast", "灰兔草稿.md")], [{"id": "coast", "options": "highlight"}]):
            with self.subTest(value=invalid):
                for function in (self.catalog.preview, self.catalog.verify, self.catalog.items):
                    with self.assertRaises(ValueError):
                        function(invalid)

    def test_partial_sync_and_same_size_changes_refuse_entire_export(self):
        dawn = self.sample / "dawn.png"
        data = dawn.read_bytes()
        for changed in (data[:-20], data[:-1] + b"\x00"):
            dawn.write_bytes(changed)
            for function in (self.catalog.preview, self.catalog.verify):
                with self.assertRaises(ValueError):
                    function(ALL)
            self.assertIsNone(self.catalog.verify([select("gallery", "noon")]))
        (self.sample / "thought.json").unlink()
        with self.assertRaises(ValueError):
            self.catalog.preview([select("coast", "thought")])
        self.catalog.verify([select("coast", "highlight")])

    def test_links_and_directory_substitution_fail_even_for_identical_bytes(self):
        file = self.sample / "coast.md"
        copy = self.root / "same.md"
        file.rename(copy)
        file.symlink_to(copy)
        with self.assertRaises(ValueError):
            self.catalog.verify(ALL)
        file.unlink()
        os.link(copy, file)
        with self.assertRaises(ValueError):
            self.catalog.preview(ALL)
        copy.unlink()
        self.catalog.verify(ALL)
        original = self.root / "old"
        self.sample.rename(original)
        self.sample.symlink_to(original, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.catalog.verify(ALL)
        self.sample.unlink()
        original.rename(self.sample)
        relocated = self.root.parent / "moved"
        self.root.rename(relocated)
        self.root.symlink_to(relocated, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.catalog.preview(ALL)
