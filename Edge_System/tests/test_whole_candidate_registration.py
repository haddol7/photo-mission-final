import unittest

import numpy as np

from capture import Registration
from foreground import Segmentation, covers_candidate


class WholeCandidateRegistrationTests(unittest.TestCase):
    def test_tight_detector_box_rejects_label_and_neighbor(self):
        box = (.25, .10, .40, .80)

        def mask_at(x, y, w, h):
            mask = np.zeros((100, 100), dtype=np.uint8)
            mask[y:y+h, x:x+w] = 255
            return Segmentation(mask, (x/100, y/100, w/100, h/100), .9, "fixture")

        self.assertTrue(covers_candidate(mask_at(26, 12, 38, 76), box))
        self.assertFalse(covers_candidate(mask_at(35, 32, 22, 40), box))
        self.assertFalse(covers_candidate(mask_at(25, 12, 62, 76), box))

    def test_missing_candidate_does_not_save_an_observation(self):
        capture = Registration(whole_candidate=True)
        capture.set_region((.25, .10, .40, .80))
        missing = capture.observe_candidate(np.zeros((100, 100, 3), dtype=np.uint8), 1., None)
        self.assertEqual(missing.captured_views, 0)
        self.assertFalse(missing.ready)
        self.assertIsNone(capture.observed_region)
