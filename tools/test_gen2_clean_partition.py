import unittest
from gen2_clean_partition import partition_clean, GAP

U = 1_000_000
C = 1000 * U

def row(k, a=None, b=None, h=None, closed=True):
    return dict(id=k, start_us=None if a is None else a*U,
                end_us=None if b is None else b*U,
                sha256=None if h is None else h*64, closed=closed)


class CleanTransition(unittest.TestCase):
    def test_isolated_history_no_global_block(self):
        records = [row("old"), row("fresh", 1100, 1101, "a")]
        a, s = partition_clean(records, C, archived_upper_bounds={"old":500*U})
        self.assertEqual(a["old"]["prospective"], "quarantined_historical")
        self.assertEqual(a["fresh"]["prospective"], "unassigned_requires_frozen_cohort")
        self.assertFalse(s["independent_cohort_verified"])
        self.assertFalse(s["production_ready"])
        self.assertFalse(s["actual_boundary_verified"])

    def test_unknown_without_bound_blocks(self):
        a, _ = partition_clean([row("old"),row("fresh",1100,1101,"a")],C)
        self.assertEqual(a["fresh"]["prospective"],"blocked_unverified_current_scope")

    def test_bound_exact_gap_not_safe(self):
        a,_=partition_clean([row("old"),row("fresh",1000,1001,"a")],C,
                            archived_upper_bounds={"old":C-GAP})
        self.assertEqual(a["fresh"]["prospective"],"blocked_unverified_current_scope")

    def test_new_unknown_still_blocks(self):
        a,s=partition_clean([row("old"),row("new",1100,1101,None),
                             row("fresh",1300,1301,"a")],C,
                            archived_upper_bounds={"old":400*U})
        self.assertEqual(s["blocking_unverified_records"],1)
        self.assertEqual(a["fresh"]["prospective"],"blocked_unverified_current_scope")

    def test_partial_hash_transmits_quarantine(self):
        a,_=partition_clean([row("old",h="a"),row("fresh",1100,1101,"a"),
                             row("linked",1200,1201,"b")],C,
                            archived_upper_bounds={"old":500*U})
        self.assertEqual(a["fresh"]["prospective"],"quarantined_connected_component")
        self.assertEqual(a["linked"]["prospective"],"quarantined_connected_component")

    def test_transitive_time_and_hash_links_preserve_protection(self):
        a,_=partition_clean([row("held",100,101,"a"),row("alias",1100,1101,"a"),
                             row("near",1200,1201,"b")],C,protected_ids={"held"})
        self.assertEqual(a["near"]["prospective"],"protected_component")

    def test_quarantine_explicit_valid_historical_metadata(self):
        a,_=partition_clean([row("old",100,101,"a"),row("fresh",1100,1101,"a")],C,
                            archived_upper_bounds={"old":101*U})
        self.assertEqual(a["old"]["prospective"],"quarantined_historical")
        self.assertEqual(a["fresh"]["prospective"],"quarantined_connected_component")

    def test_known_old_alias_not_independent(self):
        a,_=partition_clean([row("old",100,101,"a"),row("fresh",1100,1101,"a")],C)
        self.assertEqual(a["fresh"]["prospective"],"historically_connected")
        self.assertEqual(a["old"]["prospective"],"historical_requires_separate_fit_audit")

    def test_prior_exposure_remains_excluded(self):
        a,_=partition_clean([row("fresh",1100,1101,"a")],C,prior_exposed_hashes={"a"*64})
        self.assertEqual(a["fresh"]["prospective"],"historically_connected")

    def test_bridge_not_prospective(self):
        a,_=partition_clean([row("bridge",999,1001,"a"),row("near",1002,1003,"b")],C)
        self.assertEqual(a["bridge"]["prospective"],"bridge_not_prospective")
        self.assertEqual(a["near"]["prospective"],"historically_connected")

    def test_contradictory_bound_rejected(self):
        with self.assertRaises(ValueError):
            partition_clean([row("old",300,500,"a")],C,archived_upper_bounds={"old":400*U})

    def test_physical_hash_unknown_still_retains_partial_time_links(self):
        a,_=partition_clean([row("old",200,201,None),row("related",250,251,"a"),
                             row("fresh",1500,1501,"a")],C,
                            archived_upper_bounds={"old":201*U})
        self.assertEqual(a["fresh"]["prospective"],"quarantined_connected_component")

    def test_summary_no_identifiers_and_conserves_count(self):
        _,s=partition_clean([row("secret-old"),row("secret-fresh",1500,1501,"f")],C,
                             archived_upper_bounds={"secret-old":500*U})
        self.assertNotIn("secret",repr(s))
        self.assertEqual(sum(s["dispositions"].values()),2)
        self.assertFalse(s["training_membership_verified"])


if __name__=="__main__":
    unittest.main()
