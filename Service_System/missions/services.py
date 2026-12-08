import hashlib
import json
from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from PIL import Image, UnidentifiedImageError
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from .locations import distance_m, fix_problem
from .models import Attempt, CaptureSession, Completion, Mission, TargetVersion


class Conflict(APIException):
    status_code = 409
    default_detail = "이미 처리됐거나 사용할 수 없는 상태입니다."


def mission_status(mission):
    if mission.closed or mission.room.closed:
        return "closed"
    return "active" if mission.targets.exists() else "draft"


def approved_attempts_on(day):
    start = timezone.make_aware(datetime.combine(day, time.min))
    end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
    return Attempt.objects.filter(
        Q(verdict=Attempt.Verdict.APPROVED, review_verdict="", created_at__gte=start, created_at__lt=end)
        | Q(review_verdict=Attempt.Verdict.APPROVED, reviewed_at__gte=start, reviewed_at__lt=end),
        session__purpose=CaptureSession.Purpose.VERIFY,
    )


def ensure_live(session):
    if session.state == CaptureSession.State.CANCELLED or session.expires_at <= timezone.now():
        raise Conflict("촬영 세션이 종료됐습니다.")
    if session.mission.closed or session.mission.room.closed:
        raise Conflict("미션이 종료됐습니다.")


@transaction.atomic
def start_session(user, mission_id, data):
    mission = get_object_or_404(
        Mission.objects.select_related("room").filter(room__memberships__user=user), pk=mission_id
    )
    if mission.closed or mission.room.closed:
        raise Conflict("미션이 종료됐습니다.")
    purpose = data["purpose"]
    if mission.gps_enabled and data.get("browser_location") and not mission.allow_browser_location:
        raise Conflict("이 미션은 안드로이드 앱에서 위치를 확인해야 합니다.")
    if purpose == CaptureSession.Purpose.REGISTER and mission.room.owner_id != user.pk:
        raise PermissionDenied("방장만 타겟을 등록할 수 있습니다.")
    target = None
    if purpose == CaptureSession.Purpose.VERIFY:
        if not mission.runs_on(timezone.localdate()):
            raise Conflict("오늘은 이 미션의 인증일이 아니에요.")
        target = mission.targets.defer("artifact").order_by("-number").first()
        if target is None:
            raise Conflict("방장이 타겟을 등록한 뒤 촬영할 수 있습니다.")
    running = CaptureSession.objects.filter(
        user=user, mission=mission, purpose=purpose, expires_at__gt=timezone.now(),
        state__in=(CaptureSession.State.CREATED, CaptureSession.State.PROCESSING),
    )
    previous = running.filter(offer=data["offer"], framing=data.get("framing", CaptureSession.Framing.AUTO)).first()
    if previous is not None:
        return previous
    running.update(state=CaptureSession.State.CANCELLED, offer={}, answer={})
    if not mission.gps_enabled:
        data = {
            **data, "latitude": None, "longitude": None, "accuracy_m": None,
            "location_age_ms": None, "location_mocked": None,
        }
    return CaptureSession.objects.create(
        user=user, mission=mission, target=target, expires_at=timezone.now() + timedelta(minutes=3), **data,
    )


@transaction.atomic
def take_session(session_id, answer):
    session = get_object_or_404(CaptureSession.objects.select_related("mission__room"), pk=session_id)
    ensure_live(session)
    if session.state == CaptureSession.State.PROCESSING and session.answer == answer:
        return
    if session.state != CaptureSession.State.CREATED:
        raise Conflict("엣지가 이미 세션을 처리하고 있습니다.")
    session.answer = answer
    session.claimed_at = timezone.now()
    session.state = CaptureSession.State.PROCESSING
    session.save(update_fields=("answer", "claimed_at", "state"))


def check_location(session):
    mission = session.mission
    if not mission.gps_enabled:
        return None
    if mission.latitude is None or mission.longitude is None:
        return Attempt.Verdict.RETRY, "미션 기준 위치를 다시 설정해 주세요."
    problem = fix_problem(
        session.latitude, session.longitude, session.accuracy_m,
        session.location_age_ms, session.location_mocked, mission.radius_m,
        allow_unknown_mock=session.browser_location and mission.allow_browser_location,
    )
    if problem:
        return Attempt.Verdict.RETRY, problem
    # Older missions stored only an explicit center coordinate.
    accuracy = session.accuracy_m + (mission.center_accuracy_m or 0)
    distance = distance_m(mission.latitude, mission.longitude, session.latitude, session.longitude)
    if distance - accuracy > mission.radius_m:
        return Attempt.Verdict.REJECTED, "미션 위치 범위를 벗어났습니다."
    if distance + accuracy > mission.radius_m:
        return Attempt.Verdict.RETRY, "위치 오차가 미션 경계와 겹칩니다. 목표 가까이에서 다시 촬영해 주세요."
    return None


def result_files(data):
    image = data.get("image")
    target = data.get("target")
    binary = b""
    artifact = b""
    if image:
        if image.size > 2_000_000:
            raise ValidationError({"image": "대표 사진은 2MB까지 저장할 수 있습니다."})
        try:
            with Image.open(image) as photo:
                if photo.format != "JPEG" or photo.width * photo.height > 12_000_000:
                    raise ValueError
                photo.verify()
            image.seek(0)
            binary = image.read()
        except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError) as exc:
            raise ValidationError({"image": "올바른 JPEG 사진이 필요합니다."}) from exc
    if target:
        if target.size > 5_000_000:
            raise ValidationError({"target": "목표 자료는 5MB까지 저장할 수 있습니다."})
        artifact = target.read()
        if not artifact.startswith(b"PK\x03\x04"):
            raise ValidationError({"target": "목표 자료는 NPZ 파일이어야 합니다."})
    return binary, artifact


def fingerprint(status, reason, image, artifact, metrics):
    contents = json.dumps([status, reason, metrics], ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(contents + hashlib.sha256(image).digest() + hashlib.sha256(artifact).digest()).hexdigest()


@transaction.atomic
def save_result(session_id, status, reason, image, artifact, metrics):
    session = get_object_or_404(CaptureSession.objects.select_related("mission__room"), pk=session_id)
    signature = fingerprint(status, reason, image, artifact, metrics)
    existing = Attempt.objects.filter(session=session).defer("image").first()
    if existing:
        if signature != existing.fingerprint:
            raise Conflict("동일한 세션에 다른 결과를 저장할 수 없습니다.")
        return existing
    ensure_live(session)
    if session.state != CaptureSession.State.PROCESSING:
        raise Conflict("연결을 수락한 세션에만 결과를 저장할 수 있습니다.")
    mission = session.mission
    if session.purpose == CaptureSession.Purpose.REGISTER:
        allowed = {Attempt.Verdict.REGISTERED, Attempt.Verdict.RETRY, Attempt.Verdict.FAILED}
    else:
        allowed = set(Attempt.Verdict.values) - {Attempt.Verdict.REGISTERED}
    if status not in allowed:
        raise ValidationError({"status": "촬영 목적에 맞는 결과를 전송하세요."})
    if status in {Attempt.Verdict.REGISTERED, Attempt.Verdict.APPROVED, Attempt.Verdict.REVIEW} and not image:
        raise ValidationError({"image": "결과를 확인할 대표 사진이 필요합니다."})
    if (status == Attempt.Verdict.REGISTERED) != bool(artifact):
        raise ValidationError({"target": "타겟 등록 결과에만 기준 자료를 첨부할 수 있습니다."})
    verification = session.purpose == CaptureSession.Purpose.VERIFY
    object_verdict, object_reason = (status, reason) if verification else ("", "")
    location_status, location_reason = Attempt.LocationStatus.NOT_REQUIRED, ""
    if mission.gps_enabled:
        location_error = check_location(session)
        location_status = Attempt.LocationStatus.PASSED
        if location_error:
            location_outcome, location_reason = location_error
            location_status = (Attempt.LocationStatus.OUTSIDE if location_outcome == Attempt.Verdict.REJECTED
                               else Attempt.LocationStatus.UNVERIFIED)
            # Location can block mission completion after the image decision.
            # Persist the original decision even when the location condition fails.
            if status in {Attempt.Verdict.REGISTERED, Attempt.Verdict.APPROVED, Attempt.Verdict.REVIEW}:
                status, reason = location_outcome, location_reason
    if status == Attempt.Verdict.REGISTERED:
        last = mission.targets.order_by("-number").values_list("number", flat=True).first() or 0
        session.target = TargetVersion.objects.create(mission=mission, number=last + 1, artifact=artifact)
    attempt = Attempt.objects.create(
        session=session, verdict=status, reason=reason, object_verdict=object_verdict, object_reason=object_reason,
        location_status=location_status, location_reason=location_reason, metrics=metrics, image=image,
        fingerprint=signature,
    )
    if status == Attempt.Verdict.APPROVED:
        Completion.objects.get_or_create(mission=mission, user=session.user, defaults={"attempt": attempt})
    session.state = CaptureSession.State.COMPLETED
    session.offer = {}
    session.answer = {}
    session.save(update_fields=("target", "state", "offer", "answer"))
    return attempt


@transaction.atomic
def review_attempt(user, attempt_id, approved, reason):
    attempt = get_object_or_404(
        Attempt.objects.select_related("session__mission__room")
        .defer("image", "session__offer", "session__answer"), pk=attempt_id,
    )
    mission = attempt.session.mission
    if mission.room.owner_id != user.pk:
        raise PermissionDenied("방장만 결과를 확인할 수 있습니다.")
    if mission.removed_at is not None:
        raise Conflict("삭제된 미션의 인증은 변경할 수 없습니다.")
    verdict = Attempt.Verdict.APPROVED if approved else Attempt.Verdict.REJECTED
    if attempt.reviewed_at:
        if attempt.review_verdict != verdict or attempt.review_reason != reason:
            raise Conflict("이미 확인한 결과입니다.")
        return attempt
    if attempt.verdict != Attempt.Verdict.REVIEW:
        raise Conflict("방장 확인을 기다리는 결과가 아닙니다.")
    if approved and (location_error := check_location(attempt.session)):
        raise Conflict(location_error[1])
    attempt.review_verdict = verdict
    attempt.review_reason = reason
    attempt.reviewed_by = user
    attempt.reviewed_at = timezone.now()
    attempt.save(update_fields=("review_verdict", "review_reason", "reviewed_by", "reviewed_at"))
    if approved:
        Completion.objects.get_or_create(
            mission=mission, user=attempt.session.user, defaults={"attempt": attempt},
        )
    return attempt
