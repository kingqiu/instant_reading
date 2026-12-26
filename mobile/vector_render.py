"""AppKit's native vector decoder. Only reconstructed shapes enter an isolated
worker. Prime the system fonts on constant input before sealing the worker.
"""
from contextlib import ExitStack
import ctypes as c
import re

from shelf_raster import PTR, Rect, bind, keep, lib


class VectorRender:
    def __init__(self,renderer):
        self.renderer=renderer
        app=lib('AppKit')
        get=bind(app,'objc_getClass',PTR,c.c_char_p)
        select=bind(app,'sel_registerName',PTR,c.c_char_p)
        send=c.cast(app.objc_msgSend,PTR).value
        def method(name,result=PTR,*args):
            fun=c.CFUNCTYPE(result,PTR,PTR,*args)(send)
            sel=select(name.encode())
            return lambda obj,*values:fun(obj,sel,*values)
        self.alloc=method('alloc')
        self.init=method('initWithData:',PTR,PTR)
        self.drop=method('release',None)
        self.start=method('init')
        self.pool=get(b'NSAutoreleasePool')
        self.nsimage=get(b'NSImage')
        self.draw=method('CGImageForProposedRect:context:hints:',PTR,PTR,PTR,PTR)
        self.convert(('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="64">'
                      '<text font-family="PingFang SC" x="1" y="18">示例 A</text>'
                      '<text font-family="PingFang SC" font-weight="bold" x="1" y="45">文字 B</text></svg>').encode())

    def convert(self,raw):
        m=re.match(br'<svg xmlns="http://www.w3.org/2000/svg" width="(\d{1,4})" height="(\d{1,4})"',raw)
        if not m or len(raw)>1<<20 or not raw.endswith(b'</svg>'):
            raise ValueError()
        w,h=int(m[1]),int(m[2])
        if not (0<w<=1024 and 0<h<=1024):
            raise ValueError()
        render=self.renderer
        with ExitStack() as stack:
            keep(stack,self.start(self.alloc(self.pool)),self.drop)
            blob=keep(stack,render.blob(None,raw,len(raw)),render.release)
            source=keep(stack,self.init(self.alloc(self.nsimage),blob),self.drop)
            rect=Rect(0,0,w,h)
            image=self.draw(source,c.byref(rect),None,None)
            if not image:
                raise ValueError()
            return render.frame(image=image)
