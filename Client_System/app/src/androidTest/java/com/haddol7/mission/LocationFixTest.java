package com.haddol7.mission;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.location.Location;
import android.os.Build;
import android.os.SystemClock;

import org.json.JSONObject;
import org.junit.Test;

public class LocationFixTest {
    @Test public void emitsFreshLocationAndAccuracyOnTheOffer() throws Exception {
        JSONObject body = new JSONObject();
        CurrentLocation.putFix(body, location(5_000, 8), 30);
        assertEquals(37.5, body.getDouble("latitude"), 0);
        assertEquals(127.1, body.getDouble("longitude"), 0);
        assertEquals(8, body.getDouble("accuracy_m"), 0);
        assertFalse(body.getBoolean("location_mocked"));
        assertTrue(body.getLong("location_age_ms") >= 5_000);
        assertTrue(body.getLong("location_age_ms") <= 30_000);
    }

    @Test public void rejectsStaleOrFutureLocations() {
        assertThrows(CurrentLocation.InvalidFix.class,
                () -> CurrentLocation.putFix(new JSONObject(), location(31_000, 5), 30));
        assertThrows(CurrentLocation.InvalidFix.class,
                () -> CurrentLocation.putFix(new JSONObject(), location(-1_000, 5), 30));
    }

    @Test public void rejectsLowAccuracyOrInvalidCoordinates() {
        assertThrows(CurrentLocation.InvalidFix.class,
                () -> CurrentLocation.putFix(new JSONObject(), location(0, 19), 10));
        Location invalid = location(0, 8);
        invalid.setLatitude(91);
        assertThrows(CurrentLocation.InvalidFix.class,
                () -> CurrentLocation.putFix(new JSONObject(), invalid, 30));
    }

    @Test public void rejectsAndroidMockLocationFlagOnModernAndroid() {
        org.junit.Assume.assumeTrue(Build.VERSION.SDK_INT >= 31);
        Location mock = location(0, 5);
        mock.setMock(true);
        assertThrows(CurrentLocation.InvalidFix.class,
                () -> CurrentLocation.putFix(new JSONObject(), mock, 30));
    }

    private static Location location(long ageMs, float accuracy) {
        Location result = new Location("gps");
        result.setLatitude(37.5);
        result.setLongitude(127.1);
        result.setAccuracy(accuracy);
        result.setElapsedRealtimeNanos(SystemClock.elapsedRealtimeNanos() - ageMs * 1_000_000);
        return result;
    }
}
