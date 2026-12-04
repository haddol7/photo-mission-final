from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import APIException

from .api import mission_cards, mission_data
from .models import Attempt, CaptureSession, Room
from .security import member_rooms, visible_attempts
from .services import review_attempt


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
def camera_page(request, room_id, mission_id, purpose):
    room = get_object_or_404(member_rooms(request.user), pk=room_id, closed=False)
    cards = mission_cards(room, request.user).filter(closed=False)
    if purpose == CaptureSession.Purpose.VERIFY:
        cards = cards.filter(is_registered=True)
    elif purpose != CaptureSession.Purpose.REGISTER or room.owner_id != request.user.pk:
        raise Http404
    mission = get_object_or_404(cards, pk=mission_id)
    return render(request, "missions/camera.html", {
        "room": room, "mission": mission, "purpose": purpose,
        "registering": purpose == CaptureSession.Purpose.REGISTER,
    })


@login_required
@require_http_methods(["GET", "POST"])
def record_detail(request, attempt_id):
    record = get_object_or_404(visible_attempts(request.user), pk=attempt_id)
    can_review = (
        record.session.mission.room.owner_id == request.user.pk
        and record.verdict == Attempt.Verdict.REVIEW
        and record.reviewed_at is None
    )
    if request.method == "POST":
        action = request.POST.get("decision")
        reason = request.POST.get("reason", "").strip()
        if not can_review or action not in {"approve", "reject"} or len(reason) > 500:
            return render(request, "missions/detail.html", {
                "record": record, "can_review": can_review, "error": "확인 상태와 입력을 점검해 주세요.",
            }, status=400)
        try:
            review_attempt(request.user, record.pk, action == "approve", reason)
        except APIException as exc:
            return render(request, "missions/detail.html", {
                "record": record, "can_review": can_review, "error": exc.detail,
            }, status=exc.status_code)
        return redirect("record-detail", attempt_id=record.pk)
    return render(request, "missions/detail.html", {"record": record, "can_review": can_review})
