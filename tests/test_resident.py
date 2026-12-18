"""Exercise startup and authorization with temporary state and a fake vault only."""
import base64, contextlib, hashlib, hmac, http.client, json, os, plistlib, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch, Mock
here=Path(__file__).resolve().parent
app=here.parent
sys.path.insert(0,str(app))
import server, launch, background
assert server.HERE==app

@contextlib.contextmanager
def account():
    with tempfile.TemporaryDirectory() as td:
        base=Path(td)
        root=base/'library'
        root.mkdir()
        state=base/'state'
        state.mkdir(mode=0o700)
        (root/'测试笔记.md').write_text('# 测试笔记\n\n临时测试资料，用于恢复检查。\n')
        def production():
            if not (root/'.obsidian').is_dir():raise RuntimeError('not available')
            return root
        with patch.object(server,'STATE',state),patch.object(launch,'STATE',state),patch.object(server,'production',production):
            yield root,state

@contextlib.contextmanager
def running(port=0,resident=True):
    srv=server.Local(None if resident else server.startup_store(),port,resident=resident)
    t=threading.Thread(target=srv.serve_forever,args=(.02,),daemon=True)
    t.start()
    try:yield srv
    finally:
        srv.shutdown();t.join(2);srv.server_close()

def call(srv, path, args=None, headers=None, method='POST'):
    with contextlib.closing(http.client.HTTPConnection('127.0.0.1',srv.server_port,timeout=4)) as conn:
        h={'Content-Type':'application/json','Origin':srv.origin,'X-Reader':srv.token}
        h.update(headers or {})
        conn.request(method,path,json.dumps(args or {}).encode() if method=='POST' else None,h)
        response=conn.getresponse()
        return response.status,response.read()

def wait_ready(srv):
    limit=time.monotonic()+6
    while time.monotonic()<limit:
        if srv.index is not None and srv.index.ready.is_set() and not srv.index.busy:return
        time.sleep(.03)
    raise AssertionError('index did not become ready')

class Resident(unittest.TestCase):
    def setUp(self):
        self.ctx=account()
        self.root,self.state=self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__,None,None,None)
        (self.root/'.obsidian').mkdir()
    def test_wait_for_drive_and_recover(self):
        (self.root/'.obsidian').rename(self.root/'.offline')
        with running() as srv:
            self.assertTrue(json.loads(call(srv,'/hello')[1])['waiting'])
            self.assertEqual(call(srv,'/search')[0],503)
            self.assertEqual(call(srv,'/save',dict(path='test.md',text='no write'))[0],503)
            self.assertEqual(call(srv,'/media?key='+srv.media,method='GET')[0],503)
            self.assertFalse((self.root/'test.md').exists())
            (self.root/'.offline').rename(self.root/'.obsidian')
            wait_ready(srv)
            self.assertFalse(json.loads(call(srv,'/hello')[1])['waiting'])
            self.assertEqual(json.loads(call(srv,'/search')[1])['total'],1)
            self.assertEqual(srv.store.root,self.root)
    def test_idle_stays_up_and_clean_stop(self):
        with running() as srv:
            wait_ready(srv)
            srv.last_use=time.monotonic()-86400
            time.sleep(.15)
            self.assertEqual(call(srv,'/hello')[0],200)
            self.assertEqual(call(srv,'/bye')[0],200)
            time.sleep(.08)
            self.assertTrue(srv._BaseServer__is_shut_down.is_set())
    def test_manual_mode_still_times_out(self):
        with running(resident=False) as srv:
            wait_ready(srv)
            self.assertFalse(json.loads(call(srv,'/hello',{'remember':True})[1])['resident'])
            self.assertNotIn('pair',json.loads(call(srv,'/hello',{'remember':True})[1]))
            self.assertFalse((self.state/'browser.key').exists())
            self.assertEqual(call(srv,'/challenge',method='GET')[0],404)
            srv.last_use=time.monotonic()-3700
            self.assertTrue(srv._BaseServer__is_shut_down.wait(2))
    def test_credential_rotation_and_permissions(self):
        with running() as srv:
            wait_ready(srv)
            older=srv.token
            hello=json.loads(call(srv,'/hello',{'remember':True})[1])
            seed=base64.b64decode(hello['pair'])
            self.assertEqual(len(seed),32)
            self.assertEqual((self.state/'browser.key').stat().st_mode & 0o777,0o600)
            self.assertEqual(srv.server_address[0],'127.0.0.1')
            self.assertNotIn('pair',json.loads(call(srv,'/hello')[1]))
        with running() as srv:
            wait_ready(srv)
            self.assertNotEqual(older,srv.token)
            self.assertEqual(call(srv,'/search',headers={'X-Reader':older})[0],403)
            nonce=json.loads(call(srv,'/challenge',method='GET')[1])['nonce']
            signed=base64.urlsafe_b64encode(hmac.digest(seed,nonce.encode(),'sha256')).decode().rstrip('=')
            self.assertEqual(call(srv,'/hello',headers={'X-Reader':signed})[0],200)
            for h in ({'Origin':'https://example.invalid'},{'X-Reader':nonce},{'X-Reader':''},{'Host':'localhost'},{'Content-Type':'text/plain'}):
                for route in ['/hello','/read','/save','/bye']:
                    self.assertEqual(call(srv,route,{'remember':True},h)[0],403)
            self.assertEqual(call(srv,'/challenge',headers={'Host':'example.invalid'},method='GET')[0],403)
            self.assertEqual(call(srv,'/media?key=',method='GET')[0],403)
            for p in ['/','/challenge','/web/resident.js','/web/app.js']:
                status,body=call(srv,p,method='GET')
                self.assertEqual(status,200)
                self.assertNotIn(srv.token.encode(),body)
                self.assertNotIn(base64.b64encode(seed),body)
            self.assertEqual(call(srv,'/browser.key',method='GET')[0],404)
    def test_atomic_publication_and_refuse_insecure_credentials(self):
        original=self.state/'unrelated'
        original.write_bytes(b'unchanged')
        target=self.state/'session';target.symlink_to(original)
        server.private_write(target,b'test')
        self.assertEqual(original.read_bytes(),b'unchanged')
        self.assertFalse(target.is_symlink())
        self.assertEqual(target.stat().st_mode&0o777,0o600)
        bad=self.state/'browser.key'
        bad.symlink_to(original)
        with self.assertRaises(OSError):server.browser_secret(self.state)
        bad.unlink()
        bad.write_bytes(b'x'*32);bad.chmod(0o644)
        with self.assertRaises(PermissionError):server.browser_secret(self.state)
    def test_agent_intent_and_activation(self):
        cfg=background.config()
        self.assertTrue(cfg['RunAtLoad'])
        self.assertIs(cfg['KeepAlive']['SuccessfulExit'],False)
        self.assertIn('--resident',cfg['ProgramArguments'])
        self.assertIn(str(app/'server.py'),cfg['ProgramArguments'])
        self.assertFalse(any('launch.py' in v for v in cfg['ProgramArguments']))
        where=self.state/'LaunchAgents'/background.PLIST.name
        with patch.object(background,'PLIST',where),patch.object(background,'loaded',return_value=False) as loaded,patch.object(background,'ctl') as ctl,patch.object(background.socket,'socket') as sock:
            sock.return_value.__enter__.return_value.connect_ex.return_value=1
            background.enable()
            self.assertEqual(plistlib.loads(where.read_bytes()),cfg)
            ctl.assert_called_with('bootstrap',background.DOMAIN,str(where))
            loaded.return_value=True
            background.start()
            ctl.assert_called_with('kickstart',background.JOB)
            background.disable()
            self.assertFalse(where.exists())
            ctl.assert_called_with('bootout',background.JOB)
            where.write_bytes(plistlib.dumps({'Label':'other'}))
            with self.assertRaises(SystemExit):background.disable()
            self.assertTrue(where.exists())
    def test_launcher_uses_job_without_spawning_second_copy(self):
        address='http://127.0.0.1:17839/'
        with patch.object(background,'PLIST',self.state/'launch.lock'),patch.object(background,'start') as start,patch.object(launch,'existing',side_effect=[None,address,address]),patch.object(launch.subprocess,'Popen') as fork,patch.object(launch.subprocess,'run') as run:
            launch.main();launch.main()
            start.assert_called_once()
            fork.assert_not_called()
            self.assertEqual(run.call_count,2)
            run.assert_called_with(['/usr/bin/open',address],check=True)
if __name__=='__main__':
    print('Source',app.name,'Python',sys.version.split()[0])
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Resident))
    if not result.wasSuccessful():sys.exit(1)
