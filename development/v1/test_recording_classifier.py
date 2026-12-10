import unittest
from recording_classifier import classify,evaluate,experiment
class Tests(unittest.TestCase):
    def test_missing(self): self.assertEqual(classify([], .1,.8),"uncertain")
    def test_isolated(self): self.assertNotEqual(classify([0]*99+[.99],.1,.8),"likely_noise")
    def test_noise(self): self.assertEqual(classify([.01]*20,.1,.8),"likely_noise")
    def test_bark(self): self.assertEqual(classify([.9]*20,.1,.8),"likely_bark")
    def test_leakage(self):
        row=dict(recording="a",group="day1",label="bark",scores=[.9])
        with self.assertRaises(ValueError): experiment([row],[row])
    def test_independent(self):
        d=[dict(recording="a",group="day1",label="bark",scores=[.9]),dict(recording="b",group="day1",label="other",scores=[.01])]
        t=[dict(recording="c",group="day2",label="bark",scores=[.9]),dict(recording="d",group="day2",label="other",scores=[.01])]
        self.assertEqual(experiment(d,t)["independent"]["bark_retained"],1)
if __name__=="__main__": unittest.main()
