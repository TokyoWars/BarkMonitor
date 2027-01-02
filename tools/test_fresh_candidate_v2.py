import contextlib
import io
import json
import unittest
from unittest.mock import patch
import fresh_candidate_v2 as app

class CandidateEntryTests(unittest.TestCase):
    def test_insufficient_data_does_not_save_or_activate(self):
        with patch.object(app,'run',return_value=({'state':'insufficient_development_validation','production_ready':False},None)) as run, \
             patch.object(app,'save_private') as save,contextlib.redirect_stdout(io.StringIO()) as out:
            app.main()
        self.assertTrue(run.call_args.kwargs['candidate_v2']);save.assert_not_called()
        self.assertFalse(json.loads(out.getvalue())['production_ready'])
    def test_model_is_saved_only_to_private_research_path(self):
        with patch.object(app,'run',return_value=({'state':'research_fit_complete','production_ready':False},{'production_ready':False})), \
             patch.object(app,'save_private',return_value='/private/research') as save,contextlib.redirect_stdout(io.StringIO()) as out:
            app.main()
        save.assert_called_once();self.assertEqual(json.loads(out.getvalue())['private_research_directory'],'/private/research')

if __name__=='__main__':unittest.main()
