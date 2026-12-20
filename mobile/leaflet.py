"""Rasterize the two verified 400 × 550 pt sample pages in memory on macOS."""
from contextlib import ExitStack
from ctypes import CDLL, c_void_p, c_size_t, c_uint32, c_double, create_string_buffer
from functools import lru_cache
import struct
import zlib


@lru_cache(maxsize=1)
def render_pages(pdf):
    # Only called by the trusted export process, after checking the fixed sample.
    # No external PDF viewer, URLs, temporary images or client-side scripts.
    cg = CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
    width, height = 1200, 1650
    stride = 4 * width

    def fn(name, result, *args):
        func = getattr(cg, name)
        func.restype, func.argtypes = result, list(args)
        return func

    ptr, size = c_void_p, c_size_t
    provider = fn('CGDataProviderCreateWithData', ptr, ptr, ptr, size, ptr)
    open_pdf = fn('CGPDFDocumentCreateWithProvider', ptr, ptr)
    count = fn('CGPDFDocumentGetNumberOfPages', size, ptr)
    page = fn('CGPDFDocumentGetPage', ptr, ptr, size)
    rgb = fn('CGColorSpaceCreateDeviceRGB', ptr)
    bitmap = fn('CGBitmapContextCreate', ptr, ptr, size, size, size, size, ptr, c_uint32)
    scale = fn('CGContextScaleCTM', None, ptr, c_double, c_double)
    draw = fn('CGContextDrawPDFPage', None, ptr, ptr)

    def checked(resource):
        if not resource:
            raise ValueError('sample page unavailable')
        return resource

    def keep(stack, resource, release):
        stack.callback(fn(release, None, ptr), checked(resource))
        return resource

    def png(pixels):
        def chunk(kind, data):
            return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
        header = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
        rows = b''.join(b'\0' + pixels[p:p+stride] for p in range(0, stride*height, stride))
        return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR',header) + chunk(b'IDAT',zlib.compress(rows))
                + chunk(b'IEND',b''))

    pages = []
    with ExitStack() as stack:
        data = create_string_buffer(pdf)
        source = keep(stack, provider(None,data,len(pdf),None), 'CGDataProviderRelease')
        doc = keep(stack, open_pdf(source), 'CGPDFDocumentRelease')
        if count(doc) != 2:
            raise ValueError('unexpected sample size')
        space = keep(stack, rgb(), 'CGColorSpaceRelease')
        for number in (1,2):
            pixels = create_string_buffer(stride*height)
            with ExitStack() as context:
                # RGBA, 8 bits per component, premultiplied alpha last.
                canvas = keep(context, bitmap(pixels,width,height,8,stride,space,1), 'CGContextRelease')
                scale(canvas,3,3)
                draw(canvas,checked(page(doc,number)))
            pages.append(png(pixels))
    return tuple(pages)
