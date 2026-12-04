package com.haddol7.mission;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assume.assumeTrue;

import android.app.Instrumentation;
import android.content.Intent;
import android.location.Location;

import androidx.test.platform.app.InstrumentationRegistry;

import org.json.JSONObject;
import org.junit.Test;

import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

public class EmulatorLocationApiTest {
    @Test public void sendsEmulatorProviderFixForMissionAndRegistration() throws Exception {
        String endpoint = InstrumentationRegistry.getArguments().getString("gpsApi", "");
        assumeTrue("Run against a disposable local test server", endpoint.equals("http://10.0.2.2:8184"));
        Instrumentation instrumentation = InstrumentationRegistry.getInstrumentation();
        instrumentation.startActivitySync(new Intent(instrumentation.getTargetContext(), MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        instrumentation.waitForIdleSync();
        CountDownLatch received = new CountDownLatch(1);
        AtomicReference<Location> fix = new AtomicReference<>();
        AtomicReference<String> error = new AtomicReference<>("");
        instrumentation.runOnMainSync(() -> new CurrentLocation(instrumentation.getTargetContext(), 30,
                (location, problem) -> {
                    fix.set(location);
                    error.set(problem);
                    received.countDown();
                }).start());
        assertTrue("Emulator GPS callback timed out", received.await(15, TimeUnit.SECONDS));
        Location location = fix.get();
        assertNotNull(error.get(), location);
        assertEquals(37.5, location.getLatitude(), 0.0001);
        assertEquals(127.1, location.getLongitude(), 0.0001);

        MissionApi accountApi = new MissionApi(endpoint, "");
        JSONObject account = accountApi.post("auth/register/", new JSONObject()
                .put("username", "gps_emulator_" + UUID.randomUUID().toString().substring(0, 8))
                .put("password", UUID.randomUUID().toString()));
        MissionApi missionApi = new MissionApi(endpoint, account.getString("token"));
        JSONObject room = missionApi.post("rooms/", MainActivity.object("name", "GPS emulator", "kind", "personal"));
        JSONObject mission = MainActivity.object("name", "GPS emulator", "gps_enabled", true, "radius_m", 50);
        CurrentLocation.putFix(mission, location, 30);
        JSONObject created = missionApi.post("rooms/" + room.getLong("id") + "/missions/", mission);
        assertTrue(created.getBoolean("gps_enabled"));
        assertEquals(50, created.getInt("radius_m"));

        JSONObject capture = MainActivity.object("purpose", "register", "offer",
                MainActivity.object("type", "offer", "sdp", "v=0\r\n"));
        CurrentLocation.putFix(capture, location, 30);
        JSONObject session = missionApi.post("missions/" + created.getLong("id") + "/sessions/", capture);
        String sessionRoute = "sessions/" + session.getString("id") + "/";
        assertEquals("pending", missionApi.get(sessionRoute).getString("status"));
        missionApi.post(sessionRoute + "cancel/", new JSONObject());
    }
}
