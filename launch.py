"""Start a single local session. Never put credentials in output or logs."""
import os, sys, time, secrets, subprocess, re, http.client, json, fcntl
from server import HERE, STATE, PORT, production
from pathlib import Path
import background
def existing():
    try:
        url=(STATE/'session').read_text()
        if not re.fullmatch('http://127[.]0[.]0[.]1:'+str(PORT)+'/[#]key=[A-Za-z0-9_-]{43}',url):return None
        conn=http.client.HTTPConnection('127.0.0.1',PORT,timeout=2)
        try:
            conn.request('POST','/hello','{}',{'Content-Type':'application/json','Origin':url.split('/#')[0],'X-Reader':url.split('key=')[1]})
            res=conn.getresponse()
            if res.status==200 and 'media' in json.loads(res.read()):return url
        finally:conn.close()
    except (OSError,ValueError,http.client.HTTPException):pass
    return None
def main():
    os.umask(0o077)
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (STATE/'launch.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        url=existing()
        if not url:
            proc=None
            if background.PLIST.exists():
                try:background.start()
                except (OSError,ValueError,subprocess.SubprocessError):
                    raise SystemExit('无法启动轻阅后台服务，请检查系统设置中的登录项和后台活动权限。')
            else:
                try:production()
                except Exception:raise SystemExit('请先运行 python3 configure.py 选择 Obsidian 笔记库，并确认该目录已在本机就绪。')
                proc=subprocess.Popen([sys.executable,'-B','-E','-s',str(HERE/'server.py')],cwd=HERE,
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            for i in range(120):
                time.sleep(.12)
                if proc and proc.poll() is not None:break
                url=existing()
                if url:break
        if not url:raise SystemExit('无法启动轻阅。请检查本机端口 17839 是否被占用，以及当前用户的笔记库权限。')
    subprocess.run(['/usr/bin/open',url],check=True)
if __name__=='__main__':main()
