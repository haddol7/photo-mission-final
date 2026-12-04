"""Optical-flow controls: one plane, relative depth, and background changes."""

import unittest
import cv2
import numpy as np

from parallax import foreground_nonplanarity, foreground_nonplanarity_detail


class ForegroundMotionTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(5671)
        self.image = np.full((360,480,3),128,np.uint8)
        texture = rng.integers(10,245,(200,220,3),dtype=np.uint8)
        self.image[80:280,130:350] = cv2.GaussianBlur(texture,(3,3),.6)
        self.mask = np.zeros(self.image.shape[:2],np.uint8)
        self.mask[80:280,130:350] = 255

    def test_single_plane_translation_is_not_nonplanarity(self):
        transform = np.float32([[1,0,-18],[0,1,3]])
        image = cv2.warpAffine(self.image,transform,(480,360),borderValue=(128,)*3)
        mask = cv2.warpAffine(self.mask,transform,(480,360))
        cv2.setRNGSeed(5671)
        result = foreground_nonplanarity(self.image,self.mask,image,mask)
        self.assertGreater(result['foreground_tracks'],20)
        self.assertFalse(result['spatial'],result)
        self.assertFalse(result.get('distributed_motion', False), result)

    def test_detail_capture_does_not_accept_a_flat_perspective_change(self):
        points = np.float32([[130, 80], [349, 80], [349, 279], [130, 279]])
        moved = np.float32([[151, 84], [344, 104], [331, 280], [139, 258]])
        transform = cv2.getPerspectiveTransform(points, moved)
        image = cv2.warpPerspective(self.image, transform, (480, 360), borderValue=(128,) * 3)
        mask = cv2.warpPerspective(self.mask, transform, (480, 360), flags=cv2.INTER_NEAREST)

        cv2.setRNGSeed(5671)
        result = foreground_nonplanarity_detail(self.image, self.mask, image, mask)

        self.assertGreater(result['foreground_tracks'], 20)
        self.assertFalse(result['spatial'], result)

    def test_two_depth_layers_have_nonplanar_motion(self):
        image = np.full_like(self.image,128)
        mask = np.zeros_like(self.mask)
        # Two surfaces have different horizontal displacement under the same
        # camera translation. This is a geometry unit input, not field evidence.
        image[80:280,108:218] = self.image[80:280,130:240]
        image[80:280,228:338] = self.image[80:280,240:350]
        mask[80:280,108:218] = 255
        mask[80:280,228:338] = 255
        cv2.setRNGSeed(5671)
        result = foreground_nonplanarity(self.image,self.mask,image,mask)
        self.assertTrue(result['spatial'],result)

    def test_background_rgb_does_not_supply_motion_evidence(self):
        changed = self.image.copy()
        rng = np.random.default_rng(22)
        changed[self.mask==0] = rng.integers(0,256,(np.count_nonzero(self.mask==0),3),dtype=np.uint8)
        cv2.setRNGSeed(5671)
        result = foreground_nonplanarity(self.image,self.mask,changed,self.mask)
        self.assertFalse(result['spatial'],result)
        self.assertEqual(result['off_plane'],0)


if __name__=='__main__':
    unittest.main()
