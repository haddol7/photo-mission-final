"""Exercise the capture path on generated inputs with no claim of real-camera testing."""

import json
import unittest

import cv2
import numpy as np

from capture import Registration, Target, Verification
from matching import DEFAULT_REGION, Features, has_spatial_evidence, parse_region
from fixture_foreground import FixtureForegroundCase


def patterned_object(seed):
    generator = np.random.default_rng(seed)
    image = np.full((520, 640, 3), 155, dtype=np.uint8)
    cv2.rectangle(image, (133, 109), (506, 410), (215, 215, 215), -1)
    for _ in range(110):
        x = int(generator.integers(147, 498))
        y = int(generator.integers(120, 400))
        radius = int(generator.integers(3, 11))
        intensity = int(generator.integers(20, 185))
        color = (intensity,) * 3
        if radius % 2:
            cv2.circle(image, (x, y), radius, color, -1)
        else:
            cv2.rectangle(image, (x - radius, y - radius), (x + radius, y + radius), color, -1)
    return image


def translate(image, dx):
    matrix = np.array([[1, 0, dx], [0, 1, 0]], dtype=np.float32)
    return cv2.warpAffine(image, matrix, image.shape[1::-1], borderValue=(155, 155, 155))


class CaptureTests(FixtureForegroundCase):
    @classmethod
    def setUpClass(cls):
        cls.object = patterned_object(1234)
        cls.shifted = translate(cls.object, -45)

    def register(self):
        from test_multiview_registration import registration_sequence

        capture = Registration()
        first = capture.observe(self.object, 0)
        self.assertEqual(first.direction, "right")
        self.assertFalse(first.ready)
        self.assertFalse(capture.observe(self.object, 0.5).ready)
        self.assertFalse(capture.observe(translate(self.object, 45), 0.7).ready)
        for index, frame in enumerate(registration_sequence(self.object)[1:], start=1):
            guide = capture.observe(frame, 1 + index * 0.5)
        self.assertTrue(guide.ready, guide.reason)
        outcome = capture.finish()
        self.assertEqual(outcome.status, "registered")
        self.assertTrue(outcome.image.startswith(b"\xff\xd8"))
        self.assertEqual(json.loads(json.dumps(outcome.metrics))["views"], 5)
        return Target.decode(outcome.target)

    def test_planar_target_matches_but_does_not_automatically_prove_presence(self):
        reference = self.register()
        self.assertEqual(len(reference.views), 5)
        self.assertFalse(reference.spatial)
        check = Verification(reference)
        self.assertFalse(check.observe(self.object, 0).ready)
        self.assertFalse(check.observe(self.shifted, 0.4).ready)
        outcome = check.finish()
        self.assertEqual(outcome.status, "review")
        self.assertEqual(outcome.metrics["matched_samples"], 2)
        self.assertFalse(outcome.metrics["observed_spatial"])

    def test_clear_unrelated_objects_do_not_pass(self):
        reference = self.register()
        check = Verification(reference)
        for time in (0.0, 0.4, 0.8):
            check.observe(patterned_object(805), time)
        self.assertEqual(check.finish().status, "rejected")

    def test_static_appearance_requests_another_observation(self):
        reference = self.register()
        check = Verification(reference)
        for timestamp in (0, 0.4, 0.8):
            self.assertFalse(check.observe(self.object, timestamp).ready)
        self.assertEqual(check.finish().status, "retry")

    def test_later_unrelated_candidate_invalidates_previously_matched_capture(self):
        reference = self.register()
        check = Verification(reference)
        check.observe(self.object, 0)
        self.assertFalse(check.observe(self.shifted, 0.4).ready)
        self.assertEqual(check.finish().status, "review")
        wrong_object = patterned_object(805)
        for timestamp in (0.8, 1.2, 1.6):
            self.assertFalse(check.observe(wrong_object, timestamp).ready)
        outcome = check.finish()
        self.assertEqual(outcome.status, "rejected")
        self.assertEqual(outcome.metrics["matched_samples"], 2)
        self.assertEqual(outcome.metrics["current_matching_samples"], 0)

    def test_shared_label_is_insufficient_for_whole_object(self):
        reference = self.register()
        check = Verification(reference)
        wrong_object = patterned_object(9090)
        wrong_object[206:356, 235:411] = self.object[206:356, 235:411]
        shifted_wrong = translate(wrong_object, -45)
        for index, image in enumerate((wrong_object, shifted_wrong, wrong_object)):
            self.assertFalse(check.observe(image, index * 0.4).ready)
        self.assertIn(check.finish().status, ("review", "rejected"))

    def test_dark_frame_retries_and_bad_roi_or_artifact_is_rejected(self):
        dark = np.zeros_like(self.object)
        capture = Registration()
        self.assertEqual(capture.observe(dark, 0).direction, "hold")
        self.assertEqual(capture.finish().status, "retry")
        with self.assertRaises(ValueError):
            parse_region((0.2, 0.2, float("inf"), 0.6))
        with self.assertRaises(ValueError):
            Target.decode(b"invalid")

    def test_nonplanar_tracks_are_distinct_from_flat_constant_depth(self):
        generator = np.random.default_rng(42)
        points = generator.uniform(0.30, 0.7, size=(90, 2)).astype(np.float32)
        descriptors = generator.uniform(0.0, 240.0, size=(90, 128)).astype(np.float32)
        reference = Features(points, descriptors, DEFAULT_REGION)
        flat = points - np.array((0.045, 0.0), dtype=np.float32)
        spatial = points.copy()
        spatial[:, 0] -= generator.uniform(0.02, 0.12, size=90).astype(np.float32)
        self.assertIs(has_spatial_evidence(reference, Features(flat, descriptors, DEFAULT_REGION)), False)
        self.assertIs(has_spatial_evidence(reference, Features(spatial, descriptors, DEFAULT_REGION)), True)
