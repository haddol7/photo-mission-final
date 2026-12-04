package com.haddol7.mission;

import android.app.AlertDialog;
import android.app.Instrumentation;
import android.content.Intent;
import android.widget.Button;
import androidx.test.platform.app.InstrumentationRegistry;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.Test;
import static org.junit.Assert.*;

public class MissionMapTest {
    @Test public void positionPreviewRequiresExplicitHostConfirmation() throws Exception {
        Instrumentation runner = InstrumentationRegistry.getInstrumentation();
        MainActivity activity = (MainActivity) runner.startActivitySync(
                new Intent(runner.getTargetContext(), MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        AtomicBoolean saved = new AtomicBoolean(false);
        AtomicReference<AlertDialog> viewing = new AtomicReference<>();
        runner.runOnMainSync(() -> {
            AlertDialog preview = MissionMap.show(activity, 37.5665, 126.9780, 50, () -> saved.set(true));
            assertTrue(preview.isShowing());
            preview.getButton(AlertDialog.BUTTON_NEGATIVE).performClick();
        });
        runner.waitForIdleSync();
        assertFalse(saved.get());
        runner.runOnMainSync(() -> {
            AlertDialog confirmed = MissionMap.show(activity, 37.5665, 126.9780, 50, () -> saved.set(true));
            Button save = confirmed.getButton(AlertDialog.BUTTON_POSITIVE);
            assertEquals("이 위치로 만들기", save.getText().toString());
            save.performClick();
        });
        runner.waitForIdleSync();
        assertTrue(saved.get());
        runner.runOnMainSync(() -> {
            AlertDialog member = MissionMap.show(activity, 37.5665, 126.9780, 50, null);
            assertEquals("닫기", member.getButton(AlertDialog.BUTTON_POSITIVE).getText().toString());
            assertEquals("내 위치 확인", member.getButton(AlertDialog.BUTTON_NEUTRAL).getText().toString());
            viewing.set(member);
        });
        runner.waitForIdleSync();
        if ("true".equals(InstrumentationRegistry.getArguments().getString("mapScreenshot"))) {
            android.os.SystemClock.sleep(5500);
            try (var output = new java.io.FileOutputStream(new java.io.File(activity.getCacheDir(), "mission-map-preview.png"))) {
                assertTrue(runner.getUiAutomation().takeScreenshot().compress(android.graphics.Bitmap.CompressFormat.PNG, 100, output));
            }
        }
        runner.runOnMainSync(() -> {
            viewing.get().dismiss();
            activity.finish();
        });
        runner.waitForIdleSync();
    }
}
