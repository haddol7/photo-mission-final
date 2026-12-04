"""Deterministic foreground for generated geometry fixtures only.

This is dependency injection into unit tests, never a production segmentation
fallback. Public RGB integration benchmarks exercise the actual pretrained
segmenter separately. The fixture's flat border colors identify its canvas;
the largest external component supplies the synthetic object's filled mask.
"""

from contextlib import contextmanager
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from foreground import Segmentation


def fixture_segment(image, region, prior=None):
    border = np.concatenate((image[0], image[-1], image[:, 0], image[:, -1]))
    colors, counts = np.unique(border, axis=0, return_counts=True)
    backgrounds = colors[counts >= max(8, len(border) * .05)]
    mask = np.ones(image.shape[:2], dtype=np.uint8)
    if not len(backgrounds):
        return Segmentation(mask * 0, None, 0., 'unit-fixture-rgb')
    for color in backgrounds:
        mask[np.all(image == color, axis=2)] = 0
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return Segmentation(mask * 0, None, 0., 'unit-fixture-rgb')
    contour = max(contours, key=cv2.contourArea)
    mask[:] = 0
    cv2.drawContours(mask, [contour], -1, 255, -1)
    x, y, width, height = cv2.boundingRect(contour)
    rows, columns = image.shape[:2]
    bbox = x / columns, y / rows, width / columns, height / rows
    return Segmentation(mask, bbox, 1., 'unit-fixture-rgb')


@contextmanager
def synthetic_foreground():
    with patch('capture.segment', side_effect=fixture_segment), \
            patch('capture.segment_detail', side_effect=fixture_segment, create=True), \
            patch('object_capture.segment', side_effect=fixture_segment):
        yield


class FixtureForegroundCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(synthetic_foreground())
