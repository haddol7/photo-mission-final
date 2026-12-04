package com.haddol7.mission;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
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
import org.webrtc.SurfaceViewRenderer;

import java.util.concurrent.Executor;
import java.util.function.Consumer;

final class CaptureScreen implements AutoCloseable {
    private static final long POLL_MS = 5_000L;
    private static final long TIMEOUT_MS = 120_000L;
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
    private final Button finish;
    private final Aim aim;
    private final LiveCamera camera;
    private volatile boolean closed;
    private String session = "";
    private long guideSeq = -1;
    private boolean answering;
    private boolean connected;
    private boolean settling;
    private boolean ready;
    private boolean stored;
    private final Runnable expireGuide = this::clearGuide;
    private final Runnable connectTimeout = () -> failed("영상 분석 장치에 연결하지 못했습니다. 연결 설정을 확인해 주세요.");
    private final Runnable captureTimeout = () -> failed("촬영 시간이 지났습니다. 같은 미션에서 다시 촬영해 주세요.");
    private final Runnable storeTimeout = () -> failed("저장 확인이 지연됩니다. 미션의 인증 내역을 먼저 확인해 주세요.");

    CaptureScreen(MainActivity activity, MissionApi api, Executor network, JSONObject mission, boolean registering, boolean closeup,
                  Location location, Consumer<JSONObject> complete, Runnable back) {
        this.activity = activity;
        this.api = api;
        this.network = network;
        this.mission = mission;
        this.registering = registering;
        this.closeup = closeup;
        this.location = location;
        this.complete = complete;

        LinearLayout layout = activity.page();
        activity.top(layout, closeup ? "가까운 부위 등록" : (registering ? "목표 등록" : "미션 인증"), "닫기", back);
        TextView title = activity.label(mission.optString("name"), 18, MainActivity.INK);
        layout.addView(title);
        if (!registering && !mission.isNull("reference_image_url")) {
            layout.addView(activity.button("목표 사진 보기", false, () -> {
                LinearLayout photo = new LinearLayout(activity);
                photo.setOrientation(LinearLayout.VERTICAL);
                activity.referencePhoto(photo, mission);
                new android.app.AlertDialog.Builder(activity).setTitle("찾을 물체").setView(photo)
                        .setPositiveButton("촬영 계속", null).show();
            }));
        }

        FrameLayout cameraFrame = new FrameLayout(activity);
        cameraFrame.setBackgroundColor(Color.parseColor("#172B27"));
        SurfaceViewRenderer preview = new SurfaceViewRenderer(activity);
        cameraFrame.addView(preview, new FrameLayout.LayoutParams(-1, -1));
        aim = new Aim(activity);
        cameraFrame.addView(aim, new FrameLayout.LayoutParams(-1, -1));
        LinearLayout.LayoutParams previewParams = new LinearLayout.LayoutParams(-1, 0, 1f);
        previewParams.topMargin = activity.dp(12);
        layout.addView(cameraFrame, previewParams);

        status = activity.label("카메라와 분석 장치를 연결하고 있습니다.", 14, MainActivity.MUTED);
        status.setGravity(Gravity.CENTER_VERTICAL);
        status.setMinHeight(activity.dp(48));
        layout.addView(status);
        finish = activity.button(registering ? "등록 완료" : "인증 요청", true, this::finishCapture);
        finish.setEnabled(false);
        layout.addView(finish);
        camera = new LiveCamera(preview, listener);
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
                if (closed) return;
                connected = true;
                main.removeCallbacks(connectTimeout);
                main.removeCallbacks(captureTimeout);
                main.postDelayed(captureTimeout, TIMEOUT_MS);
                camera.send(MainActivity.object("type", "roi", "x", 0.2, "y", 0.2, "w", 0.6, "h", 0.6));
                status.setText(registering
                        ? (closeup ? "볼트나 접합부처럼 구별되는 부분을 가까이에서 담아 주세요."
                                   : "목표 물체의 전체 모습을 사각형 안에 맞춰 주세요.")
                        : "등록 사진과 같은 부분을 사각형 안에 맞춰 주세요.");
                finish.setEnabled(ready);
            });
        }

        @Override public void frameSize(int width, int height) {
            main.post(() -> {
                if (!closed) aim.videoSize(width, height);
            });
        }

        @Override public void message(JSONObject message) { main.post(() -> receive(message)); }
        @Override public void failed(String message) { main.post(() -> CaptureScreen.this.failed(message)); }
    };

    private void registerOffer(String sdp) {
        if (closed) return;
        JSONObject body = MainActivity.object("purpose", registering ? "register" : "verify",
                "framing", closeup ? "detail" : "auto",
                "offer", MainActivity.object("type", "offer", "sdp", sdp));
        String route = "missions/" + mission.optString("id") + "/sessions/";
        network.execute(() -> {
            try {
                if (mission.optBoolean("gps_enabled") && (registering || location != null)) {
                    try {
                        CurrentLocation.putFix(body, location, Math.min(30, mission.optInt("radius_m", 50)));
                    } catch (CurrentLocation.InvalidFix error) {
                        if (registering) throw error;
                    }
                }
                JSONObject response = api.post(route, body);
                String id = response.getString("id");
                if (closed) cancelNow(id);
                else main.post(() -> {
                    if (closed) {
                        cancel(id);
                        return;
                    }
                    session = id;
                    main.postDelayed(this::poll, POLL_MS);
                });
            } catch (Exception e) {
                main.post(() -> failed(MainActivity.errorMessage(e)));
            }
        });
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
                        failed(MainActivity.errorMessage(e));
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

    private void receive(JSONObject message) {
        if (closed) return;
        String type = message.optString("type");
        if ("result".equals(type)) {
            main.removeCallbacks(expireGuide);
            main.removeCallbacks(captureTimeout);
            main.removeCallbacks(storeTimeout);
            main.postDelayed(storeTimeout, TIMEOUT_MS);
            status.setText("서버 저장 결과를 확인하고 있습니다.");
            settling = true;
            finish.setEnabled(false);
            aim.direction("");
            return;
        }
        String sourceSession = message.optString("session_id");
        if ("framing".equals(type)) {
            if (!settling && guideSeq <= 0 && session.equals(sourceSession)) {
                status.setText(message.optString("reason"));
            }
            return;
        }
        long current = message.optLong("seq", -1);
        if (!"guide".equals(type) || settling || current <= guideSeq
                || (!sourceSession.isEmpty() && !sourceSession.equals(session))) return;
        guideSeq = current;
        ready = message.optBoolean("ready");
        String direction = message.optString("direction");
        aim.direction(direction);
        String detail = message.optString("reason", "");
        status.setText(detail.trim().isEmpty() ? guidance(direction) : detail);
        finish.setText(registering ? "등록 완료" : ready ? "인증 요청" : "현재 장면으로 판정 요청");
        finish.setEnabled(connected && (!registering || ready));
        main.removeCallbacks(expireGuide);
        long lifetime = Math.max(250L, Math.min(5_000L, message.optLong("ttl_ms", 2_000L)));
        main.postDelayed(expireGuide, lifetime);
    }

    private void clearGuide() {
        if (closed || settling) return;
        ready = false;
        aim.direction("");
        finish.setEnabled(false);
        status.setText("촬영 안내를 기다리고 있습니다.");
    }

    private String guidance(String direction) {
        switch (direction) {
            case "left": return "대상을 화면에 두고 왼쪽으로 이동해 주세요.";
            case "right": return "대상을 화면에 두고 오른쪽으로 이동해 주세요.";
            case "up": return "카메라를 위로 이동해 주세요.";
            case "down": return "카메라를 아래로 이동해 주세요.";
            case "closer": return "구별되는 부분이 크게 보이도록 가까이 이동해 주세요.";
            default: return ready ? "필요한 촬영 장면을 모았습니다." : "목표를 사각형 안에 맞춰 주세요.";
        }
    }

    private void finishCapture() {
        if (closed || settling || !connected) return;
        if (!registering && !ready) {
            new android.app.AlertDialog.Builder(activity).setMessage("아직 촬영 근거가 부족합니다. 현재 장면으로 판정을 요청할까요?")
                    .setNegativeButton("촬영 계속", null).setPositiveButton("판정 요청", (d,w) -> submitCapture()).show();
            return;
        }
        submitCapture();
    }

    private void submitCapture() {
        if (closed || settling || !connected) return;
        if (!camera.send(MainActivity.object("type", "finish"))) {
            status.setText("Edge 연결을 확인해 주세요.");
            return;
        }
        settling = true;
        main.removeCallbacks(captureTimeout);
        main.postDelayed(storeTimeout, TIMEOUT_MS);
        main.removeCallbacks(expireGuide);
        finish.setEnabled(false);
        aim.direction("");
        status.setText("분석 결과를 저장하고 있습니다.");
    }

    private void failed(String reason) {
        if (closed) return;
        JSONObject failure = MainActivity.object("status", "failed", "reason", reason,
                "elapsed_ms", SystemClock.elapsedRealtime() - startedAt);
        complete.accept(failure);
    }

    @Override public void close() {
        if (closed) return;
        closed = true;
        main.removeCallbacksAndMessages(null);
        camera.close();
        if (!stored && !session.isEmpty()) cancel(session);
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

    private static final class Aim extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF box = new RectF();
        private int videoWidth;
        private int videoHeight;
        private String direction = "";

        Aim(Context context) {
            super(context);
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        }

        void videoSize(int width, int height) {
            videoWidth = width;
            videoHeight = height;
            invalidate();
        }

        void direction(String value) {
            direction = value;
            invalidate();
        }

        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            float width = getWidth();
            float height = getHeight();
            if (videoWidth > 0 && videoHeight > 0) {
                float scale = Math.min(width / videoWidth, height / videoHeight);
                width = scale * videoWidth;
                height = scale * videoHeight;
            }
            float cx = getWidth() / 2f;
            float cy = getHeight() / 2f;
            box.set(cx - width * 0.3f, cy - height * 0.3f,
                    cx + width * 0.3f, cy + height * 0.3f);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(4f);
            paint.setColor(Color.WHITE);
            canvas.drawRoundRect(box, 16f, 16f, paint);
            String arrow;
            switch (direction) {
                case "left": arrow = "←"; break;
                case "right": arrow = "→"; break;
                case "up": arrow = "↑"; break;
                case "down": arrow = "↓"; break;
                case "closer": arrow = "가까이"; break;
                default: return;
            }
            float size = Math.min(width, height) * 0.18f;
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(Color.argb(190, 12, 57, 48));
            canvas.drawCircle(cx, cy, size * 0.67f, paint);
            paint.setColor(Color.WHITE);
            paint.setTextSize("closer".equals(direction) ? size * 0.31f : size);
            paint.setTextAlign(Paint.Align.CENTER);
            canvas.drawText(arrow, cx, cy - (paint.ascent() + paint.descent()) / 2f, paint);
        }
    }
}
