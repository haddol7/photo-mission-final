from base64 import b64encode
from io import BytesIO

from PIL import Image, ImageOps
from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import serializers as inputs
from . import services
from .models import Attempt, CaptureSession, Completion, Membership, Mission, Room, TargetVersion
from .security import member_rooms, require_edge, require_host, visible_attempts


class FileContentNegotiation(DefaultContentNegotiation):
    def select_renderer(self, request, renderers, format_suffix=None):
        # File endpoints return an HttpResponse with their own media type. DRF still renders errors.
        renderer = renderers[0]
        return renderer, renderer.media_type


def image_url(request, attempt_id):
    return request.build_absolute_uri(reverse("image-file", args=[attempt_id]))


def room_data(room, user):
    host = room.owner_id == user.pk
    return {
        "id": room.pk, "name": room.name, "kind": room.kind, "closed": room.closed,
        "role": "host" if host else "participant",
        "invite_code": room.invite_code if host and room.kind != Room.Kind.PERSONAL else "",
    }


def mission_card_fields(queryset, user):
    photos = Attempt.objects.filter(session__mission_id=OuterRef("pk"), verdict=Attempt.Verdict.REGISTERED)
    targets = TargetVersion.objects.filter(mission_id=OuterRef("pk")).order_by("-number")
    return queryset.annotate(
        target_id=Subquery(targets.values("pk")[:1]),
        treasure_available=Subquery(targets.annotate(available=Q(treasure_pose__isnull=False)).values("available")[:1]),
        photo_id=Subquery(photos.order_by("-created_at", "-pk").values("pk")[:1]),
        is_completed=Exists(Completion.objects.filter(mission_id=OuterRef("pk"), user=user)),
        completed_today=Exists(services.approved_attempts_on(timezone.localdate()).filter(
            session__mission_id=OuterRef("pk"), session__user=user,
        )),
        is_registered=Exists(TargetVersion.objects.filter(mission_id=OuterRef("pk"))),
    )


def mission_cards(room, user, *, include_pose=False, include_removed=False):
    cards = room.missions.all()
    if not include_removed:
        cards = cards.filter(removed_at__isnull=True)
    cards = mission_card_fields(cards, user)
    if room.owner_id == user.pk:
        cards = cards.annotate(review_count=Count("capturesession__attempt", filter=Q(
            capturesession__attempt__verdict=Attempt.Verdict.REVIEW, capturesession__attempt__reviewed_at__isnull=True)))
        if include_pose:
            targets = TargetVersion.objects.filter(mission_id=OuterRef("pk")).order_by("-number")
            cards = cards.annotate(registered_pose=Subquery(targets.values("treasure_pose")[:1]))
    else:
        cards = cards.filter(is_registered=True)
    return cards.order_by("-created_at", "-pk")


def mission_data(mission, user):
    status = "active" if mission.is_registered else "draft"
    if mission.closed or mission.room.closed:
        status = "closed"
    photo_id = mission.photo_id
    today = timezone.localdate()
    upcoming = mission.next_run_on(today) if status == "active" else None
    days_until = (upcoming - today).days if upcoming and mission.schedule_kind != Mission.Schedule.ANY else None
    return {
        "id": mission.pk, "name": mission.title, "condition": mission.condition,
        "target_id": mission.target_id, "treasure_available": bool(mission.treasure_available),
        "hunt_open": mission.room.hunt_day == today and upcoming == today and bool(mission.treasure_available),
        "status": status, "gps_enabled": mission.gps_enabled, "allow_browser_location": mission.allow_browser_location,
        "verification_open": upcoming == today,
        "has_capture_relay": bool(getattr(settings, "LAB_TURN_URL", "")),
        "schedule_label": mission.schedule_label,
        "schedule_kind": mission.schedule_kind, "schedule_start": mission.schedule_start,
        "days_until": days_until,
        "radius_m": mission.radius_m,
        "completed": mission.is_completed if mission.schedule_kind == Mission.Schedule.ANY else mission.completed_today,
        "map_center": {"latitude": mission.latitude, "longitude": mission.longitude}
        if mission.gps_enabled and mission.latitude is not None and mission.longitude is not None else None,
        "reference_image_url": reverse("image-file", args=[photo_id]) if photo_id else None,
        "pending_reviews": getattr(mission, "review_count", 0) if mission.room.owner_id == user.pk else None,
    }


def attempt_data(request, attempt, *, include_conditions=True):
    length = getattr(attempt, "image_size", None)
    has_image = bool(attempt.image) if length is None else length > 0
    response = {
        "id": attempt.pk, "status": attempt.effective_verdict,
        "reason": attempt.effective_reason,
        "username": attempt.session.user.get_username(), "mission_name": attempt.session.mission.title,
        "image_url": image_url(request, attempt.pk) if has_image else None,
        "created_at": attempt.created_at.isoformat(), "purpose": attempt.session.purpose,
        "metrics": attempt.metrics,
    }
    if include_conditions:
        response["object_result"] = {
            "status": attempt.object_verdict, "label": attempt.object_result_label, "reason": attempt.object_reason,
        } if attempt.object_verdict else None
        response["location_result"] = {
            "status": attempt.location_status, "label": attempt.get_location_status_display(),
            "reason": attempt.location_reason,
        } if attempt.location_status else None
    return response


def capture_data(request, session, *, include_conditions=True):
    response = {"id": str(session.pk), "answer": session.answer or None, "reason": ""}
    if session.state == CaptureSession.State.COMPLETED:
        outcome = attempt_data(request, session.attempt, include_conditions=include_conditions)
        response.update(status=outcome["status"], reason=outcome["reason"], image_url=outcome["image_url"])
        if include_conditions and outcome["status"] == Attempt.Verdict.REGISTERED:
            response["target_id"] = session.target_id
        if include_conditions:
            response.update(object_result=outcome["object_result"], location_result=outcome["location_result"],
                            record_url=reverse("record-detail", args=[outcome["id"]]))
    elif session.state == CaptureSession.State.CANCELLED:
        response.update(status="failed", reason="촬영을 취소했습니다.")
    elif session.expires_at <= timezone.now():
        response.update(status="failed", reason="연결 또는 촬영 시간이 지나 세션이 종료됐습니다.")
    elif session.mission.closed or session.mission.room.closed:
        response.update(status="failed", reason="미션이 종료됐습니다.")
    else:
        response["status"] = "active" if session.state == CaptureSession.State.PROCESSING else "pending"
    return response


class Register(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "signup"

    def create_account(self, request):
        data = inputs.cleaned(inputs.Registration, request.data)
        try:
            with transaction.atomic():
                return get_user_model().objects.create_user(**data)
        except IntegrityError as exc:
            raise ValidationError({"username": "사용 중인 ID입니다."}) from exc

    def post(self, request):
        with transaction.atomic():
            user = self.create_account(request)
            token = Token.objects.create(user=user)
        return Response({"token": token.key, "username": user.get_username()}, status=201)


class Login(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        user = authenticate(request=request, **inputs.cleaned(inputs.Credentials, request.data))
        if user is None:
            return Response({"detail": "ID와 비밀번호를 확인해 주세요."}, status=401)
        token, _ = Token.objects.get_or_create(user=user)
        return Response({"token": token.key, "username": user.get_username()})


class Logout(APIView):
    def post(self, request):
        if isinstance(request.auth, Token):
            request.auth.delete()
        return Response(status=204)


class Me(APIView):
    def get(self, request):
        return Response({"username": request.user.get_username()})


class Rooms(APIView):
    def get(self, request):
        return Response([room_data(room, request.user) for room in member_rooms(request.user).order_by("-created_at")])

    def post(self, request):
        data = inputs.cleaned(inputs.RoomInput, request.data)
        with transaction.atomic():
            room = Room.objects.create(owner=request.user, **data)
            Membership.objects.create(room=room, user=request.user)
        return Response(room_data(room, request.user), status=201)


def invited_room(request):
    data = inputs.cleaned(inputs.JoinInput, request.data)
    room = Room.objects.select_related("owner").exclude(kind=Room.Kind.PERSONAL).filter(
        invite_code=data["invite_code"], closed=False).first()
    if room is None:
        raise NotFound("참여할 수 있는 방을 찾지 못했습니다. 방장에게 초대 코드를 확인해 주세요.")
    return room


def thumbnail(jpeg, size):
    stream = BytesIO()
    with Image.open(BytesIO(bytes(jpeg))) as original:
        image = ImageOps.exif_transpose(original)
        image.thumbnail(size)
        image.convert("RGB").save(stream, "JPEG", quality=80)
    return stream.getvalue()


class PreviewInvitation(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "join"

    def post(self, request):
        room = invited_room(request)
        cards = mission_cards(room, request.user).filter(is_registered=True, closed=False)
        samples = list(cards.values("title", "photo_id")[:3])
        images = dict(Attempt.objects.filter(pk__in=[s["photo_id"] for s in samples])
                      .values_list("pk", "image"))
        for sample in samples:
            photo = images.get(sample.pop("photo_id"))
            sample["jpeg"] = b64encode(thumbnail(photo, (640, 420))).decode("ascii") if photo else None
        return Response({"name": room.name, "host": room.owner.get_username(),
                         "count": cards.count(), "targets": samples}, headers={"Cache-Control": "private, no-store"})


class JoinRoom(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "join"

    def post(self, request):
        with transaction.atomic():
            room = invited_room(request)
            Membership.objects.get_or_create(room=room, user=request.user)
        return Response(room_data(room, request.user))


class RoomMissions(APIView):
    def get(self, request, room_id):
        room = get_object_or_404(member_rooms(request.user), pk=room_id)
        missions = mission_cards(room, request.user, include_pose=room.owner_id == request.user.pk)
        cards = []
        for mission in missions:
            card = mission_data(mission, request.user)
            pose = getattr(mission, "registered_pose", None)
            if pose:
                card.update(place_name=pose.get("place_name", ""), camera_heading=pose["heading"])
            cards.append(card)
        return Response(cards)

    def post(self, request, room_id):
        room = get_object_or_404(member_rooms(request.user), pk=room_id)
        require_host(request.user, room)
        if room.closed:
            raise services.Conflict("방이 종료됐습니다.")
        serializer = inputs.MissionInput(data=request.data, context={
            "browser_center": isinstance(request.successful_authenticator, SessionAuthentication)
        })
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        mission = Mission.objects.create(room=room, title=data.pop("name"), **data)
        mission = mission_cards(room, request.user).get(pk=mission.pk)
        return Response(mission_data(mission, request.user), status=201)


def room_progress(room):
    missions = list(room.missions.filter(targets__isnull=False, removed_at__isnull=True)
                    .values_list("id", "schedule_kind").distinct())
    users = room.memberships.order_by("user__username").values_list("user_id", "user__username")
    completion = set(Completion.objects.filter(mission__room=room).values_list("mission_id", "user_id"))
    today = set(services.approved_attempts_on(timezone.localdate()).filter(
        session__mission__room=room,
    ).values_list("session__mission_id", "session__user_id"))
    return [
        {"username": username, "mission_id": mission_id,
         "completed": (mission_id, user_id) in (completion if kind == Mission.Schedule.ANY else today)}
        for user_id, username in users for mission_id, kind in missions
    ]


class RoomProgress(APIView):
    def get(self, request, room_id):
        room = get_object_or_404(member_rooms(request.user), pk=room_id)
        return Response(room_progress(room))


class MissionAttempts(APIView):
    def get(self, request, mission_id):
        mission = get_object_or_404(
            Mission.objects.select_related("room"), room__memberships__user=request.user, pk=mission_id,
        )
        attempts = visible_attempts(request.user).filter(session__mission=mission)
        if request.query_params.get("pending_review") == "1":
            require_host(request.user, mission.room)
            attempts = attempts.filter(
                verdict=Attempt.Verdict.REVIEW, reviewed_at__isnull=True,
            ).order_by("created_at", "pk")
        else:
            attempts = attempts.order_by("-created_at", "-pk")
        return Response([attempt_data(request, attempt) for attempt in attempts[:100]])


class Review(APIView):
    def post(self, request, attempt_id):
        data = inputs.cleaned(inputs.ReviewInput, request.data)
        attempt = services.review_attempt(request.user, attempt_id, **data)
        return Response(attempt_data(request, attempt))


class CloseMission(APIView):
    def post(self, request, mission_id):
        mission = get_object_or_404(Mission.objects.select_related("room"), pk=mission_id, removed_at__isnull=True)
        require_host(request.user, mission.room)
        mission.closed = True
        mission.save(update_fields=["closed"])
        mission = mission_cards(mission.room, request.user).get(pk=mission.pk)
        return Response(mission_data(mission, request.user))


class RemoveMission(APIView):
    def post(self, request, mission_id):
        mission = get_object_or_404(Mission.objects.select_related("room"),
                                    pk=mission_id, room__memberships__user=request.user)
        require_host(request.user, mission.room)
        Mission.objects.filter(pk=mission.pk, removed_at__isnull=True).update(
            closed=True, removed_at=timezone.now(),
        )
        return Response(status=204)


class StartCapture(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "capture"

    def post(self, request, mission_id):
        data = inputs.cleaned(inputs.SessionInput, request.data)
        if isinstance(request.successful_authenticator, SessionAuthentication):
            data.update(browser_location=True, location_mocked=None)
        capture = services.start_session(request.user, mission_id, data)
        return Response({"id": str(capture.pk)}, status=201)


class UserCapture(APIView):
    def get(self, request, session_id):
        session = get_object_or_404(
            CaptureSession.objects.select_related("mission__room"), pk=session_id, user=request.user,
        )
        return Response(capture_data(request, session))


class CancelCapture(APIView):
    def post(self, request, session_id):
        sessions = CaptureSession.objects.filter(pk=session_id, user=request.user)
        states = (CaptureSession.State.CREATED, CaptureSession.State.PROCESSING)
        sessions.filter(state__in=states).update(state=CaptureSession.State.CANCELLED, offer={}, answer={})
        return Response(capture_data(request, get_object_or_404(sessions)))


class EdgeView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_edge(request)


class PendingCaptures(EdgeView):
    def get(self, request):
        pending = CaptureSession.objects.filter(
            state=CaptureSession.State.CREATED, expires_at__gt=timezone.now(), mission__closed=False,
            mission__room__closed=False,
        ).select_related("mission").order_by("created_at")[:12]
        return Response([{
            "id": str(session.pk), "purpose": session.purpose, "offer": session.offer,
            "mission_name": session.mission.title,
            **({"framing": session.framing} if session.framing != CaptureSession.Framing.AUTO else {}),
            "target_url": request.build_absolute_uri(reverse("edge-target", args=[session.pk]))
            if session.target_id else None,
        } for session in pending])


class EdgeCapture(EdgeView):
    def get(self, request, session_id):
        session = get_object_or_404(CaptureSession.objects.select_related("mission__room"), pk=session_id)
        return Response(capture_data(request, session, include_conditions=False))


class EdgeAnswer(EdgeView):
    def post(self, request, session_id):
        data = inputs.validate_description(request.data, "answer")
        services.take_session(session_id, data)
        return Response({"id": str(session_id), "status": "active"})


class EdgeTarget(EdgeView):
    content_negotiation_class = FileContentNegotiation

    def get(self, request, session_id):
        session = get_object_or_404(CaptureSession.objects.select_related("mission__room"), pk=session_id)
        services.ensure_live(session)
        target = get_object_or_404(TargetVersion, pk=session.target_id)
        return binary_response(target.artifact, "application/octet-stream")


class EdgeResult(EdgeView):
    def post(self, request, session_id):
        data = inputs.cleaned(inputs.ResultInput, request.data)
        photo, artifact = services.result_files(data)
        attempt = services.save_result(session_id, data["status"], data["reason"], photo, artifact, data["metrics"])
        return Response(attempt_data(request, attempt, include_conditions=False))


def binary_response(data, content_type):
    return HttpResponse(bytes(data), content_type=content_type, headers={"Cache-Control": "private, no-store"})


class Images(APIView):
    def get(self, request):
        images = visible_attempts(request.user).filter(image_size__gt=0).order_by("-created_at")[:100]
        return Response([attempt_data(request, attempt) for attempt in images])


class ImageFile(APIView):
    content_negotiation_class = FileContentNegotiation

    def get(self, request, attempt_id):
        attempt = get_object_or_404(visible_attempts(request.user).filter(image_size__gt=0), pk=attempt_id)
        if request.query_params.get("size") == "thumb":
            return binary_response(thumbnail(attempt.image, (480, 360)), "image/jpeg")
        return binary_response(attempt.image, "image/jpeg")
