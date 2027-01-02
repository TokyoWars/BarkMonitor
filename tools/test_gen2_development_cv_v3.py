import unittest
from unittest.mock import patch
import gen2_development_cv_v3 as cv

class DevelopmentCVTests(unittest.TestCase):
    def setUp(self):
        self.examples=[]
        for i in range(18):
            label=('T','N','O')[i%3]
            score={'T':0.8,'N':0.55,'O':0.65}[label]
            self.examples.append(('group-%d'%i,label,[float(i),score]+[0.0]*16))

    def test_group_holdout_and_threshold_are_development_only(self):
        def fit(xs,ys,return_trees):
            self.assertTrue(return_trees);return {x[0] for x in xs}
        def probability(training_groups,feature):
            self.assertNotIn(feature[0],training_groups)
            return feature[1]
        with patch.object(cv,'forest_fit',side_effect=fit),patch.object(cv,'forest_probability',side_effect=probability):
            report=cv.select_threshold(self.examples)
        self.assertEqual(report['threshold'],0.8)
        self.assertEqual(report['selection'],'development_group_cv_only')
        self.assertFalse(report['independent_validation']);self.assertFalse(report['production_ready'])
        self.assertGreater(next(c for c in report['curves'] if c['threshold']==0.8)['other_dog_groups'],0)

    def test_fails_when_no_development_threshold_reaches_recall_target(self):
        with patch.object(cv,'forest_fit',return_value=[]),patch.object(cv,'forest_probability',return_value=0.1):
            result=cv.select_threshold(self.examples)
        self.assertEqual(result['state'],'no_threshold_meets_rule')
        self.assertIsNone(result['threshold']);self.assertEqual(len(result['curves']),5)
        self.assertEqual(result['curves'][0]['target_group_mean_recall'],0.0)
        self.assertFalse(result['production_ready'])

    def test_refuses_fewer_than_three_groups_in_a_class(self):
        examples=[('target','T',[0.0]*18)]+[('noise-%d'%i,'N',[0.0]*18) for i in range(3)]
        with self.assertRaisesRegex(ValueError,'insufficient groups per'):cv.select_threshold(examples)

    def test_rejects_nonfinite_features(self):
        self.examples[0][2][1]=float('nan')
        with self.assertRaisesRegex(ValueError,'invalid example'):cv.select_threshold(self.examples)

    def test_real_rc72_forest_completes_grouped_development_fit(self):
        examples=[('group-%02d'%i,('T','N','O')[i%3],
                   [1.0 if i%3==0 else 0.0]*18) for i in range(18)]
        result=cv.select_threshold(examples)
        selected=next(c for c in result['curves'] if c['threshold']==result['threshold'])
        self.assertEqual(selected['target_group_mean_recall'],1.0)
        self.assertEqual(selected['non_target_macro_false_positive'],0.0)
        self.assertFalse(result['production_ready'])

    def test_extended_32_feature_vectors_are_supported(self):
        examples=[('group-%02d'%i,('T','N','O')[i%3],
                   [1.0 if i%3==0 else 0.0]*32) for i in range(18)]
        result=cv.select_threshold(examples)
        self.assertEqual(result['feature_dimensions'],32)
        self.assertFalse(result['production_ready'])

    def test_mixing_feature_recipes_is_rejected(self):
        self.examples[0][2].extend([0.0]*14)
        with self.assertRaisesRegex(ValueError,'mixed feature recipes'):cv.select_threshold(self.examples)

if __name__=='__main__':unittest.main()
