"""Previously observed graph-expansion poisoning cases stay blocked by V1."""

import unittest

import numpy as np

from capture import Registration, Target
from test_capture import patterned_object
from test_multiview_registration import registration_sequence
from fixture_foreground import FixtureForegroundCase


class LargeSharedLabelTests(FixtureForegroundCase):
    def test_large_label_substitution_cannot_complete_registration(self):
        original = patterned_object(1234)
        wrong = patterned_object(9090)
        wrong[120:400, 170:470] = original[120:400, 170:470]
        legitimate = registration_sequence(original, extra=True)
        substituted = registration_sequence(wrong, extra=True)
        for prefix in (2, 3):
            with self.subTest(valid_initial_views=prefix):
                registration = Registration()
                for index, image in enumerate(legitimate[:prefix] + substituted[prefix:]):
                    registration.observe(image, index*0.5)
                self.assertEqual(registration.finish().status, "retry")

    def test_large_label_optional_views_do_not_change_ready_reference(self):
        original = patterned_object(1234)
        wrong = patterned_object(9090)
        wrong[120:400, 150:490] = original[120:400, 150:490]
        registration = Registration()
        for index, image in enumerate(registration_sequence(original)):
            registration.observe(image, index*0.5)
        before = Target.decode(registration.finish().target)
        for index, image in enumerate(registration_sequence(wrong, extra=True)[5:], start=5):
            registration.observe(image, index*0.5)
        after = Target.decode(registration.finish().target)
        self.assertEqual(len(before.views), 5)
        self.assertEqual(len(after.views), 5)
        for first, retained in zip(before.views, after.views, strict=True):
            np.testing.assert_array_equal(first.points, retained.points)
            np.testing.assert_array_equal(first.descriptors, retained.descriptors)


if __name__ == "__main__":
    unittest.main()
