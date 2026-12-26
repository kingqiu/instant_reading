"""Convert images and PDF pages to inert JPEGs in an isolated macOS worker.
Only a byte stream crosses the socket. No vault or cache paths enter the worker.
"""
from contextlib import ExitStack
import ctypes as c
import os
import socket
import struct
import subprocess
import sys
from pathlib import Path

from vault_source import SourceIssue

MAX_PAGES = 500
MAX_JPG = 6 << 20
PTR, SIZE, NUM = c.c_void_p, c.c_size_t, c.c_double


class Rect(c.Structure):
    _fields_ = [(k,NUM) for k in ('x','y','width','height')]


class Matrix(c.Structure):
    _fields_ = [(k,NUM) for k in 'abcdxy']


def lib(name):
    return c.CDLL('/System/Library/Frameworks/'+name+'.framework/'+name)


def bind(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = restype, argtypes
    return fn


def keep(stack, pointer, release):
    if not pointer:
        raise ValueError('invalid image')
    stack.callback(release, pointer)
    return pointer


class Render:
    def __init__(self):
        cf, cg, io = lib('CoreFoundation'), lib('CoreGraphics'), lib('ImageIO')
        self.release = bind(cf,'CFRelease',None,PTR)
        string = bind(cf,'CFStringCreateWithCString',PTR,PTR,c.c_char_p,c.c_uint32)
        self.jpeg = string(None,b'public.jpeg',0x08000100)
        self.blob = bind(cf,'CFDataCreate',PTR,PTR,PTR,SIZE)
        self.output = bind(cf,'CFDataCreateMutable',PTR,PTR,SIZE)
        self.length = bind(cf,'CFDataGetLength',SIZE,PTR)
        self.bytes = bind(cf,'CFDataGetBytePtr',PTR,PTR)
        number = bind(cf,'CFNumberCreate',PTR,PTR,c.c_long,PTR)
        dictionary = bind(cf,'CFDictionaryCreate',PTR,PTR,PTR,PTR,c.c_long,PTR,PTR)
        yes = PTR.in_dll(cf,'kCFBooleanTrue').value
        def options(values):
            array = PTR * len(values)
            keys = array(*(PTR.in_dll(io,key).value for key in values))
            return dictionary(None,keys,array(*values.values()),len(keys),None,None)
        # These options and their CFNumber values live for the worker's lifetime.
        self.options = options({'kCGImageSourceCreateThumbnailFromImageAlways':yes,
                                'kCGImageSourceCreateThumbnailWithTransform':yes,
                                'kCGImageSourceThumbnailMaxPixelSize':number(None,3,c.byref(c.c_int(2048)))})
        self.compression = options({'kCGImageDestinationLossyCompressionQuality':
                                      number(None,6,c.byref(NUM(.9)))})
        self.source = bind(io,'CGImageSourceCreateWithData',PTR,PTR,PTR)
        self.thumb = bind(io,'CGImageSourceCreateThumbnailAtIndex',PTR,PTR,SIZE,PTR)
        self.status = bind(io,'CGImageSourceGetStatusAtIndex',c.c_int,PTR,SIZE)
        self.destination = bind(io,'CGImageDestinationCreateWithData',PTR,PTR,PTR,SIZE,PTR)
        self.add = bind(io,'CGImageDestinationAddImage',None,PTR,PTR,PTR)
        self.finalize = bind(io,'CGImageDestinationFinalize',c.c_bool,PTR)
        self.width = bind(cg,'CGImageGetWidth',SIZE,PTR)
        self.height = bind(cg,'CGImageGetHeight',SIZE,PTR)
        self.colors = bind(cg,'CGColorSpaceCreateDeviceRGB',PTR)()
        self.bitmap = bind(cg,'CGBitmapContextCreate',PTR,PTR,SIZE,SIZE,SIZE,SIZE,PTR,c.c_uint32)
        self.snap = bind(cg,'CGBitmapContextCreateImage',PTR,PTR)
        self.set_color = bind(cg,'CGContextSetRGBFillColor',None,PTR,NUM,NUM,NUM,NUM)
        self.fill = bind(cg,'CGContextFillRect',None,PTR,Rect)
        self.draw = bind(cg,'CGContextDrawImage',None,PTR,Rect,PTR)
        self.provider = bind(cg,'CGDataProviderCreateWithCFData',PTR,PTR)
        self.pdf = bind(cg,'CGPDFDocumentCreateWithProvider',PTR,PTR)
        self.encrypted = bind(cg,'CGPDFDocumentIsEncrypted',c.c_bool,PTR)
        self.count = bind(cg,'CGPDFDocumentGetNumberOfPages',SIZE,PTR)
        self.page = bind(cg,'CGPDFDocumentGetPage',PTR,PTR,SIZE)
        self.box = bind(cg,'CGPDFPageGetBoxRect',Rect,PTR,c.c_int)
        self.rotation = bind(cg,'CGPDFPageGetRotationAngle',c.c_int,PTR)
        self.transform = bind(cg,'CGPDFPageGetDrawingTransform',Matrix,PTR,c.c_int,Rect,c.c_int,c.c_bool)
        self.concat = bind(cg,'CGContextConcatCTM',None,PTR,Matrix)
        self.paint = bind(cg,'CGContextDrawPDFPage',None,PTR,PTR)
        if not all([self.jpeg,self.colors,self.options,self.compression]):
            raise ValueError()

    def frame(self, image=None, page=None):
        if page:
            box = self.box(page,1)
            w,h = box.width,box.height
            if self.rotation(page)%180:
                w,h = h,w
            if not 1 <= w <= 100000 or not 1 <= h <= 100000:
                raise ValueError()
            scale = 2160/max(w,h)
            w,h = max(1,round(w*scale)), max(1,round(h*scale))
        elif image:
            w,h = self.width(image), self.height(image)
        else:
            w,h = 8,8
        if not (0<w<=2160 and 0<h<=2160):
            raise ValueError()
        rect = Rect(0,0,w,h)
        with ExitStack() as stack:
            canvas = keep(stack,self.bitmap(None,w,h,8,w*4,self.colors,1),self.release)
            self.set_color(canvas,1,1,1,1)
            self.fill(canvas,rect)
            if page:
                self.concat(canvas,self.transform(page,1,rect,0,True))
                self.paint(canvas,page)
            elif image:
                self.draw(canvas,rect,image)
            pixels = keep(stack,self.snap(canvas),self.release)
            out = keep(stack,self.output(None,0),self.release)
            dest = keep(stack,self.destination(out,self.jpeg,1,None),self.release)
            self.add(dest,pixels,self.compression)
            if not self.finalize(dest) or not 0 < self.length(out) <= MAX_JPG:
                raise ValueError()
            return c.string_at(self.bytes(out),self.length(out))

    def convert(self,data,pdf):
        with ExitStack() as stack:
            src = keep(stack,self.blob(None,data,len(data)),self.release)
            if pdf:
                provider = keep(stack,self.provider(src),self.release)
                doc = keep(stack,self.pdf(provider),self.release)
                count = self.count(doc)
                if self.encrypted(doc) or not 0<count<=MAX_PAGES:
                    raise ValueError()
                for i in range(1,count+1):
                    page = self.page(doc,i)
                    if not page:
                        raise ValueError()
                    yield self.frame(page=page)
            else:
                source = keep(stack,self.source(src,None),self.release)
                image = keep(stack,self.thumb(source,0,self.options),self.release)
                if self.status(source,0) != 0:
                    raise ValueError()
                yield self.frame(image=image)


def read_exact(sock,n):
    buf=bytearray()
    while len(buf)<n:
        b=sock.recv(min(n-len(buf),262144))
        if not b:
            raise EOFError()
        buf.extend(b)
    return bytes(buf)


def worker(fd,vector=False):
    import resource
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    render=Render()
    # Load the platform encoders before forbidding file and network access.
    list(render.convert(render.frame(),False))
    if vector:
        from vector_render import VectorRender
        converter=VectorRender(render)
    with socket.socket(fileno=fd) as channel:
        err=c.c_char_p()
        policy=b"(version 1)(deny default)(allow sysctl-read)"
        if c.CDLL(None).sandbox_init(policy,0,c.byref(err)) != 0:
            raise RuntimeError()
        channel.sendall(b'1')
        for _ in range(96):
            kind,n=struct.unpack('!cI',read_exact(channel,5))
            if n>80<<20 or (vector and n>1<<20) or kind not in ((b'v',) if vector else (b'p',b'i')):
                return
            data=read_exact(channel,n)
            try:
                frames=(converter.convert(data),) if vector else render.convert(data,kind==b'p')
                for jpg in frames:
                    channel.sendall(struct.pack('!I',len(jpg))+jpg)
                channel.sendall(bytes(4))
            except (ValueError,OverflowError):
                channel.sendall(b'\xff'*4)
            del data


class Rasterizer:
    def __init__(self):
        self.sock=self.proc=None
        self.uses=0

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock=None
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            self.proc=None
        self.uses=0

    def frames(self, kind, data):
        vector=kind=='vector'
        if vector:
            if len(data)>1<<20 or not data.startswith(b'<svg xmlns="http://www.w3.org/2000/svg"'):
                raise SourceIssue('format')
        elif kind == 'pdf':
            if not data.startswith(b'%PDF-'):
                raise SourceIssue("format")
        elif not (data.startswith((b'\x89PNG\r\n\x1a\n',b'\xff\xd8\xff',b'GIF8',b'BM',b'MM\0*',b'II*\0'))
                  or data[8:12]==b'WEBP' or data[4:8]==b'ftyp'):
            raise SourceIssue('format')
        try:
            if self.uses>=96 or not self.proc or self.proc.poll() is not None or self.vector!=vector:
                self.close()
                self.sock,peer=socket.socketpair()
                self.vector=vector
                self.sock.settimeout(6 if vector else 20)
                with peer:
                    self.proc=subprocess.Popen([sys.executable,'-IBS','-c',
                        'import sys;sys.path.insert(0,".");from shelf_raster import worker; worker(int(sys.argv[1]),sys.argv[2]=="v")',
                        str(peer.fileno()),'v' if vector else 'i'],pass_fds=(peer.fileno(),),cwd=Path(__file__).resolve().parent,
                        env={'LANG':'en_US.UTF-8'},stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                if read_exact(self.sock,1)!=b'1':
                    raise EOFError()
            self.uses+=1
            self.sock.sendall(struct.pack('!cI',b'v' if vector else b'p' if kind=='pdf' else b'i',len(data)))
            self.sock.sendall(data)
            for i in range(MAX_PAGES+1):
                size=struct.unpack('!I',read_exact(self.sock,4))[0]
                if not size and i:
                    return
                if not 0<size<=MAX_JPG or i==MAX_PAGES:
                    raise ValueError()
                frame=read_exact(self.sock,size)
                if not frame.startswith(b'\xff\xd8') or not frame.endswith(b'\xff\xd9'):
                    raise ValueError()
                yield frame
        except (EOFError,OSError,ValueError,struct.error):
            self.close()
            raise SourceIssue('format') from None
