"""Replay the real printed-head false positive using only its native tracks."""
from pathlib import Path
import unittest
import cv2
import numpy as np
from parallax import dominant_plane


class DominantPlaneTests(unittest.TestCase):
    def test_underfit_plane_never_manufactures_3d_motion(self):
        with np.load(Path(__file__).with_name('fixtures')/'printed_head_tracks.npz',allow_pickle=False) as f:
            first,second,bad=f['first'],f['second'],f['underfit']
        def residual(matrix):
            return np.linalg.norm(cv2.perspectiveTransform(first[:,None],matrix).reshape(-1,2)-second,axis=1)
        self.assertGreaterEqual(np.count_nonzero(residual(bad)>1.5),8)
        for seed in (0,42,5671):
            with self.subTest(seed=seed):
                cv2.setRNGSeed(seed)
                matrix,method,inliers=dominant_plane(first,second)
                self.assertIsNotNone(matrix)
                self.assertGreaterEqual(inliers,49)
                self.assertEqual(np.count_nonzero(residual(matrix)>1.5),0)

    def test_insufficient_tracks_have_no_plane_or_3d_claim(self):
        matrix,method,inliers=dominant_plane(np.zeros((3,2),np.float32),np.zeros((3,2),np.float32))
        self.assertIsNone(matrix)
        self.assertEqual(inliers,0)
