package com.haddol7.mission;

import android.location.Location;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;

import java.util.concurrent.Executor;
import java.util.function.Consumer;

final class CaptureScreen implements AutoCloseable {
    private static final long POLL_MS = 5_000L;
    private static final long TIMEOUT_MS = 120_000L;
    // The Edge has 125 s to capture. Allow its result to be posted and polled before cancelling.
    private static final long CAPTURE_TIMEOUT_MS = 150_000L;
    private static final long MIN_GUIDE_DISPLAY_MS = 1_800L;
    private static final long GUIDE_SWITCH_MS = 350L;
    private static final long GUIDE_SILENCE_MS = 4_500L;
    private static final long OUTLINE_SILENCE_MS = 4_500L;
    private final MainActivity activity;
    private final MissionApi api;
    private final Executor network;
    private final JSONObject mission;
    private final boolean registering;
    private final boolean closeup;
    private final Location location;
    private final Consumer<JSONObject> complete;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final long startedAt = SystemClock.elapsedRealtime();
    private final TextView status;
    private final TextView progress;
    private final Button finish;
    private final Button records;
    private final CapturePreview preview;
    private final CaptureTargets targets;
    private final LiveCamera camera;
    private volatile boolean closed;
    private String session = "";
    private long guideSeq = -1;
    private long lastOutlineFrame = -1;
    private String shownGuide = "", candidateGuide = "";
    private long shownGuideSince, candidateGuideSince;
    private boolean answering;
    private boolean connected;
    private boolean settling;
    private boolean resultReceived;
    private android.app.AlertDialog leaveDialog;
    private boolean ready;
    private boolean stored;
    private final Runnable expireGuide = this::expireEvidence;
    private final Runnable expireDisplay = this::expireDisplay;
    private final Runnable expireOutline = this::hideOutline;
    private final Runnable connectTimeout = () -> failed("영상 분석 장치에 연결하지 못했습니다. 연결 설정을 확인해 주세요.");
    private final Runnable captureTimeout = () -> failed("촬영 시간이 지났습니다. 같은 미션에서 다시 촬영해 주세요.");
    private final Runnable storeTimeout = this::unconfirmed;

    CaptureScreen(MainActivity activity, MissionApi api, Executor network, JSONObject mission, boolean registering, boolean closeup,
                  Location location, Consumer<JSONObject> complete, Runnable back, Runnable openRecords) {
        this.activity = activity;
        this.api = api;
        this.network = network;
        this.mission = mission;
        this.registering = registering;
        this.closeup = closeup;
        this.location = location;
        this.complete = complete;

        LinearLayout layout = activity.page();
        FrameLayout cameraPane = new FrameLayout(activity);
        preview = new CapturePreview(activity);
        cameraPane.addView(preview, new FrameLayout.LayoutParams(-1, -1));
        Button close = activity.button("‹  닫기", false, back);
        FrameLayout.LayoutParams closeSize = new FrameLayout.LayoutParams(-2,-2,Gravity.TOP | Gravity.START);
        closeSize.setMargins(activity.dp(8),activity.dp(4),0,0);
        cameraPane.addView(close,closeSize);
        if (!registering && !mission.isNull("reference_image_url")) {
            LinearLayout inset = new LinearLayout(activity);
            inset.setOrientation(LinearLayout.VERTICAL);
            inset.setBackgroundColor(MainActivity.INK);
            inset.setPadding(activity.dp(2), activity.dp(2), activity.dp(2), activity.dp(2));
            inset.addView(activity.thumbnailView(mission), new LinearLayout.LayoutParams(-1, activity.dp(48)));
            TextView caption = activity.label("기준 사진", 12, android.graphics.Color.WHITE);
            caption.setGravity(Gravity.CENTER);
            inset.addView(caption);
            inset.setContentDescription("목표 사진 보기");
            inset.setFocusable(true);
            inset.setOnClickListener(v -> {
                LinearLayout photo = new LinearLayout(activity);
                photo.setOrientation(LinearLayout.VERTICAL);
                activity.referencePhoto(photo, mission);
                new android.app.AlertDialog.Builder(activity).setTitle("찾을 타겟").setView(photo)
                        .setPositiveButton("촬영 계속", null).show();
            });
            FrameLayout.LayoutParams position = new FrameLayout.LayoutParams(activity.dp(76), -2, Gravity.TOP | Gravity.END);
            position.topMargin = position.rightMargin = activity.dp(8);
            cameraPane.addView(inset, position);
        }

        progress = activity.label("", 14, android.graphics.Color.WHITE);
        progress.setBackgroundColor(0xeb18292f);
        progress.setPadding(activity.dp(8), activity.dp(4), activity.dp(8), activity.dp(4));
        progress.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        progress.setVisibility(View.GONE);
        FrameLayout.LayoutParams progressParams = new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.START);
        progressParams.setMarginStart(activity.dp(8));
        progressParams.topMargin = activity.dp(60);
        cameraPane.addView(progress, progressParams);
        LinearLayout.LayoutParams previewParams = new LinearLayout.LayoutParams(-1, 0, 1f);
        layout.addView(cameraPane, previewParams);

        LinearLayout controls = new LinearLayout(activity);
        controls.setOrientation(LinearLayout.VERTICAL);
        controls.setBackgroundColor(0xea162320);
        controls.setPadding(activity.dp(14), activity.dp(6), activity.dp(14), activity.dp(8));
        cameraPane.addView(controls, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
        status = activity.label("카메라와 분석 장치를 연결하고 있습니다.", 16, android.graphics.Color.WHITE);
        status.setGravity(Gravity.CENTER_VERTICAL);
        status.setMinHeight(activity.dp(48));
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        camera = new LiveCamera(preview.renderer, listener);
        controls.addView(status);
        LinearLayout targetOptions = new LinearLayout(activity);
        targetOptions.setOrientation(LinearLayout.VERTICAL);
        targetOptions.setVisibility(View.GONE);
        Button toggleOptions = activity.button("촬영 방식", false, () ->
                targetOptions.setVisibility(targetOptions.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE));
        controls.addView(toggleOptions);
        controls.addView(targetOptions);
        targets = new CaptureTargets(activity, targetOptions, preview.overlay, status, main, camera::send, this::resetGuide);
        finish = activity.button("등록 완료", true, () -> {
            if (ready) submitCapture(MainActivity.object("type", "finish"));
        });
        finish.setVisibility(View.GONE);
        finish.setEnabled(false);
        controls.addView(finish);
        records = activity.button("촬영 기록 보기", false, openRecords);
        records.setVisibility(android.view.View.GONE);
        controls.addView(records);
    }

    void start(String iceUrl, String iceUsername, String iceCredential) {
        main.postDelayed(connectTimeout, TIMEOUT_MS);
        try {
            camera.start(activity, iceUrl, iceUsername, iceCredential);
        } catch (RuntimeException | UnsatisfiedLinkError e) {
            failed("이 기기에서 카메라 전송을 시작할 수 없습니다.");
        }
    }

    private final LiveCamera.Listener listener = new LiveCamera.Listener() {
        @Override public void offer(String sdp) { main.post(() -> registerOffer(sdp)); }

        @Override public void connected() {
            main.post(() -> {
                if (closed || settling) return;
                connected = true;
                main.removeCallbacks(connectTimeout);
                main.removeCallbacks(captureTimeout);
                main.postDelayed(captureTimeout, CAPTURE_TIMEOUT_MS);
                targets.connected();
                status.setText(registering
                        ? (closeup ? "볼트나 접합부처럼 구별되는 부분을 가까이에서 담아 주세요."
                                   : "타겟의 전체 모습을 사각형 안에 맞춰 주세요.")
                        : "타겟을 비추고 천천히 움직이세요. 자동으로 판정해요.");
            });
        }

        @Override public void frameSize(int width, int height) {
            main.post(() -> {
                if (!closed) preview.videoSize(width, height);
            });
        }

        @Override public void message(JSONObject message) { main.post(() -> receive(message)); }
        @Override public void failed(String message) { main.post(() -> {
            if (closed) return;
            if (settling) status.setText("영상 연결이 끊겼어요. 서버에서 저장 결과를 확인하고 있어요.");
            else CaptureScreen.this.failed(message);
        }); }
    };

    private void registerOffer(String sdp) {
        if (closed) return;
        JSONObject body = MainActivity.object("purpose", registering ? "register" : "verify",
                "framing", closeup ? "detail" : "auto",
                "offer", MainActivity.object("type", "offer", "sdp", sdp));
        String route = "missions/" + mission.optString("id") + "/sessions/";
        network.execute(() -> {
            try {
                if (mission.optBoolean("gps_enabled")) {
                    CurrentLocation.putFix(body, location, Math.min(30, mission.optInt("radius_m", 50)));
                }
                JSONObject response = api.post(route, body);
                String id = response.getString("id");
                if (closed) cancelNow(id);
                else main.post(() -> sessionOpened(id));
            } catch (Exception e) {
                main.post(() -> failed(MainActivity.errorMessage(e)));
            }
        });
    }

    void sessionOpened(String id) {
        if (closed) { cancel(id); return; }
        session = id;
        main.postDelayed(this::poll, POLL_MS);
    }

    private void poll() {
        if (closed || session.isEmpty()) return;
        final String id = session;
        network.execute(() -> {
            try {
                JSONObject sessionState = api.get("sessions/" + id + "/");
                main.post(() -> pollResult(sessionState));
            } catch (Exception e) {
                main.post(() -> {
                    if (closed) return;
                    if (e instanceof MissionApi.RequestException
                            && ((MissionApi.RequestException) e).status < 500) {
                        if (settling) unconfirmed();
                        else failed(MainActivity.errorMessage(e));
                    } else {
                        status.setText("서버 연결을 다시 확인하고 있습니다.");
                        main.postDelayed(this::poll, POLL_MS);
                    }
                });
            }
        });
    }

    private void pollResult(JSONObject state) {
        if (closed) return;
        String code = state.optString("status");
        switch (code) {
            case "registered": case "approved": case "rejected": case "review": case "retry":
            case "failed": case "cancelled": case "canceled": case "expired":
                stored = true;
                complete.accept(state);
                return;
            default:
                JSONObject answer = state.optJSONObject("answer");
                if (answer != null && !answering && !answer.optString("sdp").isEmpty()) {
                    answering = true;
                    camera.acceptAnswer(answer.optString("sdp"));
                }
                main.postDelayed(this::poll, POLL_MS);
        }
    }

    void receive(JSONObject message) {
        if (closed) return;
        String type = message.optString("type");
        String sourceSession = message.optString("session_id");
        if (session.isEmpty() || !session.equals(sourceSession)) return;
        if ("result".equals(type)) {
            awaitResult();
            resultReceived = true;
            dismissLeaveDialog();
            records.setVisibility(android.view.View.VISIBLE);
            status.setText("분석 결과가 도착했어요. 서버에서 저장 여부를 확인하고 있어요.");
            return;
        }
        if ("candidates".equals(type)) {
            if (!settling) targets.receive(message);
            return;
        }
        if ("observation".equals(type)) {
            if (!registering && !settling && targets.capturing()) showObservation(message);
            return;
        }
        if ("framing".equals(type)) {
            if (!settling && targets.capturing() && guideSeq <= 0) {
                status.setText(message.optString("reason"));
            }
            return;
        }
        long current = message.optLong("seq", -1);
        if (!"guide".equals(type) || settling || current <= guideSeq) return;
        guideSeq = current;
        if (!targets.capturing()) return;
        ready = message.optBoolean("ready");
        long lifetime = Math.max(1L, Math.min(5_000L, message.optLong("ttl_ms", 2_000L)));
        long frame = message.optLong("source_frame_id", -1);
        if (!registering && ready) {
            if (frame > 0) submitCapture(MainActivity.object("type", "finish", "guide_seq", current, "source_frame_id", frame));
            return;
        }
        showObservation(message);
        renderGuide(message.optString("direction"), message.optString("reason"), ready, message.optDouble("motion_scale"));
        if (registering) {
            finish.setVisibility(ready ? View.VISIBLE : View.GONE);
            finish.setEnabled(connected && ready);
        }
        main.removeCallbacks(expireGuide);
        main.postDelayed(expireGuide, lifetime);
    }

    private void resetGuide() {
        progress.setVisibility(View.GONE);
        expireEvidence();
        hideOutline();
        main.removeCallbacks(expireOutline);
        finish.setVisibility(View.GONE);
        main.removeCallbacks(expireDisplay);
        shownGuide = candidateGuide = "";
        preview.overlay.direction("");
    }

    private void expireEvidence() {
        main.removeCallbacks(expireGuide);
        ready = false;
        if (registering) hideOutline();
        finish.setEnabled(false);
    }

    private void hideOutline() {
        preview.overlay.observedObject(null);
    }

    private void showObservation(JSONObject message) {
        long frame = message.optLong("source_frame_id");
        boolean fresh = frame > 0;
        if (!registering) {
            if (!fresh || frame <= lastOutlineFrame) return;
            lastOutlineFrame = frame;
            main.removeCallbacks(expireOutline);
            long ttl = "observation".equals(message.optString("type"))
                    ? message.optLong("ttl_ms", OUTLINE_SILENCE_MS) : OUTLINE_SILENCE_MS;
            main.postDelayed(expireOutline, Math.max(1L, Math.min(OUTLINE_SILENCE_MS, ttl)));
        }
        preview.overlay.observedObject(fresh ? CapturePreview.readBox(message.optJSONArray("object_region"), true) : null);
        int count = message.optInt("captured_views", -1);
        int goal = message.optInt("required_views", 0);
        if (!registering || !fresh || count < 0 || goal < 1) return;
        String text = "확보한 각도 " + count + "개 / 목표 " + goal + "개";
        if (!text.contentEquals(progress.getText())) progress.setText(text);
        progress.setVisibility(View.VISIBLE);
    }

    private void expireDisplay() {
        if (closed || settling || !targets.capturing()) return;
        if (registering) resetGuide();
        else {
            shownGuide = candidateGuide = "";
            preview.overlay.direction("");
        }
        status.setText("영상을 기다리고 있어요. 타겟을 화면에 유지하세요.");
    }

    private String directionText(String direction) {
        switch (direction) {
            case "left": return "왼쪽으로 천천히 이동하세요.";
            case "right": return "오른쪽으로 천천히 이동하세요.";
            case "up": return "카메라를 조금 높이세요.";
            case "down": return "카메라를 조금 낮추세요.";
            case "closer": return "타겟에 조금 더 가까이 가세요.";
            default: return "";
        }
    }

    private void renderGuide(String direction, String reason, boolean actionable, double motionScale) {
        String instruction = directionText(direction);
        if (registering && !instruction.isEmpty()) {
            if (!"closer".equals(direction) && motionScale >= 1) instruction += " 이번에는 조금 더 이동하세요.";
        } else if (!reason.isEmpty()) {
            instruction = reason;
        }
        if (instruction.isEmpty()) return;
        String key = direction + ":" + instruction;
        long now = SystemClock.elapsedRealtime();
        if (shownGuide.equals(key)) {
            candidateGuide = "";
        } else {
            if (!candidateGuide.equals(key)) {
                candidateGuide = key;
                candidateGuideSince = now;
            }
            boolean stopMoving = !registering && "hold".equals(direction) && !shownGuide.startsWith("hold:");
            if (shownGuide.isEmpty() || actionable || stopMoving || (now - shownGuideSince >= MIN_GUIDE_DISPLAY_MS
                    && now - candidateGuideSince >= GUIDE_SWITCH_MS)) {
                shownGuide = key;
                shownGuideSince = now;
                status.setText(instruction);
                preview.overlay.direction(direction);
            }
        }
        main.removeCallbacks(expireDisplay);
        main.postDelayed(expireDisplay, GUIDE_SILENCE_MS);
    }

    private void submitCapture(JSONObject decision) {
        if (closed || settling || !connected || !targets.capturing()) return;
        if (!camera.send(decision)) {
            status.setText("Edge 연결을 확인해 주세요.");
            return;
        }
        awaitResult();
    }

    void awaitResult() {
        if (settling) return;
        settling = true;
        targets.lock();
        main.removeCallbacks(connectTimeout);
        main.removeCallbacks(captureTimeout);
        main.postDelayed(storeTimeout, TIMEOUT_MS);
        resetGuide();
        status.setText(registering ? "등록한 타겟을 저장하고 있어요."
                : "촬영 근거를 확인했어요. 인증 결과를 저장하고 있어요.");
    }

    private void failed(String reason) {
        if (closed) return;
        JSONObject failure = MainActivity.object("status", "failed", "reason", reason,
                "elapsed_ms", SystemClock.elapsedRealtime() - startedAt);
        complete.accept(failure);
    }

    boolean awaitingResult() { return settling && !stored; }

    String interruptedNotice() {
        if (!settling) return "촬영을 중단했어요. 미션에서 다시 촬영할 수 있어요.";
        return resultReceived ? "분석 결과가 도착했어요. 저장된 결과는 촬영 기록에서 확인하세요."
                : "결과를 받기 전에 촬영 화면을 벗어났어요. 촬영 기록을 확인하고, 기록이 없으면 다시 촬영하세요.";
    }

    void requestLeave(Runnable leave) {
        if (closed) return;
        if (!awaitingResult() || resultReceived) { leave.run(); return; }
        if (leaveDialog != null && leaveDialog.isShowing()) return;
        leaveDialog = new android.app.AlertDialog.Builder(activity)
                .setTitle("결과를 기다리고 있어요")
                .setMessage("지금 나가면 영상 연결이 끊겨 다시 촬영해야 할 수 있어요.")
                .setNegativeButton("나가기", (dialog, which) -> leave.run())
                .setPositiveButton("계속 기다리기", null).create();
        leaveDialog.setOnDismissListener(dialog -> { if (leaveDialog == dialog) leaveDialog = null; });
        leaveDialog.show();
    }

    private void dismissLeaveDialog() {
        if (leaveDialog != null) leaveDialog.dismiss();
    }

    private void unconfirmed() {
        if (closed) return;
        complete.accept(MainActivity.object("status", "unconfirmed", "reason",
                "촬영 요청은 보냈지만 아직 결과를 확인할 수 없어요. 잠시 뒤 미션 목록을 다시 확인하세요."));
    }

    @Override public void close() {
        if (closed) return;
        closed = true;
        dismissLeaveDialog();
        targets.lock();
        main.removeCallbacksAndMessages(null);
        camera.close();
        if (!settling && !stored && !session.isEmpty()) cancel(session);
    }

    private void cancel(String id) {
        if (!networkIsAvailable()) return;
        network.execute(() -> cancelNow(id));
    }

    private boolean networkIsAvailable() {
        return !(network instanceof java.util.concurrent.ExecutorService)
                || !((java.util.concurrent.ExecutorService) network).isShutdown();
    }

    private void cancelNow(String id) {
        try {
            api.post("sessions/" + id + "/cancel/", new JSONObject());
        } catch (Exception ignored) {
            // The server will expire abandoned capture sessions.
        }
    }
}
