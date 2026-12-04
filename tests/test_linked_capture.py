"""Loopback RTP/SCTP -> local Edge -> Django integration on generated input.

The controlled planar stream checks transport, matching, conservative review
and host approval. It is not evidence of physical-phone capture or 3D presence.
Accounts, data, media and the segmentation cache are disposable and local.
"""

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path

import cv2
import numpy as np
import requests
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from av import VideoFrame


ROOT = Path(__file__).resolve().parents[1]
# This is an integration/liveness deadline, not a frame-freshness allowance.
# Cold local model import/reference extraction can consume the first seconds.
# The production 2-second stale-frame guard and all result assertions remain.
OBSERVATION_TIMEOUT_SECONDS = 60


class TestObjectStream(VideoStreamTrack):
    def __init__(self, object_seed, purpose):
        super().__init__()
        rng = np.random.default_rng(object_seed)
        self.frame = np.full((360, 480, 3), 170, np.uint8)
        # Leave a visible background margin inside the normal framing ROI.
        # A panel filling nearly the entire ROI is intentionally refused by
        # foreground extraction as a possible background plane.
        cv2.rectangle(self.frame, (139, 104), (341, 254), (235, 235, 235), -1)
        for _ in range(120):
            x, y = (int(value) for value in rng.integers([147, 112], [334, 247]))
            color = (int(rng.integers(0, 140)),) * 3
            radius = int(rng.integers(2, 7))
            cv2.circle(self.frame, (x, y), radius, color, -1)
        self.purpose = purpose
        self.frames = 0
        self.registration_pose = 0

    def follow_guide(self, guide):
        if self.purpose == 'register':
            # Test-only feedback control: hold each pose until the real Edge
            # accepts it, including while the local model loads for the first time.
            self.registration_pose = min(int(guide.get('captured_views', 0)), 4)

    async def recv(self):
        pts, timestamp_base = await self.next_timestamp()
        self.frames += 1
        if self.purpose == "register":
            # Synthetic projective changes exercise live registration, without a physical-camera claim.
            projections = ((0.0, 0.0), (0.4, 0.0), (-0.4, 0.0), (0.0, 0.4), (0.0, -0.4))
            horizontal, vertical = projections[self.registration_pose]
            to_center = np.array([[1, 0, -0.5], [0, 1, -0.5], [0, 0, 1]], dtype=float)
            from_center = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1]], dtype=float)
            camera = np.array([[1, 0, 0], [0, 1, 0], [horizontal, vertical, 1]], dtype=float)
            normalizer = np.diag([1 / 480, 1 / 360, 1])
            transform = np.linalg.inv(normalizer) @ from_center @ camera @ to_center @ normalizer
            shifted = cv2.warpPerspective(self.frame, transform, (480, 360),
                                          borderValue=(170, 170, 170))
        else:
            # Keep moving after signaling so the Edge sees distinct samples even if it loads the target late.
            phase = self.frames % 72
            dx = -min(phase, 72 - phase)
            shifted = cv2.warpAffine(
                self.frame, np.float32([[1, 0, dx], [0, 1, 0]]), (480, 360),
                borderValue=(170, 170, 170),
            )
        frame = VideoFrame.from_ndarray(shifted, format="bgr24")
        frame.pts, frame.time_base = pts, timestamp_base
        return frame


class LinkedCaptureTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.work = self.enterContext(tempfile.TemporaryDirectory(prefix="mission-integration-"))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}/api/v1/"
        token = secrets.token_hex(24)
        self.env = {
            **os.environ,
            "DJANGO_DEBUG": "true",
            "DJANGO_DB_PATH": str(Path(self.work) / "test.sqlite3"),
            "MISSION_EDGE_TOKEN": token,
            "EDGE_API_KEY": token,
            "MISSION_API_URL": self.base,
            "EDGE_POLL_SECONDS": "1",
            "EDGE_ICE_URLS": "",
            "EDGE_STATE_DIR": str(Path(self.work) / "edge"),
            "PHOTO_MISSION_SEGMENT_MODEL": str(ROOT.parent / '.local/final-3d-audit/mobile-sam/mobile_sam.pt'),
            "PHOTO_MISSION_SEGMENT_CACHE": str(Path(self.work) / 'segmentation-cache'),
        }
        service = ROOT / "Service_System"
        subprocess.run(
            [sys.executable, "manage.py", "migrate", "--noinput", "--verbosity=0"],
            cwd=service, env=self.env, check=True,
        )
        self.start_process(service, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload")
        for _ in range(80):
            try:
                requests.get(self.base + "rooms/", timeout=0.5)
                break
            except requests.exceptions.ConnectionError:
                time.sleep(0.1)
        else:
            self.fail("Django did not start")
        self.start_process(ROOT / "Edge_System", "main.py")

    def start_process(self, directory, *args):
        proc = subprocess.Popen(
            [sys.executable, *args], cwd=directory, env=self.env,
        )
        self.addCleanup(self.stop_process, proc)

    @staticmethod
    def stop_process(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def call(self, http, method, path, data=None):
        reply = http.request(method, self.base + path, json=data, timeout=8)
        self.assertLess(reply.status_code, 300, f"{method} {path}: {reply.status_code} {reply.text[:240]}")
        return reply.json()

    async def conduct_capture(self, http, mission, purpose, *, seed=5671, expected):
        conn = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(conn.close)
        stream = TestObjectStream(seed, purpose)
        conn.addTrack(stream)
        channel = conn.createDataChannel("mission")
        received = []
        ready = asyncio.Event()
        observed = asyncio.Event()
        matched = asyncio.Event()
        guided_frames = set()
        matching_frames = set()

        @channel.on("message")
        def receive(value):
            signal = json.loads(value)
            received.append(signal)
            if signal["type"] == "guide":
                print('linked guide', purpose, signal.get('captured_views'),
                      signal.get('direction'), signal.get('reason'), flush=True)
                stream.follow_guide(signal)
                source = signal.get('source_frame_id', 0)
                if source:
                    guided_frames.add(source)
                if len(guided_frames) >= 3:
                    observed.set()
                if source and signal.get('direction') in {'left', 'right', 'up', 'down', 'none'}:
                    matching_frames.add(source)
                if len(matching_frames) >= 2:
                    matched.set()
                if signal.get("ready"):
                    ready.set()

        await conn.setLocalDescription(await conn.createOffer())
        session = self.call(http, "POST", f"missions/{mission}/sessions/", {
            "purpose": purpose,
            "offer": {"type": "offer", "sdp": conn.localDescription.sdp},
        })["id"]
        for _ in range(24):
            report = self.call(http, "GET", f"sessions/{session}/")
            if report.get("answer"):
                break
            await asyncio.sleep(0.6)
        else:
            self.fail("Edge did not answer the WebRTC offer")
        await conn.setRemoteDescription(RTCSessionDescription(**report["answer"]))
        if purpose == "register":
            try:
                await asyncio.wait_for(ready.wait(), timeout=60)
            except TimeoutError:
                self.fail(f"{purpose} did not become ready. Guides: {received[-5:]}")
            self.assertTrue(any(item.get("direction") in {"left", "right", "up", "down"} for item in received))
            self.assertTrue(any(item.get('captured_views', 0) >= 5 for item in received))
        elif expected == {'review'}:
            try:
                await asyncio.wait_for(matched.wait(), timeout=OBSERVATION_TIMEOUT_SECONDS)
            except TimeoutError:
                self.fail(f"Matching planar input did not produce repeated match guides: {received[-5:]}")
        else:
            try:
                await asyncio.wait_for(observed.wait(), timeout=OBSERVATION_TIMEOUT_SECONDS)
            except TimeoutError:
                self.fail(f"Input was not analyzed repeatedly: {received[-5:]}")
        self.assertEqual(channel.readyState, "open")
        channel.send(json.dumps({"type": "finish"}))
        for _ in range(20):
            result = self.call(http, "GET", f"sessions/{session}/")
            if result["status"] not in {"pending", "active"}:
                break
            await asyncio.sleep(0.5)
        self.assertIn(result["status"], expected, result.get("reason", ""))
        await conn.close()
        return result

    async def test_two_accounts_register_verify_and_read_evidence(self):
        with ExitStack() as stack:
            host = stack.enter_context(requests.Session())
            visitor = stack.enter_context(requests.Session())
            for session, name in ((host, "test-host-5671"), (visitor, "test-visitor-5671")):
                key = self.call(session, "POST", "auth/register/", {
                    "username": name, "password": secrets.token_urlsafe(24),
                })["token"]
                session.headers["Authorization"] = f"Token {key}"
            room = self.call(host, "POST", "rooms/", {"name": "Test room 5671", "kind": "game"})
            self.call(visitor, "POST", "rooms/join/", {"invite_code": room["invite_code"]})
            mission = self.call(host, "POST", f"rooms/{room['id']}/missions/", {
                "name": "Target 5671", "condition": "Match the generated object", "gps_enabled": False,
            })["id"]
            await self.conduct_capture(host, mission, "register", expected={"registered"})
            await self.conduct_capture(visitor, mission, "verify", seed=9082, expected={"rejected", "retry", "review"})
            before = self.call(host, "GET", f"rooms/{room['id']}/progress/")
            self.assertFalse(any(row["username"] == "test-visitor-5671" and row["completed"] for row in before))
            await self.conduct_capture(visitor, mission, "verify", expected={"review"})
            attempts = self.call(visitor, 'GET', f'missions/{mission}/attempts/')
            matched_attempt = attempts[0]
            self.assertEqual(matched_attempt['status'], 'review')
            self.assertGreaterEqual(matched_attempt['metrics']['matched_samples'], 2)
            self.assertFalse(matched_attempt['metrics']['observed_spatial'])
            self.assertTrue(matched_attempt['metrics']['background_excluded'])
            pending_progress = self.call(host, 'GET', f"rooms/{room['id']}/progress/")
            self.assertFalse(any(row['username'] == 'test-visitor-5671' and row['completed']
                                 for row in pending_progress))
            reviewed = self.call(host, 'POST', f"attempts/{matched_attempt['id']}/review/", {
                'approved': True, 'reason': '생성된 평면 대상의 일치를 방장이 확인한 테스트 5671',
            })
            self.assertEqual(reviewed['status'], 'approved')
            self.assertEqual(reviewed['object_result']['status'], 'review')
            self.assertEqual(reviewed['location_result']['status'], 'not_required')
            progress = self.call(host, "GET", f"rooms/{room['id']}/progress/")
            self.assertTrue(any(row["username"] == "test-visitor-5671" and row["completed"] for row in progress))
            images = self.call(visitor, "GET", "images/")
            image = next(row for row in images if row["status"] == "approved")
            reply = visitor.get(self.base + f"images/{image['id']}/file/", headers={"Accept": "image/*"}, timeout=8)
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.headers.get("Content-Type"), "image/jpeg")
            self.assertGreater(len(reply.content), 100)


if __name__ == "__main__":
    unittest.main()
