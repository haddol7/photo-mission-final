"""Optional treasure hints belong to one registered object, independently of verification GPS."""
import ast
import math
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from geographiclib.geodesic import Geodesic
from PIL import Image
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Mission, TargetVersion
from .security import require_host
from .services import Conflict


class Point(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-85.05112878, max_value=85.05112878)
    longitude = serializers.FloatField(min_value=-180, max_value=180)

    def validate(self, attrs):
        if not all(math.isfinite(v) for v in attrs.values()):
            raise ValidationError("지도 좌표를 확인하세요.")
        return attrs


class Pose(serializers.Serializer):
    object = Point()
    camera = Point()
    heading = serializers.FloatField(min_value=0, max_value=359.999999)
    place_name = serializers.CharField(max_length=100, required=False, allow_blank=True)

    def validate_heading(self, value):
        if not math.isfinite(value):
            raise ValidationError("카메라 방향을 확인하세요.")
        return value


class Edit(serializers.Serializer):
    target_id = serializers.IntegerField(min_value=1)
    revision = serializers.IntegerField(min_value=0)
    pose = Pose(allow_null=True)


class RadarFix(Point):
    target_id = serializers.IntegerField(min_value=1, max_value=2**63-1)


def active_target(request, mission_id, host=False):
    mission = get_object_or_404(Mission.objects.select_related("room"),
                                pk=mission_id, room__memberships__user=request.user)
    if host:
        require_host(request.user, mission.room)
    if mission.closed or mission.room.closed:
        raise Conflict("종료된 미션입니다.")
    target = mission.targets.defer("artifact").order_by("-number").first()
    if target is None:
        raise Conflict("타겟를 먼저 등록하세요.")
    return target


def editor_data(target):
    return {"target_id": target.pk, "revision": target.pose_revision, "pose": target.treasure_pose}


def capture_position(target):
    registration = target.capturesession_set.filter(
        purpose="register", latitude__isnull=False, longitude__isnull=False,
    ).values("latitude", "longitude").first()
    return registration


def update_pose(target, revision, pose):
    if target.treasure_pose == pose:
        return
    changed = TargetVersion.objects.filter(pk=target.pk, pose_revision=revision).update(
        treasure_pose=pose, pose_revision=revision + 1,
    )
    if not changed:
        raise Conflict("다른 화면에서 위치가 변경됐어요. 미션을 다시 여세요.")
    target.treasure_pose = pose
    target.pose_revision = revision + 1


class Editor(APIView):
    def get(self, request, mission_id):
        target = active_target(request, mission_id, True)
        return Response({**editor_data(target), "capture_position": capture_position(target)})

    @transaction.atomic
    def post(self, request, mission_id):
        target = active_target(request, mission_id, True)
        form = Edit(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        if target.pk != data["target_id"]:
            raise Conflict("기준 타겟가 바뀌었어요. 미션을 다시 여세요.")
        update_pose(target, data["revision"], data["pose"])
        return Response(editor_data(target))


def radar_hint(pose, point):
    def inverse(destination):
        return Geodesic.WGS84.Inverse(point["latitude"], point["longitude"],
                                      destination["latitude"], destination["longitude"])
    obj = inverse(pose["object"])
    camera = inverse(pose["camera"])
    # Strength follows the actual pin. Within ordinary GPS jitter, do not
    # require a participant to hit a single coordinate to reach full strength.
    proximity = max(0, min(1, (150 - obj["s12"]) / 142))
    # The client can lock the treasure at proximity >= .8. Throughout that
    # zone, or within GPS uncertainty of the camera, use the recorded heading.
    if proximity >= .8 or camera["s12"] <= 30:
        return {"proximity": proximity, "bearing": pose["heading"] % 360}
    # Ease into that heading over the last 20 m of the approach.
    near_object_m = 150 - .8 * 142
    remaining = min(camera["s12"] - 30, obj["s12"] - near_object_m)
    weight = max(0, 1 - remaining / 20)
    approach = obj["azi1"]
    turn = (pose["heading"] - approach + 180) % 360 - 180
    return {"proximity": proximity, "bearing": (approach + turn * weight) % 360}


class Radar(APIView):
    def post(self, request, mission_id):
        target = active_target(request, mission_id)
        form = RadarFix(data=request.data)
        form.is_valid(raise_exception=True)
        if target.treasure_pose is None or form.validated_data["target_id"] != target.pk:
            raise Conflict("보물 위치가 없거나 기준 타겟가 변경됐어요.")
        return Response(radar_hint(target.treasure_pose, form.validated_data))


def silhouette_png(artifact):
    # Prefer the native foreground crop; older targets have a 32x32 mask.
    try:
        with ZipFile(BytesIO(artifact)) as archive:
            name = "ref_mask0.npy" if "ref_mask0.npy" in archive.namelist() else "silhouette0.npy"
            info = archive.getinfo(name)
            if info.file_size > 720 * 720 + 1024:
                return None
            raw = archive.read(info)
        if raw[:8] != b"\x93NUMPY\x01\x00":
            return None
        end = 10 + int.from_bytes(raw[8:10], "little")
        if end > 1024:
            return None
        header = ast.literal_eval(raw[10:end].decode("ascii").strip())
        if not isinstance(header, dict) or header.get("descr") != "|u1" or header.get("fortran_order") is not False:
            return None
        shape = header.get("shape")
        if not isinstance(shape, tuple) or len(shape) != 2 or not all(type(n) is int and 0 < n <= 720 for n in shape):
            return None
        pixels = raw[end:]
        if len(pixels) != math.prod(shape) or set(pixels) - {0, 1} or not any(pixels):
            return None
        mask = Image.frombytes("L", shape[::-1], pixels).point([0] + [255] * 255)
        mask = mask.crop(mask.getbbox())
        mask.thumbnail((160, 160), Image.Resampling.LANCZOS)
        image = Image.new("RGBA", mask.size, "white")
        image.putalpha(mask)
        output = BytesIO()
        image.save(output, "PNG")
        return output.getvalue()
    except (BadZipFile, KeyError, ValueError, SyntaxError, OSError, RuntimeError):
        return None


class Silhouette(APIView):
    def get(self, request, mission_id):
        target = active_target(request, mission_id)
        if not target.treasure_pose or str(target.pk) != request.query_params.get("target"):
            raise NotFound()
        png = silhouette_png(target.artifact)
        if png is None:
            raise NotFound("이 등록 자료에는 실루엣이 없습니다.")
        return HttpResponse(png, content_type="image/png", headers={"Cache-Control":"private, no-store"})
