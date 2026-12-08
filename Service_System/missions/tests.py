import json
from datetime import date, timedelta
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from geographiclib.geodesic import Geodesic
from PIL import Image
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from .models import Attempt, CaptureSession, Completion, Membership, Mission, Room, TargetVersion
from .services import check_location


PREFIX = "/api/v1/"
OFFER = {"type": "offer", "sdp": "v=0\r\ns=fixture offer\r\n"}
ANSWER = {"type": "answer", "sdp": "v=0\r\ns=fixture answer\r\n"}
GPS_FIX = {
    "latitude": 37.5,
    "longitude": 127.1,
    "accuracy_m": 5,
    "location_age_ms": 1_500,
    "location_mocked": False,
}


def jpeg():
    stream = BytesIO()
    Image.new("RGB", (32, 32), (18, 112, 78)).save(stream, "JPEG")
    return stream.getvalue()


def npz_fixture():
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        # Fix ZIP member time so byte equality tests cannot cross a clock tick.
        archive.writestr(ZipInfo("reference.npy"), b"fixture artifact: uploaded by test edge")
    return stream.getvalue()


class GeofenceBoundaryTests(SimpleTestCase):
    def test_mission_schedule_recurrence(self):
        first = date(2026, 1, 31)
        cases = {
            Mission.Schedule.ANY: (True, True, True, True, True),
            Mission.Schedule.ONCE: (False, True, False, False, False),
            Mission.Schedule.DAILY: (False, True, True, True, True),
            Mission.Schedule.WEEKLY: (False, True, True, True, False),
            Mission.Schedule.MONTHLY: (False, True, False, False, True),
        }
        for kind, expected in cases.items():
            mission = Mission(schedule_kind=kind, schedule_start=first)
            days = (date(2026, 1, 24), first, date(2026, 2, 7), date(2026, 2, 28), date(2026, 3, 31))
            with self.subTest(kind=kind):
                self.assertEqual(tuple(mission.runs_on(day) for day in days), expected)

    def test_next_mission_date_respects_start_and_short_months(self):
        first = date(2026, 1, 31)
        lookup = date(2026, 2, 1)
        cases = (
            (Mission.Schedule.ONCE, None, "2026.01.31"),
            (Mission.Schedule.DAILY, lookup, "매일"),
            (Mission.Schedule.WEEKLY, date(2026, 2, 7), "매주 토요일"),
            (Mission.Schedule.MONTHLY, date(2026, 3, 31), "매달 31일"),
        )
        for kind, next_day, label in cases:
            with self.subTest(kind=kind):
                mission = Mission(schedule_kind=kind, schedule_start=first)
                self.assertEqual(mission.next_run_on(date(2026, 1, 30)), first)
                self.assertEqual(mission.next_run_on(lookup), next_day)
                self.assertEqual(mission.schedule_label, label)

    def test_wgs84_boundary_stress(self):
        centers = (
            (37.5665, 126.9780), (0.0, 32.58), (89.99, -15.0),
            (-69.0, 39.5), (-10.0, 179.9998),
        )
        for latitude, longitude in centers:
            for radius in (10, 50, 500):
                mission = Mission(
                    gps_enabled=True, latitude=latitude, longitude=longitude,
                    radius_m=radius, center_accuracy_m=4,
                )
                # Center accuracy plus the participant's reported accuracy gives 9 m of uncertainty.
                cases = (
                    (radius - 9, (None, "retry")),
                    (radius + 9, ("retry", "rejected")),
                )
                for bearing in range(0, 360, 45):
                    for boundary, (before, after) in cases:
                        for offset in (-0.25, -0.10, 0.10, 0.25):
                            distance = boundary + offset
                            point = Geodesic.WGS84.Direct(latitude, longitude, bearing, distance)
                            session = CaptureSession(
                                mission=mission, latitude=point["lat2"], longitude=point["lon2"],
                                accuracy_m=5, location_age_ms=2_000, location_mocked=False,
                            )
                            with self.subTest(center=(latitude, longitude), radius=radius, bearing=bearing, distance=distance):
                                outcome = check_location(session)
                                self.assertEqual(outcome[0] if outcome else None, before if offset < 0 else after)


@override_settings(EDGE_TOKEN="test-edge-value")
class MissionFlowTests(APITestCase):
    def setUp(self):
        cache.clear()
        users = get_user_model().objects
        self.host = users.create_user(username="host5671", password="SafeFixture81@")
        self.participant = users.create_user(username="member", password="MemberFixture82@")
        self.outsider = users.create_user(username="outside", password="OutsideFixture83@")
        self.client.force_authenticate(self.host)
        self.member_client = APIClient()
        self.member_client.force_authenticate(self.participant)
        self.outsider_client = APIClient()
        self.outsider_client.force_authenticate(self.outsider)
        self.edge = APIClient(HTTP_AUTHORIZATION="Bearer test-edge-value")
        self.room = self.client.post(PREFIX + "rooms/", {"name": "안내판 찾기", "kind": "gathering"}, format="json").json()
        self.member_client.post(PREFIX + "rooms/join/", {"invite_code": self.room["invite_code"]}, format="json")

    def mission(self, **options):
        response = self.client.post(
            PREFIX + f'rooms/{self.room["id"]}/missions/', {"name": "안내판 5671", **options}, format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def test_pc_room_camera_permissions_and_browser_location(self):
        browser = APIClient(enforce_csrf_checks=True)
        browser.force_login(self.host)
        self.assertContains(browser.get("/"), self.room["name"])
        room_url = f'/rooms/{self.room["id"]}/'
        register_url = reverse("mission-target-new", args=[self.room["id"]])
        room_page = browser.get(room_url)
        self.assertContains(room_page, "타겟 등록하기")
        self.assertNotContains(room_page, 'data-action="register-object"')
        self.assertContains(browser.get(register_url), "타겟 이름")
        self.assertNotContains(browser.get(room_url), "인증할 때 거리 제한 적용")
        fix = {k: v for k, v in GPS_FIX.items() if k != "location_mocked"}
        data = {"name": "PC 위치 미션", "gps_enabled": True, "allow_browser_location": True, **fix}
        url = PREFIX + f'rooms/{self.room["id"]}/missions/'
        self.assertEqual(browser.post(url, data, format="json").status_code, 403)
        csrf = {"HTTP_X_CSRFTOKEN": browser.cookies["csrftoken"].value}
        created = browser.post(url, data, format="json", **csrf).json()
        self.assertIs(created["allow_browser_location"], True)
        mission = created["id"]
        camera = f"{room_url}{mission}/register/"
        self.assertContains(browser.get(camera), "카메라 켜고 시작")
        link = PREFIX + f"missions/{mission}/sessions/"
        capture = {"purpose":"register", "offer": OFFER, **fix}
        session_id = browser.post(link, capture, format="json", **csrf).json()["id"]
        session = CaptureSession.objects.get(pk=session_id)
        self.assertIsNone(session.location_mocked)
        self.assertIsNone(check_location(session))
        strict = self.mission(gps_enabled=True, **GPS_FIX)
        cards = browser.get(url).json()
        self.assertIs(next(m for m in cards if m["id"] == strict)["allow_browser_location"], False)
        self.assertEqual(browser.post(PREFIX + f"missions/{strict}/sessions/", capture, format="json", **csrf).status_code, 409)
        browser.force_login(self.participant)
        self.assertNotContains(browser.get(room_url), "타겟 등록하기")
        self.assertEqual(browser.get(register_url).status_code, 403)
        self.assertEqual(browser.get(camera).status_code, 404)
        self.assertEqual(browser.get(f"{room_url}{mission}/verify/").status_code, 404)
        self.answer(session_id)
        self.result(session_id, "registered")
        verify_page = browser.get(f"{room_url}{mission}/verify/")
        self.assertContains(verify_page, "카메라 켜고 시작")
        self.assertContains(verify_page, 'id="observed-object"')
        self.assertNotContains(verify_page, 'id="finish"')
        browser.force_login(self.outsider)
        self.assertEqual(browser.get(room_url).status_code, 404)

    def test_wifi_relay_is_scoped_to_camera_permission_and_enabled_lab(self):
        camera = f'/rooms/{self.room["id"]}/{self.mission()}/register/'
        browser = APIClient()
        self.assertEqual(browser.get(camera + "?ice=1").status_code, 302)
        browser.force_login(self.host)
        self.assertEqual(browser.get(camera + "?ice=1").status_code, 404)
        turn_url = "turn:192.168.10.2:3480?transport=tcp"
        with override_settings(LAB_TURN_URL=turn_url, LAB_TURN_SECRET="unit-test-secret"):
            page = browser.get(camera)
            self.assertContains(page, 'data-local-relay="1"')
            self.assertNotContains(page, 'id="relay-fields"')
            response = browser.get(camera + "?ice=1")
            self.assertIn("no-store", response.headers["Cache-Control"])
            config = response.json()
            self.assertEqual(config["iceTransportPolicy"], "relay")
            self.assertEqual(len(config["iceServers"]), 1)
            server = config["iceServers"][0]
            expiry, user_id = server["username"].split(":")
            self.assertGreater(int(expiry), timezone.now().timestamp())
            self.assertEqual(user_id, str(self.host.pk))
            self.assertEqual(server["urls"], turn_url)
            self.assertNotContains(response, "unit-test-secret")
            self.assertTrue(server["credential"])
            browser.force_login(self.participant)
            self.assertEqual(browser.get(camera + "?ice=1").status_code, 404)

    def session(self, client, mission, purpose, **options):
        response = client.post(PREFIX + f"missions/{mission}/sessions/", {
            "purpose": purpose, "offer": OFFER, **options,
        }, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def answer(self, session):
        result = self.edge.post(PREFIX + f"edge/sessions/{session}/answer/", ANSWER, format="json")
        self.assertEqual(result.status_code, 200, result.content)

    def result(self, session, status, reason="확인", image=True):
        payload = {"status": status, "reason": reason, "metrics": '{"views": 3}'}
        if image:
            payload["image"] = SimpleUploadedFile("representative.jpg", jpeg(), content_type="image/jpeg")
        if status == "registered":
            payload["target"] = SimpleUploadedFile("target.npz", npz_fixture())
        return self.edge.post(PREFIX + f"edge/sessions/{session}/result/", payload, format="multipart")

    def register_target(self, mission, **location):
        session = self.session(self.client, mission, "register", **location)
        self.answer(session)
        outcome = self.result(session, "registered")
        self.assertEqual(outcome.status_code, 200, outcome.content)
        self.assertEqual(outcome.json()["status"], "registered", outcome.content)
        return outcome.json()["id"]

    def test_home_mission_cards_follow_membership_and_show_next_scheduled_date(self):
        scheduled = self.mission(name="다음 목요일 타겟")
        self.register_target(scheduled)
        Mission.objects.filter(pk=scheduled).update(
            schedule_kind=Mission.Schedule.WEEKLY, schedule_start=date(2026, 12, 10),
        )
        self.mission(name="등록 전 타겟")
        other_room = Room.objects.create(owner=self.host, name="두 번째 방")
        Membership.objects.create(room=other_room, user=self.host)
        Membership.objects.create(room=other_room, user=self.participant)
        other = Mission.objects.create(room=other_room, title="두 번째 방 타겟")
        self.register_target(other.pk)
        private_room = Room.objects.create(owner=self.outsider, name="비공개 방")
        private = Mission.objects.create(room=private_room, title="비공개 타겟")
        TargetVersion.objects.create(mission=private, number=1, artifact=npz_fixture())

        browser = APIClient()
        browser.force_login(self.participant)
        room_url = reverse("mission-room", args=[self.room["id"]])
        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 8)):
            home = browser.get(reverse("image-blog"))
            self.assertEqual([m["id"] for m in home.context["missions"]], [other.pk, scheduled])
            self.assertContains(home, f'href="{room_url}#mission-{scheduled}"')
            self.assertContains(home, '?size=thumb"', count=2)
            self.assertContains(home, "D-2")
            self.assertContains(home, "매주 목요일")
            self.assertContains(browser.get(room_url), 'class="room-indicator room-member"')

            browser.force_login(self.host)
            room = browser.get(room_url)
            self.assertContains(room, 'class="room-indicator room-owner"')
            self.assertContains(room, "D-2")
            self.assertNotContains(room, 'class="mission-map-link"')
            self.assertNotContains(room, 'class="page-heading room-heading"')
            self.assertNotContains(room, "누적 미션 완료")
            self.assertNotContains(room, "2026.12.10부터")

        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 10)):
            self.assertContains(browser.get(room_url), "D-Day")

    def test_app_settings_share_schedule_location_and_room_permissions(self):
        mission = self.mission()
        self.register_target(mission)
        room = self.room["id"]
        path = PREFIX + f"rooms/{room}/missions/{mission}/settings/"
        missions = PREFIX + f"rooms/{room}/missions/"
        card = self.client.get(missions).json()[0]
        pose = {"object": {"latitude": 37, "longitude": 127},
                "camera": {"latitude": 37.0001, "longitude": 127}, "heading": 120}
        change = {"target_id": card["target_id"], "pose_revision": 0, "location_action": "save",
                  "radius_m": 65, "pose_payload": {"pose": pose}, "condition": "정문",
                  "schedule_kind": "weekly", "schedule_start": "2026-12-08"}
        self.assertEqual(self.member_client.post(path, change, format="json").status_code, 403)
        self.assertEqual(self.client.post(path, change, format="json").status_code, 204)
        self.assertEqual(self.client.post(path, change, format="json").status_code, 400)
        skip = {**change, "location_action": "skip", "pose_revision": 1}
        self.assertEqual(self.client.post(path, {**skip, "schedule_start": ""}, format="json").status_code, 400)
        self.assertTrue(self.client.get(missions).json()[0]["gps_enabled"])
        self.assertEqual(self.client.post(path, skip, format="json").status_code, 204)
        dashboard = self.member_client.get(PREFIX + "dashboard/").json()
        self.assertFalse(dashboard["missions"][0]["gps_enabled"])
        self.assertEqual(dashboard["missions"][0]["schedule_kind"], "weekly")
        self.assertEqual(dashboard["rooms"][0]["registered_count"], 1)
        self.assertEqual(dashboard["rooms"][0]["member_count"], 2)
        self.assertEqual(len(self.client.get(PREFIX + f"rooms/{room}/ranking/").json()), 2)
        relay = PREFIX + f"rooms/{room}/missions/{mission}/register/relay/"
        with override_settings(LAB_TURN_URL="turn:localhost:3480", LAB_TURN_SECRET="test"):
            self.assertEqual(self.client.get(relay).json()["urls"], "turn:localhost:3480")
            self.assertEqual(self.member_client.get(relay).status_code, 404)

    def test_treasure_edit_skip_stale_and_new_target(self):
        mission = self.mission()
        base = PREFIX + f"missions/{mission}/"
        edit = base + "treasure/"
        self.assertEqual(self.client.get(edit).status_code, 409)
        attempt = self.register_target(mission)
        session = Attempt.objects.get(pk=attempt).session
        target = self.client.get(PREFIX + f"sessions/{session.pk}/").json()["target_id"]
        pose = {"camera": {"latitude": 37.5, "longitude": 127.0},
                "object": {"latitude": 37.5001, "longitude": 127.0001}, "heading": 359}
        record = {"target_id": target, "revision": 0, "pose": pose}
        self.assertEqual(self.client.get(edit).json()["capture_position"], None)
        self.assertEqual(self.member_client.get(edit).status_code, 403)
        self.assertEqual(self.member_client.post(edit, record, format="json").status_code, 403)
        sample = {"target_id": target, **pose["camera"]}
        def post(path, data):
            return self.client.post(path, data, format="json")
        for bad_pose in [{**pose, "heading": 360}, {**pose, "object": {}}, {**pose, "heading": "NaN"},
                         {**pose, "camera": {"latitude": 98, "longitude": 127}}]:
            self.assertEqual(post(edit, {**record, "pose": bad_pose}).status_code, 400)
        self.assertEqual(post(edit, record).json()["revision"], 1)
        self.assertEqual(post(edit, record).json()["revision"], 1)
        self.assertEqual(post(edit, {**record, "pose": None}).status_code, 409)
        radar = base + "radar/"
        self.assertEqual(self.member_client.post(radar, [], format="json").status_code, 400)
        self.assertEqual(self.outsider_client.post(radar, sample, format="json").status_code, 404)
        lobby = PREFIX + f'rooms/{self.room["id"]}/hunt/'
        self.assertEqual(self.member_client.post(radar, sample, format="json").status_code, 409)
        self.assertEqual(self.member_client.post(lobby).status_code, 403)
        self.assertEqual(self.outsider_client.get(lobby).status_code, 404)
        self.assertEqual(self.client.post(lobby).json(), {"open": True})
        coarse = self.member_client.post(radar, {**sample, "accuracy_m": 55}, format="json").json()
        self.assertGreater(coarse["distance_m"], 0)
        self.assertNotIn("rank", coarse)
        at_camera = self.member_client.post(radar, sample, format="json").json()
        self.assertAlmostEqual(at_camera["bearing"], 38.5, delta=1)
        self.assertGreater(at_camera["proximity"], .9)
        self.assertLess(at_camera["proximity"], 1)
        at_object = self.member_client.post(radar, {**sample, **pose["object"]}, format="json").json()
        self.assertEqual(at_object, {"proximity": 1.0, "bearing": 359.0, "distance_m": 0, "rank": 1, "players": 1})
        nearby = {**sample, "latitude": 37.50015, "longitude": 127.0001}
        self.assertEqual(post(radar, nearby).json()["bearing"], 359)
        distant = {**nearby, "latitude": 37.5011}
        far_hint = post(radar, distant).json()
        self.assertAlmostEqual(far_hint["bearing"], 180)
        self.assertAlmostEqual(far_hint["distance_m"], 111, delta=1)
        self.assertLess(far_hint["proximity"], at_camera["proximity"])
        for longitude, bearing in [(126.9995, 90), (127.0007, 270)]:
            hint = post(radar, {**sample, "latitude": 37.5001, "longitude": longitude}).json()
            self.assertAlmostEqual(hint["bearing"], bearing, delta=.01)
        outside = post(radar, {**sample, "latitude": 37}).json()
        self.assertEqual((outside["proximity"], outside["rank"], outside["players"]), (0, 2, 2))
        cards = PREFIX + f'rooms/{self.room["id"]}/missions/'
        self.assertTrue(self.member_client.get(cards).json()[0]["treasure_available"])
        self.assertNotIn("pose", self.member_client.get(cards).json()[0])
        room_url = reverse("mission-room", args=[self.room["id"]])
        browser = APIClient()
        browser.force_login(self.host)
        host_room = browser.get(room_url)
        self.assertContains(host_room, "지도에 핀 저장됨")
        self.assertNotContains(host_room, "37.50010, 127.00010")
        self.assertContains(host_room, "북 359°")
        self.assertContains(host_room, "타겟 다시 등록")
        self.assertContains(host_room, "미션 삭제")
        browser.force_login(self.participant)
        member_room = browser.get(room_url)
        self.assertContains(member_room, "보물찾기 게임")
        self.assertNotContains(member_room, "37.50010, 127.00010")
        self.assertNotContains(member_room, "미션 삭제")
        self.assertEqual(post(edit, {**record, "revision": 1, "pose": None}).json()["pose"], None)
        self.assertEqual(self.member_client.post(radar, sample, format="json").status_code, 409)
        self.assertEqual(self.member_client.get(cards).json()[0]["status"], "active")
        named_pose = {**pose, "place_name": "서천동 주민센터 입구"}
        self.assertEqual(post(edit, {**record, "revision": 2, "pose": named_pose}).json()["pose"], named_pose)
        browser.force_login(self.host)
        self.assertContains(browser.get(room_url), named_pose["place_name"])
        browser.force_login(self.participant)
        self.assertNotContains(browser.get(room_url), named_pose["place_name"])
        self.assertEqual(self.member_client.post(radar, {**sample, **pose["object"]}, format="json").json(), {**at_object, "players": 2})
        session = self.session(self.client, mission, "verify")
        self.answer(session)
        self.result(session, "approved")
        self.assertEqual(self.member_client.post(radar, sample, format="json").json()["rank"], 2)
        self.register_target(mission)
        self.assertFalse(self.member_client.get(cards).json()[0]["treasure_available"])
        self.assertEqual(post(edit, record).status_code, 409)
        self.assertEqual(post(radar, sample).status_code, 409)

    def test_create_room_screen_only_asks_for_a_name(self):
        browser = APIClient()
        browser.force_login(self.host)
        page = browser.get(reverse("mission-room-new"))
        self.assertContains(page, "방 이름")
        self.assertNotContains(page, "방 종류")
        self.assertNotContains(page, "초대 코드로 참여")
        self.assertNotContains(page, self.room["name"])
        room = browser.post(PREFIX + "rooms/", {"name": "새 방"}, format="json")
        self.assertEqual(room.status_code, 201)
        self.assertTrue(room.json()["invite_code"])

    def test_room_rank_deduplicates_missions_and_archiving_preserves_record_and_score(self):
        mission = self.mission()
        photo = self.register_target(mission)
        for actor in (self.member_client, self.member_client, self.client):
            session = self.session(actor, mission, "verify")
            self.answer(session)
            self.assertEqual(self.result(session, "approved").status_code, 200)
        browser = APIClient()
        browser.force_login(self.host)
        room_id = self.room["id"]
        url = reverse("mission-room", args=[room_id])
        board = browser.get(url)
        self.assertContains(board, "방 랭킹")
        self.assertNotContains(board, "참여 현황 보기")
        self.assertEqual([(m["score"], m["rank"]) for m in board.context["ranking"]], [(1, 1), (1, 1)])
        outsider = APIClient()
        outsider.force_login(self.outsider)
        self.assertEqual(outsider.get(url).status_code, 404)

        remove = PREFIX + f"missions/{mission}/remove/"
        self.assertEqual(self.member_client.post(remove).status_code, 403)
        self.assertEqual(self.outsider_client.post(remove).status_code, 404)
        self.assertEqual(self.client.post(remove).status_code, 204)
        archived = Mission.objects.get(pk=mission)
        self.assertTrue(archived.closed)
        self.assertIsNotNone(archived.removed_at)
        self.assertEqual(self.client.post(remove).status_code, 204)
        board = browser.get(url)
        self.assertNotContains(board, "안내판 5671")
        self.assertEqual([m["score"] for m in board.context["ranking"]], [1, 1])
        self.assertContains(browser.get(reverse("mission-records", args=[room_id, mission])), "타겟 등록")
        self.assertEqual(browser.get(reverse("image-file", args=[photo])).status_code, 200)

    def test_registered_object_settings_apply_distance_from_object_pin(self):
        mission = self.mission()
        url = reverse("mission-settings", args=[self.room["id"], mission])
        browser = APIClient()
        browser.force_login(self.host)
        self.assertEqual(browser.get(url).status_code, 404)
        self.register_target(mission)
        location_url = url + "?step=location"
        self.assertRedirects(browser.get(location_url), url)
        self.assertNotContains(browser.get(url), "인증 반경")
        self.assertContains(browser.post(url, {"schedule_kind": "weekly"}), "미션 날짜를 선택")
        today = timezone.localdate()
        self.assertRedirects(browser.post(url, {"schedule_kind": "weekly", "schedule_start": today.isoformat(),
                                                "condition": "설명 수정"}), location_url)
        self.assertEqual(Mission.objects.get(pk=mission).schedule_kind, Mission.Schedule.ANY)
        location_page = browser.get(location_url)
        self.assertContains(location_page, "인증 반경")
        self.assertNotContains(location_page, "기준일")
        self.assertNotContains(location_page, "웹에서도 위치 인증 허용")
        edit = PREFIX + f"missions/{mission}/treasure/"
        target = self.client.get(edit).json()["target_id"]
        data = {"target_id": target, "pose_revision": 0, "draft_token": location_page.context["form"]["draft_token"].value(),
                "location_action": "save", "radius_m": 50}
        self.assertContains(browser.post(location_url, data), "지도에서 타겟 위치를 먼저 설정")
        pose = {"object": {"latitude": 37.5, "longitude": 127.1},
                "camera": {"latitude": 37.6, "longitude": 127.2}, "heading": 64}
        saved = self.client.post(edit, {"target_id": target, "revision": 0, "pose": pose}, format="json")
        self.assertEqual(saved.status_code, 200)
        self.assertContains(browser.post(location_url, data), "타겟 또는 위치가 바뀌었어요")
        data["pose_revision"] = 1
        browser.force_login(self.participant)
        self.assertEqual(browser.get(url).status_code, 403)
        self.assertEqual(browser.post(location_url, data).status_code, 403)
        browser.force_login(self.host)
        # Start a new draft after switching accounts and therefore sessions.
        browser.post(url, {"schedule_kind": "weekly", "schedule_start": today.isoformat(), "condition": "설명 수정"})
        data["draft_token"] = browser.get(location_url).context["form"]["draft_token"].value()
        edited_pose = {**pose, "heading": 85, "place_name": "도서관 앞"}
        data["pose_payload"] = json.dumps({"pose": edited_pose})
        invalid = browser.post(location_url, {**data, "radius_m": 501})
        self.assertIn("radius_m", invalid.context["form"].errors)
        self.assertEqual(self.client.get(edit).json()["pose"], pose)
        self.assertEqual(Mission.objects.get(pk=mission).schedule_kind, Mission.Schedule.ANY)
        self.assertEqual(browser.post(location_url, data).status_code, 302)
        self.assertEqual(self.client.get(edit).json()["pose"], edited_pose)
        self.assertEqual(self.client.get(edit).json()["revision"], 2)
        configured = Mission.objects.get(pk=mission)
        self.assertEqual((configured.latitude, configured.longitude), (37.5, 127.1))
        self.assertEqual(configured.condition, "설명 수정")
        self.assertEqual(configured.schedule_start, today)
        self.assertTrue(configured.allow_browser_location)
        capture_url = reverse("mission-camera", args=[self.room["id"], mission, "verify"])
        with patch("django.utils.timezone.localdate", return_value=today + timedelta(days=1)):
            self.assertEqual(browser.get(capture_url).status_code, 409)
            self.assertEqual(self.member_client.post(PREFIX + f"missions/{mission}/sessions/", {
                "purpose": "verify", "offer": OFFER,
            }, format="json").status_code, 409)
        for latitude, expected in ((37.6, "rejected"), (37.5, "approved")):
            session = self.session(self.member_client, mission, "verify", **{**GPS_FIX, "latitude": latitude})
            self.answer(session)
            self.assertEqual(self.result(session, "approved").json()["status"], expected)
        browser.post(url, {"schedule_kind": "any"})
        data["draft_token"] = browser.get(location_url).context["form"]["draft_token"].value()
        self.assertEqual(browser.post(location_url, {
            "target_id": target, "pose_revision": 2, "draft_token": data["draft_token"],
            "location_action": "skip", "radius_m": 999, "pose_payload": "{",
        }).status_code, 302)
        configured.refresh_from_db()
        self.assertFalse(configured.gps_enabled)
        self.assertIsNone(configured.latitude)
        self.assertIsNone(self.client.get(edit).json()["pose"])

    def test_treasure_is_independent_of_gps_verification_and_closed_rooms(self):
        fix = dict(GPS_FIX)
        mission = self.mission(gps_enabled=True, **fix)
        self.register_target(mission, **fix)
        base = PREFIX + f"missions/{mission}/"
        data = self.client.get(base+"treasure/").json()
        self.assertEqual(data["capture_position"], {"latitude": fix["latitude"], "longitude": fix["longitude"]})
        pose = {"camera": {"latitude": 40, "longitude": 130}, "object": data["capture_position"], "heading": 0}
        self.client.post(base+"treasure/", {**data, "pose": pose}, format="json")
        m = Mission.objects.get(pk=mission)
        self.assertEqual((m.latitude, m.longitude, m.gps_enabled), (fix["latitude"], fix["longitude"], True))
        self.client.post(base+"close/", {}, format="json")
        self.assertEqual(self.client.get(base+"treasure/").status_code, 409)
        self.assertEqual(self.member_client.post(base+"radar/", pose["camera"], format="json").status_code, 409)

    def test_invitation_previews_only_registered_targets_without_joining(self):
        url = PREFIX + "rooms/invitation/"
        payload = {"invite_code": self.room["invite_code"]}
        self.mission()
        registered = self.register_target(self.mission())
        response = self.outsider_client.post(url, payload, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        self.assertTrue(response.json()["targets"][0]["jpeg"])
        self.assertFalse(Membership.objects.filter(user=self.outsider).exists())
        private_photo = reverse("image-file", args=[registered]) + "?size=thumb"
        self.assertEqual(self.outsider_client.get(private_photo).status_code, 404)
        self.assertEqual(self.member_client.get(private_photo).status_code, 200)
        Room.objects.filter(pk=self.room["id"]).update(closed=True)
        self.assertEqual(self.outsider_client.post(url, payload, format="json").status_code, 404)

    def test_join_from_shared_message_and_reopen_existing_room(self):
        code = self.room["invite_code"].upper()
        url = PREFIX + "rooms/join/"
        for invite in (f'{self.room["name"]} 초대 코드 {code}', f'{self.room["name"]} 사진 미션 초대 코드 {code}', code):
            response = self.outsider_client.post(url, {"invite_code": invite}, format="json")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["id"], self.room["id"])
            self.assertEqual(response.json()["role"], "participant")
            self.assertEqual(response.json()["invite_code"], "")
        self.assertEqual(Membership.objects.filter(user=self.outsider, room_id=self.room["id"]).count(), 1)

    def test_invalid_personal_and_closed_invites_give_actionable_feedback(self):
        url = PREFIX + "rooms/join/"
        invalid = self.outsider_client.post(url, {"invite_code": "잘못 복사한 코드"}, format="json")
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("10자리", invalid.json()["invite_code"][0])
        personal = Room.objects.create(owner=self.host, kind=Room.Kind.PERSONAL, name="개인 방")
        Room.objects.filter(pk=self.room["id"]).update(closed=True)
        for code in (personal.invite_code, self.room["invite_code"]):
            response = self.outsider_client.post(url, {"invite_code": code}, format="json")
            self.assertEqual(response.status_code, 404)
            self.assertIn("초대 코드", response.json()["detail"])
        self.assertFalse(Membership.objects.filter(user=self.outsider).exists())

    def test_host_can_review_older_submissions_outside_recent_history(self):
        mission = self.mission()
        self.register_target(mission)
        session = self.session(self.member_client, mission, "verify")
        self.answer(session)
        waiting = self.result(session, "review", "다른 각도에서 확인 필요").json()
        captures = CaptureSession.objects.bulk_create([
            CaptureSession(mission_id=mission, user=self.participant, purpose="verify",
                           state="completed", expires_at=timezone.now()) for _ in range(100)
        ])
        Attempt.objects.bulk_create([Attempt(session=item, verdict=Attempt.Verdict.RETRY) for item in captures])
        history = PREFIX + f"missions/{mission}/attempts/"
        queue = history + "?pending_review=1"
        recent = self.client.get(history).json()
        self.assertEqual(len(recent), 100)
        self.assertNotIn(waiting["id"], [item["id"] for item in recent])
        self.assertEqual([item["id"] for item in self.client.get(queue).json()], [waiting["id"]])
        self.assertEqual(self.member_client.get(queue).status_code, 403)
        self.assertEqual(self.outsider_client.get(queue).status_code, 404)
        route = PREFIX + f'attempts/{waiting["id"]}/review/'
        decision = self.client.post(route, {"approved": False, "reason": "라벨이 달라요."}, format="json").json()
        self.assertEqual(decision["status"], "rejected")
        self.assertEqual(decision["reason"], "라벨이 달라요.")
        self.assertEqual(decision["object_result"]["reason"], waiting["reason"])
        self.assertEqual(self.client.get(queue).json(), [])

    def test_account_key_authentication_and_revocation(self):
        client = APIClient()
        response = client.post(PREFIX + "auth/register/", {
            "username": "new-member", "password": "Ni6Uz7Fr23!68D",
        }, format="json")
        self.assertEqual(response.status_code, 201)
        client.credentials(HTTP_AUTHORIZATION=f'Token {response.json()["token"]}')
        self.assertEqual(client.get(PREFIX + "auth/me/").json(), {"username": "new-member"})
        self.assertEqual(client.post(PREFIX + "auth/logout/").status_code, 204)
        self.assertEqual(client.get(PREFIX + "rooms/").status_code, 401)
        response = client.post(PREFIX + "auth/login/", {
            "username": "new-member", "password": "Ni6Uz7Fr23!68D",
        }, format="json")
        self.assertEqual(response.status_code, 200)

    def test_members_see_registration_photo_and_only_opted_in_map_center(self):
        route = PREFIX + f'rooms/{self.room["id"]}/missions/'
        local = self.mission()
        gps = self.mission(gps_enabled=True, radius_m=100, **GPS_FIX)
        self.register_target(local)
        photo = self.register_target(gps, **GPS_FIX)
        rows = {item["id"]: item for item in self.member_client.get(route).json()}
        self.assertIsNone(rows[local]["map_center"])
        self.assertEqual(rows[gps]["map_center"], {k: GPS_FIX[k] for k in ("latitude", "longitude")})
        self.assertEqual(rows[gps]["radius_m"], 100)
        self.assertIsNone(rows[gps]["pending_reviews"])
        url = rows[gps]["reference_image_url"]
        self.assertEqual(url, reverse("image-file", args=[photo]))
        self.assertEqual(self.member_client.get(url).content, jpeg())
        self.assertEqual(self.outsider_client.get(route).status_code, 404)
        self.assertEqual(self.outsider_client.get(url).status_code, 404)

    def test_registration_and_repeatable_approval_yield_one_completion(self):
        mission = self.mission()
        self.register_target(mission)
        session = self.session(self.member_client, mission, "verify")
        self.assertEqual(self.client.get(PREFIX + f"sessions/{session}/").status_code, 404)
        self.assertEqual(self.member_client.get(PREFIX + "edge/pending/").status_code, 403)
        pending = self.edge.get(PREFIX + "edge/pending/").json()
        self.assertEqual([row["id"] for row in pending], [session])
        self.assertEqual(self.edge.get(pending[0]["target_url"]).content, npz_fixture())
        self.answer(session)
        state = self.member_client.get(PREFIX + f"sessions/{session}/").json()
        self.assertEqual(state["status"], "active")
        self.assertEqual(state["answer"], ANSWER)
        first = self.result(session, "approved")
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()["metrics"], {"views": 3})
        self.assertEqual(self.result(session, "approved").json()["id"], first.json()["id"])
        self.assertEqual(self.result(session, "approved", "다른 판정 사유").status_code, 409)
        new_session = self.session(self.member_client, mission, "verify")
        self.answer(new_session)
        self.assertEqual(self.result(new_session, "approved").status_code, 200)
        self.assertEqual(Completion.objects.filter(mission_id=mission, user=self.participant).count(), 1)
        image_url = first.json()["image_url"]
        self.assertEqual(self.client.get(image_url).content, jpeg())
        self.assertEqual(self.member_client.get(image_url).status_code, 200)
        self.assertEqual(self.outsider_client.get(image_url).status_code, 404)
        progress = self.client.get(PREFIX + f'rooms/{self.room["id"]}/progress/').json()
        self.assertIn({"mission_id": mission, "username": "member", "completed": True}, progress)

    def test_gps_gate_and_host_review(self):
        mission = self.mission(gps_enabled=True, radius_m=50, **GPS_FIX)
        self.register_target(mission, **GPS_FIX)
        far = self.session(self.member_client, mission, "verify", **{**GPS_FIX, "latitude": 38.0})
        self.answer(far)
        self.assertEqual(self.result(far, "approved").json()["status"], "rejected")
        close = self.session(self.member_client, mission, "verify", **GPS_FIX)
        self.answer(close)
        pending = self.result(close, "review").json()
        self.assertEqual(pending["status"], "review")
        self.assertFalse(Completion.objects.exists())
        route = PREFIX + f'attempts/{pending["id"]}/review/'
        self.assertEqual(self.member_client.post(route, {"approved": True}, format="json").status_code, 403)
        reviewed = self.client.post(route, {"approved": True}, format="json").json()
        self.assertEqual(reviewed["status"], "approved")
        self.assertEqual(reviewed["reason"], "방장이 인증을 승인했습니다.")
        self.assertEqual(reviewed["object_result"]["reason"], pending["reason"])
        self.assertEqual(reviewed["object_result"]["status"], "review")
        self.assertEqual(self.client.post(route, {"approved": False}, format="json").status_code, 409)
        self.assertEqual(Completion.objects.count(), 1)

    def test_origin_requires_recent_precise_location(self):
        route = PREFIX + f'rooms/{self.room["id"]}/missions/'
        options = {"name": "위치 검사 미션", "gps_enabled": True, "radius_m": 50, **GPS_FIX}
        cases = (
            {"accuracy_m": None}, {"location_mocked": None}, {"location_mocked": True},
            {"location_age_ms": 30_001}, {"accuracy_m": 30.01}, {"radius_m": 10, "accuracy_m": 10},
        )
        for change in cases:
            with self.subTest(change=change):
                response = self.client.post(route, {**options, **change}, format="json")
                self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(Mission.objects.exists())
        mission = self.mission(gps_enabled=True, **{**GPS_FIX, "location_age_ms": 30_000, "accuracy_m": 30})
        self.assertEqual(Mission.objects.get(pk=mission).center_accuracy_m, 30)

    def test_target_cannot_register_outside_the_geofence(self):
        mission = self.mission(gps_enabled=True, **GPS_FIX)
        outside = self.session(self.client, mission, "register", **{**GPS_FIX, "latitude": 37.501})
        self.answer(outside)
        for _ in range(2):
            response = self.result(outside, "registered")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["status"], "rejected", response.content)
        self.assertEqual(Attempt.objects.filter(session_id=outside).count(), 1)
        self.assertFalse(TargetVersion.objects.filter(mission_id=mission).exists())
        verify = self.member_client.post(PREFIX + f"missions/{mission}/sessions/", {
            "purpose": "verify", "offer": OFFER, **GPS_FIX,
        }, format="json")
        self.assertEqual(verify.status_code, 409)
        self.register_target(mission, **GPS_FIX)
        self.assertEqual(TargetVersion.objects.filter(mission_id=mission).count(), 1)

    def test_location_errors_block_approval_and_review(self):
        mission = self.mission(gps_enabled=True, **GPS_FIX)
        self.register_target(mission, **GPS_FIX)
        cases = (
            ({}, "retry", "위치를 가져온"),
            ({**GPS_FIX, "location_age_ms": None}, "retry", "불완전"),
            ({**GPS_FIX, "location_mocked": True}, "retry", "모의 위치"),
            ({**GPS_FIX, "location_age_ms": 30_001}, "retry", "오래된"),
            ({**GPS_FIX, "accuracy_m": 35}, "retry", "정확한 위치"),
            ({**GPS_FIX, "latitude": 37.50040}, "retry", "경계"),
            ({**GPS_FIX, "latitude": 37.50100}, "rejected", "범위를 벗어났습니다"),
        )
        for fix, status, reason in cases:
            with self.subTest(fix=fix):
                session = self.session(self.member_client, mission, "verify", **fix)
                self.answer(session)
                for outgoing in ("review", "review"):
                    response = self.result(session, outgoing)
                    self.assertEqual(response.status_code, 200, response.content)
                    self.assertEqual(response.json()["status"], status, response.content)
                    self.assertIn(reason, response.json()["reason"])
                review_route = PREFIX + f'attempts/{response.json()["id"]}/review/'
                self.assertEqual(self.client.post(review_route, {"approved": True}, format="json").status_code, 409)
        self.assertFalse(Completion.objects.filter(mission_id=mission).exists())

    def test_old_review_without_fix_metadata_cannot_become_completion(self):
        mission = self.mission(gps_enabled=True, **GPS_FIX)
        self.register_target(mission, **GPS_FIX)
        session = self.session(self.member_client, mission, "verify", **GPS_FIX)
        self.answer(session)
        pending = self.result(session, "review").json()
        CaptureSession.objects.filter(pk=session).update(location_age_ms=None, location_mocked=None)
        route = PREFIX + f'attempts/{pending["id"]}/review/'
        self.assertEqual(self.client.post(route, {"approved": True}, format="json").status_code, 409)
        self.assertFalse(Completion.objects.filter(mission_id=mission).exists())

    def test_video_verdict_is_preserved_while_location_only_gates_mission_completion(self):
        mission = self.mission(gps_enabled=True, **GPS_FIX)
        self.register_target(mission, **GPS_FIX)
        cases = (
            ("approved", {}, "unverified", "retry"),
            ("approved", {**GPS_FIX, "latitude": 38.0}, "outside", "rejected"),
            ("rejected", GPS_FIX, "passed", "rejected"),
            ("review", GPS_FIX, "passed", "review"),
            ("retry", GPS_FIX, "passed", "retry"),
            ("approved", GPS_FIX, "passed", "approved"),
        )
        for video_status, fix, location_status, mission_status in cases:
            with self.subTest(video=video_status, location=location_status):
                session = self.session(self.member_client, mission, "verify", **fix)
                pending = self.edge.get(PREFIX + "edge/pending/").json()
                self.assertEqual(set(pending[0]), {"id", "purpose", "offer", "mission_name", "target_url"})
                self.answer(session)
                reason = f"Edge 영상 결과 {video_status}"
                response = self.result(session, video_status, reason).json()
                self.assertNotIn("location_result", response)
                result = self.member_client.get(PREFIX + f"sessions/{session}/").json()
                self.assertEqual(result["status"], mission_status)
                self.assertEqual(result["object_result"]["status"], video_status)
                self.assertEqual(result["object_result"]["reason"], reason)
                self.assertEqual(result["location_result"]["status"], location_status)
                history = self.member_client.get(PREFIX + f"missions/{mission}/attempts/").json()
                saved = next(attempt for attempt in history if attempt["id"] == response["id"])
                self.assertEqual(saved["object_result"], result["object_result"])
                self.assertEqual(saved["location_result"], result["location_result"])
                self.assertEqual(Completion.objects.filter(attempt_id=response["id"]).exists(),
                                 mission_status == "approved")

    def test_only_host_can_request_closeup_registration_and_edge_receives_the_mode(self):
        mission = self.mission()
        route = PREFIX + f"missions/{mission}/sessions/"
        detail = {"purpose": "register", "offer": OFFER, "framing": "detail"}
        self.assertEqual(self.member_client.post(route, detail, format="json").status_code, 403)
        self.assertEqual(self.client.post(route, {**detail, "purpose": "verify"}, format="json").status_code, 400)
        standard_id = self.session(self.client, mission, "register")
        detail_id = self.session(self.client, mission, "register", framing="detail")
        self.assertNotEqual(standard_id, detail_id)
        self.assertEqual(self.session(self.client, mission, "register", framing="detail"), detail_id)
        pending = self.edge.get(PREFIX + "edge/pending/").json()
        self.assertEqual([(job["id"], job["framing"]) for job in pending], [(detail_id, "detail")])

    def test_gps_off_discards_coordinates_and_accepts_matching_target(self):
        mission = self.mission(**GPS_FIX)
        self.register_target(mission, **GPS_FIX)
        fix = {**GPS_FIX, "location_age_ms": 60_000, "location_mocked": True}
        session = self.session(self.member_client, mission, "verify", **fix)
        state = CaptureSession.objects.get(pk=session)
        self.assertIsNone(state.latitude)
        self.assertIsNone(state.location_age_ms)
        self.assertIsNone(state.location_mocked)
        self.answer(session)
        self.assertEqual(self.result(session, "approved").json()["status"], "approved")
        outcome = self.member_client.get(PREFIX + f"sessions/{session}/").json()
        self.assertEqual(outcome["object_result"]["status"], "approved")
        self.assertEqual(outcome["location_result"]["status"], "not_required")

    def test_cancellation_expiry_and_private_room_scope(self):
        mission = self.mission()
        self.assertEqual(self.member_client.get(PREFIX + f'rooms/{self.room["id"]}/missions/').json(), [])
        self.assertEqual(self.member_client.post(PREFIX + f"missions/{mission}/sessions/", {
            "offer": OFFER, "purpose": "register",
        }, format="json").status_code, 403)
        session = self.session(self.client, mission, "register")
        path = PREFIX + f"sessions/{session}/cancel/"
        self.assertEqual(self.outsider_client.post(path).status_code, 404)
        self.assertEqual(self.client.post(path).json()["status"], "failed")
        self.assertEqual(self.edge.get(PREFIX + "edge/pending/").json(), [])
        session = self.session(self.client, mission, "register")
        self.answer(session)
        CaptureSession.objects.filter(pk=session).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.result(session, "registered").status_code, 409)
        self.assertFalse(TargetVersion.objects.exists())
        self.assertFalse(Attempt.objects.exists())

    def test_authenticated_image_blog_renders_and_uses_protected_image(self):
        mission = self.mission()
        attempt_id = self.register_target(mission)
        client = APIClient()
        self.assertEqual(client.get(reverse("photo-records")).status_code, 302)
        client.force_login(self.host)
        response = client.get(reverse("photo-records"))
        self.assertContains(response, "안내판 5671")
        self.assertContains(response, f"/api/v1/images/{attempt_id}/file/")
        self.assertContains(client.get(f"/records/{attempt_id}/"), "목표 등록 완료")

    def test_room_cards_count_registered_missions_members_and_distinct_daily_completions(self):
        first, second = self.mission(), self.mission()
        self.mission()  # A draft does not count as a registered object.
        self.register_target(first)
        self.register_target(first)
        self.register_target(second)
        for mission in (first, second):
            session = self.session(self.member_client, mission, "verify")
            self.answer(session)
            self.assertEqual(self.result(session, "approved").status_code, 200)
        session = self.session(self.client, first, "verify")
        self.answer(session)
        prior = self.result(session, "approved")
        self.assertEqual(prior.status_code, 200)
        yesterday = timezone.now() - timedelta(days=1)
        Attempt.objects.filter(pk=prior.json()["id"]).update(created_at=yesterday)
        Completion.objects.filter(user=self.host).update(created_at=yesterday)
        private_room = Room.objects.create(name="다른 사람의 방", owner=self.outsider)
        Membership.objects.create(room=private_room, user=self.outsider)
        empty_room = Room.objects.create(name="빈 방", owner=self.host)
        Membership.objects.create(room=empty_room, user=self.host)

        browser = APIClient()
        browser.force_login(self.host)
        home = browser.get(reverse("image-blog"))
        self.assertContains(home, "등록 미션")
        self.assertContains(home, "오늘 완료")
        self.assertContains(home, 'aria-label="방장"')
        self.assertContains(home, 'class="room-link is-pending"', count=2)
        self.assertNotContains(home, 'class="room-link is-complete"')
        self.assertContains(home, 'class="paw-stamp"')
        self.assertNotContains(home, "등록하거나 인증한 사진이 여기에 모여요.")
        stats = {
            room.pk: (room.registered_count, room.member_count, room.completed_today_count)
            for room in home.context["rooms"]
        }
        self.assertEqual(stats, {self.room["id"]: (2, 2, 1), empty_room.pk: (0, 1, 0)})
        browser.force_login(self.participant)
        home = browser.get(reverse("image-blog"))
        self.assertNotContains(home, 'class="room-indicator ')
        self.assertContains(home, 'class="room-link is-complete"', count=1)
        self.assertNotContains(home, 'class="room-link is-pending"')

        repeat = self.session(self.client, first, "verify")
        self.answer(repeat)
        self.assertEqual(self.result(repeat, "approved").status_code, 200)
        browser.force_login(self.host)
        home = browser.get(reverse("image-blog"))
        room = next(room for room in home.context["rooms"] if room.pk == self.room["id"])
        self.assertEqual(room.completed_today_count, 2)
        self.assertTrue(room.viewer_completed_today)

    def test_browser_signup_creates_a_session_with_csrf_and_without_an_android_key(self):
        browser = APIClient(enforce_csrf_checks=True)
        url = PREFIX + "auth/browser-register/"
        signup = {"username": "눈도장회원", "password": "Fixture-web-82@only"}
        login_url = reverse("login")
        page = browser.get(login_url)
        self.assertContains(page, 'data-action="signup" method="post"')
        self.assertContains(page, '<label for="id_username">ID</label>', html=True)
        self.assertContains(page, '<label>ID<input name="username" autocomplete="username" maxlength="150" required></label>', html=True)
        self.assertEqual(browser.post(url, signup, format="json").status_code, 403)
        headers = {"HTTP_X_CSRFTOKEN": browser.cookies["csrftoken"].value}
        created = browser.post(url, signup, format="json", **headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json(), {"username": signup["username"]})
        self.assertEqual(browser.get(PREFIX + "auth/me/").json()["username"], signup["username"])
        self.assertFalse(Token.objects.filter(user__username=signup["username"]).exists())
        login_browser = APIClient(enforce_csrf_checks=True)
        login_browser.get(login_url)
        login = login_browser.post(login_url, {**signup, "csrfmiddlewaretoken": login_browser.cookies["csrftoken"].value})
        self.assertRedirects(login, reverse("image-blog"), fetch_redirect_response=False)
        self.assertEqual(login_browser.get(PREFIX + "auth/me/").json()["username"], signup["username"])

    def test_signed_out_browser_cannot_revisit_private_pages(self):
        mission = self.mission()
        photo = self.register_target(mission)
        room = self.room["id"]
        urls = [
            reverse("image-blog"),
            reverse("mission-room", args=[room]),
            reverse("mission-progress", args=[room]),
            reverse("mission-records", args=[room, mission]),
            reverse("mission-camera", args=[room, mission, "register"]),
            reverse("record-detail", args=[photo]),
        ]
        browser = APIClient()
        browser.force_login(self.host)
        for url in urls:
            with self.subTest(url=url):
                response = browser.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response.headers["Cache-Control"])

        login = reverse("login")
        self.assertRedirects(browser.post(reverse("logout")), login, fetch_redirect_response=False)
        for url in urls:
            with self.subTest(url=url):
                self.assertRedirects(browser.get(url), f"{login}?next={url}", fetch_redirect_response=False)

    def test_web_progress_and_attempts_follow_membership_and_capture_permissions(self):
        mission = self.mission()
        base = f"/rooms/{self.room['id']}/"
        records = f"{base}{mission}/records/"
        member = APIClient()
        member.force_login(self.participant)
        self.assertEqual(member.get(records).status_code, 404)
        photo = self.register_target(mission)
        self.assertContains(member.get(base), 'href="'+records+'"')
        self.assertContains(member.get(records), f"/records/{photo}/")
        self.assertContains(member.get(base+"progress/"), "미완료")
        self.assertNotContains(member.get(base), 'data-action="close"')
        member.force_login(self.outsider)
        self.assertEqual(member.get(base+"progress/").status_code, 404)
        self.assertEqual(member.get(records).status_code, 404)

    def test_web_host_reviews_from_queue_and_returns_to_remaining_requests(self):
        mission = self.mission()
        registered = self.register_target(mission)
        session = self.session(self.member_client, mission, "verify")
        self.answer(session)
        pending = self.result(session, "review").json()["id"]
        room_url = f"/rooms/{self.room['id']}/"
        queue = f"{room_url}{mission}/records/?pending_review=1"
        detail = reverse("record-detail", args=[pending]) + "?pending_review=1"
        browser = APIClient()
        browser.force_login(self.host)
        self.assertContains(browser.get(room_url), f'href="{queue}"')
        page = browser.get(queue)
        self.assertContains(page, f'href="{detail}"')
        self.assertNotContains(page, reverse("record-detail", args=[registered]))
        for _ in range(2):
            result = browser.post(detail, {"decision": "approve", "reason": ""})
            self.assertRedirects(result, queue)
        self.assertEqual(browser.post(detail, {"decision": "reject", "reason": ""}).status_code, 409)
        self.assertEqual(Completion.objects.filter(mission_id=mission, user=self.participant).count(), 1)
        self.assertNotContains(browser.get(queue), detail)
        self.assertContains(browser.get(reverse("record-detail", args=[pending])), "방장이 인증을 승인했습니다.")
        browser.force_login(self.participant)
        self.assertEqual(browser.get(queue).status_code, 403)
