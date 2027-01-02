import contextlib
import io
import json
import unittest
from unittest.mock import patch
import fresh_candidate_v3 as app

class CandidateV3Tests(unittest.TestCase):
    def test_no_qualifying_model_is_not_saved(self):
        with patch.object(app,'run',return_value=({'state':'insufficient_development_validation','production_ready':False},None)) as run, \
             patch.object(app,'save_private') as save,contextlib.redirect_stdout(io.StringIO()) as out:
            app.main()
        self.assertTrue(run.call_args.kwargs['candidate_v2'])
        self.assertTrue(run.call_args.kwargs['extended_features'])
        save.assert_not_called();self.assertFalse(json.loads(out.getvalue())['production_ready'])

if __name__=='__main__':unittest.main()
