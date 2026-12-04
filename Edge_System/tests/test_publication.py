"""Inspect the result retry state without an external service."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from capture import Outcome
from publisher import Publisher
from server import ApiError, MissionAPI


class IntermittentService:
    def __init__(self):
        self.calls = []

    async def submit(self, session_id, outcome):
        self.calls.append((session_id, outcome))
        if len(self.calls) == 1:
            raise ApiError(503, "Temporarily unavailable")
        return {"status": "review", "reason": "Location could not be confirmed"}


class ClosedCaptureService:
    async def submit(self, session_id, outcome):
        raise ApiError(409, "Capture already closed")


class PublisherTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry_persists_same_id_result_through_worker_restart(self):
        api = IntermittentService()
        session_id = str(uuid4())
        evidence = Outcome("approved", "Example", image=b"image")
        with tempfile.TemporaryDirectory() as location:
            publisher = Publisher(api, location)
            with self.assertRaises(ApiError):
                await publisher.publish(session_id, evidence)
            self.assertTrue((Path(location) / f"{session_id}.json").is_file())
            await Publisher(api, location).retry_one({})
            self.assertEqual(api.calls, [(session_id, evidence), (session_id, evidence)])
            self.assertEqual(list(Path(location).iterdir()), [])

    async def test_terminal_capture_conflict_removes_staged_result(self):
        session_id = str(uuid4())
        with tempfile.TemporaryDirectory() as location:
            publisher = Publisher(ClosedCaptureService(), location)
            with self.assertRaisesRegex(ApiError, "Capture already closed"):
                await publisher.publish(session_id, Outcome("approved", "Example"))
            self.assertEqual(list(Path(location).iterdir()), [])

    async def test_pythonanywhere_block_prevents_additional_http_requests(self):
        api = MissionAPI("https://example.pythonanywhere.com/api/v1/", "test-key", 0.1)
        with patch.object(api, "request", side_effect=api.host_block()) as request:
            for _ in range(2):
                with self.assertRaises(ApiError) as failure:
                    await api.call("GET", "edge/pending/")
                self.assertTrue(failure.exception.blocked)
            self.assertEqual(request.call_count, 1)
