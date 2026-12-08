"""Run the Python Edge worker from its WSL virtual environment."""

import asyncio
import logging
import os
from pathlib import Path
from uuid import UUID

# Keep CPU inference from using every core while WebRTC is decoding video.
# OpenMP reads this setting when the native libraries are first imported.
os.environ.setdefault("OMP_NUM_THREADS", "2")
# Feature geometry uses small matrices; reserve CPU time for the incoming video.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import cv2
from publisher import Publisher
from server import ApiError, MissionAPI
from transport import CaptureConnection, rtc_configuration
from foreground import prepare_segmenter
from learned_matching import get_matcher, LearnedRuntimeUnavailable


log = logging.getLogger("mission_edge")
MAX_ACTIVE_CAPTURES = 2


def prepare_models():
    cv2.setNumThreads(min(cv2.getNumThreads(), 2))
    prepare_segmenter()
    try:
        get_matcher()
    except LearnedRuntimeUnavailable as error:
        log.warning("Optional learned matcher unavailable: %s", error)


async def worker():
    api = MissionAPI.from_environment()
    location = os.environ.get("EDGE_STATE_DIR") or Path.home() / ".local/state/photo_mission_edge"
    publisher = Publisher(api, location)
    diagnostic_flag = Path(location) / "capture-diagnostics"
    configuration = rtc_configuration()
    active = {}
    remaining_delay = api.delay
    await asyncio.to_thread(prepare_models)
    log.info("Mission Edge ready (%s)", api.base_url)
    try:
        while True:
            for session_id, task in list(active.items()):
                if task.done():
                    del active[session_id]
                    if not task.cancelled() and task.exception():
                        log.error("session=%s ended with %s", session_id, type(task.exception()).__name__)
            try:
                await publisher.retry_one(active)
                if len(active) < MAX_ACTIVE_CAPTURES:
                    pending = await api.pending()
                    for entry in pending:
                        if len(active) >= MAX_ACTIVE_CAPTURES:
                            break
                        try:
                            session_id = str(UUID(str(entry["id"])))
                            if session_id in active:
                                continue
                            capture = CaptureConnection(api, publisher, entry, configuration)
                            capture.diagnostics = capture.purpose == "verify" and diagnostic_flag.is_file()
                            if capture.diagnostics:
                                capture.image_directory = Path(location) / "capture-images" / capture.session_id
                        except (KeyError, ValueError, TypeError):
                            log.warning("Ignored an invalid capture invitation")
                            continue
                        log.info("session=%s purpose=%s mission=%s", session_id, capture.purpose,
                                 str(entry.get("mission_name", ""))[:120].replace("\n", " "))
                        active[session_id] = asyncio.create_task(capture.run())
                remaining_delay = api.delay
            except ApiError as error:
                if error.blocked:
                    log.error("%s", error)
                    await asyncio.gather(*active.values(), return_exceptions=True)
                    return
                log.warning("Waiting for mission service: %s", error)
                remaining_delay = min(60.0, max(5.0, remaining_delay * 2))
            await asyncio.sleep(remaining_delay)
    finally:
        for task in active.values():
            task.cancel()
        await asyncio.gather(*active.values(), return_exceptions=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("aioice").setLevel(logging.WARNING)
    try:
        asyncio.run(worker())
    except KeyboardInterrupt:
        log.info("Mission Edge stopped")
    except ValueError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
