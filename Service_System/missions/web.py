from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from .api import Register, mission_cards, mission_data, room_progress
from .models import Attempt, CaptureSession, Room
from .security import member_rooms, visible_attempts
from .services import review_attempt
from .turn import relay_server


@method_decorator(csrf_protect, name="dispatch")
class BrowserRegister(Register):
    def post(self, request):
        user = self.create_account(request)
        login(request._request, user)
        if request.content_type != "application/json":
            return redirect("image-blog")
        return Response({"username": user.get_username()}, status=201)


@login_required
def image_blog(request):
    records = visible_attempts(request.user).filter(image_size__gt=0).order_by("-created_at")
    page = Paginator(records, 12).get_page(request.GET.get("page"))
    return render(request, "missions/records.html", {
        "page": page, "rooms": member_rooms(request.user).order_by("-created_at"),
        "kinds": Room.Kind.choices,
    })


@login_required
def room_page(request, room_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id)
    cards = [mission_data(m, request.user) for m in mission_cards(room, request.user)]
    return render(request, "missions/room.html", {
        "room": room, "host": room.owner_id == request.user.pk, "missions": cards,
    })


@login_required
def progress_page(request, room_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id)
    names = dict(room.missions.values_list("pk", "title"))
    rows = room_progress(room)
    for row in rows:
        row["mission_name"] = names[row["mission_id"]]
    return render(request, "missions/progress.html", {"room": room, "rows": rows})


@login_required
def mission_records(request, room_id, mission_id):
    room = get_object_or_404(member_rooms(request.user), pk=room_id)
    mission = get_object_or_404(mission_cards(room, request.user), pk=mission_id)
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
    return render(request, "missions/treasure.html", {"room": room, "mission": mission, "mode": mode})


@login_required
def camera_page(request, room_id, mission_id, purpose):
    room = get_object_or_404(member_rooms(request.user), pk=room_id, closed=False)
    cards = mission_cards(room, request.user).filter(closed=False)
    if purpose == CaptureSession.Purpose.VERIFY:
        cards = cards.filter(is_registered=True)
    elif purpose != CaptureSession.Purpose.REGISTER or room.owner_id != request.user.pk:
        raise Http404
    mission = get_object_or_404(cards, pk=mission_id)
    relay_url = getattr(settings, "LAB_TURN_URL", "")
    if request.GET.get("ice") == "1":
        if not relay_url:
            raise Http404
        response = JsonResponse({
            "iceTransportPolicy": "relay",
            "iceServers": [relay_server(relay_url, settings.LAB_TURN_SECRET, request.user.pk)],
        })
        response["Cache-Control"] = "private, no-store"
        return response
    return render(request, "missions/camera.html", {
        "room": room, "mission": mission, "purpose": purpose,
        "local_wifi_relay": bool(relay_url),
        "registering": purpose == CaptureSession.Purpose.REGISTER,
    })


@login_required
@require_http_methods(["GET", "POST"])
def record_detail(request, attempt_id):
    record = get_object_or_404(visible_attempts(request.user), pk=attempt_id)
    reviewable_by_user = (
        record.session.mission.room.owner_id == request.user.pk
        and record.verdict == Attempt.Verdict.REVIEW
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
