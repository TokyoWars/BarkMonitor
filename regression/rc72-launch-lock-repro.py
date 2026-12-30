import os,pathlib,fcntl,stat,tempfile,json,time,hashlib,types,unittest
import launch70 as fixed
from unittest.mock import Mock

# Exact shared lock algorithm from RC72 AIManagement.lock, isolated temp root.
class Manager:
    def __init__(self,home): self.home=home;self.root=home/'BarkPrint-Development';self.root.mkdir()
    def safe_root(self,create): assert self.root.is_dir();return self.root
    def lock(self):
        self.safe_root(True)
        fd=os.open(str(self.root/'.browser-training.lock'),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            s=os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077: raise ValueError('Unsafe training lock')
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return fd
        except BaseException: os.close(fd); raise

with tempfile.TemporaryDirectory() as p:
    home=pathlib.Path(p);m=Manager(home)
    pin='1'*64;priorhash='2'*64;newhash='3'*64;worker='4'*64
    now=int(time.time())
    prior=fixed.issue(trusted_local_approval=lambda:True,now=now-30,expires=now+600,dashboard=priorhash,connector=pin,worker=worker);prior['remaining']=0
    fixed.write_consent(m.root,prior,None)
    failed=fixed.status_record('failed','integrity',now-10,'protection_or_health');(m.root/fixed.STATUS).write_text(json.dumps(failed))
    startup=m.lock();guard=Mock();audit=Mock();writer=Mock();read=Mock()
    try:
        try: fixed.launch(manager=m,authorized=lambda:True,verify_dashboard=lambda:newhash,worker_sha=worker,read_fixed=read,guard=guard,audit=audit,atomic_json=writer,now=time.time,connector_pin=pin)
        except BlockingIOError: print('Reproduced immediate pre-consent launch refusal while startup owns lock')
        else: raise AssertionError('Launch should not accept lock contention')
        assert fixed.read_consent(m.root)==prior and json.loads((m.root/fixed.STATUS).read_text())==failed
        assert not guard.called and not audit.called and not writer.called and not read.called
        print('No consent consumed, no new status, no audit started: prior failure envelope remains unchanged')
    finally: os.close(startup)
    f=m.lock();os.close(f);print('Shared lock available after startup completes')
