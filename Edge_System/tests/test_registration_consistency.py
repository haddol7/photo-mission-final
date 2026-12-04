"""Registration must not learn a new object merely because one printed label matches."""

import unittest

import cv2
import numpy as np

from capture import Registration, Target
from matching import DEFAULT_REGION, FeatureExtractor, coverage
from test_capture import patterned_object
from test_multiview_registration import registration_sequence
from fixture_foreground import FixtureForegroundCase


class RegistrationConsistencyTests(FixtureForegroundCase):
    @classmethod
    def setUpClass(cls):
        cls.original = patterned_object(1234)

    def observe_sequence(self, images):
        registration = Registration()
        for index, image in enumerate(images):
            registration.observe(image, index * 0.5)
        return registration

    def wrong_with_shared_label(self, bounds):
        wrong = patterned_object(9090)
        top, bottom, left, right = bounds
        wrong[top:bottom, left:right] = self.original[top:bottom, left:right]
        return wrong

    def test_slim_textured_target_can_still_register(self):
        image = np.full((520, 640, 3), 155, np.uint8)
        generator = np.random.default_rng(123)
        cv2.rectangle(image, (297, 110), (343, 410), (225, 225, 225), -1)
        for _ in range(95):
            x = int(generator.integers(301, 339))
            y = int(generator.integers(115, 405))
            cv2.circle(image, (x, y), int(generator.integers(1, 4)), (20, 20, 20), -1)
        reference = FeatureExtractor().describe(image).features.inside(DEFAULT_REGION)
        footprint = coverage(reference.points, reference.region)
        self.assertGreaterEqual(footprint, 0.075)
        self.assertLess(footprint, 0.14)
        registration = self.observe_sequence(registration_sequence(image))
        self.assertEqual(registration.finish().status, "registered")
        self.assertEqual(len(registration.views), 5)

    def test_unrelated_object_cannot_advance_registration(self):
        wrong = patterned_object(805)
        registration = self.observe_sequence([self.original] + registration_sequence(wrong)[1:])
        self.assertEqual(len(registration.views), 1)
        self.assertEqual(registration.finish().status, "retry")

    def test_small_shared_label_cannot_advance_registration(self):
        wrong = self.wrong_with_shared_label((206, 356, 235, 411))
        registration = self.observe_sequence([self.original] + registration_sequence(wrong)[1:])
        self.assertEqual(len(registration.views), 1)
        self.assertEqual(registration.finish().status, "retry")

    def test_shared_printed_label_cannot_poison_reference_bank(self):
        for bounds in ((170, 350, 220, 420), (160, 360, 210, 430), (150, 370, 190, 450)):
            with self.subTest(shared_label_bounds=bounds):
                wrong = self.wrong_with_shared_label(bounds)
                registration = self.observe_sequence([self.original] + registration_sequence(wrong)[1:])
                self.assertTrue(registration.ready_target is None, "An unrelated body entered the reference bank through its shared label")
                self.assertEqual(registration.finish().status, "retry")

    def test_substitution_after_two_valid_views_cannot_complete_registration(self):
        wrong = self.wrong_with_shared_label((170, 350, 220, 420))
        original_views = registration_sequence(self.original)
        wrong_views = registration_sequence(wrong)
        registration = self.observe_sequence(original_views[:2] + wrong_views[2:])
        self.assertTrue(registration.ready_target is None, "A shared-label substitution completed an existing reference bank")
        self.assertEqual(registration.finish().status, "retry")

    def test_shared_label_cannot_contaminate_optional_views_after_readiness(self):
        for bounds in ((170, 350, 220, 420), (160, 360, 210, 430), (150, 370, 190, 450)):
            with self.subTest(shared_label_bounds=bounds):
                registration = self.observe_sequence(registration_sequence(self.original))
                before = Target.decode(registration.finish().target)
                self.assertEqual(len(before.views), 5)
                wrong = self.wrong_with_shared_label(bounds)
                for index, image in enumerate(registration_sequence(wrong, extra=True)[5:], start=5):
                    registration.observe(image, index * 0.5)
                outcome = registration.finish()
                self.assertEqual(outcome.status, "registered")
                after = Target.decode(outcome.target)
                self.assertEqual(len(after.views), 5, "Optional frames from another object polluted an already ready target")
                for original_view, retained_view in zip(before.views, after.views, strict=True):
                    np.testing.assert_array_equal(original_view.points, retained_view.points)
                    np.testing.assert_array_equal(original_view.descriptors, retained_view.descriptors)


if __name__ == "__main__":
    unittest.main()
