"""Keep new registration's 3D exception subordinate to immutable identity."""
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import numpy as np

import capture
from capture import DetailRegistration as Registration
from foreground import Segmentation, _set_predictor_frame
from matching import Features,Match


class RegistrationPixelGuardTests(unittest.TestCase):
    def test_second_prompt_reuses_only_identical_frame_pixels(self):
        predictor = SimpleNamespace(set_image=Mock())
        pixels = np.zeros((4,8,3),np.uint8)
        _set_predictor_frame(predictor, pixels)
        _set_predictor_frame(predictor, pixels.copy())
        self.assertEqual(predictor.set_image.call_count, 1)
        pixels[0,0,0] = 1
        _set_predictor_frame(predictor, pixels)
        _set_predictor_frame(predictor, pixels.reshape(8,4,3))
        self.assertEqual(predictor.set_image.call_count, 3)

    def state(self,coverage=.5):
        state=Registration()
        points=np.array([[x,y] for x in (.31,.39,.47,.59) for y in (.31,.39,.47,.59)],np.float32)
        features=Features(points,np.ones((16,128),np.float32),(.3,.3,.3,.3))
        state.views=[features]
        state.colors=[np.zeros((10,18),np.float32)]
        image=np.full((128,128,3),128,np.uint8)
        mask=np.zeros((128,128),np.uint8);mask[38:77,38:77]=255
        state.first_rgb,state.first_mask=image,mask
        state.current_segmentation=Segmentation(mask,(.3,.3,.3,.3),1.,'unit')
        state.object_color_signature=lambda *args:np.zeros((10,18),np.float32)
        state.object_spatial_evidence=lambda *args:False
        origin=Match(pairs=25,inliers=23,ratio=.92,coverage=coverage,error=.001,
                     region=(.3,.3,.3,.3),supported_cells=4,matrix=np.eye(3))
        state.compare_objects=lambda *args:origin
        frame=SimpleNamespace(image=image,features=features)
        return state,frame

    def test_plane_cannot_bypass_contradictory_appearance(self):
        state,frame=self.state()
        with patch('capture.appearance_stats',return_value={'correlations':[.1]*8}), \
                patch('capture.foreground_nonplanarity_robust',return_value={'spatial':False}):
            self.assertFalse(state.matches_initial_target(frame))

    def test_native_3d_can_explain_nonplanar_texture_alignment(self):
        state,frame=self.state()
        with patch('capture.appearance_stats',return_value={'correlations':[.1]*8}), \
                patch('capture.foreground_nonplanarity_robust',return_value={'spatial':True}) as native:
            self.assertTrue(state.matches_initial_target(frame))
            self.assertTrue(state.matches_initial_target(frame))
            self.assertEqual(native.call_count,1)
            np.testing.assert_array_equal(native.call_args.args[0],state.first_rgb)
            np.testing.assert_array_equal(native.call_args.args[1],state.first_mask)

    def test_3d_never_replaces_broad_initial_identity(self):
        state,frame=self.state(coverage=.01)
        with patch('capture.foreground_nonplanarity_robust',return_value={'spatial':True}) as native:
            self.assertFalse(state.matches_initial_target(frame))
            native.assert_not_called()

    def test_chromatic_conflict_cannot_be_overridden_by_motion(self):
        state,frame=self.state()
        state.colors[0][0,0]=1.
        conflict=np.zeros((10,18),np.float32);conflict[0,9]=1.
        state.object_color_signature=lambda *args:conflict
        with patch('capture.foreground_nonplanarity_robust',return_value={'spatial':True}) as native:
            self.assertFalse(state.matches_initial_target(frame))
            native.assert_not_called()

    def test_region_change_resets_native_evidence_and_reference_bank(self):
        state,_=self.state()
        state.current_pixel_evidence={'spatial':True}
        state.reference_pixel_spatial=True
        state.set_region((.25,.25,.5,.5))
        self.assertIsNone(state.current_pixel_evidence)
        self.assertIsNone(state.first_rgb)
        self.assertFalse(state.views)
        self.assertFalse(state.reference_images)
        self.assertFalse(state.reference_pixel_spatial)

    def test_explicit_closeup_rejects_a_narrow_native_surface(self):
        state = capture.Registration(framing='detail')
        image = np.full((128, 128, 3), 128, np.uint8)
        mask = np.zeros((128, 128), np.uint8)
        mask[16:112, 62:67] = 255
        state.segment = lambda *args, **kwargs: Segmentation(mask, (.48, .12, .04, .75), 1., 'unit')
        guide = state.observe(image, 0)
        self.assertEqual(guide.direction, 'closer')
        self.assertFalse(guide.ready)
        self.assertEqual(state.views, [])
        self.assertEqual(state.finish().status, 'retry')
        state.set_region((.25, .25, .5, .5))
        self.assertTrue(state.requires_close_detail)

    def test_explicit_closeup_keeps_completion_blocked_without_spatial_reference(self):
        state = Registration(requires_close_detail=True)
        state.ready_target = SimpleNamespace(spatial=False)
        self.assertFalse(state.guide(ready=True).ready)
        self.assertEqual(state.guide(ready=True).direction, 'right')
        self.assertEqual(state.finish().status, 'retry')
        state.reference_pixel_spatial = True
        self.assertTrue(state.guide(ready=True).ready)
        self.assertFalse(state.guide('대상 이탈', direction='hold').ready)


class BoxForegroundSafetyTests(unittest.TestCase):
    def test_valid_central_mask_is_preserved_without_exploring_other_taps(self):
        import foreground
        rng=np.random.default_rng(5671)
        image=np.full((128,128,3),128,np.uint8)
        image[40:90,45:82]=rng.integers(0,256,(50,37,3),dtype=np.uint8)
        mask=np.zeros((128,128),bool);mask[40:90,45:82]=True
        predictor=SimpleNamespace(set_image=lambda *args:None)
        predictor.predict=lambda **kwargs:(mask[None],np.array([.97]),None)
        with patch.dict('os.environ',{'PHOTO_MISSION_SEGMENT_CACHE':'','PHOTO_MISSION_SEGMENTER':'mobile_sam'}), \
                patch('foreground._predictor',return_value=predictor), \
                patch.object(predictor,'predict',wraps=predictor.predict) as predict:
            result=foreground.segment_detail(image,(.2,.2,.6,.6))
        self.assertEqual(predict.call_count,1)
        np.testing.assert_array_equal(result.mask,mask.astype(np.uint8)*255)

    def test_smooth_wrong_surface_triggers_independent_tap_search(self):
        import foreground
        rng=np.random.default_rng(5671)
        image=np.full((128,128,3),128,np.uint8)
        image[40:90,45:61]=rng.integers(0,256,(50,16,3),dtype=np.uint8)
        target=np.zeros((128,128),bool);target[40:90,45:61]=True
        smooth=np.zeros_like(target);smooth[40:90,61:79]=True
        calls=[]
        def predict(**kwargs):
            calls.append(kwargs)
            mask=smooth if len(calls)==1 else target
            return mask[None],np.array([.97]),None
        predictor=SimpleNamespace(set_image=lambda *args:None,predict=predict)
        with patch.dict('os.environ',{'PHOTO_MISSION_SEGMENT_CACHE':'','PHOTO_MISSION_SEGMENTER':'mobile_sam'}), \
                patch('foreground._predictor',return_value=predictor):
            result=foreground.segment_detail(image,(.2,.2,.6,.6),prior=(45/128,40/128,16/128,50/128))
        self.assertGreater(len(calls),1)
        np.testing.assert_array_equal(result.mask,target.astype(np.uint8)*255)

    def test_background_covering_roi_is_rejected_without_clipping(self):
        import foreground
        image=np.zeros((128,128,3),np.uint8)
        predictor=SimpleNamespace(set_image=lambda *args:None,
            predict=lambda **kwargs:(np.ones((1,128,128),bool),np.array([.99]),None))
        with patch.dict('os.environ',{'PHOTO_MISSION_SEGMENT_CACHE':'','PHOTO_MISSION_SEGMENTER':'mobile_sam'}), \
                patch('foreground._predictor',return_value=predictor):
            result=foreground.segment_detail(image,(.2,.2,.6,.6))
        self.assertIsNone(result.bbox)
        self.assertEqual(np.count_nonzero(result.mask),0)


