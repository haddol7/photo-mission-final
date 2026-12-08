"""Candidate discovery never submits an identity decision or reuses another ROI's evidence."""
import asyncio
import json
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
from aiortc import RTCConfiguration
from av import VideoFrame

from candidate_search import DetectorUnavailable, SearchSnapshots, load_detector, segment_aimed_candidate
from foreground import DETECTED_FOREGROUND, Segmentation
from matching import DEFAULT_REGION
from transport import CaptureConnection


def box(candidate_id, left=.2):
    return dict(id=candidate_id, box=[left, .2, left+.25, .6],
                label="bottle", confidence=.92, recommended=False)


class SnapshotTests(unittest.TestCase):
    def test_intact_portrait_mask_keeps_protruding_parts_when_camera_layout_matches_registration(self):
        image = np.zeros((64, 48, 3), np.uint8)
        ref = SimpleNamespace(mask=np.full((40, 20), 255, np.uint8), original_shape=(64, 48))
        # 12 by 24 native pixels, like the registered whole-object aspect.
        initial = Segmentation(np.ones((64, 48), np.uint8), (.3,.2,.25,.375), .9, 'mobile_sam')
        with patch('candidate_search.segment', return_value=initial), patch('candidate_search.load_detector') as loader:
            result = segment_aimed_candidate(image, DEFAULT_REGION, references=[ref])
            self.assertIs(result, initial)
            loader.assert_not_called()

    def test_verification_passes_whole_box_and_keeps_ambiguous_or_missing_detections_on_manual_path(self):
        image = np.zeros((48, 64, 3), np.uint8)
        mask = np.ones(image.shape[:2], np.uint8)
        prior = (.4, .4, .1, .2)
        cup = {'box': [.375, .125, .625, .875]}
        whole = Segmentation(mask, (.375, .125, .25, .75), .9, 'sam')
        empty = Segmentation(mask * 0, None, 0, 'sam')
        with patch('candidate_search.load_detector') as detector, patch('candidate_search.segment_detail') as detail, \
                patch('candidate_search.segment') as fallback:
            detector.return_value.detect.return_value = [cup, {'box':[0,0,.25,.25]}]
            detail.return_value = whole
            self.assertIs(segment_aimed_candidate(image, DEFAULT_REGION, prior), whole)
            detail.assert_called_once_with(image, whole.bbox, whole_candidate=True)
            self.assertEqual(whole.method, DETECTED_FOREGROUND)
            for boxes in ([], [cup, cup], [cup]):
                detector.return_value.detect.return_value = boxes
                detail.return_value = empty
                self.assertIs(segment_aimed_candidate(image, DEFAULT_REGION, prior), fallback.return_value)
            detector.side_effect = DetectorUnavailable()
            self.assertIs(segment_aimed_candidate(image, DEFAULT_REGION, prior), fallback.return_value)
            self.assertEqual(fallback.call_count, 4)

    def test_stale_and_ambiguous_taps_cannot_select_another_object(self):
        history = SearchSnapshots()
        history.add(11, 0, [box(1)])
        history.add(23, .4, [box(2, .21)])
        np.testing.assert_allclose(history.region(11, 1, .5), [.21, .2, .25, .4])
        self.assertIsNone(history.region(11, 1, 2))
        self.assertIsNone(history.region(11, True, .5))
        history.add(31, .7, [box(1, .22), box(2, .23)])
        self.assertIsNone(history.region(11, 1, .8))

    def test_merged_and_disappearing_objects_clear_association(self):
        history = SearchSnapshots()
        history.add(1, 0, [box(1), box(2, .22)])
        history.add(2, .5, [box(1, .21)])
        self.assertIsNone(history.region(1, 2, .6))
        history.add(3, 1, [])
        self.assertIsNone(history.region(2, 1, 1.1))

    def test_bundled_model_runs_on_portrait_and_landscape(self):
        cv2.setNumThreads(2)
        detector = load_detector()
        for height, width in ((480, 640), (640, 480), (360, 640)):
            self.assertEqual([], detector.detect(np.zeros((height, width, 3), np.uint8)))


class ControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn = CaptureConnection(None, None, dict(id=uuid4(), purpose="register", offer={}),
                                      RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(self.conn.connection.close)
        self.messages = []
        self.conn.send = lambda data: self.messages.append(data.copy()) or True
        self.input = VideoFrame.from_ndarray(np.zeros((32, 32, 3), np.uint8), format="bgr24")

    def control(self, **data):
        self.conn.on_message(json.dumps(data))

    async def test_both_roles_select_and_restart_with_clean_evidence(self):
        for purpose in ("register", "verify"):
            self.conn.purpose = purpose
            self.control(type="search", enabled=True)
            self.control(type="finish")
            self.assertFalse(self.conn.finished.is_set())
            now = asyncio.get_running_loop().time()
            self.conn.snapshots.add(3, now, [box(1)])
            self.control(type="select_candidate", source_frame_id=2, id=1)
            self.assertEqual("stale_selection", self.messages[-1]["code"])
            self.control(type="select_candidate", source_frame_id=3, id=1)
            self.assertEqual("selected", self.messages[-1]["mode"])
            np.testing.assert_allclose(self.conn.next_region, [.2, .2, .25, .4])
            self.assertEqual({}, self.conn.snapshots.frames)
            self.control(type="roi", x=.3, y=.4, w=.25, h=.2)
            np.testing.assert_allclose(self.messages[-1]["region"], [.3, .4, .25, .2])
            self.control(type="search", enabled=False)
            self.assertEqual(DEFAULT_REGION, self.conn.next_region)
            self.assertIsNone(self.conn.selection)
        self.control(type="finish")
        self.assertTrue(self.conn.finished.is_set())

    async def test_unavailable_detector_falls_back_and_allows_center_capture(self):
        self.control(type="search", enabled=True)
        frame = (3, asyncio.get_running_loop().time(), self.input)
        with patch("transport.load_detector", side_effect=DetectorUnavailable("missing")):
            await self.conn.find_candidates(frame, self.conn.mode_revision)
        self.assertEqual("unavailable", self.messages[-1]["mode"])
        self.assertEqual("center", self.conn.search_mode)
        self.control(type="finish")
        self.assertTrue(self.conn.finished.is_set())

    async def test_verifier_can_issue_a_hint_but_must_still_select(self):
        self.conn.purpose = "verify"
        self.conn.target = object()
        self.control(type="search", enabled=True)
        now = asyncio.get_running_loop().time()
        with patch("transport.load_detector", return_value=Mock(detect=lambda image: [box(1)])), \
             patch("transport.CandidateRecommendation", return_value=Mock(observe=lambda *args: 1)):
            await self.conn.find_candidates((9, now, self.input), self.conn.mode_revision)
        self.assertEqual("search", self.messages[-1]["mode"])
        self.assertTrue(self.messages[-1]["boxes"][0]["recommended"])
        self.assertEqual(9, self.messages[-1]["source_frame_id"])
        self.control(type="finish")
        self.assertFalse(self.conn.finished.is_set())

    async def test_user_switch_cancels_inflight_candidates(self):
        self.control(type="search", enabled=True)
        revision = self.conn.mode_revision
        self.control(type="search", enabled=False)
        next_count = len(self.messages)
        with patch("transport.load_detector", return_value=Mock(detect=lambda image: [box(1)])):
            await self.conn.find_candidates((1, asyncio.get_running_loop().time(), self.input), revision)
        self.assertEqual(next_count, len(self.messages))
        self.assertEqual("center", self.conn.search_mode)

    async def test_sudden_empty_frame_forgets_previous_candidate_identity(self):
        self.conn.purpose = "verify"
        self.conn.target = object()
        self.control(type="search", enabled=True)
        self.conn.recommender = Mock()
        with patch("transport.load_detector", return_value=Mock(detect=lambda image: [])):
            await self.conn.find_candidates((1, asyncio.get_running_loop().time(), self.input), self.conn.mode_revision)
        self.assertIsNone(self.conn.recommender)
        self.assertEqual([], self.messages[-1]["boxes"])

    async def test_resending_current_mode_keeps_collected_evidence(self):
        self.control(type="search", enabled=False)
        self.assertIsNone(self.conn.next_region)
        self.control(type="roi", x=.1, y=.3, w=.4, h=.4)
        revision = self.conn.mode_revision
        self.control(type="roi", x=.1, y=.3, w=.4, h=.4)
        self.assertEqual(revision, self.conn.mode_revision)
