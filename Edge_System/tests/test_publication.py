"""Inspect the result retry state without an external service."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from capture import MAX_ARTIFACT_SIZE, Outcome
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
    async def test_large_registration_can_be_restored_after_a_temporary_outage(self):
        api = IntermittentService()
        session_id = str(uuid4())
        evidence = Outcome("registered", "등록", image=b"i" * 2_000_000, target=b"t" * MAX_ARTIFACT_SIZE)
        with tempfile.TemporaryDirectory() as location:
            with self.assertRaises(ApiError):
                await Publisher(api, location).publish(session_id, evidence)
            await Publisher(api, location).retry_one({})
            self.assertEqual(len(api.calls), 2)
            restored_id, restored = api.calls[-1]
            self.assertEqual(restored_id, session_id)
            self.assertTrue(restored.image == evidence.image and restored.target == evidence.target)
            self.assertEqual(list(Path(location).iterdir()), [])

    async def test_temporary_file_access_error_keeps_unsent_result(self):
        api = IntermittentService()
        session_id = str(uuid4())
        with tempfile.TemporaryDirectory() as location:
            with self.assertRaises(ApiError):
                await Publisher(api, location).publish(session_id, Outcome("registered", "등록"))
            publisher = Publisher(api, location)
            with patch.object(Path, "read_text", side_effect=PermissionError):
                await publisher.retry_one({})
            self.assertTrue((Path(location) / f"{session_id}.json").exists())
            await publisher.retry_one({})
            self.assertEqual(len(api.calls), 2)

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
