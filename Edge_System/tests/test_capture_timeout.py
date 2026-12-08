import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from aiortc import RTCConfiguration

from capture import Guide
from transport import CaptureConnection, MAX_SESSION_SECONDS


class CaptureTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn = CaptureConnection(None, None, {"id": uuid4(), "purpose": "register", "offer": {}},
                                      RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(self.conn.connection.close)
        self.conn.send = Mock(return_value=True)

    async def run_one_frame_then_expire(self, analysis, age):
        self.conn.frame_count = 8
        self.conn.latest_frame = (8, 0., None)
        clock = Mock()
        clock.time.side_effect = [0., 0., age, MAX_SESSION_SECONDS]
        with patch.object(asyncio, "get_running_loop", return_value=clock), \
             patch.object(asyncio, "to_thread", new=analysis), \
             patch.object(asyncio, "sleep", new=AsyncMock()):
            return await self.conn.capture_result()

    async def test_expired_guide_keeps_last_analysis_separate_from_last_sent(self):
        observed = (.1, .2, .3, .5)
        self.conn.guide(Guide("hold", "첫 각도", False, 1, 5, observed), 3, 0.)
        guide = Guide("up", "위쪽 면을 찍어 주세요.", False, 3, 5, (.3, .4, .2, .3))
        result = await self.run_one_frame_then_expire(AsyncMock(return_value=guide), 2.5)
        self.conn.send.assert_called_once()
        self.assertEqual(self.conn.send.call_args.args[0]["object_region"], observed)
        self.assertEqual(result.status, "retry")
        self.assertIn("3개 (목표 5개)", result.reason)
        metrics = json.loads(json.dumps(result.metrics))
        self.assertEqual(metrics["analyzed_frames"], 1)
        self.assertEqual(metrics["stale_analysis_guides"], 1)
        self.assertEqual(metrics["last_analysis"]["source_frame_id"], 8)
        self.assertEqual(metrics["last_analysis"]["frame_age_ms"], 2500)
        self.assertEqual(metrics["last_sent_guide"]["source_frame_id"], 3)
        self.assertEqual(metrics["last_sent_guide"]["reason"], "첫 각도")
        self.assertEqual(metrics["session_received_frames"], 8)

    async def test_switch_during_analysis_does_not_credit_previous_target(self):
        self.conn.guide(Guide("hold", "이전 타겟", False, 2, 5), 1, 0.)
        region = [.1, .2, .3, .4]
        async def switch_selection(*args):
            self.conn.select_region(region)
            return Guide("none", "이전 타겟의 등록 준비 완료", True, 5, 5)
        result = await self.run_one_frame_then_expire(switch_selection, .5)
        self.assertEqual(result.metrics["mode_revision"], 1)
        self.assertEqual(result.metrics["capture_mode"], "selected")
        self.assertEqual(result.metrics["region"], region)
        self.assertEqual(result.metrics["analyzed_frames"], 0)
        self.assertIsNone(result.metrics["last_analysis"])
        self.assertIsNone(result.metrics["last_sent_guide"])
        self.assertIn("현재 영역", result.reason)

    async def test_action_distinguishes_no_video_search_and_successfully_sent_guide(self):
        self.assertIn("카메라 연결", self.conn.timeout_outcome().reason)
        self.conn.frame_count = 4
        self.conn.change_capture_mode("search")
        waiting = self.conn.timeout_outcome()
        self.assertIn("타겟를 선택", waiting.reason)
        self.assertIsNone(waiting.metrics["last_analysis"])
        self.conn.change_capture_mode("center")
        self.conn.next_region = None
        ready = Guide("none", "등록 준비 완료", True, 5, 5)
        result = await self.run_one_frame_then_expire(AsyncMock(return_value=ready), .25)
        self.assertEqual(result.status, "retry")
        self.assertIn("등록 완료 버튼", result.reason)
        self.assertEqual(result.metrics["last_sent_guide"]["source_frame_id"], 8)
        self.assertTrue(result.metrics["last_analysis"]["ready"])
        self.assertEqual(result.metrics["stale_analysis_guides"], 0)
