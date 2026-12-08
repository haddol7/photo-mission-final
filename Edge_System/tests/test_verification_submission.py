"""The evidence accepted by a participant must be the evidence saved by Edge."""

import asyncio
import json
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import cv2
import numpy as np
from aiortc import RTCConfiguration
from av import VideoFrame

from capture import Guide, Outcome
from transport import CaptureConnection, MIN_SUBMIT_WINDOW, VERIFICATION_RESULT_TTL


class VerificationSubmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn = CaptureConnection(None, None, {"id": uuid4(), "purpose": "verify", "offer": {}},
                                      RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(self.conn.connection.close)
        self.conn.send = Mock(return_value=True)
        self.conn.capture = Mock()
        self.conn.capture.finish.side_effect = lambda: Outcome("approved", "matched", b"prior", metrics={"matches": 3})

    def issue(self, age=.1, analysis_duration=None):
        now = asyncio.get_running_loop().time()
        pixels = np.full((48, 64, 3), [60, 100, 200], dtype=np.uint8)
        video = (63, now - age, VideoFrame.from_ndarray(pixels, format='bgr24'))
        self.conn.latest_frame = video
        started = now - analysis_duration if analysis_duration is not None else None
        self.conn.verification_guide(Guide("none", "ready", True), video, now, analysis_started=started)
        return self.conn.send.call_args.args[0], video

    def submit(self, seq, frame):
        self.conn.on_message(json.dumps({"type": "finish", "guide_seq": seq, "source_frame_id": frame}))

    async def test_only_a_prepared_approved_packet_is_advertised(self):
        def send(packet):
            decision = self.conn.ready_decisions[packet['seq']]
            self.assertEqual(decision[0], packet['source_frame_id'])
            self.assertTrue(decision[2].image.startswith(b'\xff\xd8'))
            self.assertEqual(decision[2].status, 'approved')
            return True
        self.conn.send.side_effect = send
        packet, _ = self.issue()
        self.assertTrue(packet['ready'])

    async def test_verification_packet_reports_observed_region_and_clears_it_when_lost(self):
        pixels = np.full((48, 64, 3), 120, dtype=np.uint8)
        frame = VideoFrame.from_ndarray(pixels, format='bgr24')
        now = asyncio.get_running_loop().time()
        self.conn.capture.observe.return_value = Guide("hold", "move")
        for frame_id, region in ((10, (.22, .17, .48, .60)), (11, None)):
            self.conn.capture.observed_region = region
            video = (frame_id, now, frame)
            result = self.conn.analyze(video)
            self.conn.verification_guide(result, video, now)
            packet = self.conn.send.call_args.args[0]
            self.assertEqual(packet["source_frame_id"], frame_id)
            self.assertEqual(packet["object_region"], region)
            self.assertFalse(packet["ready"])

    async def test_final_review_revokes_an_earlier_approval_and_reports_guidance(self):
        old, _ = self.issue()
        self.conn.capture.finish.side_effect = lambda: Outcome('review', '다른 면을 더 촬영해 주세요.')
        packet, _ = self.issue()
        self.assertFalse(packet['ready'])
        self.assertEqual(packet['reason'], '다른 면을 더 촬영해 주세요.')
        self.submit(old['seq'], old['source_frame_id'])
        self.assertEqual((await self.conn.capture_result()).status, 'retry')

    async def test_refused_or_failed_encoding_does_not_offer_submission(self):
        for encoder in (Mock(return_value=(False, None)), Mock(side_effect=cv2.error('encode failed'))):
            with self.subTest(encoder=encoder), patch('transport.cv2.imencode', new=encoder):
                self.conn.last_guide = None
                packet, _ = self.issue()
                self.assertFalse(packet['ready'])
                self.assertIn('저장하지 못', packet['reason'])
                self.assertFalse(self.conn.ready_decisions)

    async def test_snapshot_that_expires_during_preparation_requests_a_new_frame(self):
        with patch('transport.monotonic', side_effect=[100., 100.8]):
            packet, _ = self.issue(age=2.5)
        self.assertFalse(packet['ready'])
        self.assertEqual(packet['source_frame_id'], 0)
        self.assertFalse(self.conn.ready_decisions)

    async def test_coffee_result_can_be_submitted_after_2160_ms(self):
        with patch('transport.monotonic', side_effect=[100., 100.01]):
            packet, video = self.issue(age=2.16)
        self.assertTrue(packet["ready"])
        self.assertAlmostEqual(packet["ttl_ms"], 830, delta=1)
        self.submit(packet["seq"], video[0])
        self.assertEqual((await self.conn.capture_result()).status, "approved")

    async def test_three_second_old_result_is_expired(self):
        packet, _ = self.issue(age=3.)
        self.assertFalse(packet["ready"])
        self.assertFalse(self.conn.ready_decisions)

    async def test_fresh_admission_allows_bounded_processing_of_its_exact_frame(self):
        packet, video = self.issue(age=4.4, analysis_duration=3.9)
        self.assertTrue(packet['ready'])
        self.assertAlmostEqual(packet['ttl_ms'], MIN_SUBMIT_WINDOW * 1000, delta=1)
        self.submit(packet['seq'], video[0])
        self.assertEqual(self.conn.submitted_decision.metrics['source_frame_id'], video[0])

    async def test_stale_admission_or_slow_analysis_cannot_extend_approval(self):
        for age, duration in ((3.6, 1.0), (5.4, 5.1)):
            with self.subTest(age=age, duration=duration):
                self.conn.last_guide = None
                packet, _ = self.issue(age=age, analysis_duration=duration)
                self.assertFalse(packet['ready'])
                self.assertFalse(self.conn.ready_decisions)

    async def test_ready_frame_near_deadline_allows_the_web_clients_round_trip(self):
        packet, video = self.issue(age=2.9)
        self.assertTrue(packet['ready'])
        self.assertAlmostEqual(packet['ttl_ms'], MIN_SUBMIT_WINDOW * 1000, delta=1)
        source_deadline = video[1] + VERIFICATION_RESULT_TTL
        with patch.object(asyncio.get_running_loop(), 'time', return_value=source_deadline + .25):
            self.submit(packet['seq'], video[0])
        self.assertEqual(self.conn.submitted_decision.status, 'approved')
        self.assertEqual(self.conn.submitted_decision.metrics['source_frame_id'], video[0])

    async def test_preview_coordinates_cannot_submit_and_expire_on_mode_change(self):
        now = asyncio.get_running_loop().time()
        box = (.2, .1, .5, .7)
        self.conn.send_observation(0, 41, now-.2, box)
        packet = self.conn.send.call_args.args[0]
        self.assertEqual((packet["type"], packet["source_frame_id"], packet["object_region"]),
                         ("observation", 41, box))
        self.assertGreater(packet["ttl_ms"], 4000)
        self.assertNotIn("ready", packet)
        self.assertFalse(self.conn.ready_decisions)
        self.conn.send_observation(0, 42, now, None)
        self.assertIsNone(self.conn.send.call_args.args[0]["object_region"])
        self.conn.change_capture_mode("selected", (.2, .2, .5, .5))
        self.conn.send.reset_mock()
        self.conn.send_observation(0, 43, now, box)
        self.conn.send_observation(1, 44, now-5, box)
        self.conn.send.assert_not_called()

    async def test_failed_send_discards_the_prepared_token(self):
        self.conn.send.return_value = False
        packet, _ = self.issue()
        self.assertFalse(self.conn.ready_decisions)
        self.submit(packet['seq'], packet['source_frame_id'])
        self.assertEqual((await self.conn.capture_result()).status, 'retry')

    async def test_clicked_ready_frame_is_saved_even_when_newer_video_arrives(self):
        packet, video = self.issue()
        self.assertLess(packet["ttl_ms"], VERIFICATION_RESULT_TTL * 1000)
        self.submit(packet["seq"], video[0])
        self.conn.latest_frame = (68, video[1]+.08, None)
        result = await self.conn.capture_result()
        self.assertEqual(result.status, "approved")
        self.assertEqual(result.metrics["source_frame_id"], 63)
        image = cv2.imdecode(np.frombuffer(result.image, dtype=np.uint8), cv2.IMREAD_COLOR)
        np.testing.assert_allclose(image[0, 0], [60, 100, 200], atol=2)
        self.conn.capture.finish.assert_called_once()

    async def test_mode_change_invalidates_the_old_subject(self):
        packet, video = self.issue()
        self.conn.change_capture_mode("selected", (.25, .25, .5, .5))
        self.submit(packet["seq"], video[0])
        self.assertEqual((await self.conn.capture_result()).status, "retry")

    async def test_expired_or_mismatched_frame_cannot_use_ready_decision(self):
        packet, video = self.issue()
        seq = packet["seq"]
        self.submit(seq, 62)
        self.assertEqual((await self.conn.capture_result()).status, "retry")
        self.conn.finished.clear()
        self.conn.ready_decisions[seq] = (63, video[1], self.conn.ready_decisions[seq][2])
        self.submit(seq, 63)
        self.assertEqual((await self.conn.capture_result()).status, "retry")

    async def test_later_negative_observation_revokes_even_an_inflight_submit(self):
        packet, video = self.issue()
        self.submit(packet["seq"], video[0])
        now = asyncio.get_running_loop().time()
        self.conn.verification_guide(Guide("hold", "different object"), (64, now, video[2]), now)
        self.assertEqual((await self.conn.capture_result()).status, "retry")
        self.assertFalse(self.conn.ready_decisions)

    async def test_auto_reply_gets_a_turn_before_another_analysis_starts(self):
        loop = asyncio.get_running_loop()
        photo = VideoFrame.from_ndarray(np.zeros((48,64,3), np.uint8), format='bgr24')
        self.conn.latest_frame = (63, loop.time(), photo)
        self.conn.analyze = Mock(side_effect=[Guide('none','ready',True), Guide('hold','changed')])

        def received(packet):
            if packet['type'] == 'guide' and packet['ready']:
                self.conn.latest_frame = (64, loop.time(), photo)
                loop.call_later(.32, self.submit, packet['seq'], packet['source_frame_id'])
            return True

        self.conn.send.side_effect = received
        result = await asyncio.wait_for(self.conn.capture_result(), timeout=2)
        self.assertEqual(result.status, 'approved')
        self.assertEqual(result.metrics['source_frame_id'], 63)
        self.conn.analyze.assert_called_once()
