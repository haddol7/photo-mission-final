package com.haddol7.mission;

import static org.junit.Assert.*;
import static org.junit.Assume.assumeTrue;

import android.Manifest;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;

import androidx.test.platform.app.InstrumentationRegistry;

import org.json.JSONObject;
import org.junit.Test;

import java.io.File;
import java.io.FileOutputStream;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Predicate;
import java.util.regex.Pattern;

/** Optional end-to-end test against a disposable WSL database, real Edge and an emulator camera fixture. */
public class LiveCandidateTest {
    private final Instrumentation device = InstrumentationRegistry.getInstrumentation();
    private final UiAutomation ui = device.getUiAutomation();

    private AccessibilityNodeInfo find(AccessibilityNodeInfo node, Pattern text) {
        return find(node, item -> {
            CharSequence label = item.getText() == null ? item.getContentDescription() : item.getText();
            return label != null && text.matcher(label).matches() && item.isEnabled();
        });
    }

    private AccessibilityNodeInfo find(AccessibilityNodeInfo node, Predicate<AccessibilityNodeInfo> matches) {
        if (node == null) return null;
        if (matches.test(node)) return node;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = find(node.getChild(i), matches);
            if (child != null) return child;
        }
        return null;
    }

    private AccessibilityNodeInfo await(Pattern text, int seconds) {
        long end = SystemClock.elapsedRealtime() + seconds*1000L;
        do {
            AccessibilityNodeInfo node = find(ui.getRootInActiveWindow(), text);
            if (node != null) return node;
            SystemClock.sleep(120);
        } while (SystemClock.elapsedRealtime() < end);
        throw new AssertionError("Missing live UI: " + text);
    }

    private AccessibilityNodeInfo awaitWidget(Predicate<AccessibilityNodeInfo> matches, String description) {
        long end = SystemClock.elapsedRealtime() + 8000L;
        do {
            AccessibilityNodeInfo widget = find(ui.getRootInActiveWindow(), matches);
            if (widget != null) return widget;
            SystemClock.sleep(100);
        } while (SystemClock.elapsedRealtime() < end);
        throw new AssertionError(description);
    }

    private void click(AccessibilityNodeInfo node) {
        while (node != null && !node.isClickable()) node = node.getParent();
        assertNotNull(node);
        assertTrue(node.performAction(AccessibilityNodeInfo.ACTION_CLICK));
    }
    private void click(String label) { click(await(Pattern.compile(Pattern.quote(label)), 30)); }

    private void fillFirstField(String text) {
        AccessibilityNodeInfo input = awaitWidget(AccessibilityNodeInfo::isEditable, "Editable field");
        Bundle value = new Bundle();
        value.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        assertTrue(input.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, value));
    }

    private void clickButton(String label) {
        AccessibilityNodeInfo button = awaitWidget(node -> node.isClickable() && node.isEnabled()
                && label.contentEquals(node.getText() == null ? "" : node.getText()), label);
        click(button);
    }

    private void snapshot(String label) throws Exception {
        ui.waitForIdle(250, 3000);
        Bitmap bitmap = ui.takeScreenshot();
        assertNotNull(bitmap);
        File path = new File(device.getTargetContext().getExternalFilesDir(null), label + ".png");
        try (FileOutputStream file = new FileOutputStream(path)) {
            assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, file));
        } finally { bitmap.recycle(); }
    }

    @Test public void gpsPermissionGatesCaptureBeforeConnecting() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        String password = args.getString("localGpsLabPassword", "");
        assumeTrue("Requires a disposable GPS fixture, denied location and disabled device location", !password.isEmpty());
        Context context = device.getTargetContext();
        boolean host = context.getPackageName().endsWith(".host");
        String username = host ? "gps_lab_host" : "gps_lab_member";
        String endpoint = LoginStore.USB_ENDPOINT;
        MissionApi api = new MissionApi(endpoint, "");
        String token = api.post("auth/login/", MainActivity.object("username", username, "password", password)).getString("token");
        LoginStore login = new LoginStore(context);
        String priorEndpoint = login.endpoint(), priorUser = login.username(), priorToken = login.token();
        login.save(endpoint, username, token);
        ui.grantRuntimePermission(context.getPackageName(), Manifest.permission.CAMERA);
        MainActivity activity = (MainActivity) device.startActivitySync(new Intent(context, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        try {
            click("GPS 시험방");
            click("GPS 적용 5671");
            if (host) {
                click("목표 촬영하기");
                click("물체 전체");
            } else click("미션 촬영하기");
            click(awaitWidget(node -> (String.valueOf(node.getViewIdResourceName()).endsWith(":id/permission_deny_button")
                    || Pattern.compile("허용 안 함|허용하지 않음|Don't allow|Don’t allow", Pattern.CASE_INSENSITIVE)
                    .matcher(String.valueOf(node.getText())).matches()) && String.valueOf(node.getPackageName()).contains("permissioncontroller"),
                    "Android location permission dialog"));
            await(Pattern.compile("현재 위치를 확인할 수 없어요"), 8);
            snapshot("gps-denied");
            assertNull(find(ui.getRootInActiveWindow(), Pattern.compile("인증 요청|목표 등록하기")));
            click("앱 설정");
            awaitWidget(node -> "com.android.settings".equals(String.valueOf(node.getPackageName())), "Android app settings");
            assertTrue(ui.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK));
            await(Pattern.compile("다시 확인"), 8);
            ui.grantRuntimePermission(context.getPackageName(), Manifest.permission.ACCESS_COARSE_LOCATION);
            ui.grantRuntimePermission(context.getPackageName(), Manifest.permission.ACCESS_FINE_LOCATION);
            click("다시 확인");
            await(Pattern.compile("위치 신호를 받을 수 없습니다.*"), 8);
            snapshot("gps-location-disabled");
            click("돌아가기");
            click("뒤로");
            click("GPS 미적용 5671");
            if (host) {
                click("목표 촬영하기");
                click("물체 전체");
            } else click("미션 촬영하기");
            awaitWidget(node -> "후보 찾기".contentEquals(node.getText() == null ? "" : node.getText()), "Capture screen without GPS");
        } finally {
            device.runOnMainSync(activity::finish);
            login.save(priorEndpoint, priorUser, priorToken);
        }
    }

    /** A fresh local mission, real Edge and a moving emulator-camera input are supplied by the caller. */
    @Test public void completePublishedLocalScenarioWithCameraInput() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        String roomId = args.getString("localScenarioRoom", "");
        assumeTrue("Requires a prepared localhost scenario", !roomId.isEmpty());
        Context context = device.getTargetContext();
        LoginStore account = new LoginStore(context);
        assertEquals(LoginStore.USB_ENDPOINT, account.endpoint());
        assertFalse("Log in using the native UI before running the camera scenario", account.token().isEmpty());
        MissionApi api = new MissionApi(account.endpoint(), account.token());
        JSONObject room = null;
        org.json.JSONArray rooms = api.list("rooms/");
        for (int i = 0; i < rooms.length(); i++) {
            JSONObject item = rooms.getJSONObject(i);
            if (roomId.equals(item.getString("id"))
                    || ("owned".equals(roomId) && "host".equals(item.getString("role")) && rooms.length() == 1)) room = item;
        }
        assertNotNull(room);
        JSONObject mission = api.list("rooms/"+room.getString("id")+"/missions/").getJSONObject(0);
        boolean host = "host".equals(room.getString("role"));
        ui.grantRuntimePermission(context.getPackageName(), Manifest.permission.CAMERA);
        MainActivity activity = (MainActivity) device.startActivitySync(new Intent(context, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        try {
            click(room.getString("name"));
            click(mission.getString("name"));
            if (host) {
                click("목표 촬영하기");
                click("물체 전체");
            } else click("미션 촬영하기");
            awaitWidget(node -> "후보 찾기".contentEquals(node.getText() == null ? "" : node.getText()), "Native camera controls");
            Pattern readyText = Pattern.compile(host ? "확보한 각도 5개 / 목표 5개" : "등록한 물체의 여러 면을 확인했습니다.");
            Pattern submit = Pattern.compile(host ? "등록 완료" : "인증 요청");
            Pattern result = Pattern.compile("목표 등록 완료|인증 완료|추가 확인 필요|인증 조건 불일치|촬영을 처리하지 못했습니다");
            boolean submitted = false, observed = false;
            long start = SystemClock.elapsedRealtime();
            while (SystemClock.elapsedRealtime()-start<172_000L) {
                AccessibilityNodeInfo screen = ui.getRootInActiveWindow();
                AccessibilityNodeInfo button = find(screen, submit);
                if (!submitted && button != null && find(screen, readyText) != null) {
                    click(button);
                    submitted = true;
                    snapshot("scenario-submitted");
                } else if (!observed && find(screen, Pattern.compile(host ? "확보한 각도 [1-4]개 / 목표 5개" : "현재 장면으로 판정 요청")) != null) {
                    observed = true;
                    snapshot("scenario-observation");
                }
                AccessibilityNodeInfo verdict = find(screen, result);
                if (verdict != null) {
                    snapshot("scenario-verdict");
                    assertEquals(host ? "목표 등록 완료" : "인증 완료", verdict.getText().toString());
                    assertTrue("Result must follow the on-screen capture action", submitted);
                    return;
                }
                SystemClock.sleep(80L);
            }
            snapshot("scenario-timeout");
            fail("No stored result arrived before the camera scenario timeout");
        } finally {
            device.runOnMainSync(activity::finish);
        }
    }

    @Test public void createOrJoinRoomThroughItsNativeScreens() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        assumeTrue("Requires a disposable local server", "yes".equals(args.getString("localRoomLab")));
        Context context = device.getTargetContext();
        boolean isHost = context.getPackageName().endsWith(".host");
        String endpoint = LoginStore.USB_ENDPOINT;
        String suffix = UUID.randomUUID().toString().substring(0, 8);
        String username = "room_lab_" + suffix;
        MissionApi accounts = new MissionApi(endpoint, "");
        String token = accounts.post("auth/register/", MainActivity.object("username", username,
                "password", UUID.randomUUID().toString())).getString("token");
        MissionApi api = new MissionApi(endpoint, token);
        LoginStore login = new LoginStore(context);
        String priorEndpoint = login.endpoint(), priorUser = login.username(), priorToken = login.token();
        login.save(endpoint, username, token);
        MainActivity activity = (MainActivity) device.startActivitySync(new Intent(context, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        String roomName = "캠퍼스 물건 찾기";
        try {
            await(Pattern.compile("내 미션방"), 15);
            if (isHost) {
                click("방 만들기");
                clickButton("만들기");
                fillFirstField(roomName);
                clickButton("만들기");
                await(Pattern.compile("팀원 초대"), 8);
                JSONObject room = api.list("rooms/").getJSONObject(0);
                assertEquals("game", room.getString("kind"));
                assertEquals(roomName, room.getString("name"));
                click("미션 만들기");
                fillFirstField("도서관 앞 표지판");
                clickButton("미션 만들기");
                await(Pattern.compile("목표 촬영하기"), 8);
                snapshot("host-target");
                click("목표 촬영하기");
                await(Pattern.compile("물체 전체"), 8);
                device.sendKeyDownUpSync(android.view.KeyEvent.KEYCODE_BACK);
                click("뒤로");
                await(Pattern.compile("도서관 앞 표지판"), 8);
                JSONObject mission = api.list("rooms/" + room.getLong("id") + "/missions/").getJSONObject(0);
                assertEquals("draft", mission.getString("status"));
                verifyCaptureClose(activity, api, mission);
                device.runOnMainSync(activity::onBackPressed);
                click(roomName);
                click("팀원 초대");
                await(Pattern.compile("(?s).*" + room.getString("invite_code") + ".*"), 8);
                snapshot("host-invite");
                click("코드 복사");
            } else {
                String ownerToken = accounts.post("auth/register/", MainActivity.object("username", "owner_" + suffix,
                        "password", UUID.randomUUID().toString())).getString("token");
                MissionApi owner = new MissionApi(endpoint, ownerToken);
                JSONObject room = owner.post("rooms/", MainActivity.object("name", roomName, "kind", "game"));
                owner.post("rooms/" + room.getLong("id") + "/missions/", MainActivity.object("name", "미공개 목표", "gps_enabled", false));
                click("초대 코드로 참여");
                fillFirstField("0000000000");
                clickButton("초대장 보기");
                awaitWidget(node -> node.isEditable() && node.getError() != null, "Rejected invite stays editable with an error");
                fillFirstField(roomName + " 초대 코드 " + room.getString("invite_code"));
                clickButton("초대장 보기");
                clickButton("방에 참여하기");
                await(Pattern.compile("새로고침"), 8);
                snapshot("member-wait");
                click("새로고침");
                await(Pattern.compile("새로고침"), 8);
                assertNull(find(ui.getRootInActiveWindow(), Pattern.compile("미공개 목표|팀원 초대|미션 만들기")));
                assertEquals("participant", api.list("rooms/").getJSONObject(0).getString("role"));
            }
        } finally {
            device.runOnMainSync(activity::finish);
            login.save(priorEndpoint, priorUser, priorToken);
        }
    }

    // Exercise a local submission, its Edge acknowledgement and the server's independent record.
    private void verifyCaptureClose(MainActivity activity, MissionApi api, JSONObject mission) throws Exception {
        ExecutorService queue = Executors.newSingleThreadExecutor();
        try {
            for (int stage = 0; stage < 3; stage++) {
                boolean submitted = stage > 0;
                boolean receivedResult = stage == 2;
                JSONObject offer = MainActivity.object("type", "offer", "sdp", "v=0\r\ns=local fixture\r\n");
                String id = api.post("missions/" + mission.getLong("id") + "/sessions/",
                        MainActivity.object("purpose", "register", "offer", offer)).getString("id");
                String route = "sessions/" + id + "/";
                String initial = api.get(route).getString("status");
                AtomicReference<CaptureScreen> screen = new AtomicReference<>();
                AtomicBoolean left = new AtomicBoolean();
                device.runOnMainSync(() -> {
                    CaptureScreen capture = new CaptureScreen(activity, api, queue, mission, true, false,
                            null, result -> fail("No server result has been stored"), () -> {}, () -> {});
                    screen.set(capture);
                    capture.sessionOpened(id);
                    if (submitted) capture.awaitResult();
                    capture.receive(MainActivity.object("type", "result", "session_id", UUID.randomUUID().toString()));
                    assertEquals(submitted, capture.awaitingResult());
                    capture.requestLeave(() -> left.set(true));
                });
                if (submitted) {
                    await(Pattern.compile("계속 기다리기"), 5);
                    assertFalse(left.get());
                    if (receivedResult) {
                        device.runOnMainSync(() -> screen.get().receive(MainActivity.object("type", "result", "session_id", id)));
                        await(Pattern.compile("촬영 기록 보기"), 5);
                        assertNull(find(ui.getRootInActiveWindow(), Pattern.compile("계속 기다리기")));
                        device.runOnMainSync(() -> screen.get().requestLeave(() -> left.set(true)));
                    } else {
                        snapshot("host-wait-for-result");
                        clickButton("계속 기다리기");
                        await(Pattern.compile("닫기"), 5);
                        assertFalse(left.get());
                        device.runOnMainSync(() -> screen.get().requestLeave(() -> left.set(true)));
                        clickButton("나가기");
                        ui.waitForIdle(250, 3000);
                        assertTrue(screen.get().interruptedNotice().contains("결과를 받기 전에"));
                    }
                }
                assertTrue(left.get());
                device.runOnMainSync(() -> screen.get().close());
                queue.submit(() -> {}).get(5, TimeUnit.SECONDS);
                JSONObject state = api.get(route);
                assertEquals(submitted ? initial : "failed", state.getString("status"));
                if (!submitted) assertTrue(state.getString("reason").contains("취소"));
                if (submitted) api.post(route + "cancel/", new JSONObject());
            }
        } finally {
            queue.shutdown();
        }
    }

    @Test public void openPublishedMissionFromAnotherClient() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        String invite = args.getString("localPublishedInvite", "");
        Context context = device.getTargetContext();
        assumeTrue("Requires a registered target in a disposable local room", !invite.isEmpty()
                && context.getPackageName().endsWith(".member"));
        String endpoint = LoginStore.USB_ENDPOINT;
        String username = "viewer_" + UUID.randomUUID().toString().substring(0, 8);
        String token = new MissionApi(endpoint, "").post("auth/register/", MainActivity.object(
                "username", username, "password", UUID.randomUUID().toString())).getString("token");
        MissionApi api = new MissionApi(endpoint, token);
        LoginStore login = new LoginStore(context);
        String priorEndpoint = login.endpoint(), priorUser = login.username(), priorToken = login.token();
        login.save(endpoint, username, token);
        ui.grantRuntimePermission(context.getPackageName(), Manifest.permission.CAMERA);
        MainActivity activity = (MainActivity) device.startActivitySync(new Intent(context, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        try {
            click("초대 코드로 참여");
            fillFirstField(invite);
            clickButton("초대장 보기");
            clickButton("방에 참여하기");
            await(Pattern.compile("참여 현황"), 10);
            JSONObject room = api.list("rooms/").getJSONObject(0);
            org.json.JSONArray missions = api.list("rooms/" + room.getLong("id") + "/missions/");
            String requestedId = args.getString("localPublishedMission", "");
            JSONObject mission = missions.getJSONObject(0);
            if (!requestedId.isEmpty()) {
                for (int i = 0; i < missions.length(); i++) {
                    if (requestedId.equals(missions.getJSONObject(i).getString("id"))) {
                        mission = missions.getJSONObject(i);
                        break;
                    }
                }
                assertEquals(requestedId, mission.getString("id"));
            }
            assertEquals("active", mission.getString("status"));
            assertNotNull(api.image(mission.getString("reference_image_url")));
            click(mission.getString("name"));
            await(Pattern.compile("방장이 등록한 목표 사진"), 10);
            snapshot("member-active");
            click("미션 촬영하기");
            await(Pattern.compile("목표 사진 보기"), 10);
            if ("yes".equals(args.getString("localLivePreview"))) {
                await(Pattern.compile("후보 찾기"), 60);
            }
            snapshot("member-camera");
            click("닫기");
            await(Pattern.compile("미션 촬영하기"), 10);
        } finally {
            device.runOnMainSync(activity::finish);
            login.save(priorEndpoint, priorUser, priorToken);
        }
    }

    @Test public void selectRealEdgeCandidateAndReturnToCenter() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        assumeTrue("Requires disposable local server, relay and camera fixture", "yes".equals(args.getString("localCandidateLab")));
        Context context = device.getTargetContext();
        boolean registering = context.getPackageName().endsWith(".host");
        String endpoint = LoginStore.USB_ENDPOINT;
        String suffix = UUID.randomUUID().toString().substring(0, 8);
        String username = "android_lab_" + suffix;
        String token = new MissionApi(endpoint, "").post("auth/register/", MainActivity.object("username", username,
                "password", UUID.randomUUID().toString())).getString("token");
        MissionApi api = new MissionApi(endpoint, token);
        JSONObject room, mission;
        if (registering) {
            room = api.post("rooms/", MainActivity.object("name", "가상 카메라 " + suffix, "kind", "personal"));
            mission = api.post("rooms/" + room.getLong("id") + "/missions/", MainActivity.object("name", "목표물 " + suffix, "gps_enabled", false));
        } else {
            room = api.post("rooms/join/", MainActivity.object("invite_code", args.getString("candidateInvite")));
            mission = api.list("rooms/" + room.getLong("id") + "/missions/").getJSONObject(0);
        }
        LoginStore login = new LoginStore(context);
        String priorEndpoint = login.endpoint(), priorUser = login.username(), priorToken = login.token();
        login.save(endpoint, username, token);
        ui.grantRuntimePermission(context.getPackageName(), Manifest.permission.CAMERA);
        MainActivity activity = (MainActivity) device.startActivitySync(new Intent(context, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        try {
            click(room.getString("name"));
            click(mission.getString("name"));
            if (registering) {
                click("목표 촬영하기");
                click("물체 전체");
            } else click("미션 촬영하기");
            click(await(Pattern.compile("후보 찾기"), 90));
            Pattern candidate = Pattern.compile("[0-9]+ .+");
            await(candidate, 60);
            snapshot("candidates");
            click(await(candidate, 5));
            await(Pattern.compile("선택한 물체 촬영 영역"), 8);
            snapshot("selected");
            click("중앙 촬영");
            await(Pattern.compile("중앙 촬영 영역"), 8);
            if (registering) {
                click("닫기");
            } else {
                AccessibilityNodeInfo submit = await(Pattern.compile("현재 장면으로 판정 요청|인증 요청"), 45);
                boolean confirm = "현재 장면으로 판정 요청".contentEquals(submit.getText());
                click(submit);
                if (confirm) click("판정 요청");
                await(Pattern.compile("미션 목록"), 35);
                snapshot("result");
                org.json.JSONArray attempts = api.list("missions/" + mission.getLong("id") + "/attempts/");
                JSONObject stored = null;
                for (int i = 0; i < attempts.length(); i++) {
                    JSONObject attempt = attempts.getJSONObject(i);
                    if (username.equals(attempt.optString("username"))) { stored = attempt; break; }
                }
                assertNotNull("The server must store the decision for this account", stored);
                android.util.Log.i("MissionCandidateLab", "room=" + room.getLong("id") + " mission=" + mission.getLong("id")
                        + " attempt=" + stored.getLong("id") + " user=" + username + " decision=" + stored.getString("status"));
            }
        } finally {
            device.runOnMainSync(activity::finish);
            login.save(priorEndpoint, priorUser, priorToken);
        }
    }
}
