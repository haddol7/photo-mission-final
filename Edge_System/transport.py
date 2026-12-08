"""Receive a WebRTC camera stream and send mission guidance over SCTP."""

import asyncio
from copy import deepcopy
from functools import partial
import json
import logging
import os
from dataclasses import asdict, dataclass, replace
from time import monotonic
from uuid import UUID
import cv2
import numpy as np

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError

from capture import MAX_ARTIFACT_SIZE, Guide, Outcome, Registration, Target, Verification
from capture_images import CaptureImages
from matching import DEFAULT_REGION, parse_region
from candidate_recommendation import CandidateRecommendation, overlap
from candidate_search import DetectorUnavailable, SNAPSHOT_TTL, SearchSnapshots, load_detector, segment_aimed_candidate
from server import ApiError


log = logging.getLogger(__name__)
MAX_SESSION_SECONDS = 125
OFFER_TIMEOUT_SECONDS = 25
MAX_FRAME_AGE = 2.0
VERIFICATION_RESULT_TTL = 3.0  # Lifetime of camera guidance from frame arrival.
MAX_VERIFY_PROCESSING = 5.0  # CPU budget for an already admitted, fresh source frame.
MIN_SUBMIT_WINDOW = .75  # Allow a client round trip after the exact JPEG is ready.
OUTLINE_HOLD_MS = 4500  # Display time after a fresh localization, independent of approval.
CONTROL_CHANNEL = "mission"


@dataclass
class CaptureProgress:
    """Observations for the current region only; all frame IDs are session-wide."""

    analyzed_frames: int = 0
    stale_analysis_guides: int = 0
    last_analysis: dict | None = None
    last_sent_guide: dict | None = None


class RegistrationPace:
    """Keep adjacent views close; suggest a wider step after prolonged stagnation."""

    def __init__(self):
        self.views = None
        self.since = None

    def scale(self, guide, now):
        if guide.ready or guide.direction not in ('right', 'left', 'up', 'down'):
            return 1.
        if guide.captured_views != self.views or now < self.since:
            self.since = now
        elif now - self.since >= 4.:
            # Give one larger movement a chance, then look for nearby references again.
            self.since = now
            return 1.
        self.views = guide.captured_views
        return .5


def rtc_configuration():
    urls = os.environ.get("EDGE_ICE_URLS", "stun:stun.l.google.com:19302")
    username = os.environ.get("EDGE_ICE_USERNAME")
    credential = os.environ.get("EDGE_ICE_CREDENTIAL")
    servers = [
        RTCIceServer(url, username=username, credential=credential)
        if url.startswith(("turn:", "turns:")) else RTCIceServer(url)
        for item in urls.split(",") if (url := item.strip())
    ]
    return RTCConfiguration(iceServers=servers)


class CaptureConnection:
    def __init__(self, api, publisher, pending, configuration):
        self.api = api
        self.publisher = publisher
        self.session_id = str(UUID(str(pending["id"])))
        self.purpose = pending["purpose"]
        self.framing = pending.get("framing", "auto")
        self.offer = pending["offer"]
        self.target_url = pending.get("target_url")
        self.connection = RTCPeerConnection(configuration)
        self.channel = None
        self.capture = None
        self.receive_task = None
        self.latest_frame = None
        self.framing_sent = False
        self.registration_pace = RegistrationPace()
        self.progress = CaptureProgress()
        self.next_region = None
        self.target = None
        self.search_mode = "center"
        self.mode_revision = 0
        self.snapshots = SearchSnapshots()
        self.recommender = None
        self.selection = None
        self.detected_selection = False
        self.candidate_region = None
        self.frame_count = 0
        self.diagnostics = False
        self.image_directory = None
        self.image_log = None
        self.next_receive_log = 0.
        self.seq = 0
        self.last_guide = None
        self.last_guidance = 0
        self.ready_decisions = {}
        self.submitted_decision = None
        self.finished = asyncio.Event()
        self.lost = asyncio.Event()
        self.remote_ended = asyncio.Event()
        self.bind_peer_events()

    def bind_peer_events(self):
        @self.connection.on("track")
        def on_track(track):
            if track.kind == "video" and self.receive_task is None:
                self.receive_task = asyncio.create_task(self.receive(track))

        @self.connection.on("datachannel")
        def on_channel(channel):
            if channel.label != CONTROL_CHANNEL or self.channel is not None:
                channel.close()
                return
            self.channel = channel
            channel.on("message", self.on_message)

        @self.connection.on("connectionstatechange")
        async def state_changed():
            state = self.connection.connectionState
            log.info("session=%s transport=%s", self.session_id, state)
            if state in ("failed", "closed"):
                self.lost.set()

    def on_message(self, message):
        if self.finished.is_set() or not isinstance(message, (str, bytes)) or len(message) > 1024:
            return
        try:
            data = json.loads(message)
            kind = data.get("type") if isinstance(data, dict) else None
            if kind == "finish":
                if self.search_mode == "search":
                    self.candidate_message(reason="타겟를 선택하거나 중앙 촬영으로 전환해 주세요.")
                else:
                    if self.purpose == "verify" and ("guide_seq" in data or "source_frame_id" in data):
                        seq, frame = data.get("guide_seq"), data.get("source_frame_id")
                        decision = self.ready_decisions.get(seq) if type(seq) is int else None
                        now = asyncio.get_running_loop().time()
                        if decision and type(frame) is int and decision[0] == frame and now < decision[1]:
                            self.submitted_decision = decision[2]
                        else:
                            self.submitted_decision = self.expired_decision()
                        self.trace("submit", seq=seq if type(seq) is int else None,
                                   frame=frame if type(frame) is int else None,
                                   status=self.submitted_decision.status)
                    self.finished.set()
            elif kind == "search" and type(data.get("enabled")) is bool:
                if data["enabled"]:
                    if self.search_mode != "search":
                        self.change_capture_mode("search")
                    self.candidate_message(reason="화면에서 촬영할 타겟를 선택해 주세요.")
                else:
                    if self.search_mode != "center":
                        self.change_capture_mode("center")
                    self.candidate_message(reason="중앙 촬영을 사용합니다.")
            elif kind == "select_candidate" and self.search_mode == "search":
                now = asyncio.get_running_loop().time()
                region = self.snapshots.region(data.get("source_frame_id"), data.get("id"), now)
                if region is None:
                    self.candidate_message(code="stale_selection", reason="후보 위치가 바뀌었습니다. 현재 표시된 타겟를 다시 선택해 주세요.")
                else:
                    self.select_region(parse_region(region), detected=True)
            elif kind == "roi":
                self.select_region(parse_region(data[key] for key in ("x", "y", "w", "h")))
        except (ValueError, TypeError, KeyError) as error:
            log.debug("session=%s ignored control message: %s", self.session_id, type(error).__name__)

    def change_capture_mode(self, mode, region=None, *, detected=False):
        self.search_mode = mode
        self.mode_revision += 1
        self.selection = region
        self.detected_selection = detected
        self.next_region = region if region is not None else DEFAULT_REGION
        self.recommender = None
        self.snapshots = SearchSnapshots()
        self.last_guide = None
        self.ready_decisions.clear()
        self.registration_pace = RegistrationPace()
        self.progress = CaptureProgress()

    def select_region(self, region, *, detected=False):
        if self.selection != region or self.search_mode != "selected" or self.detected_selection != detected:
            self.change_capture_mode("selected", region, detected=detected)
        self.candidate_message(code="selected", reason="선택한 타겟를 여러 각도에서 촬영해 주세요.")

    def candidate_message(self, *, code=None, reason="", mode=None):
        mode = mode or self.search_mode
        frame_id = self.frame_count
        boxes = []
        ttl = int(SNAPSHOT_TTL * 1000)
        if mode == "search" and self.snapshots.frames:
            frame_id = max(self.snapshots.frames)
            captured, latest = self.snapshots.frames[frame_id]
            remaining = SNAPSHOT_TTL - (asyncio.get_running_loop().time() - captured)
            if remaining > 0:
                boxes = latest
                ttl = max(1, int(remaining * 1000))
        return self.send(dict(type="candidates", mode=mode, code=code, session_id=self.session_id,
                              source_frame_id=frame_id, ttl_ms=ttl, boxes=boxes, region=self.selection, reason=reason))

    async def find_candidates(self, video, revision):
        frame_id, timestamp, frame = video
        bgr = frame.to_ndarray(format="bgr24")

        def detect_image():
            return load_detector().detect(bgr)

        try:
            boxes = await asyncio.to_thread(detect_image)
        except (DetectorUnavailable, OSError, RuntimeError, ValueError, cv2.error) as error:
            if revision == self.mode_revision:
                log.warning("session=%s candidate search unavailable: %s", self.session_id, type(error).__name__)
                self.change_capture_mode("center")
                self.candidate_message(mode="unavailable", reason="후보 탐색을 사용할 수 없어 중앙 촬영으로 전환했습니다.")
            return
        loop = asyncio.get_running_loop()
        if revision != self.mode_revision or loop.time() - timestamp >= SNAPSHOT_TTL:
            return
        self.snapshots.add(frame_id, timestamp, boxes)
        self.candidate_message(reason=("촬영할 타겟를 선택해 주세요." if boxes else
                              "후보가 없습니다. 타겟에 가까이 가거나 촬영 영역을 직접 지정해 주세요."))
        if not boxes:
            self.recommender = None
        if not boxes or self.purpose != "verify" or self.target is None:
            return
        if self.recommender is None:
            self.recommender = CandidateRecommendation(self.target)
        try:
            recommended = await asyncio.to_thread(self.recommender.observe, bgr, timestamp, boxes)
        except (RuntimeError, ValueError, cv2.error) as error:
            log.warning("session=%s candidate recommendation unavailable: %s", self.session_id, type(error).__name__)
            self.recommender = None
            return
        if recommended is not None and revision == self.mode_revision and loop.time() - timestamp < SNAPSHOT_TTL:
            for box in boxes:
                box['recommended'] = box['id'] == recommended
            self.candidate_message(reason="등록 모습과 일치하는 후보입니다. 해당 타겟를 선택해 가까이 촬영해 주세요.")

    def trace(self, event, **fields):
        if self.diagnostics:
            log.info("session=%s capture_diag=%s %s", self.session_id, event,
                     json.dumps(fields, ensure_ascii=False, separators=(",", ":")))

    async def receive(self, track):
        loop = asyncio.get_running_loop()
        try:
            while True:
                frame = await track.recv()
                self.frame_count += 1
                now = loop.time()
                self.latest_frame = self.frame_count, now, frame
                if self.diagnostics and now >= self.next_receive_log:
                    self.trace("receive", frame=self.frame_count, width=frame.width, height=frame.height)
                    self.next_receive_log = now + 1.
                if (not self.framing_sent and self.last_guide is None
                        and self.channel is not None and self.channel.readyState == "open"):
                    gray = frame.reformat(width=64, height=48, format="gray").to_ndarray()
                    high = np.percentile(gray[12:36, 16:48], 90)
                    reason = ("화면 중앙이 어둡습니다. 타겟에 빛이 닿도록 해 주세요." if high < 45
                              else "카메라가 연결됐습니다. 타겟가 보이도록 잠시 멈춰 주세요.")
                    self.framing_sent = self.send(dict(type="framing", session_id=self.session_id,
                                                       source_frame_id=self.frame_count, reason=reason))
                if self.frame_count == 1:
                    log.info("session=%s live first frame %sx%s", self.session_id, frame.width, frame.height)
        except MediaStreamError:
            pass

    def send(self, data):
        if self.channel is None or self.channel.readyState != "open":
            return False
        self.channel.send(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return True

    def guide(self, guide, frame_id, now, ttl_ms=2000):
        scale = self.registration_pace.scale(guide, now) if self.purpose == 'register' else 1.
        if not guide.ready and (guide, scale) == self.last_guide and now - self.last_guidance < 1.0:
            return
        reason = guide.reason
        if self.purpose == 'register' and guide.direction in ('right','left','up','down') and not guide.ready and scale >= 1.:
            reason += " 이번에는 조금 더 멀리 움직여 주세요."
        self.seq += 1
        if self.send({
            "type": "guide",
            "session_id": self.session_id,
            "seq": self.seq,
            "source_frame_id": frame_id,
            "direction": guide.direction,
            "reason": reason,
            "motion_scale": scale,
            "ready": guide.ready,
            "captured_views": guide.captured_views,
            "required_views": guide.required_views,
            "object_region": guide.object_region,
            "ttl_ms": ttl_ms,
        }):
            self.last_guide = (guide, scale)
            self.last_guidance = now
            self.progress.last_sent_guide = {
                **asdict(guide), "reason": reason, "source_frame_id": frame_id or None,
            }
            return self.seq

    @staticmethod
    def expired_decision():
        return Outcome("retry", "촬영 장면이 바뀌었거나 판정 시간이 지났습니다. 타겟를 다시 촬영해 주세요.")

    def prepare_verification(self, frame):
        try:
            outcome = self.capture.finish()
            if outcome.status != 'approved':
                return outcome
            ok, photo = cv2.imencode('.jpg', frame.to_ndarray(format='bgr24'),
                                     [cv2.IMWRITE_JPEG_QUALITY, 86])
            if ok and photo is not None and photo.size:
                return replace(outcome, image=photo.tobytes(), metrics=deepcopy(outcome.metrics))
        except (cv2.error, ValueError, OSError, RuntimeError):
            log.warning("session=%s could not prepare verification evidence", self.session_id)
        return Outcome("retry", "확인한 장면을 저장하지 못했습니다. 타겟를 화면에 두고 잠시 멈춰 주세요.")

    def verification_guide(self, result, video, now, *, analysis_started=None):
        frame_id, arrived, frame = video
        expires = arrived + VERIFICATION_RESULT_TTL
        if result.ready and analysis_started is not None and 0 <= analysis_started - arrived < MAX_FRAME_AGE:
            # Admission already checked the camera frame's age. Allow one
            # bounded analysis of that frame, then offer only its exact JPEG.
            expires = analysis_started + MAX_VERIFY_PROCESSING
        if result.ready and now < expires:
            started = monotonic()
            outcome = self.prepare_verification(frame)
            now += monotonic() - started
            if outcome.status != 'approved':
                result = Guide("hold", outcome.reason, object_region=result.object_region)
            elif now < expires:
                # Make the exact decision and photo available before advertising
                # them. A failed send cannot create a usable submission token.
                seq = self.seq + 1
                outcome.metrics.update(guide_seq=seq, source_frame_id=frame_id)
                expires = max(arrived + VERIFICATION_RESULT_TTL, now + MIN_SUBMIT_WINDOW)
                self.ready_decisions = {key: value for key, value in self.ready_decisions.items() if now < value[1]}
                self.ready_decisions[seq] = (frame_id, expires, outcome)
                sent = self.guide(result, frame_id, now, max(1, int((expires - now) * 1000)))
                if sent != seq:
                    self.ready_decisions.pop(seq, None)
                return
        if not result.ready:
            # Supersede a prior positive even when the newer analysis was
            # slow, or a submit arrived while that frame was being analyzed.
            self.ready_decisions.clear()
            if self.submitted_decision is not None:
                self.submitted_decision = self.expired_decision()
        if now >= expires:
            self.ready_decisions.clear()
            self.guide(Guide("hold", "새 장면을 기다리고 있습니다. 타겟를 화면에 유지해 주세요."), 0, now)
            return
        self.guide(result, frame_id, now, max(1, int((expires - now) * 1000)))

    async def watch_session(self):
        while True:
            await asyncio.sleep(20)
            try:
                state = await self.api.status(self.session_id)
            except ApiError as error:
                if error.status == 404:
                    self.remote_ended.set()
                if error.blocked or self.remote_ended.is_set():
                    return
                continue
            if isinstance(state, dict) and state.get("status") not in ("active", "pending"):
                self.remote_ended.set()
                return

    async def create_answer(self):
        if not isinstance(self.offer, dict) or self.offer.get("type") != "offer":
            raise ValueError("Expected an SDP offer")
        sdp = self.offer["sdp"]
        if not isinstance(sdp, str) or len(sdp) > 96_000:
            raise ValueError("Invalid SDP offer")
        await self.connection.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
        await self.connection.setLocalDescription(await self.connection.createAnswer())
        return self.connection.localDescription

    async def initialize_capture(self):
        if self.purpose == "verify" and self.target_url:
            content = await self.api.call("GET", self.target_url, download_limit=MAX_ARTIFACT_SIZE)
            self.target = await asyncio.to_thread(Target.decode, content)
            if self.image_directory is not None:
                try:
                    self.image_log = await asyncio.to_thread(CaptureImages, self.image_directory, self.target, content)
                except (OSError, ValueError, cv2.error):
                    log.exception("session=%s could not initialize image diagnostics", self.session_id)
        elif self.purpose != "register":
            raise ValueError("Capture does not have a supported purpose or target")
        self.reset_capture(DEFAULT_REGION)

    def reset_capture(self, region):
        # A different object cannot inherit frames, motion or readiness from the
        # previous selection. Reset both classical and learned evidence together.
        self.candidate_region = None
        if self.purpose == "register":
            if self.detected_selection and self.framing == "auto":
                self.candidate_region = region
                self.capture = Registration(whole_candidate=True)
            else:
                self.capture = Registration(framing=self.framing)
        else:
            whole_object = self.search_mode == "center" or self.detected_selection
            self.capture = Verification(self.target, whole_object_segmenter=segment_aimed_candidate if whole_object else None)
        if region != DEFAULT_REGION:
            self.capture.set_region(region)

    def analyze(self, video):
        _, timestamp, frame = video
        capture = self.capture
        revision = self.mode_revision
        image = frame.to_ndarray(format="bgr24")
        if self.candidate_region is None:
            guide = capture.observe(image, timestamp)
        else:
            x, y, w, h = self.candidate_region
            anchor = (x, y, x+w, y+h)
            boxes = load_detector().detect(image)
            ordered = sorted(((overlap(anchor, row["box"]), row["box"]) for row in boxes), reverse=True)
            box = None
            if ordered and ordered[0][0] >= .25 and (len(ordered) == 1 or ordered[0][0]-ordered[1][0] >= .10):
                left, top, right, bottom = ordered[0][1]
                box = (left, top, right-left, bottom-top)
            before = len(capture.views)
            guide = capture.observe_candidate(image, timestamp, box)
            if self.mode_revision == revision and len(capture.views) > before:
                self.candidate_region = box
        if self.image_log is not None:
            self.image_log.record(video[0], timestamp, image, capture, guide)
        return replace(guide, object_region=getattr(capture, "observed_region", None))

    def send_observation(self, revision, frame_id, arrived, region):
        age = asyncio.get_running_loop().time() - arrived
        if (age >= MAX_FRAME_AGE or revision != self.mode_revision or self.finished.is_set()
                or self.remote_ended.is_set() or self.lost.is_set()):
            return
        sent = self.send(dict(type="observation", session_id=self.session_id, source_frame_id=frame_id,
                              object_region=region, ttl_ms=OUTLINE_HOLD_MS))
        self.trace("outline", frame=frame_id, emitted=sent, box=region, age_ms=round(age*1000))

    def timeout_outcome(self):
        progress = self.progress
        analysis = progress.last_analysis
        if self.frame_count == 0:
            advice = "카메라 영상이 도착하지 않았습니다. 카메라 연결을 확인한 뒤 다시 시작해 주세요."
        elif self.search_mode == "search":
            advice = "다시 시작해 화면에서 타겟를 선택하거나 중앙에 맞춰 주세요."
        elif analysis is None:
            advice = "현재 영역의 영상을 분석하지 못했습니다. 다시 시작하고 타겟를 화면에 두세요."
        elif self.purpose == "register" and analysis["ready"]:
            advice = "등록에 필요한 각도를 확보했습니다. 다시 촬영하고 등록 완료 버튼을 눌러 주세요."
        elif self.purpose == "register":
            count = analysis["captured_views"]
            required = analysis["required_views"]
            progress_text = f"마지막 분석에서 확보한 각도 {count}개 (목표 {required}개). " if required else ""
            advice = progress_text + "다시 시작해 타겟의 무늬가 보이도록 옆면과 위쪽도 천천히 찍어 주세요."
        else:
            advice = "인증 근거를 모으지 못했어요. 다시 시작해 등록한 타겟을 여러 각도에서 천천히 비춰 주세요."
        metrics = {
            "timeout_seconds": MAX_SESSION_SECONDS, "purpose": self.purpose, "framing": self.framing,
            "capture_mode": self.search_mode, "mode_revision": self.mode_revision,
            "region": self.selection, "session_received_frames": self.frame_count, **asdict(progress),
        }
        return Outcome("retry", "촬영 시간이 끝났습니다. " + advice, metrics=metrics)

    async def capture_result(self):
        previous_frame = 0
        loop = asyncio.get_running_loop()
        start = loop.time()
        next_sample = start
        while not (self.finished.is_set() or self.lost.is_set() or self.remote_ended.is_set()):
            now = loop.time()
            if now - start >= MAX_SESSION_SECONDS:
                return self.timeout_outcome()
            region, self.next_region = self.next_region, None
            if region is not None:
                self.reset_capture(region)
                previous_frame = 0
                next_sample = now
            video = self.latest_frame
            revision = self.mode_revision
            if self.search_mode == "search":
                if video and video[0] != previous_frame and now >= next_sample and now - video[1] < MAX_FRAME_AGE:
                    previous_frame = video[0]
                    await self.find_candidates(video, revision)
                    self.trace("candidate_search", frame=previous_frame,
                               ms=round((loop.time()-now)*1000), received=self.frame_count)
                    next_sample = now + .35
                await asyncio.sleep(.04)
                continue
            if video is not None and now - video[1] > MAX_FRAME_AGE:
                self.guide(Guide("hold", "새 영상이 도착하면 안내를 계속합니다."), 0, now)
            elif video is not None and video[0] != previous_frame and now >= next_sample:
                previous_frame = video[0]
                if self.purpose == "verify":
                    lane = getattr(self.capture, "primary", self.capture)
                    if hasattr(lane, "on_region"):
                        lane.on_region = partial(loop.call_soon_threadsafe, self.send_observation,
                                                 revision, previous_frame, video[1])
                self.trace("analysis_start", frame=previous_frame, received=self.frame_count,
                           age_ms=round((now - video[1]) * 1000), mode=self.search_mode)
                result = await asyncio.to_thread(self.analyze, video)
                display_at = loop.time()
                if self.diagnostics:
                    lanes = {}
                    for name in ("primary", "secondary"):
                        lane = getattr(self.capture, name, None)
                        if lane is not None:
                            lanes[name] = dict(matches=lane.matches, current=lane.currently_matched,
                                               spatial=lane.spatial,
                                               match=lane.match_metrics[-1] if lane.match_metrics else None)
                    self.trace("analysis_end", frame=previous_frame, received=self.frame_count,
                               ms=round((display_at-now)*1000), age_ms=round((display_at-video[1])*1000),
                               ready=result.ready, box=result.object_region, reason=result.reason, lanes=lanes)
                if revision == self.mode_revision and not self.remote_ended.is_set():
                    age = display_at - video[1]
                    self.progress.analyzed_frames += 1
                    self.progress.last_analysis = {
                        **asdict(result), "source_frame_id": previous_frame, "frame_age_ms": round(age * 1000),
                    }
                    if self.purpose == "verify":
                        stale = display_at - now >= MAX_VERIFY_PROCESSING if result.ready else age >= VERIFICATION_RESULT_TTL
                        if stale:
                            self.progress.stale_analysis_guides += 1
                        previous_guide = self.progress.last_sent_guide
                        self.verification_guide(result, video, display_at, analysis_started=now)
                        self.trace("guide", frame=previous_frame,
                                   emitted=self.progress.last_sent_guide is not previous_guide,
                                   approval_token=self.seq in self.ready_decisions,
                                   age_ms=round((loop.time()-video[1])*1000))
                    elif age <= MAX_FRAME_AGE:
                        self.guide(result, previous_frame, display_at)
                    else:
                        self.progress.stale_analysis_guides += 1
                next_sample = now + 0.22
                if (self.purpose == "verify" and revision == self.mode_revision
                        and self.seq in self.ready_decisions):
                    # The client is replying to this exact approved photo. Keep
                    # receiving video, but allow the reply before starting a
                    # costly verification that could supersede it mid-flight.
                    next_sample = max(next_sample, loop.time() + MIN_SUBMIT_WINDOW)
            elif self.latest_frame is None and now - start > 3:
                self.guide(Guide("hold", "카메라 영상 연결을 기다리는 중입니다."), 0, now)
            await asyncio.sleep(0.04)
        if self.remote_ended.is_set():
            return None
        if self.finished.is_set() and self.latest_frame is not None:
            if self.submitted_decision is not None:
                return self.submitted_decision
            video = self.latest_frame
            if self.next_region is not None:
                self.reset_capture(self.next_region)
                self.next_region = None
                previous_frame = 0
            if loop.time() - video[1] > MAX_FRAME_AGE:
                return Outcome("retry", "최근 영상이 도착하지 않았습니다. 다시 촬영해 주세요.")
            if (self.purpose == "verify" or self.framing == "detail") and video[0] != previous_frame:
                await asyncio.to_thread(self.analyze, video)
            return await asyncio.to_thread(self.capture.finish)
        return Outcome("retry", "영상 연결이 끊어졌습니다. 다시 촬영해 주세요.")

    async def run(self):
        monitor = None
        try:
            async with asyncio.timeout(OFFER_TIMEOUT_SECONDS):
                answer = await self.create_answer()
            await self.api.answer(self.session_id, answer)
            try:
                await self.initialize_capture()
                monitor = asyncio.create_task(self.watch_session())
                outcome = await self.capture_result()
            except Exception as error:
                log.error("session=%s analysis error: %s", self.session_id, type(error).__name__)
                outcome = Outcome("failed", "분석을 시작하거나 완료할 수 없습니다.")
            if outcome is None:
                return
            self.trace("outcome", status=outcome.status, reason=outcome.reason)
            try:
                response = await self.publisher.publish(self.session_id, outcome)
            except ApiError as error:
                log.warning("session=%s publication: %s", self.session_id, error)
                self.send({
                    "type": "result", "session_id": self.session_id,
                    "status": "pending" if error.retryable else "failed",
                    "reason": "서비스 저장을 기다리는 중입니다." if error.retryable else "결과를 저장하지 못했습니다.",
                })
                return
            self.trace("published", status=response["status"])
            self.send({
                "type": "result", "session_id": self.session_id,
                "status": response["status"], "reason": response.get("reason", outcome.reason),
            })
            if self.channel is not None and self.channel.readyState == "open":
                await asyncio.sleep(0.4)
        except (TimeoutError, ValueError, ApiError) as error:
            log.warning("session=%s negotiation failed: %s", self.session_id, type(error).__name__)
        finally:
            self.trace("end", received=self.frame_count, analyzed=self.progress.analyzed_frames,
                       stale=self.progress.stale_analysis_guides, finished=self.finished.is_set(),
                       connection_lost=self.lost.is_set())
            tasks = [task for task in (monitor, self.receive_task) if task is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.connection.close()
            if self.image_log is not None:
                await asyncio.to_thread(self.image_log.close)
