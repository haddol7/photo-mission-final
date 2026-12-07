package com.haddol7.mission;

import static org.junit.Assert.*;

import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.test.platform.app.InstrumentationRegistry;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import java.util.ArrayList;
import java.util.List;

public class CaptureTargetsTest {
    private final Instrumentation device = InstrumentationRegistry.getInstrumentation();
    private final List<JSONObject> outbound = new ArrayList<>();
    private CapturePreview preview;
    private CaptureTargets picker;
    private LinearLayout root;
    private MainActivity activity;

    @Before public void open() {
        activity = (MainActivity) device.startActivitySync(new Intent(device.getTargetContext(), MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        device.runOnMainSync(() -> {
            root = activity.page();
            preview = new CapturePreview(activity);
            FrameLayout cameraPane = new FrameLayout(activity);
            cameraPane.addView(preview);
            root.addView(cameraPane, new LinearLayout.LayoutParams(-1, 0, 1));
            picker = new CaptureTargets(activity, root, cameraPane, preview.overlay, new TextView(activity),
                    new Handler(Looper.getMainLooper()), command -> outbound.add(command), () -> {});
            picker.connected();
        });
    }

    @After public void close() {
        device.runOnMainSync(() -> { picker.lock(); activity.finish(); });
    }

    private static Button button(View view, String name) {
        if (view instanceof Button && name.contentEquals(((Button) view).getText())) return (Button) view;
        if (view instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) view;
            for (int i = 0; i < group.getChildCount(); i++) {
                Button child = button(group.getChildAt(i), name);
                if (child != null) return child;
            }
        }
        return null;
    }

    private static JSONArray values(double... values) {
        JSONArray array = new JSONArray();
        try {
            for (double value : values) array.put(value);
        } catch (org.json.JSONException e) { throw new AssertionError(e); }
        return array;
    }

    private static JSONObject snapshot(int frame, int id, int ttl) {
        JSONArray box = values(.1,.2,.5,.8);
        JSONObject choice = MainActivity.object("id", id, "box", box, "label", "bottle", "recommended", false);
        return MainActivity.object("mode", "search", "source_frame_id", frame, "ttl_ms", ttl, "boxes", new JSONArray().put(choice));
    }

    private void layoutPreview(int videoW, int videoH, int screenW, int screenH) {
        preview.videoSize(videoW, videoH);
        preview.measure(View.MeasureSpec.makeMeasureSpec(screenW, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(screenH, View.MeasureSpec.EXACTLY));
        preview.layout(0, 0, screenW, screenH);
    }

    private void touch(View view, int action, float x, float y) {
        long now = SystemClock.uptimeMillis();
        MotionEvent event = MotionEvent.obtain(now, now, action, x, y, 0);
        try { view.dispatchTouchEvent(event); } finally { event.recycle(); }
    }

    @Test public void measuredObjectOutlineFollowsVideoAndDisappearsWhenEvidenceExpires() {
        device.runOnMainSync(() -> {
            layoutPreview(640, 480, 400, 600);
            Bitmap pixels = Bitmap.createBitmap(400, 300, Bitmap.Config.ARGB_8888);
            Canvas canvas = new Canvas(pixels);
            try {
                preview.overlay.observedObject(CapturePreview.readBox(values(.1, .2, .4, .6), true));
                preview.overlay.draw(canvas);
                assertEquals(0xff65f4c1, pixels.getPixel(40, 180));
                preview.overlay.observedObject(null);
                pixels.eraseColor(0);
                preview.overlay.draw(canvas);
                assertEquals(0, pixels.getPixel(40, 180));
            } finally {
                pixels.recycle();
            }
        });
    }

    @Test public void uprightVideoAndOverlayHaveIdenticalBoundsAndLetterboxRejectsTouches() {
        device.runOnMainSync(() -> {
            layoutPreview(1280, 720, 400, 600);
            assertEquals(187, preview.overlay.getTop());
            assertEquals(400, preview.overlay.getWidth());
            assertEquals(225, preview.overlay.getHeight());
            assertEquals(preview.renderer.getTop(), preview.overlay.getTop());
            layoutPreview(720, 1280, 600, 400);
            assertEquals(187, preview.overlay.getLeft());
            assertEquals(225, preview.overlay.getWidth());
            assertEquals(preview.renderer.getLeft(), preview.overlay.getLeft());
            button(root, "직접 지정").performClick();
            touch(preview, MotionEvent.ACTION_DOWN, 30, 200);
            touch(preview, MotionEvent.ACTION_UP, 30, 200);
            assertTrue(outbound.isEmpty());
            touch(preview, MotionEvent.ACTION_DOWN, 402, 200);
            touch(preview, MotionEvent.ACTION_UP, 402, 200);
            JSONObject sent = outbound.get(0);
            assertEquals("roi", sent.optString("type"));
            assertEquals(.66, sent.optDouble("x"), .001);
            assertEquals(.33, sent.optDouble("y"), .001);
            assertEquals(.34, sent.optDouble("w"), .001);
            assertEquals(.34, sent.optDouble("h"), .001);
            assertFalse(picker.capturing());
            picker.receive(MainActivity.object("mode", "selected", "region", values(.66,.33,.34,.34)));
            assertTrue(picker.capturing());
        });
    }

    @Test public void lateTapCannotSelectANewFrameAndStaleResponseCanRecover() {
        device.runOnMainSync(() -> {
            layoutPreview(640, 480, 640, 480);
            button(root, "후보 찾기").performClick();
            assertEquals("search", outbound.get(0).optString("type"));
            assertFalse(picker.capturing());
            picker.receive(snapshot(10, 1, 2000));
            touch(preview, MotionEvent.ACTION_DOWN, 170, 200);
            picker.receive(snapshot(11, 2, 2000));
            touch(preview, MotionEvent.ACTION_UP, 170, 200);
            assertEquals(1, outbound.size());
            picker.receive(snapshot(10, 1, 2000));
            assertNull(button(root, "1 bottle"));
            button(root, "2 bottle").performClick();
            assertEquals(11, outbound.get(1).optInt("source_frame_id"));
            assertEquals(2, outbound.get(1).optInt("id"));
            JSONObject fresh = snapshot(15, 3, 2000);
            picker.receive(fresh);
            assertNull(button(root, "3 bottle"));
            try { fresh.put("code", "stale_selection"); } catch (org.json.JSONException e) { throw new AssertionError(e); }
            picker.receive(fresh);
            assertNotNull(button(root, "3 bottle"));
            touch(preview, MotionEvent.ACTION_DOWN, 170, 200);
            touch(preview, MotionEvent.ACTION_UP, 170, 200);
            assertEquals(3, outbound.get(2).optInt("id"));
            picker.receive(MainActivity.object("mode", "selected", "region", values(.1,.2,.4,.6)));
            assertTrue(picker.capturing());
            button(root, "중앙 촬영").performClick();
            assertFalse(outbound.get(3).optBoolean("enabled", true));
            assertFalse(picker.capturing());
            picker.receive(MainActivity.object("mode", "center"));
            assertTrue(picker.capturing());
        });
    }

    @Test public void expiredBoxesCannotBeUsedAndUnavailableRestoresTheCenter() {
        device.runOnMainSync(() -> {
            button(root, "후보 찾기").performClick();
            picker.receive(snapshot(3, 1, 1));
        });
        SystemClock.sleep(30);
        device.runOnMainSync(() -> {
            picker.candidate(3,1);
            assertEquals(1, outbound.size());
            assertNull(button(root,"1 bottle"));
            picker.receive(MainActivity.object("mode","unavailable"));
            assertTrue(picker.capturing());
            assertTrue(button(root, "직접 지정").isEnabled());
            RectF dragged = CapturePreview.manualRegion(.85f, .7f, .22f, .10f);
            assertEquals(.22f, dragged.left, .001);
            assertEquals(.7f, dragged.bottom, .001);
        });
    }
}
