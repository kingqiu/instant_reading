"""4B 专用虚拟库。可信端只创建和校验固定样本，不发现或导入用户目录。

格式转换只适用于下面生成且校验过的固定样本，不能作为任意用户文件的清理器。
"""
from __future__ import annotations

import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import random
import stat
import struct
from typing import NamedTuple
import zlib

from leaflet import render_pages


class Item(NamedTuple):
    id: str
    title: str
    kind: str
    label: str
    file: str
    options: tuple = ()  # (id, label, file)


ITEMS = (
    Item("coast", "潮间带的一天", "md", "Markdown · 中文", "coast.md", (
        ("highlight", "已有划线", "highlight.json"), ("thought", "个人想法", "thought.json"))),
    Item("coast-en", "A Day on the Shore", "md", "Markdown · 英译", "coast-en.md"),
    Item("sky", "夜空观测手记", "html", "HTML · 纯文字", "sky.html"),
    Item("gallery", "海岸色谱", "gallery", "图集", "", (
        ("dawn", "晨雾", "dawn.png"), ("noon", "正午", "noon.png"), ("dusk", "暮色", "dusk.png"))),
    Item("guide", "观潮折页", "pdf", "PDF", "guide.pdf"),
)

_COAST = """---
草稿号: 烛台暗号
---
# 潮间带的一天

## 六点，沿着沙滩走

退潮线是一条每天重画两次的路。今天它绕过码头，穿过一小片海菜，在木栈桥下忽然消失。

我在沙滩上捡起一截枯枝，沿着湿沙和干沙之间的边界画了一笔。走出十几步回头，它已经被一阵细浪擦去了一半。

## 八点，第一座小岛

海水退下去，石头的影子先浮了上来。再过十分钟，刚才还和海面齐平的那块礁石，已经高出水面一只手掌。

礁石的凹处留着几汪小水。近处有寄居蟹拖着螺壳缓慢地走，远处有几只小鸟在水边跑跑停停。每次鸟停下，我也跟着停下来。

## 十一点，水洼里的天

午前的云散开了。蹲下去看石缝，能看见头顶一小块完整的天。我换了个方向，才发现水下还有一只半透明的小虾。

它在绿藻的阴影里待了很久。风一吹，天上的云和水底的虾一起动了起来。

## 午后，折回木桥

午饭后再去看，水洼之间已经通了。细细的水流把浮在水面的泡沫带向同一个出口。那只寄居蟹还守在原来的石头边。

我沿着来时的路折回木桥，在本子上补了一幅地图。图上只留了栈桥、礁石和一条虚线，标记早晨海水停过的位置。

## 傍晚，潮水盖住脚印

木桥下的影子越拉越长。今天写下的时间都画在地图旁边，明天再来，就能看出同一段海岸在哪些时刻有了变化。

离开前我合上本子，又望了一次沙滩。脚印已经不见了，海面上有一行小鸟经过。

![[红陶底片.png]]"""

_TRANSLATION = """# A Day on the Shore

## Along the waterline

The intertidal zone is a path redrawn twice a day. This morning it winds past the pier, skirts a patch of seaweed and disappears under the wooden walkway.

I trace the edge of the damp sand with a twig. A dozen steps on, I turn around. A small wave has already erased half my line.

## The first island

As the water recedes, the shadows of the rocks appear first. Ten minutes later the low reef stands a hand above the water.

There are tiny pools in its hollows. A hermit crab trails its shell through one of them. At the water's edge a few shorebirds run and pause. Each time they stop, I stop too.

## A pool of sky

By noon the clouds have parted. I crouch beside a crevice and see a whole patch of sky. From another angle I can make out a nearly transparent shrimp under the surface.

It waits in the shade of the green weeds. A breeze stirs both the clouds in the sky and the shrimp in the pool.

## Back to the pier

After lunch the pools are connected. Threads of water carry the foam towards a single opening. The hermit crab is still beside the same rock.

I walk back and draw a map in my notebook. There is just the pier, a rock and a dotted line where the sea paused this morning.

## The tide covers the tracks

The shadows under the pier grow longer. I mark the times in the margin, ready to compare them with tomorrow's shore.

I close the notebook and look back. The footprints have vanished. A line of birds crosses the water."""

_SKY = """<!doctype html><html><head><title>夜空观测手记</title>
<style>body {background:url("https://example.invalid/红陶底片")}</style>
<script>const secret = "烛台暗号";</script></head>
<body><h2>先找北方</h2>
<p>在小镇的旧灯塔旁，我抬头找到了北极星。朋友把三脚架支在一段矮墙上，我们约好每隔半小时在同一张纸上标一次星星的位置。</p>
<img src="红陶底片.png" alt="红陶底片">
<p>第一笔落在屋顶上方。第二笔略偏西。到了第三笔，纸上的点已经连成一小段弧线。</p>
<h2>海面上的另一片天</h2>
<p>星星在纸上走得很慢，倒映在海上的灯却一刻也不停。远处有一条渔船返航，我顺手把那条光带也画了下来。</p>
<p>回到屋里，我给两张图分别写上日期。下次有风的晚上，还想在这里画一张。</p>
<a href="https://example.invalid/灰兔草稿">灰兔草稿</a></body></html>"""


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def _seascape(index):
    """画三张虚拟海报和一张排除样本，在源文件里刻意留下不应导出的元数据。"""
    palettes = (
        ("97c5ca fce3ba fff7d2 5d959c 164b60 82a3a0 486d73 214456", 220, 225),
        ("50acda caeee8 fffbd5 43b7b0 04547c 579a9a 167675 07495f", 555, 122),
        ("565792 ff9866 ffd37d b25e72 322f60 8d5771 573f62 282344", 435, 246),
        ("9d5360 fbba8a f9d98c 9a4428 622327 983937 7e312b 401c24", 520, 201),
    )
    colors, sun_x, sun_y = palettes[index]
    top, haze, sun, sea, deep, far, mid, near = [bytes.fromhex(c) for c in colors.split()]
    rng = random.Random(index)
    width, height, horizon, radius = 800, 600, 303, 62
    pixels = bytearray()

    def blend(a, b, t):
        return bytes(round(x * (1 - t) + y * t) for x, y in zip(a, b))

    for y in range(height):
        sky = y < horizon
        color = blend(top, haze, y / horizon) if sky else blend(sea, deep, (y - horizon) / (height - horizon))
        row = bytearray(color * width)
        if abs(y - sun_y) < radius:
            r = round(math.sqrt(radius ** 2 - (y - sun_y) ** 2))
            row[3 * (sun_x - r):3 * (sun_x + r)] = sun * (2 * r)
        if not sky:
            for _ in range(10):
                x, size = rng.randrange(width - 34), rng.randrange(6, 34)
                t = rng.uniform(.42, .87) if abs(x - sun_x) < 48 + (y - horizon) / 5 else .1
                row[x * 3:(x + size) * 3] = blend(color, sun, t) * size
        pixels.extend(b"\x00" + row)
    # 岛屿与岬角的剪影
    for origin, base, span, rise, color in (
        (810, 310, 390, 100, far), (-10, 331, 325, 148, mid),
        (-20, 622, 640, 154, near), (830, 614, 420, 229, near),
    ):
        for x in range(width):
            d = abs(x - origin) / span
            if d >= 1:
                continue
            peak = rise * (1 - d) * (1 + .19 * math.sin(11 * d + index) + .04 * math.sin(42 * d))
            for y in range(round(base - peak), min(base, height)):
                p = y * (1 + width * 3) + 1 + 3 * x
                pixels[p:p + 3] = color
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) +
            _chunk(b"iTXt", b"Comment\0\0\0\0\0" + "烛台暗号".encode()) +
            _chunk(b"IDAT", zlib.compress(pixels)) + _chunk(b"IEND", b""))


def _strip_image_metadata(src):
    result = bytearray(src[:8])
    pos = 8
    while pos < len(src):
        end = pos + 12 + struct.unpack_from(">I", src, pos)[0]
        if src[pos + 4:pos + 8] in (b"IHDR", b"IDAT", b"IEND"):
            result.extend(src[pos:end])
        pos = end
    return bytes(result)


def _leaflet():
    """两页固定的文字与矢量图。无注释、脚本、附件、路径和外部引用。"""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R 6 0 R] /Count 2 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, (title, note, water) in enumerate([
        ("Low tide", "Separate pools appear between the rocks.", 244),
        ("High tide", "The sea reaches the steps of the pier.", 340),
    ]):
        drawing = f""".98 .97 .92 rg 0 0 400 550 re f
.08 .32 .27 rg BT /F 10 Tf 32 510 Td (COAST   /   FIELD NOTES                                     0{i+1}    /    02) Tj ET
BT /F 40 Tf 30 441 Td ({title}) Tj ET
.77 .87 .86 rg 32 110 336 298 re f
.98 .64 .32 rg 253 370 m 253 407 309 407 309 370 c 309 333 253 333 253 370 c f
.09 .29 .27 rg 32 358 m 160 303 l 200 219 l 285 252 l 368 228 l 368 110 l 32 110 l f
.13 .56 .57 rg 32 {water} m 368 {water} l 368 110 l 32 110 l f
.98 .97 .93 RG 2 w 32 {water} m 368 {water} l S
BT .08 .32 .27 rg /F 13 Tf 32 69 Td ({note}) Tj ET
""".encode("ascii")
        objects.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 550] "
                        f"/Resources << /Font << /F 3 0 R >> >> /Contents {5 + i*2} 0 R >>").encode())
        objects.append(f"<< /Length {len(drawing)} >>\nstream\n".encode() + drawing + b"endstream")
    pdf = bytearray(b"%PDF-1.4\n")
    index = ["0000000000 65535 f "]
    for number, obj in enumerate(objects, 1):
        index.append(f"{len(pdf):010} 00000 n ")
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    offset = len(pdf)
    pdf.extend(f"xref\n0 {len(index)}\n".encode() + "\n".join(index).encode())
    pdf.extend(f"\ntrailer\n<< /Root 1 0 R /Size {len(index)} >>\nstartxref\n{offset}\n%%EOF\n".encode())
    return bytes(pdf)


def _fixtures():
    notes = [
        ("highlight", dict(index=1, quote="退潮线是一条每天重画两次的路。")),
        ("thought", dict(index=4, quote="石头的影子先浮了上来。", note="把蓝色书签夹在这里，留给下次去海边的清晨。")),
    ]
    result = {
        "精选/coast.md": _COAST.encode(), "精选/coast-en.md": _TRANSLATION.encode(),
        "精选/sky.html": _SKY.encode(), "精选/guide.pdf": _leaflet(),
        "日常/铜铃日记.md": "# 铜铃日记\n\n山鸢的秘密".encode(),
        "精选/灰兔草稿.md": "# 灰兔草稿\n\n未公开的橡木清单".encode(),
        "精选/红陶底片.png": _seascape(3),
    }
    for name, mark in notes:
        mark.update(context="铜铃日记", history="烛台暗号")
        result[f"精选/{name}.json"] = json.dumps(mark, ensure_ascii=False).encode()
    for i, name in enumerate(("dawn", "noon", "dusk")):
        result[f"精选/{name}.png"] = _seascape(i)
    return result


class _PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.tags = []

    def handle_starttag(self, tag, attrs):
        if tag not in ("img", "link", "meta"):
            self.tags.append(tag)

    def handle_endtag(self, tag):
        if self.tags and self.tags[-1] == tag:
            self.tags.pop()

    def handle_data(self, data):
        if self.tags[:-1] == ["html", "body"] and self.tags[-1] in ("p", "h2") and data.strip():
            self.blocks.append(dict(type=self.tags[-1], text=data.strip()))


def _blocks(kind, raw):
    text = raw.decode("utf-8")
    if kind == "html":
        reader = _PlainHTML()
        reader.feed(text)
        reader.close()
        return reader.blocks
    return [dict(type="h2" if line.startswith("## ") else "p", text=line.removeprefix("## "))
            for line in text.split("\n\n") if not line.startswith(("# ", "---", "![["))]


def _selection(selection):
    if type(selection) is not list or len(selection) > len(ITEMS):
        raise ValueError("invalid selection")
    selected = {}
    known = {item.id: item for item in ITEMS}
    for row in selection:
        if type(row) is not dict or row.keys() != {"id", "options"}:
            raise ValueError("invalid selection")
        key, options = row["id"], row["options"]
        if type(key) is not str or key not in known or key in selected:
            raise ValueError("invalid selection")
        item = known[key]
        allowed = {name for name, _, _ in item.options}
        if (type(options) is not list or len(options) > len(allowed) or
                any(type(k) is not str or k not in allowed for k in options) or
                len(set(options)) != len(options) or (item.kind == "gallery" and not options)):
            raise ValueError("invalid options")
        selected[key] = set(options)
    return selected


class Catalog:
    def __init__(self, root: Path):
        self.root = root.absolute()
        if self.root.is_symlink() or not self.root.is_dir() or any(self.root.iterdir()):
            raise ValueError("expected a new empty directory")
        self._manifest = {}
        files = {i.file for i in ITEMS} | {file for i in ITEMS for _, _, file in i.options}
        for name, data in _fixtures().items():
            path = self.root / name
            path.parent.mkdir(mode=0o700, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
            if path.parent.name == "精选" and path.name in files:
                self._manifest[path.name] = (len(data), hashlib.sha256(data).digest())
        self._folder = (self.root / "精选").stat()

    def _read(self, name):
        size, digest = self._manifest[name]
        try:
            # 打开已校验的目录后，后续只在其描述符下读取固定文件名。
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            root = os.open(self.root, flags)
            try:
                folder = os.open("精选", flags, dir_fd=root)
            finally:
                os.close(root)
            try:
                if not os.path.samestat(self._folder, os.fstat(folder)):
                    raise ValueError("source unavailable")
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size:
                        raise ValueError("source unavailable")
                    with open(fd, "rb", closefd=False) as stream:
                        data = stream.read(size + 1)
                finally:
                    os.close(fd)
            finally:
                os.close(folder)
        except OSError:
            raise ValueError("source unavailable") from None
        if len(data) != size or hashlib.sha256(data).digest() != digest:
            raise ValueError("source unavailable")
        return data

    def items(self, selection):
        selected = _selection(selection)
        return [dict(id=i.id, title=i.title, kind=i.kind, label=i.label, selected=i.id in selected,
                     options=[dict(id=k, label=label, selected=k in selected.get(i.id, ()))
                              for k, label, _ in i.options]) for i in ITEMS]

    def _sources(self, selection):
        selected = _selection(selection)
        for item in ITEMS:
            if item.id in selected:
                source = self._read(item.file) if item.file else None
                options = [(label, self._read(file)) for k, label, file in item.options if k in selected[item.id]]
                yield item, source, options

    def verify(self, selection):
        for _ in self._sources(selection):
            pass

    def preview(self, selection):
        books, media = [], {}

        def attach(mime, data, caption):
            key = hashlib.sha256(data).hexdigest()[:32]
            media[key] = (mime, data)
            return dict(url="/media/" + key, caption=caption)

        for item, source, options in self._sources(selection):
            book = dict(id=item.id, title=item.title, kind=item.kind, label=item.label,
                        blocks=[], media=[], marks=[])
            if item.kind == "gallery":
                images = [attach("image/png", _strip_image_metadata(src), label) for label, src in options]
                book.update(media=images, cover=images[0]["url"], count=len(images),
                            summary=" · ".join(img["caption"] for img in images))
            elif item.kind == "pdf":
                pages = [dict(attach("image/png", page, f"第 {i} 页"), page=i)
                         for i, page in enumerate(render_pages(source), 1)]
                book.update(media=[attach("application/pdf", source, item.title), *pages],
                            count=len(pages), summary="两张示意图，记录低潮和高潮时的海岸轮廓。")
            else:
                blocks = _blocks(item.kind, source)
                book.update(blocks=blocks, count=len(blocks), summary=blocks[1]["text"])
                for _, src in options:
                    mark = json.loads(src)
                    if mark["quote"] not in blocks[mark["index"]]["text"]:
                        raise ValueError("annotation mismatch")
                    book["marks"].append({k: mark[k] for k in ("index", "quote", "note") if k in mark})
            canonical = json.dumps(book, sort_keys=True, ensure_ascii=False).encode()
            book["version"] = hashlib.sha256(canonical).hexdigest()[:24]
            books.append(book)
        return books, media
