import hashlib
import inspect
import math
import unittest
from gen2_extended_features import extra_acoustic_features

class ExtendedFeaturesTests(unittest.TestCase):
    def test_exact_rc72_function_and_valid_audio(self):
        src=inspect.getsource(extra_acoustic_features).rstrip('\n')
        self.assertEqual(hashlib.sha256(src.encode()).hexdigest(),'0c2d6a6ee807a6e9a3105056ecc02f9f66f755c5ab7b7ccd16a34110ddfa479c')
        result=extra_acoustic_features([int(12000*math.sin(i/20)) for i in range(24000)])
        self.assertEqual(len(result),14);self.assertTrue(all(math.isfinite(x) for x in result))
    def test_silence_is_not_a_feature_vector(self):
        with self.assertRaises(ValueError):extra_acoustic_features([0]*24000)

if __name__=='__main__':unittest.main()
