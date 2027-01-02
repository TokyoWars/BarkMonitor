import unittest
from unittest.mock import patch
import gen2_calibrated_cv as cv

class TestCalibration(unittest.TestCase):
    def examples(self):
        return [(str(g),label,[p]*32) for g in range(9)
                for label,p in [('T',0.4),('N',0.1),('O',0.2)]]
    def test_below_half_threshold(self):
        with patch.object(cv,'forest_fit',return_value=None),patch.object(cv,'forest_probability',side_effect=lambda _,x:x[0]):
            r=cv.select_threshold(self.examples())
        self.assertEqual(r['state'],'threshold_selected')
        self.assertLess(r['threshold'],0.5)
        self.assertEqual(r['selected']['other_dog_false_positive'],0)
        self.assertFalse(r['production_ready'])
    def test_indistinguishable_classes_fail_closed(self):
        rows=[(g,y,[0.3]*32) for g,y,_ in self.examples()]
        with patch.object(cv,'forest_fit',return_value=None),patch.object(cv,'forest_probability',return_value=0.3):
            self.assertIsNone(cv.select_threshold(rows)['threshold'])
    def test_invalid_features_and_groups(self):
        for rows in [[],[('a','T',[0]*18)],[('a','T',[float('nan')]*32)]]:
            with self.assertRaises(ValueError):cv.select_threshold(rows)

if __name__=='__main__':unittest.main()
