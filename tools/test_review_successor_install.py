"""Exercise the new candidate through the real manager in an isolated directory."""
import unittest
from unittest.mock import patch
import gen2_build_review_successor as candidate
import gen2_review_authenticated_stage as stage
import test_real_release_updater_integration as real
import test_rc73_real_signed_manager as signed


def suite():
    return unittest.defaultTestLoader.loadTestsFromNames([
        'test_real_release_updater_integration.IsolatedRealManagerTests',
        'test_rc73_real_signed_manager.SignedRealManagerTests',
    ])


if __name__ == '__main__':
    with patch.object(real, 'builder', candidate), patch.object(signed, 'authenticated_stage', stage.authenticated_stage):
        result = unittest.TextTestRunner(verbosity=2).run(suite())
    raise SystemExit(not result.wasSuccessful())
