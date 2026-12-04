"""Result-size and latest-frame safety contracts for the foreground verifier."""

import json
from unittest.mock import patch
import cv2
import numpy as np

from capture import Guide, Outcome, Registration, Target, Verification
from fixture_foreground import FixtureForegroundCase
from object_capture import ObjectVerification
from test_capture import patterned_object,translate
from test_multiview_registration import registration_sequence


class ObjectStateTests(FixtureForegroundCase):
    def target(self):
        image = patterned_object(1234)
        registration = Registration()
        for i,frame in enumerate(registration_sequence(image)):
            registration.observe(frame,i*.5)
        self.assertEqual(registration.finish().status,'registered')
        return image,Target.decode(registration.finish().target)

    def test_long_session_metrics_fit_server_json_limit(self):
        image,target = self.target()
        state = Verification(target)
        detail = {'spatial':False,'foreground_tracks':600,'epipolar_tracks':590,
                  'off_plane':5,'off_fraction':.12345678912345678,'off_hull_fraction':.12345678912345678,
                  'epipolar_fraction':.12345678912345678,'forward_backward_error_p95':.12345678912345678,
                  'homography_residual_quantiles_px':{str(q):.12345678912345678 for q in (50,75,90,95,100)}}
        with patch('object_capture.object_spatial_metrics',return_value={'spatial':False}), \
                patch('object_capture.foreground_nonplanarity',return_value=detail):
            for i in range(32):
                state.observe(translate(image,-35 if i%2 else 0),i*.4)
        metrics = state.finish().metrics
        self.assertGreater(metrics['spatial_comparison_count'],8)
        self.assertLessEqual(len(json.dumps(metrics)),8000)
        self.assertLessEqual(len(metrics['spatial_comparisons']),8)

    def test_unusable_last_frame_disables_previous_ready_evidence(self):
        image,target = self.target()
        state = Verification(target)
        # This synthetic translation is planar. Isolate the state transition
        # by controlling both the proposed geometry and its independent check.
        with patch('object_capture.object_spatial_metrics',return_value={'spatial':True}), \
                patch('object_capture.descriptor_plane_support',return_value=None):
            state.observe(image,0)
            self.assertTrue(state.observe(translate(image,-35),.4).ready)
        self.assertFalse(state.observe(np.zeros_like(image),.8).ready)
        result = state.finish()
        self.assertNotEqual(result.status,'approved')
        decoded = cv2.imdecode(np.frombuffer(result.image,np.uint8),cv2.IMREAD_COLOR)
        self.assertLess(float(decoded.mean()),1.)

    def test_low_light_needs_three_strong_observations_even_with_geometry(self):
        image,target = self.target()
        dim = np.rint(image*.3).astype(np.uint8)
        state = Verification(target)
        # Isolate the stricter low-light state contract; actual geometry has
        # independent planar/nonplanar controls and the rendered-scene test.
        with patch('object_capture.object_spatial_metrics',return_value={'spatial':True}), \
                patch('object_capture.descriptor_plane_support',return_value=None):
            self.assertFalse(state.observe(dim,0).ready)
            self.assertFalse(state.observe(translate(dim,-25),.4).ready)
            self.assertTrue(state.observe(translate(dim,-35),.8).ready)
        self.assertTrue(state.current_low_light)
        self.assertEqual(state.finish().metrics['low_light_strong_run'],3)

    def test_low_light_plane_never_approves_from_identity_alone(self):
        image,target = self.target()
        dim = np.rint(image*.3).astype(np.uint8)
        state = Verification(target)
        for i,dx in enumerate((0,-25,-35,-15)):
            state.observe(translate(dim,dx),i*.4)
        self.assertNotEqual(state.finish().status,'approved')

    def test_distributed_motion_requires_two_successive_intervals(self):
        image, target = self.target()

        def spatial_result(first, first_mask, current, current_mask):
            shift = abs(first_mask.nonzero()[1].mean() - current_mask.nonzero()[1].mean())
            return {'spatial': False, 'distributed_motion': 24 < shift < 26}

        with patch('object_capture.object_spatial_metrics', return_value={'spatial': False}), \
                patch('object_capture.descriptor_plane_support', return_value=None):
            state = ObjectVerification(target, Guide, Outcome, spatial_checker=spatial_result)
            self.assertFalse(state.observe(image, 0).ready)
            self.assertFalse(state.observe(translate(image, -25), .4).ready)
            self.assertEqual(state.finish().status, 'review')
            self.assertTrue(state.observe(translate(image, -50), .8).ready)
            self.assertEqual(state.finish().status, 'approved')
            self.assertFalse(state.observe(patterned_object(805), 1.2).ready)
            self.assertNotEqual(state.finish().status, 'approved')

    def test_actually_planar_translation_vetoes_spurious_motion_in_both_forms(self):
        image, target = self.target()
        for proposal in ({'spatial': True}, {'spatial': False, 'distributed_motion': True}):
            with self.subTest(proposal=proposal), patch('object_capture.object_spatial_metrics',return_value={'spatial':False}):
                state = ObjectVerification(target, Guide, Outcome, spatial_checker=lambda *args: dict(proposal))
                for index, shift in enumerate((0,-25,-50)):
                    self.assertFalse(state.observe(translate(image,shift),index*.4).ready)
                result = state.finish()
                self.assertNotEqual(result.status,'approved')
                self.assertTrue(any('descriptor_plane' in item for item in result.metrics['spatial_comparisons']))
