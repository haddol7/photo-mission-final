"""Raw foreground exposure and sharpness gates, without segmentation inference."""

import unittest

import cv2
import numpy as np

from foreground import Segmentation
from object_matching import describe_object


class ObjectQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = np.full((520, 640, 3), 185, np.uint8)
        cv2.rectangle(cls.image, (128, 104), (511, 415), (12, 12, 12), -1)
        generator = np.random.default_rng(72017)
        for _ in range(180):
            x, y = int(generator.integers(145, 495)), int(generator.integers(120, 400))
            radius, value = int(generator.integers(3, 10)), int(generator.integers(165, 241))
            if radius % 2:
                cv2.circle(cls.image, (x, y), radius, (value,) * 3, -1)
            else:
                cv2.rectangle(cls.image, (x-radius, y-radius), (x+radius, y+radius), (value,) * 3, -1)
        mask = np.zeros(cls.image.shape[:2], np.uint8)
        mask[104:416, 128:512] = 255
        cls.segmentation = Segmentation(mask, (128/640, 104/520, 384/640, 312/520), 1., 'test')

    def frame(self, image):
        return describe_object(image, self.segmentation)

    def test_bright_details_on_dark_surface_remain_usable(self):
        frame = self.frame(self.image)
        values = frame.gray[self.segmentation.mask > 0]
        self.assertGreater(float(np.mean(values < 30)), .65)
        self.assertEqual(frame.quality(), 'clear')

    def test_uniform_dark_object_is_underexposed(self):
        self.assertEqual(self.frame(np.full_like(self.image, 20)).quality(), 'too_dark')

    def test_low_sensor_noise_is_not_rescued_by_detector_features(self):
        image = np.random.default_rng(88).integers(0, 36, self.image.shape, dtype=np.uint8)
        frame = self.frame(image)
        self.assertGreater(frame.features.count, 12)
        self.assertEqual(frame.quality(), 'too_dark')

    def test_dim_low_contrast_noise_is_not_clear(self):
        image = np.random.default_rng(88).integers(0, 56, self.image.shape, dtype=np.uint8)
        frame = self.frame(image)
        self.assertGreater(frame.features.count, 12)
        self.assertEqual(frame.quality(), 'too_dark')

    def test_underexposed_texture_is_not_rescued_by_clahe(self):
        image = np.rint(self.image.astype(np.float32) * .2).astype(np.uint8)
        frame = self.frame(image)
        self.assertGreater(frame.features.count, 12)
        self.assertEqual(frame.quality(), 'too_dark')

    def test_blurred_details_remain_blurred_despite_a_sharp_silhouette(self):
        image = cv2.GaussianBlur(self.image, (71, 71), 12)
        frame = self.frame(image)
        self.assertGreater(frame.features.count, 12)
        self.assertEqual(frame.quality(), 'blur')

    def test_bright_blurred_patch_does_not_bypass_sharpness_check(self):
        image = cv2.GaussianBlur(self.image, (71, 71), 12)
        cv2.rectangle(image, (420, 104), (511, 415), (220, 220, 220), -1)
        frame = self.frame(cv2.GaussianBlur(image, (51, 51), 9))
        self.assertGreater(frame.features.count, 12)
        self.assertEqual(frame.quality(), 'blur')

    def test_background_changes_do_not_change_foreground_quality(self):
        altered = np.random.default_rng(5671).integers(0, 256, self.image.shape, dtype=np.uint8)
        altered[self.segmentation.mask > 0] = self.image[self.segmentation.mask > 0]
        self.assertEqual(self.frame(altered).quality(), self.frame(self.image).quality())


if __name__ == '__main__':
    unittest.main()
