"""Foreground boundary and artifact safety regressions, without model calls."""

from dataclasses import replace
from io import BytesIO
import unittest
import cv2
import numpy as np

from capture import Target, Verification
from foreground import Segmentation
from matching import Features
from object_matching import describe_object, valid_object_region, object_spatial_metrics


class ForegroundTests(unittest.TestCase):
    def test_descriptor_support_does_not_read_background_rgb(self):
        rng = np.random.default_rng(5671)
        first = rng.integers(0,256,(280,360,3),dtype=np.uint8)
        second = rng.integers(0,256,first.shape,dtype=np.uint8)
        mask = np.zeros(first.shape[:2],np.uint8)
        cv2.rectangle(mask,(130,55),(230,230),255,-1)
        second[mask>0] = first[mask>0]
        seg = Segmentation(mask,(130/360,55/280,101/360,176/280),.95,'test')
        one,two = describe_object(first,seg),describe_object(second,seg)
        self.assertGreater(one.features.count,12)
        np.testing.assert_array_equal(one.features.descriptors,two.features.descriptors)
        np.testing.assert_array_equal(one.features.points,two.features.points)

    def test_failed_segmentation_has_no_whole_frame_fallback(self):
        rgb = np.random.default_rng(1).integers(0,256,(200,300,3),dtype=np.uint8)
        seg = Segmentation(np.zeros(rgb.shape[:2],np.uint8),None,0,'test')
        result = describe_object(rgb,seg)
        self.assertEqual(result.features.count,0)
        self.assertEqual(result.quality(),'target_lost')

    def test_internal_narrow_object_box_differs_from_user_framing(self):
        valid_object_region((.5,.2,.02,.5))
        for region in ((.5,.2,0,.5),(.99,.2,.02,.5),(.1,float('nan'),.1,.1)):
            with self.assertRaises(ValueError):
                valid_object_region(region)

    def target(self):
        rng = np.random.default_rng(5671)
        points = rng.uniform((.5,.2),(.52,.7),(30,2)).astype(np.float32)
        desc = rng.integers(0,90,(30,128)).astype(np.float32)
        view = Features(points,desc,(.5,.2,.02,.5))
        return Target([view]*5,False,[np.zeros((10,18),np.float32)]*5,3,
                      [np.ones((32,32),np.uint8)]*5)

    def test_foreground_codec_roundtrip_keeps_narrow_box_and_masks(self):
        source = self.target()
        restored = Target.decode(source.encode())
        self.assertEqual(restored.registration_revision,3)
        self.assertEqual(len(restored.silhouettes),5)
        np.testing.assert_array_equal(restored.silhouettes[0],source.silhouettes[0])
        np.testing.assert_allclose(restored.views[0].region,source.views[0].region)
        self.assertEqual(type(Verification(restored)).__name__,'ObjectVerification')

    def test_foreground_codec_rejects_invalid_or_missing_silhouettes(self):
        with self.assertRaises(ValueError):
            replace(self.target(),silhouettes=[]).encode()
        with np.load(BytesIO(self.target().encode()),allow_pickle=False) as archive:
            arrays = {name:archive[name].copy() for name in archive.files}
        arrays['silhouette0'][0,0] = 2
        content = BytesIO()
        np.savez_compressed(content,**arrays)
        with self.assertRaises(ValueError):
            Target.decode(content.getvalue())

    def test_root_descriptor_roundtrip_preserves_match_distance(self):
        source = self.target()
        rng = np.random.default_rng(5671)
        descriptors = rng.integers(0,90,(30,128)).astype(np.float32)
        source.views = [Features(view.points,descriptors,view.region) for view in source.views]
        restored = Target.decode(source.encode())
        self.assertEqual(restored.algorithm,'sift')
        np.testing.assert_array_equal(restored.views[0].descriptors,descriptors)

    def geometric_pair(self,planar):
        rng = np.random.default_rng(5671)
        xyz = rng.uniform((-1.,-1.,3.),(1.,1.,6.),(140,3))
        if planar:
            xyz[:,2] = 4.
        def project(xyz):
            return (xyz[:,:2]/xyz[:,2,None]*.8+.5).astype(np.float32)
        descriptors = rng.integers(0,255,(140,128)).astype(np.float32)
        first = Features(project(xyz),descriptors,(.15,.15,.7,.7))
        second = Features(project(xyz+(-.8,0,0)),descriptors,(.05,.15,.8,.7))
        return first,second

    def test_real_depth_variation_can_support_nonplanarity(self):
        cv2.setRNGSeed(5671)
        result = object_spatial_metrics(*self.geometric_pair(False))
        self.assertTrue(result['spatial'],result)

    def test_camera_motion_over_one_flat_plane_is_not_spatial_evidence(self):
        cv2.setRNGSeed(5671)
        result = object_spatial_metrics(*self.geometric_pair(True))
        self.assertFalse(result['spatial'],result)


if __name__=='__main__':
    unittest.main()
