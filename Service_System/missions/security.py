from django.conf import settings
from django.db.models import Q
from django.db.models.functions import Length
from django.utils.crypto import constant_time_compare
from rest_framework.exceptions import PermissionDenied

from .models import Attempt, Room


def member_rooms(user):
    return Room.objects.filter(memberships__user=user).select_related("owner")


def visible_attempts(user):
    return (
        Attempt.objects.filter(session__mission__room__memberships__user=user)
        .filter(Q(session__user=user) | Q(session__mission__room__owner=user)
                | Q(verdict=Attempt.Verdict.REGISTERED))
        .select_related("session__user", "session__mission__room", "reviewed_by")
        .defer("image", "session__offer", "session__answer")
        .annotate(image_size=Length("image"))
    )


def require_host(user, room):
    if user.pk != room.owner_id:
        raise PermissionDenied("방장만 사용할 수 있습니다.")


def require_edge(request):
    header = request.headers.get("Authorization", "")
    expected = f"Bearer {settings.EDGE_TOKEN}"
    if not settings.EDGE_TOKEN or not constant_time_compare(header, expected):
        raise PermissionDenied("엣지 보안키가 필요합니다.")
