"""R9. Real two-process shelf and loopback proxy. Only the tailnet is synthetic."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_resident as base
from test_resident import Mobile, wait
from test_rehearsal import Client, identity
from test_private import HOST, others, network
from private_link import inspect_status
from transport import REMEMBER, encode
from mobile_store import Cabinet, upgrade, check_state, atomic_write

ANDROID = ['100.100.9.4','fd7a:115c:a1e0::4']
THIRD = ['100.100.9.5','fd7a:115c:a1e0::5']


class Android(Mobile):
    def __init__(self, app, source=ANDROID[0]):
        super().__init__(app)
        self.ip = source

    def request(self, *args, **kwargs):
        kwargs.setdefault('source',self.ip)
        return super().request(*args, **kwargs)


def add_peer(cli, *, online=True):
    peer = dict(UserID=12, ID='oppo', HostName='OPPO', OS='android',
                Online=online, TailscaleIPs=list(ANDROID))
    cli.status['Peer']['oppo'] = peer
    return peer


def lookup(cli, fallback):
    def read(*args):
        if args[:2]==('whois','--json'):
            peer = cli.status['Peer'].get('oppo',{})
            if args[2] in peer.get('TailscaleIPs',[]):
                return dict(UserProfile=dict(ID=12),Node=dict(User=12,StableID=peer['ID'],
                            Addresses=[ip+('/128' if ':' in ip else '/32') for ip in peer['TailscaleIPs']]))
        return fallback(*args)
    return read


def add_phone(admin, status=200):
    listing = admin.admin('phone-candidates')
    dev = next(d for d in listing['devices'] if d['platform']=='android' and d['name']=='OPPO')
    admin.admin('phone-add',status,device=dev['id'],domain=listing['domain'],consent=True)


def enroll(admin, mobile, name='手机', ink=False):
    code = mobile.post('pair',name=name)['code']
    state = admin.admin('state')
    row = next(d for d in state['pending'] if d['code']==code)
    assert 'phoneId' in row and 'grant' not in row
    extra = dict(ink=True,fence=state['ink']['fence']) if ink else {}
    admin.admin('approve',id=row['id'],code=code,**extra)
    info = mobile.post('status')
    assert info['state']=='ready' and bool(info.get('ink'))==ink and 'grant' not in info
    return row


class PhoneCases(base.ResidentFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cli.current=others()
        mock=patch('private_link.read_json',lookup(self.cli,self.cli.read))
        mock.start()
        self.addCleanup(mock.stop)
        self.activate()
        self.publish()
        self.apple = self.enroll()
        self.apple_jar = dict(self.mobile.jar)
        self.peer = add_peer(self.cli)
        self.other = Android(self.app)

    def state(self):
        return self.admin.admin('state')

    def check_apple(self):
        self.assertEqual(self.mobile.post('status')['state'],'ready')
        self.assertEqual(self.mobile.jar[REMEMBER],self.apple_jar[REMEMBER])
        self.assertEqual(self.state()['phone']['url'],'https://'+HOST)
        self.assertEqual(len(self.mobile.post('library',q='')['books']),2)

    def test_add_offline_denied_stale_duplicate_and_approval(self):
        self.peer['Online']=False
        dev=self.admin.admin('phone-candidates')['devices']
        self.assertEqual([(d['online'],d['added']) for d in dev],[(True,True),(False,False)])
        add_phone(self.admin,409)
        Client(self.app.admin_url).admin('phone-candidates',401)
        self.check_apple()
        self.peer['Online']=True
        add_phone(self.admin)
        add_phone(self.admin,409)
        self.assertEqual(self.cli.opened,1)
        self.other.post('pair',name='手机')
        pending=self.state()['pending'][0]
        self.admin.admin('approve',409,id=pending['id'],code='wrong!')
        self.admin.admin('deny',id=pending['id'])
        self.assertEqual(self.other.post('status')['state'],'denied')
        self.check_apple()
        row=enroll(self.admin,self.other)
        state=self.state()
        self.assertEqual(row['phoneId'],state['phones'][1]['id'])
        self.assertEqual(len(state['devices']),2)
        self.assertNotIn('grant',str(state))
        self.assertNotIn('TailscaleIPs',str(state))
        self.assertEqual(self.other.post('library',q='')['books'],self.mobile.post('library',q='')['books'])
        self.assertEqual(self.mobile.jar,self.apple_jar)
        self.check_apple()

    def test_wrong_device_and_unapproved_third_never_get_content(self):
        add_phone(self.admin)
        enroll(self.admin,self.other)
        self.cli.status['Peer']['third']=dict(self.peer,ID='other',HostName='示例 iPhone',TailscaleIPs=THIRD)
        gallery=next(b for b in self.other.post('library',q='')['books'] if b['kind']=='gallery')
        url=self.other.post('book',**identity(gallery))['book']['media'][0]['url']
        for victim,copycat in [(self.mobile,Android(self.app)),(self.other,Mobile(self.app))]:
            copycat.jar=dict(victim.jar)
            state=copycat.post('status')
            self.assertNotEqual(state['state'],'ready')
            self.assertNotIn('progress',state)
            self.assertNotIn('ink',state)
            copycat.post('library',401,q='')
            copycat.post('book',401,**identity(gallery))
            copycat.post('progress',401,**identity(gallery),position=0,rev=0)
            copycat.post('ink',401,op='list')
            copycat.request(url,status=401)
            copycat.request('/',source=THIRD[0],status=None)
            copycat.request('/',source='100.100.9.9',status=None)
        self.check_apple()

    def test_remove_all_browsers_pending_and_restart_without_reviving(self):
        add_phone(self.admin)
        row=enroll(self.admin,self.other)
        second=Android(self.app)
        enroll(self.admin,second,'新浏览器')
        third=Android(self.app)
        code=third.post('pair',name='待批准')['code']
        pending=self.state()['pending'][0]['id']
        self.admin.admin('phone-remove',id=row['phoneId'])
        self.assertEqual(len(self.state()['devices']),1)
        self.assertEqual(self.state()['pending'],[])
        self.admin.admin('approve',404,id=pending,code=code)
        self.check_apple()
        self.other.request('/',status=None)
        self.restart()
        self.check_apple()
        add_phone(self.admin)
        for browser in (self.other,second,third):
            browser.app=self.app
            self.assertNotEqual(browser.post('status')['state'],'ready')
            browser.post('library',401,q='')
        self.admin.admin('phone-close')
        self.assertEqual(self.cli.current,others())
        self.assertEqual(self.state()['devices'],[])

    def test_sleep_handover_and_replacement_loses_only_its_grant(self):
        add_phone(self.admin)
        row=enroll(self.admin,self.other)
        self.peer.update(Online=False)
        self.app.phone.next_check=0
        wait(lambda:not self.state()['phones'][1]['online'])
        self.check_apple()
        self.peer.update(Online=True,TailscaleIPs=['100.100.9.8'])
        self.app.phone.next_check=0
        wait(lambda:self.state()['phones'][1]['online'])
        self.other.request('/',status=None)
        self.other.ip='100.100.9.8'
        self.assertEqual(self.other.post('status')['state'],'ready')
        self.peer['ID']='replacement'
        self.app.phone.next_check=0
        wait(lambda:not self.state()['phones'][1]['verified'])
        self.other.request('/',status=None)
        self.check_apple()
        self.assertEqual(self.state()['phones'][1]['id'],row['phoneId'])
        add_phone(self.admin)
        self.assertNotEqual(self.other.post('status')['state'],'ready')
        self.assertEqual(self.cli.opened,1)
        self.check_apple()

    def test_remove_primary_or_restore_with_only_second_reachable(self):
        add_phone(self.admin)
        row=enroll(self.admin,self.other)
        first=self.state()['phones'][0]['id']
        self.cli.who['Node']['StableID']='not-apple'
        self.restart()
        self.other.app=self.app
        self.assertEqual(self.other.post('status')['state'],'ready')
        self.mobile.request('/',status=None)
        self.admin.admin('phone-remove',id=first)
        self.assertEqual(len(self.state()['phones']),1)
        self.assertEqual(self.state()['phones'][0]['id'],row['phoneId'])
        self.assertEqual(self.other.post('status')['state'],'ready')
        self.restart()
        self.other.app=self.app
        self.assertEqual(self.other.post('status')['state'],'ready')
        self.assertEqual(self.state()['phone']['url'],'https://'+HOST)
        self.assertEqual(len(self.state()['devices']),1)

    def test_v1_migration_preserves_exact_owner_even_when_android_is_first(self):
        uid=self.apple
        data=copy.deepcopy(self.app.store.data)
        data['format']=1
        pin=data['binding']=data.pop('bindings')[0]
        data.pop('writers')
        del data['records'][uid]['pin']
        data['writer']=dict(id=uid,vault='1'*32,epoch='2'*32)
        newer=upgrade(data)
        self.assertEqual(newer['records'][uid]['pin'],pin)
        self.assertEqual(newer['writers'][uid]['epoch'],'2'*32)
        for changed in (dict(binding=None),dict(writer=dict(data['writer'],id='a'*24))):
            with self.assertRaises(ValueError):
                upgrade(dict(data,**changed))
        state=self.app.store.path
        self.stop()
        atomic_write(state,encode(data))
        peers=self.cli.status['Peer']
        self.cli.status['Peer']=dict(oppo=peers['oppo'],b=peers['b'])
        self.start()
        self.mobile.jar=dict(self.apple_jar)
        self.app.reconnect()
        self.ready()
        self.check_apple()
        self.assertEqual(self.app.store.data['writers'],newer['writers'])
        self.assertEqual(self.app.store.data['bindings'],[pin])
        self.other.app=self.app
        self.other.request('/',status=None)
        add_phone(self.admin)
        check_state(self.app.store.data)
        self.assertEqual(len(self.app.store.data['bindings']),2)
        self.check_apple()

    def test_ambiguous_source_and_untrusted_nodes_are_never_offered(self):
        for changes in (dict(UserID=11),dict(Expired=True),dict(ShareeNode=True),
                        dict(Tags=['tag:work']),dict(OS='macOS'),dict(MachineAuthorized=False)):
            status=network()
            status['Peer']['other']=dict(self.peer,**changes)
            self.assertEqual(len(inspect_status(status,include_offline=True).devices),1)
        self.cli.status['Peer']['wrong']=dict(self.peer,ID='different',OS='macOS')
        self.assertEqual(len(self.admin.admin('phone-candidates')['devices']),1)
        self.check_apple()

    def test_invalid_legacy_owner_aborts_without_rewriting_disk(self):
        bad=copy.deepcopy(self.app.store.data)
        bad['format']=1
        bad.pop('bindings')
        bad.pop('writers')
        bad['binding']=None
        del bad['records'][self.apple]['pin']
        folder=self.root/'unrelated-test-state'
        folder.mkdir(mode=0o700)
        file=folder/'state.json'
        original=encode(bad)
        atomic_write(file,original)
        with self.assertRaises(ValueError):
            Cabinet(folder)
        self.assertEqual(file.read_bytes(),original)
        self.check_apple()

    def test_approved_but_unclaimed_request_cannot_outlive_device_removal(self):
        add_phone(self.admin)
        self.other.post('pair',name='手机')
        pending=self.state()['pending'][0]
        self.admin.admin('approve',id=pending['id'],code=pending['code'])
        self.assertNotIn(REMEMBER,self.other.jar)
        self.admin.admin('phone-remove',id=pending['phoneId'])
        self.assertNotIn(pending['id'],self.app.broker.approvals)
        add_phone(self.admin)
        self.assertNotEqual(self.other.post('status')['state'],'ready')
        self.other.post('library',401,q='')
        self.assertEqual(len(self.state()['devices']),1)
        self.check_apple()

    def test_mismatched_new_phone_rejected_without_switching_route(self):
        listed=self.admin.admin('phone-candidates')
        device=next(d['id'] for d in listed['devices'] if not d['added'])
        for fields in (dict(Online=False),dict(ID='changed'),dict(UserID=99)):
            self.peer.update(fields)
            self.admin.admin('phone-add',409,device=device,domain=listed['domain'],consent=True)
            self.peer=add_peer(self.cli)
            self.check_apple()
        self.assertEqual(len(self.state()['phones']),1)
        self.assertEqual(self.cli.opened,1)
        self.assertTrue(self.cli.current['Web']==others()['Web'])
