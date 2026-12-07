"""Persist a completed capture until the service acknowledges it."""

import asyncio
import base64
import binascii
import json
import logging
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from capture import MAX_ARTIFACT_SIZE, Outcome
from server import ApiError


log = logging.getLogger(__name__)
MAX_QUEUED_AGE = 900
# The service accepts a 2 MB JPEG alongside the target. The outbox stores both
# as base64 plus the result envelope (8 KB of metrics and a 500-character reason).
MAX_RECORD_SIZE = 4 * ((2_000_000 + 2) // 3 + (MAX_ARTIFACT_SIZE + 2) // 3) + 16_384


class Publisher:
    def __init__(self, api, location):
        self.api = api
        self.location = Path(location).expanduser()
        self.location.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.retries = {}

    def save(self, session_id, outcome):
        path = self.location / f"{UUID(str(session_id))}.json"
        record = {
            "created": time.time(),
            "status": outcome.status,
            "reason": outcome.reason,
            "metrics": outcome.metrics,
            "image": base64.b64encode(outcome.image or b"").decode("ascii"),
            "target": base64.b64encode(outcome.target or b"").decode("ascii"),
        }
        pending = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.location, prefix=".pending-", delete=False,
            ) as stream:
                pending = Path(stream.name)
                json.dump(record, stream, ensure_ascii=False)
            os.replace(pending, path)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
        return path

    async def publish(self, session_id, outcome):
        queued = self.save(session_id, outcome)
        return await self.send(queued, outcome)

    async def send(self, queued, outcome):
        name = queued.stem
        try:
            response = await self.api.submit(name, outcome)
            if not isinstance(response, dict) or not isinstance(response.get("status"), str):
                raise ApiError(502, "Publication response did not include a result status")
        except ApiError as error:
            if error.retryable:
                attempts, _ = self.retries.get(name, (0, 0))
                retry_at = asyncio.get_running_loop().time() + min(60.0, 2 ** min(attempts, 6))
                self.retries[name] = attempts + 1, retry_at
            else:
                self.retries.pop(name, None)
                queued.unlink(missing_ok=True)
            raise
        self.retries.pop(name, None)
        queued.unlink(missing_ok=True)
        log.info("session=%s result=%s", name, response["status"])
        return response

    async def retry_one(self, active_ids):
        now = asyncio.get_running_loop().time()
        for path in sorted(self.location.glob("*.json")):
            if path.stem in active_ids or self.retries.get(path.stem, (0, 0))[1] > now:
                continue
            try:
                if path.stat().st_size > MAX_RECORD_SIZE:
                    raise ValueError("Queued result is too large")
                record = json.loads(path.read_text(encoding="utf-8"))
                UUID(path.stem)
                if time.time() - float(record["created"]) > MAX_QUEUED_AGE:
                    log.warning("Discarding expired queued capture %s", path.stem)
                    self.retries.pop(path.stem, None)
                    path.unlink(missing_ok=True)
                    continue
                outcome = Outcome(
                    record["status"], record["reason"],
                    base64.b64decode(record["image"], validate=True) or None,
                    base64.b64decode(record["target"], validate=True) or None,
                    record.get("metrics", {}),
                )
            except FileNotFoundError:
                self.retries.pop(path.stem, None)
                continue
            except OSError as error:
                log.warning("Could not read queued capture %s (%s)", path.name, type(error).__name__)
                continue
            except (ValueError, TypeError, KeyError, binascii.Error) as error:
                log.warning("Ignoring unreadable outbox entry %s (%s)", path.name, type(error).__name__)
                self.retries.pop(path.stem, None)
                path.unlink(missing_ok=True)
                continue
            try:
                await self.send(path, outcome)
            except ApiError as error:
                if error.blocked:
                    raise
                log.warning("Deferred result %s: %s", path.stem, error)
            return
