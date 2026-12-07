"""Automatic RGB-only capture policy selection; all observation lanes mocked."""
import inspect
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import capture
from foreground import Segmentation


def masks():
    small=np.zeros((100,100),np.uint8);small[40:50,40:50]=255
    complete=np.zeros_like(small);complete[35:55,35:55]=255
    return small,complete


def boxed(mask,confidence=.95,bbox=(.35,.35,.2,.2)):
    return Segmentation(mask,bbox,confidence,'test')


class FakeLane:
    """One accepted frame is one observation, never a registered target."""
    def __init__(self,name,first_mask,accept=True):
        self.name,self._mask,self.accept=name,first_mask,accept
        self.region=(.2,.2,.6,.6)
        self.view=None;self.views=[];self.first_mask=None;self.ready_target=None
        self.observations=[]
        self.registration_quality_issue = None
        self.current_segmentation = None
        self.last_accepted_at = None

    def set_region(self,region):
        self.region=region
        self.view=None;self.views=[];self.first_mask=None;self.ready_target=None

    def observe(self,image,timestamp):
        self.observations.append((image,timestamp))
        if self.accept:
            self.view=object();self.views.append(self.view)
            self.first_mask=self._mask.copy()
            self.last_accepted_at=timestamp
        return capture.Guide('right' if self.accept else 'hold','controlled '+self.name,
                             False,len(self.views),5)

    def finish(self):
        return capture.Outcome('retry','Five validated observations are still required',
                               metrics={'lane':self.name,'observations':len(self.views)})


class FramedDetailCriterionTests(unittest.TestCase):
    def setUp(self):
        self.small,self.complete=masks()
        self.image=np.zeros((100,100,3),np.uint8)
        self.quality=Mock(return_value='clear')
        self.describe=self.enterContext(patch.object(capture,'describe_object',
                    return_value=SimpleNamespace(quality=self.quality)))

    def test_exact_fourfold_area_is_enough_but_one_pixel_less_is_not(self):
        self.assertTrue(capture.prefer_framed_detail(self.image,self.small,boxed(self.complete)))
        short=self.complete.copy();short[35,35]=0
        self.assertFalse(capture.prefer_framed_detail(self.image,self.small,boxed(short)))

    def test_containment_must_cover_at_least_85_percent_of_initial_mask(self):
        # Keep complete area fixed at 400 while changing initial-mask overlap.
        for overlap,expected in ((85,True),(84,False)):
            complete=self.complete.copy()
            ys,xs=np.nonzero(self.small)
            removed=100-overlap
            complete[ys[:removed],xs[:removed]]=0
            complete[34,35:35+removed]=255
            self.assertEqual(np.count_nonzero(complete),400)
            with self.subTest(overlap=overlap):
                self.assertEqual(capture.prefer_framed_detail(self.image,self.small,boxed(complete)),expected)

    def test_native_quality_and_confidence_remain_required(self):
        for quality in ('blur','too_dark','few_features'):
            self.quality.return_value=quality
            with self.subTest(quality=quality):
                self.assertFalse(capture.prefer_framed_detail(self.image,self.small,boxed(self.complete)))
        self.quality.return_value='clear'
        self.assertFalse(capture.prefer_framed_detail(self.image,self.small,boxed(self.complete,confidence=.549)))
        self.assertTrue(capture.prefer_framed_detail(self.image,self.small,boxed(self.complete,confidence=.55)))
        self.assertFalse(capture.prefer_framed_detail(self.image,self.small,boxed(self.complete,bbox=None)))

    def test_absent_classic_component_still_requires_a_clear_boxed_subject(self):
        self.assertTrue(capture.prefer_framed_detail(self.image,None,boxed(self.complete)))
        self.assertTrue(capture.prefer_framed_detail(self.image,np.zeros_like(self.small),boxed(self.complete)))
        self.quality.return_value='blur'
        self.assertFalse(capture.prefer_framed_detail(self.image,None,boxed(self.complete)))

    def test_incompatible_mask_shapes_cannot_select_detail(self):
        self.assertFalse(capture.prefer_framed_detail(self.image,self.small[:90],boxed(self.complete)))

    def test_selector_contract_has_no_filename_class_or_ground_truth_inputs(self):
        self.assertEqual(tuple(inspect.signature(capture.prefer_framed_detail).parameters),
                         ('image','classic_mask','boxed'))
        self.assertEqual(tuple(inspect.signature(capture.Registration.observe).parameters),
                         ('self','image','timestamp'))
        selected=boxed(self.complete)
        self.assertTrue(capture.prefer_framed_detail(self.image,self.small,selected))
        self.describe.assert_called_once_with(self.image,selected)
        self.quality.assert_called_once_with()


class AutomaticProfileStateTests(unittest.TestCase):
    def test_stalled_registration_shows_measured_framing_issue(self):
        state = capture.Registration()
        self.classic.views = [object()]
        self.classic.last_accepted_at = 10.0
        correction = capture.Guide("hold", "처음 찍은 무늬를 다시 보여 주세요.", False, 1, 5)
        direction = capture.Guide("right", "오른쪽으로 이동해 주세요.", False, 1, 5)
        self.classic.guide = Mock(return_value=direction)
        with patch.object(state, "_observe_profile", return_value=correction):
            self.assertEqual(state.observe(self.image, 11.0), direction)
            self.assertEqual(state.observe(self.image, 18.0), correction)
            self.classic.last_accepted_at = 18.0
            self.assertEqual(state.observe(self.image, 19.0), direction)

    def setUp(self):
        self.small,self.complete=masks()
        self.image=np.zeros((100,100,3),np.uint8)
        self.classic=FakeLane('classic',self.small)
        self.detail=FakeLane('detail',self.complete)
        self.classic_factory=self.enterContext(patch.object(capture,'ClassicalRegistration',return_value=self.classic))
        self.detail_factory=self.enterContext(patch.object(capture,'DetailRegistration',return_value=self.detail))
        self.segment=self.enterContext(patch.object(capture,'segment_detail',return_value=boxed(self.complete)))
        self.describe=self.enterContext(patch.object(capture,'describe_object',
                    return_value=SimpleNamespace(quality=lambda:'clear')))

    def test_first_frame_detail_selection_freezes_across_later_frames(self):
        state=capture.Registration()
        first=state.observe(self.image,0)
        self.assertIs(state._capture,self.detail)
        self.assertTrue(state._profile_locked)
        self.assertFalse(first.ready)
        self.segment.side_effect=AssertionError('wrapper tried to reselect its profile')
        state.observe(np.ones_like(self.image),.4)
        self.assertIs(state._capture,self.detail)
        self.assertEqual(len(self.detail.observations),2)
        self.assertEqual(len(self.classic.observations),1)
        self.segment.assert_called_once_with(self.image,self.classic.region,prior=None)

    def test_missing_reticle_mask_allows_containing_body_but_not_neighbor(self):
        label = np.zeros_like(self.small)
        label[24:65,40:60] = 255
        body = np.zeros_like(label)
        body[12:85,35:65] = 255
        self.classic._mask = label
        self.segment.return_value = Segmentation(np.zeros_like(label), None, 0, 'empty')
        for shift, expected in ((0, self.detail), (27, self.classic)):
            with self.subTest(shift=shift), patch.object(capture, 'segment_with_context',
                    return_value=boxed(np.roll(body, shift, axis=1), .78, (.35+shift/100,.12,.30,.73))):
                self.classic.set_region(capture.DEFAULT_REGION)
                self.detail.set_region(capture.DEFAULT_REGION)
                state = capture.Registration()
                state.observe(self.image, 0)
                self.assertIs(state._capture, expected)

    def test_first_frame_classic_selection_cannot_later_switch_to_detail(self):
        self.segment.return_value=boxed(self.small)
        state=capture.Registration();state.observe(self.image,0)
        self.assertIs(state._capture,self.classic)
        self.assertTrue(state._profile_locked)
        self.segment.side_effect=AssertionError('later image must not alter policy')
        state.observe(np.ones_like(self.image),.4)
        self.assertIs(state._capture,self.classic)
        self.detail_factory.assert_not_called()
        self.assertEqual(len(self.classic.observations),2)

    def test_same_roi_keeps_policy_but_changed_roi_resets_then_selects_again(self):
        state=capture.Registration();state.observe(self.image,0)
        state.set_region(self.detail.region)
        self.assertIs(state._capture,self.detail)
        self.assertTrue(state._profile_locked)
        fresh=FakeLane('fresh-classic',self.small)
        self.classic_factory.return_value=fresh
        region=(.25,.25,.5,.5)
        state.set_region(region)
        self.assertIs(state._capture,fresh)
        self.assertEqual(state.region,region)
        self.assertFalse(state._profile_locked)
        self.assertEqual(state.views,[])
        self.assertIsNone(state.ready_target)
        self.segment.return_value=boxed(self.small)
        state.observe(self.image,.8)
        self.assertIs(state._capture,fresh)
        self.assertTrue(state._profile_locked)

    def test_unusable_detail_lane_cannot_replace_accepted_classic_observation(self):
        self.detail.accept=False
        state=capture.Registration();guide=state.observe(self.image,0)
        self.assertIs(state._capture,self.classic)
        self.assertTrue(state._profile_locked)
        self.assertEqual(guide.reason,'controlled classic')
        self.assertFalse(guide.ready)

    def test_classic_rejection_can_start_detail_capture_but_cannot_register_or_approve(self):
        self.classic.accept=False
        state=capture.Registration();guide=state.observe(self.image,0)
        self.assertIs(state._capture,self.detail)
        self.assertEqual(len(state.views),1)
        self.assertFalse(guide.ready)
        self.assertIsNone(state.ready_target)
        outcome=state.finish()
        self.assertEqual(outcome.status,'retry')
        self.assertIsNone(outcome.target)

    def test_two_failed_lanes_leave_profile_unlocked_and_target_absent(self):
        self.classic.accept=False;self.detail.accept=False
        state=capture.Registration();guide=state.observe(self.image,0)
        self.assertIs(state._capture,self.classic)
        self.assertFalse(state._profile_locked)
        self.assertFalse(guide.ready)
        self.assertEqual(state.views,[])
        self.assertIsNone(state.finish().target)


if __name__=='__main__':unittest.main()
