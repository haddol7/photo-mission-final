package com.haddol7.mission;

import android.annotation.SuppressLint;
import android.content.Context;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.function.BiConsumer;

final class CurrentLocation implements AutoCloseable {
    private static final long MAX_AGE_MS = 30_000;
    private static final long CACHED_AGE_MS = 8_000;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final LocationManager manager;
    private final double maximumAccuracy;
    private final BiConsumer<Location, String> done;
    private String problem = "최근 위치를 얻지 못했습니다. 위치 설정을 확인해 주세요.";
    private boolean closed;

    CurrentLocation(Context context, double maximumAccuracy, BiConsumer<Location, String> done) {
        manager = context.getSystemService(LocationManager.class);
        this.maximumAccuracy = maximumAccuracy;
        this.done = done;
    }

    private final LocationListener listener = new LocationListener() {
        @Override public void onLocationChanged(Location location) { consider(location, MAX_AGE_MS); }
        @Override public void onStatusChanged(String provider, int status, Bundle extras) {}
        @Override public void onProviderEnabled(String provider) {}
        @Override public void onProviderDisabled(String provider) {}
    };

    @SuppressLint("MissingPermission")
    void start() {
        main.postDelayed(() -> finish(null), 12_000);
        boolean listening = false;
        if (manager != null) {
            for (String provider : new String[]{LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER}) {
                try {
                    if (!manager.isProviderEnabled(provider)) continue;
                    consider(manager.getLastKnownLocation(provider), CACHED_AGE_MS);
                    if (closed) return;
                    manager.requestLocationUpdates(provider, 1_000, 0f, listener, Looper.getMainLooper());
                    listening = true;
                } catch (SecurityException | IllegalArgumentException ignored) {
                    // Continue with the other location provider.
                }
            }
        }
        if (!listening) {
            problem = "위치 신호를 받을 수 없습니다. 기기의 위치 설정을 켜고 다시 확인해 주세요.";
            finish(null);
        }
    }

    private void consider(Location location, long maximumAge) {
        if (closed || location == null) return;
        String error = check(location, maximumAccuracy, ageMillis(location), maximumAge);
        if (error == null) finish(location);
        else problem = error;
    }

    private void finish(Location location) {
        if (closed) return;
        close();
        done.accept(location, problem);
    }

    static void putFix(JSONObject body, Location location, double maximumAccuracy) throws JSONException {
        long age = ageMillis(location);
        String error = check(location, maximumAccuracy, age, MAX_AGE_MS);
        if (error != null) throw new InvalidFix(error);
        body.put("latitude", location.getLatitude());
        body.put("longitude", location.getLongitude());
        body.put("accuracy_m", location.getAccuracy());
        body.put("location_age_ms", age);
        body.put("location_mocked", isMock(location));
    }

    private static long ageMillis(Location location) {
        if (location == null) return -1;
        long timestamp = location.getElapsedRealtimeNanos();
        long now = SystemClock.elapsedRealtimeNanos();
        return timestamp > 0 && timestamp <= now ? (now - timestamp) / 1_000_000L : -1;
    }

    private static boolean isMock(Location location) {
        return Build.VERSION.SDK_INT >= 31 ? location.isMock() : location.isFromMockProvider();
    }

    private static String check(Location location, double maximumAccuracy, long age, long maximumAge) {
        if (location == null || age < 0 || age > maximumAge) {
            return "위치가 오래되었습니다. 현재 위치를 다시 확인해 주세요.";
        }
        if (isMock(location)) return "테스트용 위치는 인증에 사용할 수 없습니다.";
        double latitude = location.getLatitude();
        double longitude = location.getLongitude();
        if (!Double.isFinite(latitude) || !Double.isFinite(longitude)
                || Math.abs(latitude) > 90 || Math.abs(longitude) > 180) {
            return "현재 위치를 다시 확인해 주세요.";
        }
        float reportedAccuracy = location.getAccuracy();
        if (!location.hasAccuracy() || !Float.isFinite(reportedAccuracy) || reportedAccuracy < 0.01
                || reportedAccuracy > maximumAccuracy) {
            return "위치 오차가 큽니다. 실외에서 정확한 위치를 다시 확인해 주세요.";
        }
        return null;
    }

    static final class InvalidFix extends IllegalArgumentException {
        InvalidFix(String message) { super(message); }
    }

    @Override public void close() {
        closed = true;
        main.removeCallbacksAndMessages(null);
        if (manager != null) manager.removeUpdates(listener);
    }
}
