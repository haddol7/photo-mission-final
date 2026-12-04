"""Regression checks for query-to-reference color alignment in the frozen candidate."""

from pathlib import Path
import sys
import unittest

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(1, str(ROOT / "final_project/Edge_System/tests"))
from capture import Registration, Target, Verification, aligned_color_signature, color_conflict, color_signature
from test_capture import patterned_object, translate
from fixture_foreground import FixtureForegroundCase


def panel():
    image = np.zeros((180, 180, 3), dtype=np.uint8)
    image[:, :90] = (20, 25, 180)
    image[:, 90:] = (20, 150, 25)
    return image


class AlignedColorTests(FixtureForegroundCase):
    def test_same_panel_quarter_turn_preserves_colors(self):
        image = panel()
        rotated = cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
        transform = np.array([[0, -1, 179 / 180], [1, 0, 0], [0, 0, 1]], dtype=float)
        actual = aligned_color_signature(rotated, (0, 0, 1, 1), transform)
        self.assertFalse(color_conflict(color_signature(image, (0, 0, 1, 1)), actual))

    def test_perspective_preserves_colors(self):
        image = panel()
        source = np.array([[0, 0], [179, 0], [179, 179], [0, 179]], dtype=np.float32)
        destination = np.array([[25, 6], [169, 21], [176, 167], [5, 151]], dtype=np.float32)
        pixels = cv2.getPerspectiveTransform(source, destination)
        normalizer = np.diag([1 / 180, 1 / 180, 1])
        transform = normalizer @ pixels @ np.linalg.inv(normalizer)
        changed = cv2.warpPerspective(image, pixels, (180, 180))
        actual = aligned_color_signature(changed, (0, 0, 1, 1), transform)
        self.assertFalse(color_conflict(color_signature(image, (0, 0, 1, 1)), actual))

    def test_legacy_color_grid_distinguishes_equal_histograms_with_wrong_layout(self):
        image = panel()
        actual = aligned_color_signature(image[:, ::-1], (0, 0, 1, 1), np.eye(3))
        reference = color_signature(image, (0, 0, 1, 1))
        self.assertLess(cv2.compareHist(reference[0], actual[0], cv2.HISTCMP_BHATTACHARYYA), 1e-5)
        self.assertTrue(color_conflict(reference, actual))

    def test_normal_exposure_and_white_balance_preserve_colors(self):
        image = panel()
        for shift in (np.array([0.45, 0.45, 0.45]), np.array([1.10, 0.90, 1.02])):
            changed = np.clip(np.rint(image * shift), 0, 255).astype(np.uint8)
            actual = aligned_color_signature(changed, (0, 0, 1, 1), np.eye(3))
            self.assertFalse(color_conflict(color_signature(image, (0, 0, 1, 1)), actual))

    def test_rotated_planar_fixture_keeps_color_match_without_auto_approval(self):
        from test_multiview_registration import registration_sequence

        image = patterned_object(1234)
        gray = image.astype(np.float32)
        gray[:, :320] *= np.array([0.5, 0.5, 1.0])
        gray[:, 320:] *= np.array([0.5, 1.0, 0.5])
        image = gray.astype(np.uint8)
        registration = Registration()
        for index, frame in enumerate(registration_sequence(image)):
            guide = registration.observe(frame, index * 0.5)
        self.assertTrue(guide.ready, guide.reason)
        target = Target.decode(registration.finish().target)
        verification = Verification(target)
        verification.observe(image, 0)
        guide = verification.observe(cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE), 0.4)
        self.assertFalse(guide.ready)
        outcome = verification.finish()
        self.assertEqual(outcome.status, "review")
        self.assertEqual(outcome.metrics["chromatic_conflicts"], 0)
        self.assertEqual(outcome.metrics["matched_samples"], 2)
        self.assertFalse(outcome.metrics["observed_spatial"])


if __name__ == "__main__":
    unittest.main()
