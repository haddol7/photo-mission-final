"""Regression controls for learned recovery, not a substitute for RGB benchmarks."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np

from capture import Guide, Outcome
from fusion_capture import FusionVerification, ViewpointGuidance
from learned_identity import LearnedIdentity
from learned_matching import LearnedRuntimeUnavailable
from matching import Match
from photometric import photometric_support
from object_matching import descriptor_plane_support


class FakeLane:
    def __init__(self, target, guide, outcome, provider=None):
        self.target = target
        self.ready = False
        self.currently_matched = False
        self.distributed_motion_run = 0
        self.current_low_light = False
        self.segmentation = None
        self.last_frame = None
        self.last_segmentation = None
        self.status = 'retry'
        self.provider = provider
        self.observations = 0

    def observe(self, image, timestamp, prepared=None):
        self.observations += 1
        self.ready = bool(image)
        self.currently_matched = bool(image)
        self.status = 'approved' if image else 'retry'
        return Guide('none', 'controlled state', self.ready)

    def finish(self):
        return Outcome(self.status, 'controlled state', metrics={})

    def set_region(self, region):
        self.region = region


class FusionSafetyTests(unittest.TestCase):
    def test_enhanced_identity_needs_recent_raw_multichannel_motion(self):
        image = np.full((32, 32, 3), 20, np.uint8)
        mask = np.full(image.shape[:2], 255, np.uint8)
        for elapsed, support, expected in (
            (.4, (False, True, False), False),
            (.4, (False, True, True), True),
            (1.1, (True, True, True), False),
        ):
            with self.subTest(elapsed=elapsed, support=support):
                with patch('fusion_capture.ObjectVerification', FakeLane):
                    state = FusionVerification(SimpleNamespace(registration_revision=5, spatial=True), Guide, Outcome)
                    night = FusionVerification(SimpleNamespace(), Guide, Outcome)
                state.night = night
                state.primary.current_low_light = True
                state.primary.latest = image
                night.primary.currently_matched = night.primary.ready = True
                night.primary.status = 'approved'
                night.primary.last_direct = True
                night.primary.last_reference_index = 0
                night.primary.anchor_time = None
                night.primary.last_segmentation = SimpleNamespace(mask=mask)
                pending = Guide('none', 'pending', False)
                with patch.object(state, '_observe_rgb', return_value=pending), \
                        patch.object(night, '_observe_rgb', return_value=pending), \
                        patch('fusion_capture.foreground_nonplanarity_detail',
                              side_effect=[{'spatial': value} for value in support]):
                    self.assertFalse(state.observe(image, 0).ready)
                    self.assertEqual(state.observe(image, elapsed).ready, expected)
                    self.assertEqual(state.finish().status == 'approved', expected)
                    if expected:
                        self.assertIs(state.finish().image, image)
                        state.set_region((.2, .2, .5, .5))
                        self.assertFalse(state.ready)

    def test_missing_model_keeps_classical_verification_and_discards_secondary_state(self):
        with patch('fusion_capture.ObjectVerification', FakeLane):
            state = FusionVerification(SimpleNamespace(), Guide, Outcome)
        state.secondary.ready = state.secondary.currently_matched = True
        state.secondary.status = 'approved'
        with patch.object(state.secondary, 'observe', side_effect=LearnedRuntimeUnavailable('learned_checkpoint_unverified')):
            self.assertFalse(state.observe(False, 0).ready)
        self.assertFalse(state.ready)
        self.assertNotEqual(state.finish().status, 'approved')
        self.assertEqual(state.finish().metrics['learned_runtime_unavailable'], 'learned_checkpoint_unverified')
        self.assertTrue(state.observe(True, .4).ready)
        self.assertEqual(state.finish().status, 'approved')

    def test_real_inference_errors_are_not_silently_hidden(self):
        with patch('fusion_capture.ObjectVerification', FakeLane):
            state = FusionVerification(SimpleNamespace(), Guide, Outcome)
        with patch.object(state.secondary, 'observe', side_effect=RuntimeError('inference failed')):
            with self.assertRaisesRegex(RuntimeError, 'inference failed'):
                state.observe(False, 0)

    def test_primary_success_never_invokes_learned_fallback(self):
        with patch('fusion_capture.ObjectVerification', FakeLane):
            state = FusionVerification(SimpleNamespace(), Guide, Outcome)
        self.assertTrue(state.observe(True, 0).ready)
        self.assertEqual(state.secondary.observations, 0)

    def test_distributed_motion_updates_an_already_tracking_secondary_lane(self):
        with patch('fusion_capture.ObjectVerification', FakeLane):
            state = FusionVerification(SimpleNamespace(), Guide, Outcome)
        state.primary.distributed_motion_run = 2
        state.secondary.currently_matched = True
        self.assertTrue(state.observe(True, .8).ready)
        self.assertEqual(state.secondary.observations, 1)
        self.assertEqual(state.finish().status, 'approved')

    def test_bad_latest_frame_clears_success_in_both_lanes(self):
        with patch('fusion_capture.ObjectVerification', FakeLane):
            state = FusionVerification(SimpleNamespace(), Guide, Outcome)
        # Model a previous secondary success which outlived a primary success.
        state.secondary.ready = state.secondary.currently_matched = True
        state.secondary.status = 'approved'
        state.observe(True, 0)
        self.assertFalse(state.observe(False, .4).ready)
        self.assertFalse(state.ready)
        self.assertNotEqual(state.finish().status, 'approved')

    def test_fine_appearance_gate_refuses_wrong_instance_or_too_few_patches(self):
        target = SimpleNamespace(reference_images=[], views=[object()], silhouettes=[object()],
                                 colors=[(np.zeros((10, 18), np.float32), None)])
        primary = SimpleNamespace(currently_matched=False)
        model = SimpleNamespace(extract=lambda *args: object(),
                    correspondences=lambda *args: (np.zeros((30, 2)), np.zeros((30, 2)), np.ones(30)))
        frame = SimpleNamespace(image=np.zeros((32, 32, 3), np.uint8), features=object())
        provider = LearnedIdentity(target, primary)
        provider.model, provider.references = model, [object()]
        accepted = Match(inliers=25, pairs=30, ratio=.9, coverage=.3, error=.001,
                         supported_cells=4, matrix=np.eye(3), region=(.1,.1,.8,.8))
        self.assertTrue(accepted.confirmed)
        with patch('learned_identity.geometry', return_value=accepted), \
                patch('learned_identity.silhouette_agreement', return_value=1.), \
                patch('learned_identity.object_color_signature', return_value=(np.zeros((10,18),np.float32),None)):
            for count, ncc, expected in ((30, .74, False), (11, .99, False), (12, .81, True)):
                with self.subTest(count=count, ncc=ncc), patch('learned_identity.photometric_support',
                        return_value={'informative_patches': count, 'median_ncc': ncc}):
                    result, _, direct, _ = provider.match(frame, SimpleNamespace(mask=np.ones((32,32),np.uint8)), 0)
                    self.assertEqual(result.confirmed, expected)
                    self.assertEqual(direct, expected)


class ViewpointGuidanceTests(unittest.TestCase):
    def test_clear_cup_outline_without_identity_does_not_keep_pointing_right(self):
        from foreground import DETECTED_FOREGROUND
        lane = self.lane(False)
        lane.currently_matched = False
        lane.last_segmentation.method = DETECTED_FOREGROUND
        planner = ViewpointGuidance()
        for t in (0, 3.5, 5.3, 7.1, 9.0):
            hint = planner.next(Guide('hold','pending'), lane, t, Guide)
            self.assertEqual(hint.direction, 'hold')
            self.assertFalse(hint.ready)
        lane.currently_matched = True
        lane.last_geometry = SimpleNamespace(inliers=40)
        self.assertEqual(planner.next(Guide('right','pending'),lane,10.7,Guide).direction, 'right')

    def test_initial_texture_search_waits_then_requests_a_new_view_without_approval(self):
        lane = self.lane()
        lane.currently_matched = False
        lane.last_frame.quality = lambda: 'few_features'
        pending = Guide('hold', 'pending')
        planner = ViewpointGuidance()
        self.assertIs(planner.next(pending, lane, 0, Guide), pending)
        self.assertEqual(planner.next(pending, lane, .4, Guide).direction, 'right')
        next_view = planner.next(pending, lane, 1.6, Guide)
        self.assertEqual(next_view.direction, 'up')
        self.assertFalse(next_view.ready)
        lane.last_frame.quality = lambda: 'blur'
        self.assertIs(planner.next(pending, lane, 2, Guide), pending)

    def lane(self, wide=True):
        gray = np.indices((80, 100)).sum(axis=0).astype(np.uint8)
        box = (.1, .3, .8, .3) if wide else (.4, .1, .2, .8)
        return SimpleNamespace(last_frame=SimpleNamespace(gray=gray, quality=lambda: 'clear'),
                               last_segmentation=SimpleNamespace(bbox=box, confidence=.9, mask=np.full_like(gray,255)),
                               currently_matched=True, distinct=False, spatial=False, color_conflicts=0,
                               silhouette_conflicts=0, last_geometry=None, spatial_metrics=[])

    def test_same_clock_different_foreground_shapes_request_different_axes(self):
        guide = Guide('right','pending')
        for wide, expected in ((True,'up'), (False,'right')):
            planner = ViewpointGuidance()
            lane = self.lane(wide)
            requested = planner.next(guide, lane, 0, Guide)
            self.assertEqual(requested.direction, expected)
            self.assertFalse(requested.ready)
            self.assertEqual(planner.next(guide, lane, .4, Guide), requested)

    def test_lost_match_reverses_motion_but_a_new_session_does_not_inherit_it(self):
        planner = ViewpointGuidance()
        lane = self.lane()
        pending = Guide('hold','pending')
        self.assertEqual(planner.next(pending,lane,1,Guide).direction,'up')
        lane.currently_matched = False
        self.assertEqual(planner.next(pending,lane,1.4,Guide).direction,'down')
        lane.last_segmentation.bbox = None
        self.assertIs(planner.next(pending,lane,4,Guide),pending)

    def test_new_rgb_after_vertical_exploration_requests_a_side_view(self):
        planner = ViewpointGuidance()
        lane = self.lane()
        pending = Guide('right','pending')
        self.assertEqual(planner.next(pending,lane,0,Guide).direction,'up')
        lane.last_frame.gray = np.flip(lane.last_frame.gray,axis=1)
        lane.distinct = True
        self.assertEqual(planner.next(pending,lane,.4,Guide).direction,'right')
        ready = Guide('none','done',True)
        self.assertIs(planner.next(ready,lane,.8,Guide),ready)

    def test_strong_initial_match_tries_parallax_then_changes_axis_when_motion_stalls(self):
        planner = ViewpointGuidance()
        lane = self.lane()
        lane.last_geometry = SimpleNamespace(inliers=42)
        pending = Guide('right','pending')
        self.assertEqual(planner.next(pending,lane,0,Guide).direction,'right')
        self.assertEqual(planner.next(pending,lane,.4,Guide).direction,'right')
        self.assertEqual(planner.next(pending,lane,.8,Guide).direction,'up')

    def test_search_bridges_one_unusable_image_without_marking_identity(self):
        planner = ViewpointGuidance()
        lane = self.lane(False)
        lane.currently_matched = False
        pending = Guide('hold','pending')
        self.assertEqual(planner.next(pending,lane,0,Guide).direction,'right')
        lane.last_segmentation.bbox = None
        hint = planner.next(pending,lane,.4,Guide)
        self.assertEqual(hint.direction,'right')
        self.assertFalse(hint.ready)
        self.assertIs(planner.next(pending,lane,.8,Guide),pending)

    def test_two_dense_flat_comparisons_after_changing_height_explore_opposite_side(self):
        planner = ViewpointGuidance()
        lane = self.lane()
        lane.last_geometry = SimpleNamespace(inliers=50)
        lane.distinct = True
        pending = Guide('right','pending')
        self.assertEqual(planner.next(pending,lane,0,Guide).direction,'right')
        lane.last_frame.gray = np.flip(lane.last_frame.gray,axis=1)
        lane.spatial_metrics = [{'foreground_tracks':185,'off_fraction':.02}]
        self.assertEqual(planner.next(pending,lane,.4,Guide).direction,'up')
        lane.last_frame.gray = np.flip(lane.last_frame.gray,axis=1)
        lane.spatial_metrics.append({'foreground_tracks':160,'off_fraction':.01})
        self.assertEqual(planner.next(pending,lane,.8,Guide).direction,'left')


class PhotometricSafetyTests(unittest.TestCase):
    def test_independent_plane_requires_broad_subpixel_support(self):
        gray = np.zeros((100, 160),np.uint8)
        frame = SimpleNamespace(gray=gray, mask=np.full_like(gray,255), extra_features=object())
        points = np.float32([(x,y) for x in np.linspace(.1,.9,12) for y in np.linspace(.15,.85,7)])
        translated = points + np.float32([.01,.035])
        nonplanar = translated.copy()
        nonplanar[::3, 0] += .06
        for left,right,expected in ((points,translated,True), (points,nonplanar,False),
                                    (points*.2,translated*.2,False)):
            with patch('object_matching.correspondences',return_value=(left,right)):
                self.assertEqual(descriptor_plane_support(frame,frame) is not None,expected)

    def observation(self, image, mask):
        return SimpleNamespace(image=image, mask=mask)

    def test_background_changes_do_not_change_patch_support(self):
        rng = np.random.default_rng(771)
        original = rng.integers(0, 256, (80, 80, 3), dtype=np.uint8)
        mask = np.zeros((80,80), np.uint8)
        mask[15:65,15:65] = 255
        changed = original.copy()
        changed[mask==0] = 255-original[mask==0]
        points = np.array([[x/80,y/80] for x in (15.4,24.2,32.3,40.1,48.3,54.6,63.1)
                                       for y in (15.4,24.2,32.3,40.1,48.3,54.6,63.1)],np.float32)
        first = self.observation(original,mask)
        expected = photometric_support(first, first, points, points, np.eye(3))
        actual = photometric_support(first, self.observation(changed,mask), points, points, np.eye(3))
        self.assertGreaterEqual(actual['informative_patches'],12)
        self.assertEqual(actual,expected)

    def test_blank_object_has_no_informative_matches(self):
        image = np.full((80,80,3),128,np.uint8)
        sample = self.observation(image,np.full((80,80),255,np.uint8))
        points = np.full((20,2),.5,np.float32)
        actual = photometric_support(sample,sample,points,points,np.eye(3))
        self.assertEqual(actual['informative_patches'],0)
        self.assertIsNone(actual['median_ncc'])
