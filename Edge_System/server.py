"""Authenticate to the mission service and pace requests to its REST API."""

import asyncio
import json
import os
from urllib.parse import urljoin, urlsplit

import requests


class ApiError(RuntimeError):
    def __init__(self, status, message, *, blocked=False):
        self.status = status
        self.blocked = blocked
        super().__init__(message)

    @property
    def retryable(self):
        return self.blocked or self.status in (0, 408, 429) or self.status >= 500


class MissionAPI:
    def __init__(self, base_url, key, seconds_between_requests):
        base = urlsplit(base_url)
        if (
            base.scheme not in ("http", "https") or not base.hostname or base.query or base.fragment
            or base.username is not None or not base.path.rstrip("/").endswith("/api/v1")
        ):
            raise ValueError("MISSION_API_URL must be an http(s) URL ending in /api/v1/")
        if not key:
            raise ValueError("EDGE_API_KEY is required")
        self.base_url = base_url.rstrip("/") + "/"
        self.origin = base.scheme, base.netloc
        self.headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        self.pythonanywhere = base.hostname.endswith(".pythonanywhere.com")
        self.delay = max(seconds_between_requests, 5.0) if self.pythonanywhere else seconds_between_requests
        self.blocked = False
        self.ready_at = 0.0
        self.pacing = asyncio.Lock()

    @classmethod
    def from_environment(cls):
        return cls(
            os.environ.get("MISSION_API_URL", "http://127.0.0.1:8000/api/v1/"),
            os.environ.get("EDGE_API_KEY", ""),
            min(60.0, max(0.1, float(os.environ.get("EDGE_POLL_SECONDS", "5")))),
        )

    async def call(self, method, path, *, download_limit=None, **kwargs):
        url = urljoin(self.base_url, path)
        parsed = urlsplit(url)
        if (parsed.scheme, parsed.netloc) != self.origin:
            raise ApiError(400, "Edge REST endpoint must use the configured service origin")
        async with self.pacing:
            if self.blocked:
                raise self.host_block()
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0, self.ready_at - loop.time()))
            self.ready_at = loop.time() + self.delay
            try:
                return await asyncio.to_thread(self.request, method, url, download_limit, kwargs)
            except ApiError as error:
                if error.blocked:
                    self.blocked = True
                raise

    @staticmethod
    def host_block():
        return ApiError(
            403, "PythonAnywhere denied the HTTP request. Check the host or network before restarting the Edge.",
            blocked=True,
        )

    def request(self, method, url, download_limit, kwargs):
        try:
            with requests.request(
                method, url, headers=self.headers, timeout=(4, 10), stream=True,
                allow_redirects=False, **kwargs,
            ) as response:
                content_type = response.headers.get("Content-Type", "").lower()
                if self.pythonanywhere and response.status_code == 403 and "json" not in content_type:
                    raise self.host_block()
                if not 200 <= response.status_code < 300:
                    raise ApiError(response.status_code, f"Server returned HTTP {response.status_code}")
                limit = download_limit or 1_000_000
                data = bytearray()
                for chunk in response.iter_content(chunk_size=32768):
                    data.extend(chunk)
                    if len(data) > limit:
                        raise ApiError(400, "Server response exceeded its size limit")
                if download_limit is not None:
                    return bytes(data)
                try:
                    return json.loads(data)
                except ValueError as error:
                    raise ApiError(400, "Expected JSON from the mission service") from error
        except requests.RequestException as error:
            raise ApiError(0, "Mission service connection failed") from error

    async def pending(self):
        result = await self.call("GET", "edge/pending/")
        if not isinstance(result, list):
            raise ApiError(400, "Expected a list of pending captures")
        return result

    async def answer(self, session_id, description):
        path = f"edge/sessions/{session_id}/answer/"
        payload = {"type": "answer", "sdp": description.sdp}
        try:
            return await self.call("POST", path, json=payload)
        except ApiError as error:
            if not error.retryable or error.blocked:
                raise
        await asyncio.sleep(max(0.25, self.delay))
        return await self.call("POST", path, json=payload)

    async def status(self, session_id):
        return await self.call("GET", f"edge/sessions/{session_id}/")

    async def submit(self, session_id, outcome):
        files = {}
        if outcome.image:
            files["image"] = ("capture.jpg", outcome.image, "image/jpeg")
        if outcome.target:
            files["target"] = ("target.npz", outcome.target, "application/octet-stream")
        return await self.call(
            "POST", f"edge/sessions/{session_id}/result/",
            data={"status": outcome.status, "reason": outcome.reason, "metrics": json.dumps(outcome.metrics)},
            files=files,
        )
