package com.haddol7.mission;

import android.graphics.RectF;
import android.os.Handler;
import android.os.SystemClock;
import android.view.MotionEvent;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.function.Predicate;

/** Lets the user choose the pixels the existing capture engine should inspect. */
final class CaptureTargets implements CapturePreview.Touch {
    private enum Mode { CENTER, ENTER_SEARCH, SEARCH, WAIT_CHOICE, MANUAL, WAIT_ROI, WAIT_CENTER, SELECTED, UNSYNCED }
    private final MainActivity activity;
    private final CapturePreview.Overlay overlay;
    private final TextView status;
    private final Predicate<JSONObject> send;
    private final Runnable resetGuide;
    private final Handler main;
    private final Button search, manual, center;
    private final HorizontalScrollView scroll;
    private final LinearLayout list;
    private boolean connected, locked;
    private Mode mode = Mode.CENTER;
    private List<CapturePreview.Choice> choices = Collections.emptyList();
    private RectF region = CapturePreview.center();
    private long snapshot = -1, expires;
    private final Runnable expire = this::expireSnapshot;
    private final Runnable timeout = this::commandTimedOut;

    CaptureTargets(MainActivity activity, LinearLayout layout, FrameLayout cameraPane, CapturePreview.Overlay overlay, TextView status,
                   Handler main, Predicate<JSONObject> send, Runnable resetGuide) {
        this.activity = activity;
        this.overlay = overlay;
        this.status = status;
        this.send = send;
        this.main = main;
        this.resetGuide = resetGuide;
        overlay.touch = this;
        LinearLayout row = new LinearLayout(activity);
        search = activity.button("후보 찾기", false, this::search);
        manual = activity.button("직접 지정", false, this::startManual);
        center = activity.button("중앙 촬영", false, this::center);
        for (Button button : new Button[]{center, search, manual}) {
            button.setMinWidth(0);
            button.setMinimumWidth(0);
            button.setPadding(0, 0, 0, 0);
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -2, 1);
            if (button != center) params.setMarginStart(activity.dp(6));
            row.addView(button, params);
        }
        layout.addView(row);
        scroll = new HorizontalScrollView(activity);
        list = new LinearLayout(activity);
        scroll.addView(list);
        cameraPane.addView(scroll, new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.START));
        render();
    }

    boolean capturing() { return mode == Mode.CENTER || mode == Mode.SELECTED; }
    void connected() { connected = true; render(); }
    void lock() {
        locked = true;
        main.removeCallbacks(expire);
        main.removeCallbacks(timeout);
        overlay.touch = null;
        clearChoices();
        render();
    }

    private boolean waiting() {
        return mode == Mode.ENTER_SEARCH || mode == Mode.WAIT_CHOICE || mode == Mode.WAIT_ROI || mode == Mode.WAIT_CENTER;
    }

    private void search() {
        command(MainActivity.object("type", "search", "enabled", true), Mode.ENTER_SEARCH, "화면에서 타겟 후보를 찾고 있습니다.");
    }

    private void center() {
        command(MainActivity.object("type", "search", "enabled", false), Mode.WAIT_CENTER, "중앙 촬영으로 돌아가고 있습니다.");
    }

    private void startManual() {
        if (!connected || locked || waiting()) return;
        mode = Mode.MANUAL;
        resetGuide.run();
        region = null;
        clearChoices();
        render();
        status.setText("타겟를 누르거나 타겟 주위를 드래그해 주세요.");
    }

    @Override public void manual(RectF box) {
        if (mode != Mode.MANUAL) return;
        command(MainActivity.object("type", "roi", "x", (double) box.left, "y", (double) box.top,
                "w", (double) box.width(), "h", (double) box.height()), Mode.WAIT_ROI, "지정한 영역을 적용하고 있습니다.");
    }

    @Override public void candidate(long frame, int id) {
        if (mode != Mode.SEARCH || frame != snapshot || SystemClock.elapsedRealtime() >= expires) return;
        for (CapturePreview.Choice choice : choices) {
            if (choice.id == id) {
                command(MainActivity.object("type", "select_candidate", "source_frame_id", frame, "id", id),
                        Mode.WAIT_CHOICE, "선택한 후보를 확인하고 있습니다.");
                return;
            }
        }
    }

    private void command(JSONObject data, Mode next, String instruction) {
        if (!connected || locked || waiting()) return;
        if (!send.test(data)) {
            status.setText("촬영 장치 연결을 확인해 주세요.");
            return;
        }
        mode = next;
        resetGuide.run();
        clearChoices();
        region = null;
        render();
        status.setText(instruction);
        main.removeCallbacks(timeout);
        main.postDelayed(timeout, 6000);
    }

    void receive(JSONObject data) {
        if (locked || !connected) return;
        String next = data.optString("mode");
        long number = data.optLong("source_frame_id", -1);
        String reason = data.optString("reason");
        switch (next) {
            case "search":
                if (mode != Mode.ENTER_SEARCH && mode != Mode.SEARCH && mode != Mode.WAIT_CHOICE) return;
                if (number < snapshot || number < 0) return;
                if (mode == Mode.WAIT_CHOICE && !"stale_selection".equals(data.optString("code"))) return;
                mode = Mode.SEARCH;
                main.removeCallbacks(timeout);
                main.removeCallbacks(expire);
                snapshot = number;
                long ttl = Math.max(0, Math.min(2000, data.optLong("ttl_ms", 0)));
                expires = SystemClock.elapsedRealtime() + ttl;
                List<CapturePreview.Choice> proposed = new ArrayList<>();
                JSONArray boxes = data.optJSONArray("boxes");
                for (int i = 0; ttl > 0 && boxes != null && i < boxes.length(); i++) {
                    CapturePreview.Choice choice = CapturePreview.Choice.read(boxes.optJSONObject(i));
                    if (choice != null) proposed.add(choice);
                }
                choices = proposed;
                region = null;
                render();
                main.postDelayed(expire, ttl);
                status.setText(reason.isEmpty() ? (choices.isEmpty() ? "타겟를 찾는 중입니다. 직접 영역을 지정할 수도 있습니다." : "촬영할 타겟를 선택해 주세요.") : reason);
                break;
            case "selected":
                if (mode != Mode.WAIT_CHOICE && mode != Mode.WAIT_ROI) return;
                RectF selected = CapturePreview.readBox(data.optJSONArray("region"), true);
                if (selected == null) return;
                apply(Mode.SELECTED, selected, reason.isEmpty() ? "선택한 타겟를 촬영해 주세요." : reason);
                break;
            case "center":
                if (mode == Mode.WAIT_CENTER) apply(Mode.CENTER, CapturePreview.center(), reason.isEmpty() ? "타겟를 중앙에 맞춰 주세요." : reason);
                break;
            case "unavailable":
                if (mode != Mode.ENTER_SEARCH && mode != Mode.SEARCH && mode != Mode.WAIT_CHOICE) return;
                apply(Mode.CENTER, CapturePreview.center(), reason.isEmpty() ? "후보 검색을 사용할 수 없어 중앙 촬영으로 돌아왔습니다." : reason);
                break;
        }
    }

    private void commandTimedOut() {
        if (mode == Mode.WAIT_CHOICE) {
            apply(Mode.SEARCH, null, "후보가 바뀌었습니다. 최신 화면에서 다시 선택해 주세요.");
            return;
        }
        if (waiting()) apply(Mode.UNSYNCED, null, "응답이 지연됩니다. 중앙 촬영으로 돌아가거나 다시 선택해 주세요.");
    }

    private void apply(Mode next, RectF box, String instruction) {
        main.removeCallbacks(timeout);
        mode = next;
        region = box;
        clearChoices();
        resetGuide.run();
        render();
        status.setText(instruction);
    }

    private void clearChoices() {
        choices = Collections.emptyList();
        expires = 0;
        main.removeCallbacks(expire);
    }

    private void expireSnapshot() {
        if (mode != Mode.SEARCH || locked) return;
        clearChoices();
        render();
        status.setText("최신 후보 화면을 기다리고 있습니다.");
    }

    private void render() {
        boolean edit = connected && !locked && !waiting();
        center.setSelected(connected && !locked && mode == Mode.CENTER);
        search.setSelected(connected && !locked && mode == Mode.SEARCH);
        manual.setSelected(connected && !locked && mode == Mode.MANUAL);
        search.setEnabled(edit && mode != Mode.SEARCH);
        manual.setEnabled(edit && mode != Mode.MANUAL);
        center.setEnabled(edit && mode != Mode.CENTER);
        overlay.state(region, mode == Mode.SELECTED, !locked && mode == Mode.MANUAL, snapshot, choices);
        while (list.getChildCount() > choices.size()) list.removeViewAt(list.getChildCount()-1);
        for (int i = 0; i < choices.size(); i++) {
            CapturePreview.Choice choice = choices.get(i);
            Button button = (Button) list.getChildAt(i);
            if (button == null) {
                button = activity.button("", false, () -> {});
                button.setTag(new long[]{-1, -1, -1, -1});
                // Freeze the displayed identity at touch-down even if a new candidate list arrives during a tap.
                button.setOnTouchListener((v, e) -> {
                    long[] displayed = (long[]) v.getTag();
                    if (e.getActionMasked() == MotionEvent.ACTION_DOWN) {
                        displayed[2] = displayed[0];
                        displayed[3] = displayed[1];
                    }
                    if (e.getActionMasked() == MotionEvent.ACTION_CANCEL) displayed[2] = -1;
                    return false;
                });
                button.setOnClickListener(v -> {
                    long[] displayed = (long[]) v.getTag();
                    int slot = displayed[2] < 0 ? 0 : 2;
                    candidate(displayed[slot], (int) displayed[slot+1]);
                    displayed[2] = -1;
                });
                list.addView(button);
            }
            long[] displayed = (long[]) button.getTag();
            displayed[0] = snapshot;
            displayed[1] = choice.id;
            button.setText(choice.title());
        }
        scroll.setVisibility(choices.isEmpty() ? View.GONE : View.VISIBLE);
    }
}
