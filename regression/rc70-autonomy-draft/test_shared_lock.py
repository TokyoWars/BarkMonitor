import ast,fcntl,hashlib,os,pathlib,stat,tempfile,unittest
from shared_lock import UpdateLock,UPDATE_NAME,TRAINING_NAME
# Exact archived RC72 reproduction's Manager class, AST-only (not its
# executable reproduction, no actual dashboard, no real lock or HOME).
p=pathlib.Path(__file__).with_name('rc72-launch-lock-repro.py')
seed=p.read_bytes()
assert hashlib.sha256(seed).hexdigest()=='ce1b8085013f7b1a2519b56a5427042abe73f4ca474442456a530cd57ea5711b'
node=next(x for x in ast.parse(seed).body if isinstance(x,ast.ClassDef) and x.name=='Manager')
ns={'os':os,'fcntl':fcntl,'stat':stat}
exec(compile(ast.Module(body=[node],type_ignores=[]),'archived-RC72-manager-lock','exec'),ns)
Manager=ns['Manager']
class LockTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.grant=self.root/'grant';self.grant.mkdir(mode=0o700)
        self.manager=Manager(self.root);self.manager.root.chmod(0o700)
        fd=self.manager.lock();os.close(fd)
    def lock(self):return UpdateLock(self.grant,self.manager.root)
    def test_exact_rc72_audit_lock_blocks_stage(self):
        fd=self.manager.lock()
        try:
            with self.lock() as l:
                with self.assertRaises(BlockingIOError):
                    with l.training_phase():self.fail('audit lock held')
        finally:os.close(fd)
    def test_stage_blocks_exact_rc72_audit_lock(self):
        with self.lock() as l:
            with l.training_phase():
                l.assert_held()
                with self.assertRaises(BlockingIOError):self.manager.lock()
    def test_startup_handoff_releases_training_but_not_update(self):
        with self.lock() as l:
            with l.training_phase():
                with self.assertRaises(ValueError):l.assert_before_start()
            l.assert_before_start()
            # The same archived lock is available to the startup probe.
            fd=self.manager.lock();os.close(fd)
            with self.assertRaises(BlockingIOError):
                with self.lock():self.fail('other update')
    def test_missing_training_file_blocks_without_creation(self):
        p=self.manager.root/TRAINING_NAME;p.unlink()
        with self.lock() as l:
            with self.assertRaises(FileNotFoundError):
                with l.training_phase():pass
        self.assertFalse(p.exists())
    def test_lock_replacement_detected(self):
        with self.lock() as l:
            with l.training_phase():
                p=self.manager.root/TRAINING_NAME;p.rename(self.manager.root/'old')
                p.touch(mode=0o600)
                with self.assertRaises(ValueError):l.assert_held()
    def test_symlink_training_file_rejected(self):
        p=self.manager.root/TRAINING_NAME;p.unlink();p.symlink_to('/dev/null')
        with self.lock() as l:
            with self.assertRaises(OSError):
                with l.training_phase():pass
    def test_insecure_update_root_rejected(self):
        self.grant.chmod(0o755)
        with self.assertRaises(ValueError):
            with self.lock():pass
    def test_revoke_or_concurrent_install_serialized(self):
        with self.lock():
            with self.assertRaises(BlockingIOError):
                with self.lock():pass
    def test_lock_not_held_outside_scope(self):
        l=self.lock()
        with self.assertRaises(ValueError):l.assert_held()
        with l:
            with self.assertRaises(ValueError):l.assert_held()
        with self.assertRaises(ValueError):l.assert_update()
