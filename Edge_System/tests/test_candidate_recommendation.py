import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from candidate_appearance import RegisteredSurface
from candidate_recommendation import CandidateRecommendation


class Hints(unittest.TestCase):
    def test_new_marking_requires_comparable_light(self):
        reference = np.full((80, 80, 3), 160, np.uint8)
        mask = np.full((80, 80), 255, np.uint8)
        target = SimpleNamespace(reference_images=[SimpleNamespace(rgb=reference, mask=mask)] * 3)
        surface = RegisteredSurface(target)
        marked = reference.copy()
        marked[20:44, 20:44] = (20, 30, 245)
        self.assertIsNone(surface.novel_hue(reference, mask, (0, 0, 1, 1)))
        self.assertIsNotNone(surface.novel_hue(marked, mask, (0, 0, 1, 1)))
        self.assertIsNone(surface.novel_hue(marked // 3, mask, (0, 0, 1, 1)))

    def test_fresh_unique_tracks_only(self):
        image = np.zeros((100, 100, 3), dtype=np.uint8)
        proposals = [dict(id=1, label='bottle', box=[.1, .3, .3, .7]),
                     dict(id=2, label='bottle', box=[.7, .3, .9, .7])]
        class StubVerifier:
            def __init__(self, target):
                self.last_segmentation = SimpleNamespace(bbox=(.4,.3,.2,.4), valid=False)
                self.count = 0
            def observe(self, image, timestamp):
                self.count += 1
                return SimpleNamespace(ready=self.count >= 2)
        with patch('candidate_recommendation.Verification', StubVerifier):
            observer = CandidateRecommendation(SimpleNamespace(reference_images=[]))
            self.assertIsNone(observer.observe(image, 0, proposals[:1]))
            self.assertEqual(observer.observe(image, .5, proposals[:1]), 1)
            self.assertEqual(observer.observe(image, 1, proposals), 1)
            self.assertIsNone(observer.observe(image, 1.5, proposals))
            self.assertIsNone(observer.observe(image, 4.5, proposals[:1]))
            self.assertIsNone(observer.observe(image, 5, []))
            self.assertIsNone(observer.observe(image, 5.5, proposals[:1]))
