import os
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gen2_build_dashboard_preflight_draft as builder
import gen2_authenticated_stage as bridge

HERE = Path(__file__).parent
BASE = Path(os.environ['GEN2_RC72_SOURCE']).read_bytes()

class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.candidate=builder.build(BASE,HERE)

    def setUp(self):
        self.lock=SimpleNamespace(assert_held=Mock())
        self.release=Mock()
        self.release.status.return_value={'selected_for_next_start':'old'}
        self.release.db.return_value.__enter__=Mock(return_value=None)
        self.release.db.return_value.__exit__=Mock(return_value=False)
        self.release.verified.return_value={'manifest':{}}
        self.release.payload_path.return_value=Path('/unused')
        self.release.regular.return_value=BASE
        self.receipt=SimpleNamespace(source_sha='a'*64,rc=73)
        self.kw=dict(release=self.release,lock=self.lock,grant_root='/unused',receipt_raw=b'{}',signature=b'sig',now=1,
            commit='a'*40,package_raw=b'pkg',expected_active='old',reconstruct=lambda a,b:b'',rc72_source=BASE,source_dir=HERE)

    @patch.object(bridge,'stage_pinned')
    @patch.object(bridge,'verify_candidate')
    @patch.object(bridge,'bind')
    @patch.object(bridge,'verify')
    @patch.object(bridge,'read_grant')
    def test_draft_version_blocks_before_staging(self,grant,verify,bind,candidate,stage):
        grant.return_value={'key':'fixed'};verify.return_value=self.receipt
        bind.return_value=SimpleNamespace(dashboard_bytes=self.candidate)
        with self.assertRaisesRegex(ValueError,'version'): bridge.authenticated_stage(**self.kw)
        candidate.assert_called_once();stage.assert_not_called()
        self.assertEqual(bridge.dashboard_version(self.candidate),'2.2.0-rc72')

    @patch.object(bridge,'stage_pinned')
    @patch.object(bridge,'verify',side_effect=ValueError('signature'))
    @patch.object(bridge,'read_grant',return_value={'key':'fixed'})
    def test_unverified_signature_never_stages(self,grant,verify,stage):
        with self.assertRaises(ValueError):bridge.authenticated_stage(**self.kw)
        stage.assert_not_called();self.release.status.assert_not_called()

    def test_version_missing_or_duplicate_fails(self):
        for source in (b'x=1', b"DASHBOARD_VERSION='a'\nDASHBOARD_VERSION='b'\n"):
            with self.assertRaises(ValueError): bridge.dashboard_version(source)

if __name__=='__main__':unittest.main()
