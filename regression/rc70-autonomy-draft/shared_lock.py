"""Actual local file-lock interoperability with the archived RC72 manager.

No process start/stop, scheduler or remote entry point. The update lock covers
manual/automatic transactions and grant changes. The existing training/audit
lock is held across staging and selection, but released before dashboard
startup (which takes that same lock). Full updater wiring/attestation is
separate; never hold the training lock while waiting for startup.
"""
from contextlib import contextmanager
from pathlib import Path
import fcntl, os, stat

UPDATE_NAME='.auto-dashboard-update.lock'
TRAINING_NAME='.browser-training.lock'

def open_root(path):
    fd=os.open(Path(path),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd)
        if s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:
            raise ValueError('insecure lock directory')
        return fd
    except BaseException:
        os.close(fd);raise

def acquire(rootfd,name,create):
    flags=os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK
    if create:flags|=os.O_CREAT
    fd=os.open(name,flags,0o600,dir_fd=rootfd)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o600 or s.st_nlink!=1:
            raise ValueError('insecure shared lock')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        check_fd(rootfd,name,fd)
        return fd
    except BaseException:
        os.close(fd);raise

def check_fd(rootfd,name,fd):
    if fd is None:raise ValueError('lock not held')
    a=os.fstat(fd)
    b=os.stat(name,dir_fd=rootfd,follow_symlinks=False)
    if not stat.S_ISREG(b.st_mode) or (a.st_dev,a.st_ino)!=(b.st_dev,b.st_ino) or a.st_nlink!=1 or b.st_uid!=os.getuid() or stat.S_IMODE(b.st_mode)!=0o600:
        raise ValueError('lock replaced or insecure')

class UpdateLock:
    def __init__(self,grant_root,training_root):
        self.grant_root=Path(grant_root);self.training_root=Path(training_root)
        self.rootfd=self.updatefd=self.trainrootfd=self.trainfd=None
    def __enter__(self):
        if self.rootfd is not None:raise ValueError('duplicate lock entry')
        self.rootfd=open_root(self.grant_root)
        try:self.updatefd=acquire(self.rootfd,UPDATE_NAME,True)
        except BaseException:
            os.close(self.rootfd);self.rootfd=None;raise
        return self
    def assert_update(self):
        if self.rootfd is None:raise ValueError('update lock not held')
        check_fd(self.rootfd,UPDATE_NAME,self.updatefd)
        s=os.stat(self.grant_root,follow_symlinks=False);a=os.fstat(self.rootfd)
        if (s.st_dev,s.st_ino)!=(a.st_dev,a.st_ino) or not stat.S_ISDIR(s.st_mode) or stat.S_IMODE(s.st_mode)!=0o700:raise ValueError('update root replaced')
    def assert_held(self):
        self.assert_update()
        if self.trainrootfd is None:raise ValueError('training lock not held')
        check_fd(self.trainrootfd,TRAINING_NAME,self.trainfd)
        a=os.fstat(self.trainrootfd);b=os.stat(self.training_root,follow_symlinks=False)
        if (a.st_dev,a.st_ino)!=(b.st_dev,b.st_ino) or not stat.S_ISDIR(b.st_mode) or stat.S_IMODE(b.st_mode)!=0o700:raise ValueError('training root replaced')
    @contextmanager
    def training_phase(self):
        self.assert_update()
        if self.trainrootfd is not None:raise ValueError('duplicate training-lock phase')
        self.trainrootfd=open_root(self.training_root)
        try:
            # Existing production manager owns this file. A missing file or
            # unexpected mode is not permission to manufacture a new lock.
            self.trainfd=acquire(self.trainrootfd,TRAINING_NAME,False)
            self.assert_held()
            yield self
        finally:
            if self.trainfd is not None:os.close(self.trainfd)
            self.trainfd=None
            os.close(self.trainrootfd);self.trainrootfd=None
    def assert_before_start(self):
        self.assert_update()
        if self.trainfd is not None or self.trainrootfd is not None:
            raise ValueError('release audit/training lock before dashboard startup')
    def __exit__(self,*exc):
        if self.trainfd is not None:os.close(self.trainfd)
        if self.trainrootfd is not None:os.close(self.trainrootfd)
        if self.updatefd is not None:os.close(self.updatefd)
        if self.rootfd is not None:os.close(self.rootfd)
        self.rootfd=self.updatefd=self.trainrootfd=self.trainfd=None
