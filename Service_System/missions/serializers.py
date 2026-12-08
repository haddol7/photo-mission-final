import json
import re
from math import isfinite

from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from rest_framework import serializers

from .locations import fix_problem
from .models import Attempt, CaptureSession, Room


class Credentials(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)


class Registration(Credentials):
    def validate(self, attrs):
        user = get_user_model()(username=attrs["username"])
        try:
            user._meta.get_field("username").run_validators(attrs["username"])
            password_validation.validate_password(attrs["password"], user=user)
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return attrs


class RoomInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    kind = serializers.ChoiceField(choices=Room.Kind.values, default=Room.Kind.GAME)


class JoinInput(serializers.Serializer):
    invite_code = serializers.CharField(max_length=180)

    def validate_invite_code(self, value):
        # Both clients share the room name followed by the invitation code.
        code = value.rsplit("초대 코드", 1)[-1].strip()
        if not re.fullmatch(r"[0-9a-fA-F]{10}", code):
            raise serializers.ValidationError("10자리 초대 코드나 방장이 보낸 초대 문구를 붙여 넣으세요.")
        return code.lower()


class LocationInput(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-90, max_value=90, required=False, allow_null=True)
    longitude = serializers.FloatField(min_value=-180, max_value=180, required=False, allow_null=True)
    accuracy_m = serializers.FloatField(min_value=0.01, max_value=5000, required=False, allow_null=True)
    location_age_ms = serializers.IntegerField(min_value=0, max_value=86_400_000, required=False, allow_null=True)
    location_mocked = serializers.BooleanField(required=False, allow_null=True)

    def validate(self, attrs):
        for key in ("latitude", "longitude", "accuracy_m"):
            value = attrs.get(key)
            if value is not None and not isfinite(value):
                raise serializers.ValidationError({key: "유한한 숫자를 입력하세요."})
        if (attrs.get("latitude") is None) != (attrs.get("longitude") is None):
            raise serializers.ValidationError("위도와 경도를 함께 지정하세요.")
        return attrs


class MissionInput(LocationInput):
    allow_browser_location = serializers.BooleanField(default=False)
    name = serializers.CharField(max_length=120)
    condition = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")
    gps_enabled = serializers.BooleanField(required=False, default=False)
    radius_m = serializers.IntegerField(min_value=10, max_value=500, required=False, default=50)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        accuracy = attrs.pop("accuracy_m", None)
        age_ms = attrs.pop("location_age_ms", None)
        mocked = attrs.pop("location_mocked", None)
        if attrs["gps_enabled"]:
            problem = fix_problem(
                attrs.get("latitude"), attrs.get("longitude"), accuracy, age_ms, mocked, attrs["radius_m"],
                allow_unknown_mock=self.context.get("browser_center", False),
            )
            if problem:
                raise serializers.ValidationError(problem)
            if accuracy >= attrs["radius_m"]:
                raise serializers.ValidationError("기준 위치를 더 정확하게 측정하거나 인증 반경을 늘려 주세요.")
            attrs["center_accuracy_m"] = accuracy
        else:
            attrs["latitude"] = attrs["longitude"] = None
        return attrs


def validate_description(data, expected_type):
    if not isinstance(data, dict) or data.get("type") != expected_type:
        raise serializers.ValidationError("유효한 WebRTC 메시지가 필요합니다.")
    sdp = data.get("sdp")
    if not isinstance(sdp, str) or not sdp.startswith("v=0") or len(sdp) > 65536:
        raise serializers.ValidationError("연결 설명의 형식 또는 크기가 올바르지 않습니다.")
    return {"type": expected_type, "sdp": sdp}


class SessionInput(LocationInput):
    purpose = serializers.ChoiceField(choices=CaptureSession.Purpose.values)
    framing = serializers.ChoiceField(choices=CaptureSession.Framing.values, default=CaptureSession.Framing.AUTO)
    offer = serializers.JSONField()

    def validate_offer(self, value):
        return validate_description(value, "offer")

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["purpose"] != CaptureSession.Purpose.REGISTER and attrs["framing"] != CaptureSession.Framing.AUTO:
            raise serializers.ValidationError({"framing": "인증은 등록된 대상의 촬영 방식을 사용합니다."})
        return attrs


class ResultInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=Attempt.Verdict.values)
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    image = serializers.FileField(required=False)
    target = serializers.FileField(required=False)
    metrics = serializers.JSONField(required=False, default=dict)

    def validate_metrics(self, value):
        if not isinstance(value, dict) or len(json.dumps(value)) > 8000:
            raise serializers.ValidationError("분석 지표는 8KB 이하의 JSON 객체여야 합니다.")
        return value


class ReviewInput(serializers.Serializer):
    approved = serializers.BooleanField()
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


def cleaned(serializer_class, data):
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data
