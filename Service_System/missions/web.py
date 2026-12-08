from secrets import token_urlsafe

from django import forms
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import APIView
from rest_framework.response import Response

from .api import Register, mission_card_fields, mission_cards, mission_data, room_progress
from .models import Attempt, CaptureSession, Completion, Membership, Mission, Room, TargetVersion
from .security import member_rooms, visible_attempts
from .services import Conflict, approved_attempts_on, review_attempt
from .treasure import Pose, capture_position, update_pose
from .turn import relay_server


@method_decorator(csrf_protect, name="dispatch")
class BrowserRegister(Register):
    def post(self, request):
        user = self.create_account(request)
        login(request._request, user)
        if request.content_type != "application/json":
            return redirect("image-blog")
        return Response({"username": user.get_username()}, status=201)


@never_cache
@login_required
def image_blog(request):
    return render(request, "missions/records.html", dashboard(request.user))


def dashboard(user):
    targets = TargetVersion.objects.filter(
        mission__room_id=OuterRef("pk"), mission__removed_at__isnull=True,
    ).order_by().values("mission__room_id")
    members = Membership.objects.filter(room_id=OuterRef("pk")).order_by().values("room_id")
    approved_today = approved_attempts_on(timezone.localdate()).filter(session__mission__room_id=OuterRef("pk"))
    completed_users = approved_today.order_by().values("session__mission__room_id").annotate(
        total=Count("session__user_id", distinct=True),
    )
    rooms = member_rooms(user).annotate(
        registered_count=Coalesce(Subquery(targets.annotate(total=Count("mission_id", distinct=True)).values("total")), 0),
        member_count=Coalesce(Subquery(members.annotate(total=Count("pk")).values("total")), 0),
        completed_today_count=Coalesce(Subquery(completed_users.values("total")), 0),
        viewer_completed_today=Exists(approved_today.filter(session__user=user)),
    ).order_by("-created_at", "-pk")
    joined_rooms = member_rooms(user).filter(closed=False).values("pk")
    listing = Mission.objects.filter(
        room_id__in=joined_rooms, closed=False, removed_at__isnull=True,
    ).select_related("room").order_by("-created_at", "-pk")
    missions = []
    for mission in mission_card_fields(listing, user).filter(is_registered=True):
        card = mission_data(mission, user)
        card.update(room_name=mission.room.name, room_id=mission.room_id)
        missions.append(card)
    missions.sort(key=lambda card: (
        card["completed"], not card["verification_open"],
        card["days_until"] if card["days_until"] is not None else float("inf"),
    ))
    return {"rooms": rooms, "missions": missions}


class Dashboard(APIView):
    def get(self, request):
        from .api import room_data
        data = dashboard(request.user)
        rooms = [{**room_data(room, request.user), "registered_count": room.registered_count,
                  "member_count": room.member_count, "completed_today_count": room.completed_today_count,
                  "viewer_completed_today": room.viewer_completed_today} for room in data["rooms"]]
        return Response({"rooms": rooms, "missions": data["missions"]})


class Ranking(APIView):
    def get(self, request, room_id):
        room = get_object_or_404(member_rooms(request.user), pk=room_id)
        return Response(room_ranking(room))


@never_cache
@login_required
def create_room_page(request):
    return render(request, "missions/create_room.html")


@never_cache
@login_required
def create_target_page(request, room_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id, closed=False)
    if room.owner_id != request.user.pk:
        raise PermissionDenied
    return render(request, "missions/create_target.html", {"room": room})


@never_cache
@login_required
def photo_records(request):
    records = visible_attempts(request.user).filter(image_size__gt=0).order_by("-created_at")
    page = Paginator(records, 12).get_page(request.GET.get("page"))
    return render(request, "missions/photo_records.html", {"page": page})


def bearing_label(heading):
    directions = ("북", "북동", "동", "남동", "남", "남서", "서", "북서")
    return f"{directions[int((heading + 22.5) / 45) % 8]} {int(heading + 0.5) % 360}°"


def room_ranking(room):
    earned = Completion.objects.filter(mission__room=room, user_id=OuterRef("user_id")).order_by().values("user_id")
    members = list(room.memberships.annotate(
        score=Coalesce(Subquery(earned.annotate(total=Count("pk")).values("total")), 0),
    ).order_by("-score", "user__username", "user_id").values("user_id", "user__username", "score"))
    last_score, rank = None, None
    for index, member in enumerate(members, 1):
        score = member["score"]
        if score != last_score:
            rank = index if score else None
            last_score = score
        member["rank"] = rank
    return members


@never_cache
@login_required
def room_page(request, room_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id)
    host = room.owner_id == request.user.pk
    cards = []
    for mission in mission_cards(room, request.user, include_pose=host):
        card = mission_data(mission, request.user)
        card["browser_capture"] = not mission.gps_enabled or mission.allow_browser_location
        pose = getattr(mission, "registered_pose", None)
        if pose:
            card["pose"] = pose
            card["bearing_label"] = bearing_label(pose["heading"])
        cards.append(card)
    hunt_cards = [c for c in cards if c["treasure_available"] and c["verification_open"]]
    if request.method == "POST":
        if not host:
            raise PermissionDenied
        if room.closed or not hunt_cards or request.POST.get("action") != "start-hunt":
            raise Http404
        Room.objects.filter(pk=room.pk, closed=False).update(hunt_day=timezone.localdate())
        if len(hunt_cards) == 1:
            return redirect("mission-treasure", room.pk, hunt_cards[0]["id"], "radar")
        return redirect("mission-room", room.pk)
    return render(request, "missions/room.html", {
        "room": room, "host": host, "missions": cards,
        "hunt_open": room.hunt_day == timezone.localdate(),
        "hunt_eligible": bool(hunt_cards),
        "ranking": room_ranking(room) if room.kind != Room.Kind.PERSONAL else [],
        "published_count": sum(m["target_id"] is not None for m in cards),
        "completed_count": sum(m["completed"] for m in cards),
    })


@never_cache
@login_required
def progress_page(request, room_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id)
    names = dict(room.missions.values_list("pk", "title"))
    rows = room_progress(room)
    for row in rows:
        row["mission_name"] = names[row["mission_id"]]
    return render(request, "missions/progress.html", {"room": room, "rows": rows})


@never_cache
@login_required
def mission_records(request, room_id, mission_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id)
    mission = get_object_or_404(mission_cards(room, request.user, include_removed=True), pk=mission_id)
    records = visible_attempts(request.user).filter(session__mission_id=mission.pk).order_by("-created_at", "-pk")
    pending = request.GET.get("pending_review") == "1"
    if pending:
        if room.owner_id != request.user.pk:
            raise PermissionDenied
        records = records.filter(verdict=Attempt.Verdict.REVIEW, reviewed_at__isnull=True).order_by("created_at", "pk")
    return render(request, "missions/mission_records.html", {
        "room": room, "mission": mission, "pending": pending,
        "page": Paginator(records, 20).get_page(request.GET.get("page")),
    })


@never_cache
@login_required
def treasure_page(request, room_id, mission_id, mode):
    room = get_object_or_404(member_rooms(request.user), pk=room_id, closed=False)
    mission = get_object_or_404(mission_cards(room, request.user), pk=mission_id, closed=False, is_registered=True)
    if mode == "edit" and room.owner_id != request.user.pk or mode == "radar" and not mission.treasure_available or mode not in ("edit", "radar"):
        raise Http404
    back_to_settings = mode == "edit" and request.GET.get("from") == "mission"
    if mode == "radar" and (room.hunt_day != timezone.localdate() or not mission.runs_on(timezone.localdate())):
        return redirect("mission-room", room_id)
    return render(request, "missions/treasure.html", {
        "room": room, "mission": mission, "mode": mode, "back_to_settings": back_to_settings,
    })


class MissionScheduleForm(forms.Form):
    condition = forms.CharField(label="설명", required=False, max_length=500,
                                widget=forms.Textarea(attrs={"rows": 3}))
    schedule_kind = forms.ChoiceField(label="인증 일정", choices=Mission.Schedule.choices)
    schedule_start = forms.DateField(label="날짜", required=False, input_formats=["%Y-%m-%d"],
                                    widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def clean(self):
        data = super().clean()
        if data.get("schedule_kind") == Mission.Schedule.ANY:
            data["schedule_start"] = None
        elif data.get("schedule_kind") and not data.get("schedule_start") and not self.has_error("schedule_start"):
            self.add_error("schedule_start", "미션 날짜를 선택해 주세요.")
        return data


class MissionLocationForm(forms.Form):
    radius_m = forms.IntegerField(label="인증 반경 (m)", min_value=10, max_value=500, required=False)
    location_action = forms.ChoiceField(choices=[("save", "위치 저장"), ("skip", "위치 건너뛰기")], required=False)
    draft_token = forms.CharField(widget=forms.HiddenInput, max_length=64)
    target_id = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    pose_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    pose_payload = forms.JSONField(widget=forms.HiddenInput, required=False)

    def clean_pose_payload(self):
        payload = self.cleaned_data["pose_payload"]
        if payload is None:
            return None
        if not isinstance(payload, dict) or "pose" not in payload:
            raise forms.ValidationError("지도 위치를 확인해 주세요.")
        if payload["pose"] is None:
            return {"pose": None}
        pose = Pose(data=payload["pose"])
        if not pose.is_valid():
            raise forms.ValidationError("타겟 핀, 촬영 위치, 촬영 방향을 확인해 주세요.")
        return {"pose": pose.validated_data}


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def mission_settings(request, room_id, mission_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id, closed=False)
    if request.user.pk != room.owner_id:
        raise PermissionDenied
    mission = get_object_or_404(room.missions, pk=mission_id, closed=False)
    target = mission.targets.defer("artifact").order_by("-number").first()
    if target is None:
        raise Http404
    if request.GET.get("target") not in (None, str(target.pk)):
        return redirect(reverse("mission-room", args=[room.pk]) + f"#mission-{mission.pk}")
    url = reverse("mission-settings", args=[room.pk, mission.pk])
    location_url = url + "?step=location"
    draft_key = f"mission_schedule_{mission.pk}"
    draft = request.session.get(draft_key)
    if draft and draft["target_id"] != target.pk:
        del request.session[draft_key]
        draft = None
    if request.GET.get("step") != "location":
        initial = draft or {
            "condition": mission.condition, "schedule_kind": mission.schedule_kind,
            "schedule_start": mission.schedule_start,
        }
        form = MissionScheduleForm(request.POST if request.method == "POST" else None, initial=initial)
        if request.method == "POST" and form.is_valid():
            first = form.cleaned_data["schedule_start"]
            request.session[draft_key] = {
                **form.cleaned_data, "schedule_start": first.isoformat() if first else None,
                "target_id": target.pk, "token": token_urlsafe(18),
            }
            return redirect(location_url)
        return render(request, "missions/mission_settings.html", {
            "form": form, "mission": mission, "room": room, "calendar_today": timezone.localdate().isoformat(),
        })

    if draft is None:
        return redirect(url)
    initial = {
        "radius_m": mission.radius_m,
        "target_id": target.pk, "pose_revision": target.pose_revision, "draft_token": draft["token"],
    }
    submitted = request.POST if request.method == "POST" else None
    if submitted is not None and submitted.get("location_action") == "skip":
        submitted = submitted.copy()
        submitted["radius_m"] = submitted["pose_payload"] = ""
    form = MissionLocationForm(submitted, initial=initial)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["draft_token"] != draft["token"] or form.cleaned_data["target_id"] != draft["target_id"]:
            form.add_error(None, "다른 화면에서 설정을 열었어요. 이전 단계에서 다시 진행해 주세요.")
        elif save_mission_settings(room, mission.pk, form, draft):
            del request.session[draft_key]
            return redirect(reverse("mission-room", args=[room.pk]) + f"#mission-{mission.pk}")
    submitted_pose = form.cleaned_data.get("pose_payload") if form.is_bound else None
    saved_pose = submitted_pose["pose"] if submitted_pose is not None else target.treasure_pose
    editor = {
        "pose": saved_pose,
        "capture_position": capture_position(target) if not saved_pose and submitted_pose is None else None,
        "verification_center": {"latitude": mission.latitude, "longitude": mission.longitude}
        if mission.gps_enabled and mission.latitude is not None and mission.longitude is not None else None,
    }
    return render(request, "missions/mission_settings.html", {
        "form": form, "mission": mission, "room": room, "location_step": True,
        "editor": editor, "schedule_url": url,
    })


class AppMissionSettings(APIView):
    def post(self, request, room_id, mission_id):
        room = get_object_or_404(member_rooms(request.user), pk=room_id, closed=False)
        if room.owner_id != request.user.pk:
            raise PermissionDenied
        schedule = MissionScheduleForm(request.data)
        location = MissionLocationForm(request.data)
        # The native client submits both steps together without a browser session draft.
        del location.fields["draft_token"]
        location.fields["location_action"].required = True
        if not schedule.is_valid():
            raise ValidationError(dict(schedule.errors))
        if not location.is_valid() or not save_mission_settings(room, mission_id, location, schedule.cleaned_data):
            raise ValidationError(dict(location.errors))
        return Response(status=204)


@transaction.atomic
def save_mission_settings(room, mission_id, form, draft):
    mission = get_object_or_404(Mission.objects.select_for_update(), pk=mission_id, room=room,
                                closed=False, room__closed=False)
    target = mission.targets.select_for_update().defer("artifact").order_by("-number").first()
    data = form.cleaned_data
    if not target or (target.pk, target.pose_revision) != (data["target_id"], data["pose_revision"]):
        form.add_error(None, "타겟 또는 위치가 바뀌었어요. 이 화면을 새로 열고 다시 저장해 주세요.")
        return False
    gps = data["location_action"] != "skip"
    if gps and data["radius_m"] is None:
        form.add_error("radius_m", "인증 반경을 입력해 주세요.")
        return False
    submitted_pose = data["pose_payload"]
    pose = (submitted_pose["pose"] if submitted_pose is not None else target.treasure_pose) if gps else None
    center = pose["object"] if gps and pose else None
    keep_old_center = submitted_pose is None and mission.latitude is not None and mission.longitude is not None
    if gps and center is None and not keep_old_center:
        form.add_error("pose_payload", "지도에서 타겟 위치를 먼저 설정하거나 위치 설정을 건너뛰어 주세요.")
        return False
    location = {
        "gps_enabled": gps,
        "radius_m": data["radius_m"] if gps else mission.radius_m,
        "allow_browser_location": gps,
        "latitude": center["latitude"] if center else mission.latitude if gps else None,
        "longitude": center["longitude"] if center else mission.longitude if gps else None,
        "center_accuracy_m": mission.center_accuracy_m if gps and center is None else None,
    }
    changed = {field: value for field, value in location.items() if getattr(mission, field) != value}
    if changed and mission.capturesession_set.filter(
        state__in=(CaptureSession.State.CREATED, CaptureSession.State.PROCESSING), expires_at__gt=timezone.now(),
    ).exists():
        form.add_error(None, "촬영이 진행 중이에요. 촬영이 끝난 뒤 거리 설정을 바꿔 주세요.")
        return False
    if changed and Attempt.objects.filter(
        session__mission=mission, verdict=Attempt.Verdict.REVIEW, reviewed_at__isnull=True,
    ).exists():
        form.add_error(None, "확인 대기 중인 인증을 먼저 처리한 뒤 거리 설정을 바꿔 주세요.")
        return False
    changed.update(condition=draft["condition"], schedule_kind=draft["schedule_kind"],
                   schedule_start=draft["schedule_start"])
    try:
        update_pose(target, data["pose_revision"], pose)
    except Conflict as error:
        form.add_error(None, str(error.detail))
        return False
    Mission.objects.filter(pk=mission.pk).update(**changed)
    return True


def capture_target(user, room_id, mission_id, purpose):
    room = get_object_or_404(member_rooms(user), pk=room_id, closed=False)
    cards = mission_cards(room, user).filter(closed=False)
    if purpose == CaptureSession.Purpose.VERIFY:
        cards = cards.filter(is_registered=True)
    elif purpose != CaptureSession.Purpose.REGISTER or room.owner_id != user.pk:
        raise Http404
    return room, get_object_or_404(cards, pk=mission_id)


class AppCaptureRelay(APIView):
    def get(self, request, room_id, mission_id, purpose):
        _, mission = capture_target(request.user, room_id, mission_id, purpose)
        url = getattr(settings, "LAB_TURN_URL", "")
        if not url or (purpose == "verify" and not mission.runs_on(timezone.localdate())):
            raise Http404
        return Response(relay_server(url, settings.LAB_TURN_SECRET, request.user.pk))


@never_cache
@login_required
def camera_page(request, room_id, mission_id, purpose):
    room, mission = capture_target(request.user, room_id, mission_id, purpose)
    if purpose == CaptureSession.Purpose.VERIFY and not mission.runs_on(timezone.localdate()):
        return render(request, "missions/mission_unavailable.html", {"room": room, "mission": mission}, status=409)
    relay_url = getattr(settings, "LAB_TURN_URL", "")
    if request.GET.get("ice") == "1":
        if not relay_url:
            raise Http404
        return JsonResponse({
            "iceTransportPolicy": "relay",
            "iceServers": [relay_server(relay_url, settings.LAB_TURN_SECRET, request.user.pk)],
        })
    return render(request, "missions/camera.html", {
        "room": room, "mission": mission, "purpose": purpose,
        "local_wifi_relay": bool(relay_url),
        "registering": purpose == CaptureSession.Purpose.REGISTER,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def record_detail(request, attempt_id):
    record = get_object_or_404(visible_attempts(request.user), pk=attempt_id)
    reviewable_by_user = (
        record.session.mission.room.owner_id == request.user.pk
        and record.verdict == Attempt.Verdict.REVIEW
        and record.session.mission.removed_at is None
    )
    can_review = reviewable_by_user and record.reviewed_at is None
    from_pending = request.GET.get("pending_review") == "1" and record.session.mission.room.owner_id == request.user.pk
    list_url = reverse("mission-records", args=[record.session.mission.room_id, record.session.mission_id])
    if from_pending:
        list_url += "?pending_review=1"
    context = {"record": record, "can_review": can_review, "return_url": list_url, "from_pending": from_pending}
    if request.method == "POST":
        action = request.POST.get("decision")
        reason = request.POST.get("reason", "").strip()
        if not reviewable_by_user or action not in {"approve", "reject"} or len(reason) > 500:
            return render(request, "missions/detail.html", {
                **context, "error": "확인 상태와 입력을 점검해 주세요.",
            }, status=400)
        try:
            review_attempt(request.user, record.pk, action == "approve", reason)
        except APIException as exc:
            return render(request, "missions/detail.html", {
                **context, "error": exc.detail,
            }, status=exc.status_code)
        if from_pending:
            return redirect(list_url)
        return redirect("record-detail", attempt_id=record.pk)
    return render(request, "missions/detail.html", context)
