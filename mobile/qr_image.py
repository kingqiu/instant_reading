"""Render a QR as a grayscale PNG on the Mac. The URL is passed on stdin, never argv."""
import struct
import sys
import zlib
from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel


def chunk(name, data):
    return (struct.pack(">I", len(data)) + name + data +
            struct.pack(">I", zlib.crc32(name + data)))


def render(url):
    matrix = QRCode(None, QRErrorCorrectLevel.M)
    matrix.addData(url)
    matrix.make()
    n = matrix.getModuleCount()
    scale, margin = 7, 4
    width = scale * (n + margin * 2)
    white = (b"\0" + b"\xff" * width) * (margin * scale)
    blank = b"\xff" * (margin * scale)
    image = bytearray(white)
    for y in range(n):
        row = b"".join((b"\x00" if matrix.isDark(y, x) else b"\xff") * scale for x in range(n))
        image += (b"\0" + blank + row + blank) * scale
    image += white
    header = struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(image)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    sys.stdout.buffer.write(render(sys.stdin.buffer.read(512).decode("ascii")))
