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
import java.util.regex.Pattern;

/** Optional end-to-end test against a disposable WSL database, real Edge and an emulator camera fixture. */
public class LiveCandidateTest {
    private final Instrumentation device = InstrumentationRegistry.getInstrumentation();
    private final UiAutomation ui = device.getUiAutomation();

    private AccessibilityNodeInfo find(AccessibilityNodeInfo node, Pattern text) {
        if (node == null) return null;
        CharSequence label = node.getText() == null ? node.getContentDescription() : node.getText();
        if (label != null && text.matcher(label).matches() && node.isEnabled()) return node;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = find(node.getChild(i), text);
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

    private void click(AccessibilityNodeInfo node) {
        while (node != null && !node.isClickable()) node = node.getParent();
        assertNotNull(node);
        assertTrue(node.performAction(AccessibilityNodeInfo.ACTION_CLICK));
    }
    private void click(String label) { click(await(Pattern.compile(Pattern.quote(label)), 30)); }

    private void snapshot(String label) throws Exception {
        Bitmap bitmap = ui.takeScreenshot();
        assertNotNull(bitmap);
        File path = new File(device.getTargetContext().getExternalFilesDir(null), label + ".png");
        try (FileOutputStream file = new FileOutputStream(path)) {
            assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, file));
        } finally { bitmap.recycle(); }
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
