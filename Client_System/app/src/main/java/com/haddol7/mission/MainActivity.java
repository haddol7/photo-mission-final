package com.haddol7.mission;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.location.Location;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

public final class MainActivity extends Activity {
    static final int INK = Color.rgb(24, 45, 39);
    static final int MUTED = Color.rgb(75, 99, 88);
    private static final int GREEN = Color.rgb(23, 94, 82);
    private static final int PAGE = Color.rgb(247, 248, 244);
    private static final int TINT = Color.rgb(226, 237, 230);
    private static final int REQUEST_CAMERA = 12;
    private static final int REQUEST_LOCATION = 13;
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private LoginStore login;
    private MissionApi api;
    private String username = "";
    private String iceUrl = "";
    private String iceUsername = "";
    private String iceCredential = "";
    private Runnable back = () -> {};
    private Runnable cameraPermissionAction;
    private Runnable locationPermissionAction;
    private Runnable locationPermissionDeniedAction;
    private CurrentLocation locationTask;
    private CaptureScreen capture;
    private Runnable captureBack;
    private int pageVersion;
    private boolean busy;

    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        login = new LoginStore(this);
        try {
            JSONObject relay = new JSONObject(login.readSecret("relay"));
            iceUrl = relay.optString("url");
            iceUsername = relay.optString("user");
            iceCredential = relay.optString("credential");
        } catch (JSONException ignored) { /* First launch has no saved relay. */ }
        String token = login.token();
        if (!token.isEmpty()) {
            try {
                api = new MissionApi(login.endpoint(), token);
                username = login.username();
                rooms();
                return;
            } catch (IllegalArgumentException e) {
                login.forget();
            }
        }
        signIn();
    }

    private void signIn() {
        back = this::finish;
        LinearLayout root = page();
        top(root, getString(R.string.app_name), "연결 설정", this::editIce);
        LinearLayout body = body(root);
        TextView intro = label("목표를 찾고 촬영으로 인증하세요", 24, INK);
        bold(intro);
        body.addView(intro);
        EditText user = input(body, "사용자 이름", "", InputType.TYPE_CLASS_TEXT);
        EditText password = input(body, "비밀번호", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        body.addView(button("로그인", true, () -> authenticate("login", login.endpoint(), value(user), password.getText().toString())));
        body.addView(button("회원가입", false, () -> authenticate("register", login.endpoint(), value(user), password.getText().toString())));
    }

    private void authenticate(String action, String endpoint, String account, String password) {
        if (account.isEmpty() || password.isEmpty()) {
            notifyUser("사용자 이름과 비밀번호를 입력해 주세요.");
            return;
        }
        final MissionApi publicApi;
        try {
            publicApi = new MissionApi(endpoint, "");
        } catch (IllegalArgumentException e) {
            notifyUser("연결 설정에서 미션 서버 주소를 확인해 주세요.");
            editIce();
            return;
        }
        call(() -> {
            JSONObject response = publicApi.post("auth/" + action + "/", object("username", account, "password", password));
            String token = response.getString("token");
            login.save(publicApi.endpoint(), response.optString("username", account), token);
            return new MissionApi(publicApi.endpoint(), token);
        }, authenticated -> {
            api = authenticated;
            username = login.username();
            rooms();
        });
    }

    private void account() {
        new AlertDialog.Builder(this).setTitle(username)
                .setItems(new String[]{"영상 연결 설정", "로그아웃"}, (dialog, which) -> {
                    if (which == 0) editIce();
                    else logout();
                }).show();
    }

    private void editIce() {
        LinearLayout form = dialogBody();
        EditText service = input(form, "미션 서버 주소", login.endpoint(), InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        service.setEnabled(api == null);
        if (api == null) {
            String publicUrl = BuildConfig.SERVICE_URL.isEmpty() ? "https://daejinha.pythonanywhere.com" : BuildConfig.SERVICE_URL;
            form.addView(button("공개 서버 주소 사용", false, () -> service.setText(publicUrl)));
        }
        EditText url = input(form, "STUN/TURN 주소 (선택)", iceUrl, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        EditText user = input(form, "TURN 사용자 이름", iceUsername, InputType.TYPE_CLASS_TEXT);
        EditText password = input(form, "TURN 비밀번호", iceCredential, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        new AlertDialog.Builder(this).setTitle("영상 연결").setView(form)
                .setNegativeButton("취소", null).setPositiveButton("적용", (dialog, which) -> {
                    String candidate = value(url);
                    if (!candidate.isEmpty() && !candidate.startsWith("stun:")
                            && !candidate.startsWith("turn:") && !candidate.startsWith("turns:")) {
                        notifyUser("stun:, turn:, turns: 주소를 입력해 주세요.");
                        return;
                    }
                    try {
                        new MissionApi(value(service), "");
                        login.saveConnection(value(service), object("url", candidate, "user", value(user),
                                "credential", password.getText().toString()).toString());
                        iceUrl = candidate;
                        iceUsername = value(user);
                        iceCredential = password.getText().toString();
                    } catch (Exception error) { notifyUser("연결 설정을 저장할 수 없습니다. 서버 주소를 확인해 주세요."); }
                }).show();
    }

    private void logout() {
        final MissionApi previous = api;
        login.forget();
        api = null;
        username = "";
        signIn();
        network.execute(() -> {
            try {
                previous.post("auth/logout/", new JSONObject());
            } catch (Exception ignored) {
                // A local sign-out remains possible when the server is unreachable.
            }
        });
    }

    private void rooms() {
        back = this::finish;
        LinearLayout root = page();
        top(root, "사진 미션", "계정", this::account);
        LinearLayout body = body(root);
        actionRow(body, "내 미션", this::rooms, "인증 기록", this::images);
        heading(body, "내 미션 공간");
        actionRow(body, "공간 만들기", this::createRoom, "코드로 참여", this::joinRoom);
        TextView progress = small(body, "목록을 불러오는 중입니다.");
        call(() -> api.list("rooms/"), rooms -> {
            body.removeView(progress);
            if (rooms.length() == 0) small(body, "개인 미션을 만들거나 초대 코드로 모임에 참여하세요.");
            for (int i = 0; i < rooms.length(); i++) {
                JSONObject room = rooms.optJSONObject(i);
                if (room == null) continue;
                card(body, room.optString("name"), kind(room.optString("kind")) + " / "
                        + (host(room) ? "운영 중" : "참여 중"), () -> room(room));
            }
        }, problem -> {
            progress.setText(errorMessage(problem));
            body.addView(button("다시 불러오기", false, this::rooms));
        });
    }

    private void createRoom() {
        LinearLayout form = dialogBody();
        EditText name = input(form, "공간 이름", "", InputType.TYPE_CLASS_TEXT);
        android.widget.RadioGroup options = new android.widget.RadioGroup(this);
        String[] labels = {"개인", "게임", "모임"};
        String[] kinds = {"personal", "game", "gathering"};
        for (int i = 0; i < labels.length; i++) {
            android.widget.RadioButton choice = new android.widget.RadioButton(this);
            choice.setId(i + 1);
            choice.setText(labels[i]);
            options.addView(choice);
        }
        options.check(1);
        form.addView(options);
        new AlertDialog.Builder(this).setTitle("미션 공간 만들기").setView(form)
                .setNegativeButton("취소", null).setPositiveButton("만들기", (dialog, which) -> {
                    String title = value(name);
                    if (title.isEmpty()) {
                        notifyUser("공간 이름을 입력해 주세요.");
                        return;
                    }
                    call(() -> api.post("rooms/", object("name", title,
                            "kind", kinds[options.getCheckedRadioButtonId() - 1])), this::room);
                }).show();
    }

    private void joinRoom() {
        LinearLayout form = dialogBody();
        EditText code = input(form, "초대 코드", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS);
        new AlertDialog.Builder(this).setTitle("미션 공간에 참여").setView(form)
                .setNegativeButton("취소", null).setPositiveButton("참여", (dialog, which) -> {
                    String invite = value(code);
                    if (invite.isEmpty()) {
                        notifyUser("초대 코드를 입력해 주세요.");
                        return;
                    }
                    call(() -> api.post("rooms/join/", object("invite_code", invite)), this::room);
                }).show();
    }

    private void room(JSONObject room) {
        back = this::rooms;
        LinearLayout root = page();
        top(root, room.optString("name"), "목록", this::rooms);
        LinearLayout body = body(root);
        if (host(room) && !room.optString("invite_code", "").isEmpty()
                && !room.isNull("invite_code")) {
            TextView invite = small(body, "초대 코드 " + room.optString("invite_code"));
            invite.setTextIsSelectable(true);
            body.addView(button("초대 코드 공유", false, () -> {
                android.content.Intent send = new android.content.Intent(android.content.Intent.ACTION_SEND);
                send.setType("text/plain");
                send.putExtra(android.content.Intent.EXTRA_TEXT, room.optString("name") + " 초대 코드 " + room.optString("invite_code"));
                startActivity(android.content.Intent.createChooser(send, "미션 공간 초대"));
            }));
        }
        if (host(room)) body.addView(button("미션 만들기", true, () -> createMission(room)));
        if (!"personal".equals(room.optString("kind"))) {
            body.addView(button("참여 현황", false, () -> progress(room)));
        }
        heading(body, "미션");
        TextView loading = small(body, "미션을 불러오는 중입니다.");
        String route = "rooms/" + room.optString("id") + "/missions/";
        call(() -> api.list(route), missions -> {
            body.removeView(loading);
            if (missions.length() == 0) small(body, "등록된 미션이 없습니다.");
            if ("game".equals(room.optString("kind"))) {
                int published = 0, completed = 0;
                for (int i = 0; i < missions.length(); i++) {
                    JSONObject item = missions.optJSONObject(i);
                    if (item == null || "draft".equals(item.optString("status"))) continue;
                    published++;
                    if (item.optBoolean("completed")) completed++;
                }
                if (published > 0) small(body, "내 진행도   " + completed + " / " + published + "개 완료");
            }
            for (int i = 0; i < missions.length(); i++) {
                JSONObject mission = missions.optJSONObject(i);
                if (mission == null) continue;
                String details = missionStatus(mission.optString("status")) + " / " + gpsLabel(mission);
                if (mission.optBoolean("completed")) details += " / 내 인증 완료";
                if (mission.optInt("pending_reviews") > 0) details += " / 확인 대기 " + mission.optInt("pending_reviews") + "건";
                card(body, mission.optString("name"), details,
                        () -> mission(room, mission));
            }
        });
    }

    private void createMission(JSONObject room) {
        back = () -> room(room);
        LinearLayout root = page();
        top(root, "미션 만들기", "뒤로", back);
        LinearLayout form = body(root);
        EditText title = input(form, "미션 이름", "", InputType.TYPE_CLASS_TEXT);
        EditText condition = input(form, "참가자에게 보여줄 안내 (선택)", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        TextView checks = small(form, "자동 확인 항목: 등록 물체");
        CheckBox gps = new CheckBox(this);
        gps.setText("GPS 적용");
        form.addView(gps);
        LinearLayout geo = new LinearLayout(this);
        geo.setOrientation(LinearLayout.VERTICAL);
        form.addView(geo);
        EditText radius = input(geo, "허용 반경 (10~500 m)", "50", InputType.TYPE_CLASS_NUMBER);
        CheckBox browserLocation = new CheckBox(this);
        browserLocation.setText("브라우저 위치 허용");
        browserLocation.setChecked(true);
        geo.addView(browserLocation);
        small(geo, "브라우저에서는 모의 위치 여부를 확인할 수 없습니다. 선택을 해제하면 Android 앱에서만 촬영할 수 있습니다.");
        geo.setVisibility(View.GONE);
        Button submit = button("미션 만들기", true, () -> {
            String name = value(title);
            if (name.isEmpty()) {
                title.setError("미션 이름을 입력해 주세요.");
                return;
            }
            String route = "rooms/" + room.optString("id") + "/missions/";
            if (!gps.isChecked()) {
                JSONObject data = object("name", name, "condition", value(condition), "gps_enabled", false);
                call(() -> api.post(route, data), created -> mission(room, created));
                return;
            }
            final int metres;
            try {
                metres = Integer.parseInt(value(radius));
                if (metres < 10 || metres > 500) throw new NumberFormatException();
            } catch (NumberFormatException invalid) {
                radius.setError("10~500 m로 입력해 주세요.");
                return;
            }
            double accuracy = Math.min(30.0, Math.nextDown((double) metres));
            withLocation(accuracy, location -> {
                if (!gps.isChecked() || !value(radius).equals(String.valueOf(metres))) {
                    notifyUser("변경한 반경으로 위치를 다시 확인해 주세요.");
                    return;
                }
                Runnable create = () -> {
                    JSONObject data = object("name", value(title), "condition", value(condition),
                            "gps_enabled", true, "radius_m", metres, "allow_browser_location", browserLocation.isChecked());
                    call(() -> {
                        CurrentLocation.putFix(data, location, accuracy);
                        return api.post(route, data);
                    }, created -> mission(room, created));
                };
                MissionMap.show(this, location.getLatitude(), location.getLongitude(), metres, create);
            });
        });
        form.addView(submit);
        gps.setOnCheckedChangeListener((button, checked) -> {
            if (locationTask != null) { locationTask.close(); locationTask = null; }
            locationPermissionAction = null;
            geo.setVisibility(checked ? View.VISIBLE : View.GONE);
            checks.setText(checked ? "자동 확인 항목: 등록 물체와 현재 위치" : "자동 확인 항목: 등록 물체");
            submit.setText(checked ? "지도에서 위치 확인" : "미션 만들기");
        });
    }

    private String gpsLabel(JSONObject mission) {
        if (!mission.optBoolean("gps_enabled")) return "GPS 미적용";
        if (!mission.has("allow_browser_location")) return "GPS 적용";
        return mission.optBoolean("allow_browser_location") ? "GPS 적용 (앱, 웹)" : "GPS 적용 (Android 전용)";
    }

    private void mission(JSONObject room, JSONObject mission) {
        back = () -> room(room);
        LinearLayout root = page();
        top(root, mission.optString("name"), "뒤로", back);
        LinearLayout body = body(root);
        String state = mission.optString("status");
        heading(body, missionStatus(state));
        String condition = mission.optString("condition");
        if (!condition.isEmpty()) small(body, condition);
        small(body, gpsLabel(mission) + (mission.optBoolean("gps_enabled")
                ? " / 허용 반경 " + mission.optInt("radius_m", 50) + " m" : " / 물체만 확인"));
        JSONObject center = mission.optJSONObject("map_center");
        if (mission.optBoolean("gps_enabled") && center != null)
            body.addView(button("미션 위치 지도", false, () -> MissionMap.show(this, center.optDouble("latitude"),
                    center.optDouble("longitude"), mission.optInt("radius_m", 50), null)));
        if (!mission.isNull("reference_image_url")) {
            heading(body, "찾을 물체");
            referencePhoto(body, mission);
        }
        if (host(room) && "draft".equals(state)) {
            body.addView(button("목표 촬영하기", true, () -> new AlertDialog.Builder(this)
                    .setTitle("어떻게 등록할까요?")
                    .setItems(new String[]{"물체 전체", "가까운 부위"}, (dialog, which) ->
                            openCapture(room, mission, true, which == 1))
                    .show()));
        }
        if ("active".equals(state)) {
            body.addView(button("미션 촬영하기", true, () -> openCapture(room, mission, false)));
        }
        if (host(room) && !"closed".equals(state)) {
            body.addView(button("미션 종료", false, () -> new AlertDialog.Builder(this)
                    .setTitle("미션을 종료할까요?")
                    .setNegativeButton("취소", null)
                    .setPositiveButton("종료", (dialog, which) -> call(
                            () -> api.post("missions/" + mission.optString("id") + "/close/", new JSONObject()),
                            result -> room(room))).show()));
        }
        heading(body, "인증 내역");
        String route = "missions/" + mission.optString("id") + "/attempts/";
        call(() -> api.list(route), attempts -> {
            if (attempts.length() == 0) small(body, "인증 내역이 없습니다.");
            for (int i = 0; i < attempts.length(); i++) {
                JSONObject item = attempts.optJSONObject(i);
                if (item != null) card(body, item.optString("username"), status(item.optString("status")),
                        () -> attempt(room, mission, item));
            }
        });
    }

    private void attempt(JSONObject room, JSONObject mission, JSONObject attempt) {
        back = () -> mission(room, mission);
        LinearLayout root = page();
        top(root, "인증 내역", "뒤로", back);
        LinearLayout body = body(root);
        heading(body, attempt.optString("username"));
        small(body, status(attempt.optString("status")));
        showResultDetails(body, attempt);
        evidence(body, attempt);
        if (host(room) && "review".equals(attempt.optString("status"))) {
            actionRow(body, "승인", () -> review(room, mission, attempt, true),
                    "거절", () -> review(room, mission, attempt, false));
        }
    }

    private void review(JSONObject room, JSONObject mission, JSONObject attempt, boolean approved) {
        call(() -> api.post("attempts/" + attempt.optString("id") + "/review/", object("approved", approved)),
                result -> mission(room, mission));
    }

    private void progress(JSONObject room) {
        back = () -> room(room);
        LinearLayout root = page();
        top(root, "참여 현황", "뒤로", back);
        LinearLayout body = body(root);
        String route = "rooms/" + room.optString("id") + "/";
        call(() -> new JSONArray().put(api.list(route + "missions/")).put(api.list(route + "progress/")), result -> {
            JSONArray missions = result.optJSONArray(0);
            JSONArray rows = result.optJSONArray(1);
            if (rows == null || rows.length() == 0) {
                small(body, "아직 표시할 참여 기록이 없습니다.");
                return;
            }
            if ("gathering".equals(room.optString("kind")) && missions != null) {
                for (int i = 0; i < missions.length(); i++) {
                    JSONObject item = missions.optJSONObject(i);
                    if (item == null) continue;
                    int total = 0, attended = 0;
                    for (int j = 0; j < rows.length(); j++) {
                        JSONObject row = rows.optJSONObject(j);
                        if (row == null || row.optInt("mission_id") != item.optInt("id")) continue;
                        total++;
                        if (row.optBoolean("completed")) attended++;
                    }
                    if (total > 0) small(body, item.optString("name") + "   " + total + "명 중 " + attended + "명 참석");
                }
            }
            for (int i = 0; i < rows.length(); i++) {
                JSONObject row = rows.optJSONObject(i);
                if (row == null) continue;
                String missionName = "미션 " + row.optString("mission_id");
                if (missions != null) {
                    for (int j = 0; j < missions.length(); j++) {
                        JSONObject item = missions.optJSONObject(j);
                        if (item != null && item.optString("id").equals(row.optString("mission_id"))) {
                            missionName = item.optString("name", missionName);
                            break;
                        }
                    }
                }
                card(body, row.optString("username"), missionName + " / "
                        + (row.optBoolean("completed") ? "완료" : "미완료"), null);
            }
        });
    }

    private void images() {
        back = this::rooms;
        LinearLayout root = page();
        top(root, "인증 기록", "내 미션", this::rooms);
        LinearLayout body = body(root);
        body.addView(button("새로고침", false, this::images));
        call(() -> api.list("images/"), records -> {
            if (records.length() == 0) small(body, "표시할 인증 이미지가 없습니다.");
            for (int i = 0; i < records.length(); i++) {
                JSONObject record = records.optJSONObject(i);
                if (record == null) continue;
                card(body, record.optString("mission_name"), record.optString("username") + " / "
                        + status(record.optString("status")), () -> imageDetail(record));
            }
        });
    }

    private void imageDetail(JSONObject record) {
        back = this::images;
        LinearLayout root = page();
        top(root, record.optString("mission_name"), "목록", this::images);
        LinearLayout body = body(root);
        small(body, record.optString("username") + " / " + status(record.optString("status")));
        showResultDetails(body, record);
        evidence(body, record);
    }

    private void evidence(LinearLayout body, JSONObject data) {
        String url = data.optString("image_url");
        if (data.isNull("image_url") || url.isEmpty()) return;
        ImageView image = new ImageView(this);
        image.setAdjustViewBounds(true);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        image.setContentDescription("촬영 기록 이미지");
        body.addView(image, new LinearLayout.LayoutParams(-1, -2));
        call(() -> api.image(url), image::setImageBitmap);
    }

    void referencePhoto(LinearLayout body, JSONObject mission) {
        ImageView view = new ImageView(this);
        view.setScaleType(ImageView.ScaleType.FIT_CENTER);
        view.setContentDescription("방장이 등록한 목표 사진");
        body.addView(view, new LinearLayout.LayoutParams(-1, dp(154)));
        MissionApi current = api;
        String url = mission.optString("reference_image_url");
        int version = pageVersion;
        network.execute(() -> {
            try {
                android.graphics.Bitmap image = current.image(url);
                runOnUiThread(() -> { if (version == pageVersion && !isDestroyed()) view.setImageBitmap(image); });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    if (version != pageVersion || isDestroyed()) return;
                    body.removeView(view);
                    Button retry = button("목표 사진 다시 불러오기", false, () -> {});
                    retry.setOnClickListener(v -> { body.removeView(retry); referencePhoto(body, mission); });
                    body.addView(retry);
                });
            }
        });
    }

    private void openCapture(JSONObject room, JSONObject mission, boolean registering) {
        openCapture(room, mission, registering, false);
    }

    private void openCapture(JSONObject room, JSONObject mission, boolean registering, boolean closeup) {
        Runnable ready = () -> {
            if (mission.optBoolean("gps_enabled")) {
                Consumer<String> onLocationUnavailable = registering ? this::notifyUser
                        : problem -> startCapture(room, mission, false, false, null);
                withLocation(Math.min(30, mission.optInt("radius_m", 50)),
                        location -> startCapture(room, mission, registering, closeup, location), onLocationUnavailable);
            } else {
                startCapture(room, mission, registering, closeup, null);
            }
        };
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            cameraPermissionAction = ready;
            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQUEST_CAMERA);
        } else {
            ready.run();
        }
    }

    void withLocation(double maximumAccuracy, Consumer<Location> send) {
        withLocation(maximumAccuracy, send, this::notifyUser);
    }

    private void withLocation(double maximumAccuracy, Consumer<Location> send, Consumer<String> unavailable) {
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            int where = pageVersion;
            locationPermissionAction = () -> {
                if (where == pageVersion) withLocation(maximumAccuracy, send, unavailable);
            };
            locationPermissionDeniedAction = () -> {
                if (where == pageVersion) unavailable.accept("위치 조건을 확인하려면 정확한 위치 권한이 필요합니다.");
            };
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION},
                    REQUEST_LOCATION);
            return;
        }
        if (locationTask != null) return;
        int where = pageVersion;
        notifyUser("현재 위치를 확인하고 있습니다.");
        locationTask = new CurrentLocation(this, maximumAccuracy, (location, problem) -> {
            locationTask = null;
            if (where != pageVersion) return;
            if (location == null) unavailable.accept(problem);
            else send.accept(location);
        });
        locationTask.start();
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code == REQUEST_CAMERA) {
            Runnable action = cameraPermissionAction;
            cameraPermissionAction = null;
            if (action != null && grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED) action.run();
            else notifyUser("촬영하려면 카메라 권한이 필요합니다.");
        } else if (code == REQUEST_LOCATION) {
            Runnable action = locationPermissionAction;
            Runnable denied = locationPermissionDeniedAction;
            locationPermissionAction = null;
            locationPermissionDeniedAction = null;
            if (action == null) return;
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED) {
                action.run();
            } else if (denied != null) {
                denied.run();
            }
        }
    }

    private void startCapture(JSONObject room, JSONObject mission, boolean registering, boolean closeup, Location location) {
        if (capture != null) return;
        captureBack = () -> mission(room, mission);
        back = () -> {
            exitCapture();
            mission(room, mission);
        };
        capture = new CaptureScreen(this, api, network, mission, registering, closeup, location,
                outcome -> {
                    exitCapture();
                    result(room, mission, registering, closeup, outcome);
                }, back);
        String usbKey = iceUrl.isEmpty() ? login.usbRelayKey(api.endpoint()) : "";
        if (usbKey.isEmpty()) {
            capture.start(iceUrl, iceUsername, iceCredential);
        } else {
            capture.start("turn:127.0.0.1:3479?transport=tcp", "mission", usbKey);
        }
    }

    private void result(JSONObject room, JSONObject mission, boolean registering, boolean closeup, JSONObject outcome) {
        String code = outcome.optString("status");
        back = () -> room(room);
        LinearLayout root = page();
        top(root, mission.optString("name"), "미션 목록", back);
        LinearLayout body = body(root);
        heading(body, status(code));
        showResultDetails(body, outcome);
        if ("retry".equals(code) || "failed".equals(code) || "rejected".equals(code) || "expired".equals(code) || "cancelled".equals(code)) {
            body.addView(button("다시 촬영하기", true, () -> openCapture(room, mission, registering, closeup)));
        }
        evidence(body, outcome);
    }

    private void showResultDetails(LinearLayout body, JSONObject outcome) {
        JSONObject object = outcome.optJSONObject("object_result");
        JSONObject location = outcome.optJSONObject("location_result");
        String objectReason = showCondition(body, "물체 판정", object);
        String locationReason = "";
        if (location != null && !"not_required".equals(location.optString("status"))) {
            locationReason = showCondition(body, "위치 조건", location);
        }
        String reason = outcome.optString("reason", "");
        if (!reason.isEmpty() && !reason.equals(objectReason) && !reason.equals(locationReason)) small(body, reason);
    }

    private String showCondition(LinearLayout body, String title, JSONObject condition) {
        if (condition == null) return "";
        small(body, title + " · " + condition.optString("label"));
        String reason = condition.optString("reason");
        if (!reason.isEmpty()) small(body, reason);
        return reason;
    }

    private void exitCapture() {
        CaptureScreen current = capture;
        capture = null;
        captureBack = null;
        if (current != null) current.close();
    }

    @Override protected void onStop() {
        super.onStop();
        if (locationTask != null) {
            locationTask.close();
            locationTask = null;
        }
        if (capture != null) {
            Runnable next = captureBack;
            exitCapture();
            if (!isFinishing() && next != null) {
                next.run();
                notifyUser("화면을 벗어나 촬영을 중단했습니다. 이 미션에서 다시 촬영할 수 있습니다.");
            }
        }
    }

    @Override protected void onDestroy() {
        exitCapture();
        if (locationTask != null) locationTask.close();
        network.shutdown();
        super.onDestroy();
    }

    @Override public void onBackPressed() {
        back.run();
    }

    private <T> void call(Callable<T> work, Consumer<T> success) {
        call(work, success, failure -> notifyUser(errorMessage(failure)));
    }

    private <T> void call(Callable<T> work, Consumer<T> success, Consumer<Exception> failure) {
        if (busy) return;
        busy = true;
        int target = pageVersion;
        network.execute(() -> {
            try {
                T result = work.call();
                runOnUiThread(() -> {
                    if (!isDestroyed() && target == pageVersion) {
                        busy = false;
                        success.accept(result);
                    }
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (isDestroyed() || target != pageVersion) return;
                    busy = false;
                    if (api != null && e instanceof MissionApi.RequestException && ((MissionApi.RequestException)e).status == 401) {
                        login.forget();
                        api = null;
                        signIn();
                    }
                    failure.accept(e);
                });
            }
        });
    }

    LinearLayout page() {
        pageVersion++;
        busy = false;
        if (locationTask != null) {
            locationTask.close();
            locationTask = null;
        }
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setBackgroundColor(PAGE);
        layout.setOnApplyWindowInsetsListener((view, insets) -> {
            layout.setPadding(dp(16) + insets.getSystemWindowInsetLeft(), dp(8) + insets.getSystemWindowInsetTop(),
                    dp(16) + insets.getSystemWindowInsetRight(), dp(10) + insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(layout);
        layout.requestApplyInsets();
        return layout;
    }

    private LinearLayout body(LinearLayout root) {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(0, dp(8), 0, dp(12));
        scroll.addView(content);
        return content;
    }

    private LinearLayout dialogBody() {
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(20), dp(6), dp(20), 0);
        return form;
    }

    void top(LinearLayout root, String title, String action, Runnable navigation) {
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        TextView heading = label(title, 24, INK);
        bold(heading);
        row.addView(heading, new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(button(action, false, navigation));
        root.addView(row, new LinearLayout.LayoutParams(-1, -2));
    }

    private void actionRow(LinearLayout root, String first, Runnable one, String second, Runnable two) {
        LinearLayout row = new LinearLayout(this);
        LinearLayout.LayoutParams left = new LinearLayout.LayoutParams(0, -2, 1);
        left.rightMargin = dp(8);
        row.addView(button(first, false, one), left);
        row.addView(button(second, false, two), new LinearLayout.LayoutParams(0, -2, 1));
        root.addView(row);
    }

    Button button(String text, boolean emphasized, Runnable click) {
        Button button = new Button(this);
        button.setMinHeight(dp(48));
        button.setMinimumHeight(dp(48));
        button.setAllCaps(false);
        button.setText(text);
        button.setTextSize(14);
        button.setTextColor(emphasized ? Color.WHITE : GREEN);
        button.setBackgroundTintList(new android.content.res.ColorStateList(
                new int[][]{new int[]{-android.R.attr.state_enabled}, new int[]{}},
                new int[]{Color.rgb(146, 164, 157), emphasized ? GREEN : TINT}));
        button.setOnClickListener(view -> click.run());
        return button;
    }

    TextView label(String value, int size, int color) {
        TextView label = new TextView(this);
        label.setText(value);
        label.setTextSize(size);
        label.setTextColor(color);
        return label;
    }

    private void heading(LinearLayout body, String text) {
        TextView label = label(text, 18, INK);
        bold(label);
        label.setPadding(0, dp(16), 0, dp(6));
        body.addView(label);
    }

    private TextView small(LinearLayout body, String text) {
        TextView label = label(text, 14, MUTED);
        label.setPadding(0, dp(4), 0, dp(8));
        body.addView(label);
        return label;
    }

    private void bold(TextView text) {
        text.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
    }

    private void card(LinearLayout body, String title, String details, Runnable click) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(16), dp(12), dp(16), dp(12));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setCornerRadius(dp(12));
        bg.setStroke(dp(1), TINT);
        card.setBackground(bg);
        TextView name = label(title, 16, INK);
        bold(name);
        card.addView(name);
        TextView state = label(details, 13, MUTED);
        state.setPadding(0, dp(3), 0, 0);
        card.addView(state);
        if (click != null) {
            card.setOnClickListener(view -> click.run());
            card.setFocusable(true);
        }
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.bottomMargin = dp(8);
        body.addView(card, params);
    }

    private EditText input(LinearLayout root, String label, String value, int type) {
        small(root, label);
        EditText field = new EditText(this);
        field.setText(value);
        field.setHint(label);
        field.setSingleLine(true);
        field.setInputType(type);
        field.setTextColor(INK);
        field.setTextSize(16);
        field.setMinHeight(dp(48));
        root.addView(field, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, -2));
        return field;
    }

    int dp(float amount) {
        return Math.round(amount * getResources().getDisplayMetrics().density);
    }

    private static String value(EditText field) { return field.getText().toString().trim(); }

    private void notifyUser(String text) { Toast.makeText(this, text, Toast.LENGTH_LONG).show(); }

    static String errorMessage(Exception e) {
        if (e instanceof MissionApi.RequestException) return e.getMessage();
        if (e instanceof CurrentLocation.InvalidFix) return e.getMessage();
        if (e instanceof java.net.SocketTimeoutException) return "서버 응답 시간이 지났습니다. 연결을 확인해 주세요.";
        if (e instanceof java.io.IOException) return "서버에 연결할 수 없습니다. 주소와 네트워크를 확인해 주세요.";
        return "요청을 처리할 수 없습니다. 입력과 서버 설정을 확인해 주세요.";
    }

    private static boolean host(JSONObject room) { return "host".equals(room.optString("role")); }

    private static String kind(String kind) {
        switch (kind) {
            case "game": return "게임";
            case "gathering": return "모임";
            default: return "개인";
        }
    }

    private static String missionStatus(String code) {
        switch (code) {
            case "active": return "참여 가능";
            case "closed": return "종료";
            default: return "목표 등록 전";
        }
    }

    private static String status(String code) {
        switch (code) {
            case "registered": return "목표 등록 완료";
            case "approved": return "인증 완료";
            case "rejected": return "인증 조건 불일치";
            case "review": return "방장 확인 대기";
            case "retry": return "추가 확인 필요";
            case "failed": return "촬영을 처리하지 못했습니다";
            case "canceled": case "cancelled": return "촬영 취소";
            case "expired": return "촬영 시간 만료";
            default: return "확인 중";
        }
    }

    static JSONObject object(Object... pairs) {
        return fill(new JSONObject(), pairs);
    }

    private static JSONObject fill(JSONObject target, Object... pairs) {
        try {
            for (int i = 0; i < pairs.length; i += 2) target.put((String) pairs[i], pairs[i + 1]);
            return target;
        } catch (JSONException invalid) {
            throw new IllegalArgumentException(invalid);
        }
    }
}
