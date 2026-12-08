import secrets
from calendar import monthrange
from datetime import date, timedelta
from uuid import uuid4

from django.conf import settings
from django.db import models


def invite_code():
    return secrets.token_hex(5)


class Room(models.Model):
    hunt_day = models.DateField(null=True, blank=True)
    class Kind(models.TextChoices):
        PERSONAL = "personal", "개인"
        GAME = "game", "게임"
        GATHERING = "gathering", "모임"

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=12, choices=Kind, default=Kind.GAME)
    invite_code = models.CharField(max_length=10, unique=True, default=invite_code)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_rooms")
    created_at = models.DateTimeField(auto_now_add=True)
    closed = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class Membership(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mission_memberships")
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["room", "user"], name="unique_room_member")]


class Mission(models.Model):
    class Schedule(models.TextChoices):
        ANY = "any", "날짜 제한 없음"
        ONCE = "once", "특정 날짜"
        DAILY = "daily", "매일"
        WEEKLY = "weekly", "매주"
        MONTHLY = "monthly", "매달"

    allow_browser_location = models.BooleanField(default=False, db_default=False)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="missions")
    title = models.CharField(max_length=120)
    condition = models.CharField(max_length=500, blank=True)
    schedule_kind = models.CharField(max_length=7, choices=Schedule, default=Schedule.ANY, db_default=Schedule.ANY)
    schedule_start = models.DateField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    gps_enabled = models.BooleanField(default=False)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    center_accuracy_m = models.FloatField(null=True, blank=True)
    radius_m = models.PositiveIntegerField(default=50)
    created_at = models.DateTimeField(auto_now_add=True)
    closed = models.BooleanField(default=False)

    def __str__(self):
        return self.title

    def runs_on(self, day):
        return self.next_run_on(day) == day

    def next_run_on(self, day):
        if self.schedule_kind == self.Schedule.ANY:
            return day
        first = self.schedule_start
        if first is None:
            return None
        candidate = max(day, first)
        if self.schedule_kind == self.Schedule.ONCE:
            return first if candidate == first else None
        if self.schedule_kind == self.Schedule.DAILY:
            return candidate
        if self.schedule_kind == self.Schedule.WEEKLY:
            offset = (first.weekday() - candidate.weekday()) % 7
            return candidate + timedelta(days=offset) if offset <= (date.max - candidate).days else None
        if self.schedule_kind == self.Schedule.MONTHLY:
            while True:
                year, month = candidate.year, candidate.month
                if candidate.day <= first.day <= monthrange(year, month)[1]:
                    return candidate.replace(day=first.day)
                if year == date.max.year and month == 12:
                    return None
                candidate = date(year + (month == 12), month % 12 + 1, 1)
        return None

    @property
    def schedule_label(self):
        first = self.schedule_start
        if self.schedule_kind == self.Schedule.ANY or first is None:
            return ""
        if self.schedule_kind == self.Schedule.ONCE:
            return first.strftime("%Y.%m.%d")
        if self.schedule_kind == self.Schedule.WEEKLY:
            weekday = ("월", "화", "수", "목", "금", "토", "일")[first.weekday()]
            return f"매주 {weekday}요일"
        if self.schedule_kind == self.Schedule.MONTHLY:
            return f"매달 {first.day}일"
        return "매일"


class TargetVersion(models.Model):
    treasure_pose = models.JSONField(null=True, blank=True)
    pose_revision = models.PositiveIntegerField(default=0, db_default=0)
    mission = models.ForeignKey(Mission, on_delete=models.CASCADE, related_name="targets")
    number = models.PositiveIntegerField()
    artifact = models.BinaryField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["mission", "number"], name="unique_target_version")]


class HuntPlayer(models.Model):
    target = models.ForeignKey(TargetVersion, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    day = models.DateField()
    joined_at = models.DateTimeField(auto_now_add=True)
    proximity = models.FloatField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["target", "day", "user"], name="unique_daily_hunter")]


class CaptureSession(models.Model):
    browser_location = models.BooleanField(default=False, db_default=False)
    class Purpose(models.TextChoices):
        REGISTER = "register", "목표 등록"
        VERIFY = "verify", "미션 인증"

    class State(models.TextChoices):
        CREATED = "created", "연결 대기"
        PROCESSING = "processing", "처리 중"
        COMPLETED = "completed", "처리 완료"
        CANCELLED = "cancelled", "취소"

    class Framing(models.TextChoices):
        AUTO = "auto", "일반"
        DETAIL = "detail", "가까운 부위"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    mission = models.ForeignKey(Mission, on_delete=models.CASCADE)
    purpose = models.CharField(max_length=8, choices=Purpose)
    framing = models.CharField(max_length=8, choices=Framing, default=Framing.AUTO)
    target = models.ForeignKey(TargetVersion, on_delete=models.PROTECT, null=True, blank=True)
    state = models.CharField(max_length=12, choices=State, default=State.CREATED)
    offer = models.JSONField(default=dict, blank=True)
    answer = models.JSONField(default=dict, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    accuracy_m = models.FloatField(null=True, blank=True)
    location_age_ms = models.PositiveIntegerField(null=True, blank=True)
    location_mocked = models.BooleanField(null=True, blank=True)


class Attempt(models.Model):
    class Verdict(models.TextChoices):
        APPROVED = "approved", "인증 완료"
        RETRY = "retry", "다시 촬영"
        REJECTED = "rejected", "인증 조건 불일치"
        REVIEW = "review", "방장 확인"
        REGISTERED = "registered", "목표 등록 완료"
        FAILED = "failed", "처리 실패"

    class LocationStatus(models.TextChoices):
        NOT_REQUIRED = "not_required", "위치 조건 없음"
        PASSED = "passed", "위치 범위 충족"
        OUTSIDE = "outside", "위치 범위 이탈"
        UNVERIFIED = "unverified", "위치 확인 필요"

    session = models.OneToOneField(CaptureSession, on_delete=models.CASCADE, related_name="attempt")
    verdict = models.CharField(max_length=12, choices=Verdict)
    reason = models.CharField(max_length=500, blank=True)
    object_verdict = models.CharField(max_length=12, choices=Verdict, blank=True, default="")
    object_reason = models.CharField(max_length=500, blank=True, default="")
    location_status = models.CharField(max_length=12, choices=LocationStatus, blank=True, default="")
    location_reason = models.CharField(max_length=500, blank=True, default="")
    metrics = models.JSONField(default=dict, blank=True)
    image = models.BinaryField(blank=True, default=bytes)
    fingerprint = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    review_verdict = models.CharField(max_length=12, choices=Verdict, blank=True)
    review_reason = models.CharField(max_length=500, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    @property
    def effective_verdict(self):
        return self.review_verdict or self.verdict

    @property
    def effective_reason(self):
        if self.review_verdict == self.Verdict.APPROVED:
            return self.review_reason or "방장이 인증을 승인했습니다."
        if self.review_verdict == self.Verdict.REJECTED:
            return self.review_reason or "방장이 인증을 거절했습니다."
        return self.reason

    @property
    def object_result_label(self):
        return {
            self.Verdict.APPROVED: "타겟 및 실물 근거 확인",
            self.Verdict.REJECTED: "타겟 불일치",
            self.Verdict.REVIEW: "영상 근거 확인 필요",
            self.Verdict.RETRY: "추가 촬영 필요",
            self.Verdict.FAILED: "영상 처리 실패",
        }.get(self.object_verdict, "")


class Completion(models.Model):
    mission = models.ForeignKey(Mission, on_delete=models.CASCADE, related_name="completions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    attempt = models.OneToOneField(Attempt, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["mission", "user"], name="unique_mission_completion")]
