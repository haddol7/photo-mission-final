"""Raw exposure checks must distinguish dark surfaces from low-light captures."""

import unittest

import cv2
import numpy as np

from capture import Registration
from matching import DEFAULT_REGION, FeatureExtractor, coverage
from test_multiview_registration import registration_sequence
from fixture_foreground import FixtureForegroundCase


def dark_textured_surface(seed=72017):
    image = np.full((520, 640, 3), 185, np.uint8)
    cv2.rectangle(image, (128, 104), (511, 415), (12, 12, 12), -1)
    generator = np.random.default_rng(seed)
    for _ in range(180):
        x = int(generator.integers(145, 495))
        y = int(generator.integers(120, 400))
        radius = int(generator.integers(3, 10))
        value = int(generator.integers(165, 241))
        if radius % 2:
            cv2.circle(image, (x, y), radius, (value,) * 3, -1)
        else:
            cv2.rectangle(image, (x-radius, y-radius), (x+radius, y+radius), (value,) * 3, -1)
    return image


def crop_of(frame):
    rows, columns = frame.gray.shape
    x, y, width, height = DEFAULT_REGION
    return frame.gray[round(y*rows):round((y+height)*rows), round(x*columns):round((x+width)*columns)]


class DarkSurfaceQualityTests(FixtureForegroundCase):
    @classmethod
    def setUpClass(cls):
        cls.extractor = FeatureExtractor()
        cls.image = dark_textured_surface()

    def test_dark_surface_with_bright_details_is_clear_with_real_akaze(self):
        frame = self.extractor.describe(self.image)
        crop = crop_of(frame)
        features = frame.features.inside(DEFAULT_REGION)
        self.assertGreater(float(np.mean(crop < 30)), 0.65)
        self.assertGreaterEqual(features.count, 22)
        self.assertGreaterEqual(coverage(features.points, DEFAULT_REGION), 0.065)
        self.assertEqual(frame.quality(DEFAULT_REGION), "clear")

    def test_dark_surface_keeps_strict_five_view_registration(self):
        registration = Registration()
        for index, image in enumerate(registration_sequence(self.image)):
            registration.observe(image, index*0.5)
        self.assertEqual(registration.finish().status, "registered")
        self.assertEqual(len(registration.views), 5)

    def test_another_clear_dark_surface_cannot_replace_initial_target(self):
        wrong = dark_textured_surface(4021)
        self.assertEqual(self.extractor.describe(wrong).quality(DEFAULT_REGION), "clear")
        registration = Registration()
        sequence = [self.image] + registration_sequence(wrong)[1:]
        for index, image in enumerate(sequence):
            registration.observe(image, index*0.5)
        self.assertEqual(registration.finish().status, "retry")
        self.assertEqual(len(registration.views), 1)

    def test_uniform_dark_frame_remains_underexposed(self):
        frame = self.extractor.describe(np.full_like(self.image, 20))
        self.assertEqual(frame.quality(DEFAULT_REGION), "too_dark")

    def test_low_luminance_sensor_noise_remains_underexposed(self):
        noise = np.random.default_rng(88).integers(0, 36, self.image.shape, dtype=np.uint8)
        frame = self.extractor.describe(noise)
        self.assertEqual(frame.quality(DEFAULT_REGION), "too_dark")

    def test_dim_low_contrast_noise_cannot_be_clear(self):
        noise = np.random.default_rng(88).integers(0, 56, self.image.shape, dtype=np.uint8)
        frame = self.extractor.describe(noise)
        self.assertNotEqual(frame.quality(DEFAULT_REGION), "clear")

    def test_underexposed_texture_is_not_rescued_by_clahe_features(self):
        image = np.rint(self.image.astype(np.float32)*0.20).astype(np.uint8)
        frame = self.extractor.describe(image)
        self.assertGreaterEqual(frame.features.inside(DEFAULT_REGION).count, 22)
        self.assertEqual(frame.quality(DEFAULT_REGION), "too_dark")

    def test_blurred_dark_surface_does_not_bypass_blur_check(self):
        image = cv2.GaussianBlur(self.image, (71, 71), 12)
        frame = self.extractor.describe(image)
        self.assertNotEqual(frame.quality(DEFAULT_REGION), "clear")
        # A brighter large patch ensures adequate exposure while details remain blurred.
        cv2.rectangle(image, (420, 104), (511, 415), (220, 220, 220), -1)
        image = cv2.GaussianBlur(image, (51, 51), 9)
        frame = self.extractor.describe(image)
        self.assertLess(float(cv2.Laplacian(crop_of(frame), cv2.CV_32F).var()), 35)
        self.assertEqual(frame.quality(DEFAULT_REGION), "blur")


if __name__ == "__main__":
    unittest.main()
