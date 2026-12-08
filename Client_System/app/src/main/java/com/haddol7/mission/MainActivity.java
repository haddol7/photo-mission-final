package com.haddol7.mission;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.InsetDrawable;
import android.graphics.drawable.RippleDrawable;
import android.location.Location;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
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
import java.util.function.Supplier;

public final class MainActivity extends Activity {
    static final int INK = 0xff21201e;
    static final int MUTED = 0xff655f5a;
    private static final int PAGE = 0xfffaf8f5;
    private static final int LINE = 0xffded9d1;
    private static final int ACCENT = 0xffbc3915;
    private static final int[][] BUTTON_STATES = {
            {android.R.attr.state_selected}, {-android.R.attr.state_enabled}, {}};
    private static final int REQUEST_CAMERA = 12;
    private static final int REQUEST_LOCATION = 13;
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final ExecutorService thumbnails = Executors.newFixedThreadPool(2);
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
    private HuntScreen hunt;
    private Consumer<String> captureBack;
    private volatile int pageVersion;
    private boolean busy;

    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        appFont = Typeface.createFromAsset(getAssets(), "fonts/PretendardVariable.ttf");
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

    private Typeface appFont;

    private void signIn() {
        back = this::finish;
        LinearLayout root = page();
        top(root, "눈도장", "연결 설정", this::editIce);
        LinearLayout body = panel(body(root), Color.WHITE);
        View stripe = new View(this);
        stripe.setBackgroundColor(INK);
        body.addView(stripe, new LinearLayout.LayoutParams(-1, dp(3)));
        heading(body, "로그인");
        EditText user = input(body, "ID", "", InputType.TYPE_CLASS_TEXT);
        EditText password = input(body, "비밀번호", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        LinearLayout.LayoutParams submit = new LinearLayout.LayoutParams(-1, -2);
        submit.topMargin = dp(12);
        body.addView(button("로그인", true, () -> authenticate("login", login.endpoint(), value(user), password.getText().toString())), submit);
        LinearLayout signup = new LinearLayout(this);
        signup.setOrientation(LinearLayout.VERTICAL);
        body.addView(button("새 계정 만들기", false, () -> signup.setVisibility(signup.getVisibility() == View.GONE ? View.VISIBLE : View.GONE)));
        EditText newId = input(signup, "ID", "", InputType.TYPE_CLASS_TEXT);
        EditText newPassword = input(signup, "비밀번호", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        signup.addView(button("가입하고 시작하기", true, () -> authenticate("register", login.endpoint(), value(newId), newPassword.getText().toString())));
        signup.setVisibility(View.GONE);
        body.addView(signup);
    }

    private void authenticate(String action, String endpoint, String account, String password) {
        if (account.isEmpty() || password.isEmpty()) {
            notifyUser("ID와 비밀번호를 입력해 주세요.");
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
                .setItems(new String[]{"촬영 기록", "영상 연결 설정", "로그아웃"}, (dialog, which) -> {
                    if (which == 0) images();
                    else if (which == 1) editIce();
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
        top(root, "눈도장", "계정", this::account);
        LinearLayout body = body(root);
        boolean memberApp = "member".equals(BuildConfig.FLAVOR);
        LinearLayout roomButtons = new LinearLayout(this);
        body.addView(roomButtons);
        LinearLayout.LayoutParams first = new LinearLayout.LayoutParams(0,-2,1);
        first.rightMargin = dp(8);
        roomButtons.addView(button("초대 코드로 참여", true, this::joinRoom), first);
        roomButtons.addView(button("방 만들기", false, this::createRoom), new LinearLayout.LayoutParams(0,-2,1));
        TextView progress = small(body, "목록을 불러오는 중입니다.");
        request(() -> api.get("dashboard/"), dashboard -> {
            JSONArray rooms = dashboard.optJSONArray("rooms");
            JSONArray missions = dashboard.optJSONArray("missions");
            java.util.Map<Integer, JSONObject> byId = new java.util.HashMap<>();
            for (int i=0; i<rooms.length(); i++) {
                JSONObject room = rooms.optJSONObject(i);
                byId.put(room.optInt("id"), room);
            }
            heading(body, "내 미션");
            LinearLayout gridRow = null;
            if (missions.length() == 0) small(body, "참여 중인 방에 등록된 미션이 없어요.");
            for (int i=0; i<missions.length(); i++) {
                JSONObject m = missions.optJSONObject(i);
                JSONObject r = byId.get(m.optInt("room_id"));
                if (r == null) continue;
                if (gridRow == null || gridRow.getChildCount() == 2) {
                    gridRow = new LinearLayout(this);
                    gridRow.setBaselineAligned(false);
                    body.addView(gridRow);
                }
                LinearLayout tile = panel(gridRow, Color.WHITE);
                LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(0,-2,1);
                size.setMargins(dp(2),dp(4),dp(2),dp(4));
                tile.setLayoutParams(size);
                tile.setPadding(dp(8),dp(8),dp(8),dp(8));
                if (!m.isNull("reference_image_url"))
                    tile.addView(thumbnailView(m),new LinearLayout.LayoutParams(-1,dp(94)));
                small(tile,r.optString("name"));
                TextView name = label(m.optString("name"),18,INK);
                bold(name);
                tile.addView(name);
                small(tile,scheduleSummary(m));
                tile.setOnClickListener(v -> mission(r,m));
                tile.setFocusable(true);
            }
            if (gridRow != null && gridRow.getChildCount() == 1)
                gridRow.addView(new View(this),new LinearLayout.LayoutParams(0,1,1));
            heading(body, "참여 중인 방");
            body.removeView(progress);
            if (rooms.length() == 0) small(body, memberApp
                    ? "방장이 보낸 초대 코드로 참여하세요." : "방을 만든 뒤 첫 미션의 타겟을 촬영하세요.");
            for (int i = 0; i < rooms.length(); i++) {
                JSONObject room = rooms.optJSONObject(i);
                if (room == null) continue;
                LinearLayout tile = panel(body, room.optBoolean("viewer_completed_today") ? 0xffe4f4e8 : 0xffeeefed);
                TextView title = label(room.optString("name") + (host(room) ? "   ♛" : ""), 18, INK);
                bold(title);
                tile.addView(title);
                divider(tile);
                LinearLayout stats = new LinearLayout(this);
                tile.addView(stats);
                stat(stats, "등록 미션", room.optInt("registered_count")+"개");
                stat(stats, "참여 인원", room.optInt("member_count")+"명");
                stat(stats, "오늘 완료", room.optInt("completed_today_count")+"명");
                tile.setOnClickListener(v -> room(room));
                tile.setFocusable(true);
            }
        }, problem -> {
            progress.setText(errorMessage(problem));
            body.addView(button("다시 불러오기", false, this::rooms));
        }, false);
    }

    private void createRoom() {
        LinearLayout form = dialogBody();
        EditText name = input(form, "방 이름", "", InputType.TYPE_CLASS_TEXT);
        roomDialog("방 만들기", "만들기", form, name, "rooms/", () -> {
            if (value(name).isEmpty()) {
                name.setError("방 이름을 입력하세요.");
                return null;
            }
            return object("name", value(name));
        });
    }

    private void joinRoom() {
        LinearLayout form = dialogBody();
        EditText code = input(form, "초대 코드", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS);
        roomDialog("초대 코드로 참여", "초대장 보기", form, code, "rooms/invitation/", () -> {
            String invite = value(code);
            if (invite.isEmpty() || invite.length() > 180) {
                code.setError("방장이 보낸 10자리 코드나 초대 메시지를 입력하세요.");
                return null;
            }
            return object("invite_code", invite);
        });
    }

    private void roomDialog(String title, String submit, LinearLayout form, EditText field,
                            String route, Supplier<JSONObject> formData) {
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle(title).setView(form)
                .setNegativeButton("취소", null).setPositiveButton(submit, null).create();
        dialog.show();
        Button confirm = dialog.getButton(AlertDialog.BUTTON_POSITIVE);
        confirm.setOnClickListener(view -> {
            JSONObject payload = formData.get();
            if (payload == null) { field.requestFocus(); return; }
            confirm.setEnabled(false);
            confirm.setText("잠시만요…");
            dialog.setCancelable(false);
            dialog.getButton(AlertDialog.BUTTON_NEGATIVE).setEnabled(false);
            request(() -> api.post(route, payload), joined -> {
                dialog.dismiss();
                if ("rooms/invitation/".equals(route)) invitation(joined, payload);
                else room(joined);
            }, error -> {
                if (api == null) { dialog.dismiss(); return; }
                confirm.setEnabled(true);
                confirm.setText(submit);
                dialog.setCancelable(true);
                dialog.getButton(AlertDialog.BUTTON_NEGATIVE).setEnabled(true);
                field.requestFocus();
                field.setError(error instanceof MissionApi.RequestException && ((MissionApi.RequestException)error).status == 404
                        ? "이 코드로 참여할 수 있는 방이 없어요. 코드를 다시 확인하세요." : errorMessage(error));
            }, false);
        });
    }

    private void invitation(JSONObject data, JSONObject invite) {
        back = this::rooms;
        LinearLayout root = page();
        top(root, "눈도장", "뒤로", back);
        LinearLayout body = body(root);
        JSONArray targets = data.optJSONArray("targets");
        LinearLayout strip = new LinearLayout(this);
        for (int i = 0; targets != null && i < targets.length(); i++) {
            JSONObject item = targets.optJSONObject(i);
            if (item == null || item.isNull("jpeg")) continue;
            byte[] jpeg = android.util.Base64.decode(item.optString("jpeg"), android.util.Base64.DEFAULT);
            ImageView photo = new ImageView(this);
            photo.setImageBitmap(android.graphics.BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length));
            photo.setScaleType(ImageView.ScaleType.CENTER_CROP);
            photo.setContentDescription(item.optString("title"));
            if (i == 0) body.addView(photo, new LinearLayout.LayoutParams(-1, dp(216)));
            else strip.addView(photo, new LinearLayout.LayoutParams(0, dp(80), 1));
        }
        TextView title = label(data.optString("name"), 34, INK);
        bold(title);
        body.addView(title);
        small(body, data.optString("host") + "님의 초대 · 미션 " + data.optInt("count") + "개");
        body.addView(strip);
        root.addView(button("방에 참여하기", true, () -> call(() -> api.post("rooms/join/", invite), this::room)));
    }

    private boolean canInvite(JSONObject room) {
        return host(room) && !room.optBoolean("closed") && !room.isNull("invite_code")
                && !room.optString("invite_code").isEmpty();
    }

    private void inviteTeam(JSONObject room) {
        String code = room.optString("invite_code");
        new AlertDialog.Builder(this).setTitle("팀원 초대").setMessage(room.optString("name") + " 초대 코드\n\n" + code)
                .setNegativeButton("닫기", null)
                .setNeutralButton("코드 복사", (dialog, which) -> {
                    ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                    clipboard.setPrimaryClip(ClipData.newPlainText("초대 코드", code));
                    if (android.os.Build.VERSION.SDK_INT < 33) notifyUser("초대 코드를 복사했어요.");
                }).setPositiveButton("공유", (dialog, which) -> {
                    Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain");
                    send.putExtra(Intent.EXTRA_TEXT, code);
                    startActivity(Intent.createChooser(send, room.optString("name") + " 초대 코드 공유"));
                }).show();
    }

    private void room(JSONObject room) {
        room(room, "");
    }

    private void roomActions(LinearLayout actions, JSONObject room, boolean inviteFirst) {
        actions.removeAllViews();
        Runnable create = () -> createMission(room);
        Runnable invite = () -> inviteTeam(room);
        actions.addView(button(inviteFirst ? "팀원 초대" : "타겟 등록하기", true, inviteFirst ? invite : create));
        if (canInvite(room)) {
            actionRow(actions, inviteFirst ? "타겟 등록하기" : "팀원 초대", inviteFirst ? create : invite,
                    "참여 현황", () -> progress(room));
        }
    }

    private void room(JSONObject room, String notice) {
        back = this::rooms;
        LinearLayout root = page();
        top(root, room.optString("name") + (host(room) ? "  ♛" : ""), "목록", this::rooms);
        LinearLayout body = body(root);
        if (!notice.isEmpty()) small(body, notice);
        if (!"personal".equals(room.optString("kind"))) {
            LinearLayout ranking = panel(body, Color.WHITE);
            heading(ranking,"방 랭킹");
            rankingRow(ranking,"순위","참여자","완료",false);
            request(() -> api.list("rooms/"+room.optInt("id")+"/ranking/"), rows -> {
                for(int i=0;i<rows.length();i++){
                    JSONObject row=rows.optJSONObject(i);
                    String player = row.optString("user__username");
                    rankingRow(ranking,row.isNull("rank") ? "—" : row.optString("rank"),player,
                            row.optInt("score")+"개",username.equals(player));
                }
            }, e -> small(ranking,errorMessage(e)),false);
        }
        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.VERTICAL);
        boolean manage = host(room) && !room.optBoolean("closed");
        if (manage) {
            roomActions(actions, room, false);
        }
        TextView targetHeading = label("타겟", 25, INK);
        bold(targetHeading);
        targetHeading.setPadding(0, dp(12), 0, dp(8));
        body.addView(targetHeading);
        TextView loading = small(body, "미션을 불러오는 중입니다.");
        String route = "rooms/" + room.optString("id") + "/missions/";
        request(() -> api.list(route), missions -> {
            body.removeView(loading);
            if (missions.length() == 0) {
                small(body, room.optBoolean("closed") ? "등록된 미션이 없어요." : host(room)
                        ? "미션을 만들고 타겟을 촬영하면 인증을 시작할 수 있어요."
                        : "방장이 타겟을 등록하면 여기에 미션이 표시돼요.");
                if (!host(room) && !room.optBoolean("closed")) body.addView(button("새로고침", false, () -> room(room)));
            }
            int published = 0, completed = 0;
            boolean active = false;
            boolean huntLobbyShown = false;
            int huntTargets = 0;
            for (int i = 0; i < missions.length(); i++) {
                JSONObject candidate = missions.optJSONObject(i);
                if (candidate != null && candidate.optBoolean("treasure_available") && candidate.optBoolean("verification_open")) huntTargets++;
            }
            boolean singleHunt = huntTargets == 1;
            for (int i = 0; i < missions.length(); i++) {
                JSONObject mission = missions.optJSONObject(i);
                if (mission == null) continue;
                if (mission.optBoolean("treasure_available") && mission.optBoolean("verification_open")) {
                    int target = mission.optInt("target_id");
                    if (mission.optBoolean("hunt_open")) {
                        body.addView(button(mission.optString("name") + " 보물찾기", true,
                                () -> openHunt(room, mission, target, false)));
                    } else if (!huntLobbyShown) {
                        huntLobbyShown = true;
                        String routeHunt = "rooms/" + room.optInt("id") + "/hunt/";
                        Runnable opened = () -> {
                            if (singleHunt) openHunt(room, mission, target, false);
                            else room(room);
                        };
                        if (manage) body.addView(button("보물찾기 시작", true,
                                () -> call(() -> api.post(routeHunt, new JSONObject()), state -> opened.run())));
                        else waitForHunt(small(body, "방장의 게임 시작을 기다리는 중"), routeHunt, opened);
                    }
                }
                if (!mission.isNull("target_id")) published++;
                if (mission.optBoolean("completed")) completed++;
                active |= "active".equals(mission.optString("status"));
                String details = missionStatus(mission.optString("status")) + " · " + scheduleSummary(mission);
                if(mission.has("camera_heading")) details += "\n" + placeSummary(mission);
                if (mission.optBoolean("completed")) details += " / 내 인증 완료";
                if (mission.optBoolean("gps_enabled")) details += " / 위치 확인";
                if (mission.optInt("pending_reviews") > 0) details += " / 확인 대기 " + mission.optInt("pending_reviews") + "건";
                LinearLayout tile = panel(body, Color.WHITE);
                ImageView thumb = mission.isNull("reference_image_url") ? null : thumbnailView(mission);
                card(tile, mission.optString("name"), details, () -> mission(room, mission), thumb);
                if (mission.optBoolean("verification_open"))
                    tile.addView(button(mission.optBoolean("completed") ? "다시 인증하기" : "촬영 인증", true, () -> openCapture(room, mission, false)));
                if (manage && "active".equals(mission.optString("status")))
                    tile.addView(button("미션 설정", false, () -> openSettings(room, mission)));

            }
            targetHeading.setText("타겟   " + completed + " / " + published);
            if (manage) body.addView(actions);
            if (manage && active && canInvite(room)) roomActions(actions, room, true);
            if (!manage && !"personal".equals(room.optString("kind")))
                body.addView(button("참여 현황", false, () -> progress(room)));
        }, problem -> {
            loading.setText(errorMessage(problem));
            if (!manage && !"personal".equals(room.optString("kind")))
                body.addView(button("참여 현황", false, () -> progress(room)));
            body.addView(button("다시 불러오기", false, () -> room(room)));
        }, false);
    }

    private void createMission(JSONObject room) {
        back = () -> room(room);
        LinearLayout root = page();
        top(root, "타겟 등록하기", "뒤로", back);
        LinearLayout form = body(root);
        EditText title = input(form, "타겟 이름", "", InputType.TYPE_CLASS_TEXT);
        EditText condition = input(form, "설명 (선택)", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        form.addView(button("타겟 촬영하기", true, () -> {
            if (value(title).isEmpty()) { title.setError("타겟 이름을 입력하세요."); return; }
            JSONObject data=object("name", value(title), "condition", value(condition), "gps_enabled", false);
            call(() -> api.post("rooms/" + room.optInt("id") + "/missions/",data),
                    created -> openCapture(room, created, true));
        }));
    }

    private String gpsLabel(JSONObject mission) {
        if (!mission.optBoolean("gps_enabled")) return "GPS 미적용";
        if (!mission.has("allow_browser_location")) return "GPS 적용";
        return mission.optBoolean("allow_browser_location") ? "GPS 적용 (앱, 웹)" : "GPS 적용 (Android 전용)";
    }

    private void waitForHunt(View anchor, String route, Runnable opened) {
        anchor.postDelayed(() -> {
            if (!anchor.isAttachedToWindow()) return;
            request(() -> api.get(route), state -> {
                if (state.optBoolean("open")) opened.run();
                else waitForHunt(anchor, route, opened);
            }, problem -> waitForHunt(anchor, route, opened), false);
        }, 8000);
    }

    private void mission(JSONObject room, JSONObject mission) {
        back = () -> room(room);
        LinearLayout root = page();
        top(root, room.optString("name"), "뒤로", back);
        LinearLayout body = body(root);
        String state = mission.optString("status");
        boolean draft = "draft".equals(state);
        heading(body, mission.optString("name"));
        String availability = mission.optBoolean("completed") && "active".equals(state) ? "내 인증 완료" : missionStatus(state);
        String location = mission.optBoolean("gps_enabled") ? gpsLabel(mission)
                + " / 허용 반경 " + mission.optInt("radius_m", 50) + " m" : "위치 확인 꺼짐";
        small(body, availability + "   /   " + location);
        String condition = mission.optString("condition");
        if (!mission.isNull("reference_image_url")) {
            referencePhoto(body, mission);
        }
        small(body, scheduleSummary(mission));
        if (!condition.isEmpty()) small(body, condition);
        JSONObject center = mission.optJSONObject("map_center");
        if (mission.optBoolean("gps_enabled") && center != null)
            body.addView(button("미션 위치 지도", false, () -> MissionMap.show(this, center.optDouble("latitude"),
                    center.optDouble("longitude"), mission.optInt("radius_m", 50), null)));
        if ("active".equals(state)) {
            if (mission.optBoolean("verification_open")) body.addView(button("미션 촬영하기", true, () -> openCapture(room, mission, false)));
            int target = mission.optInt("target_id");
            if (target > 0 && host(room) && mission.optBoolean("treasure_available")) body.addView(button(placeSummary(mission), false,
                    () -> openHunt(room, mission, target, true)));
            if (target > 0 && mission.optBoolean("hunt_open")) body.addView(button("보물찾기 게임", true,
                    () -> openHunt(room, mission, target, false)));
            else if (!host(room) && mission.optBoolean("treasure_available") && mission.optBoolean("verification_open"))
                waitForHunt(small(body, "방장의 게임 시작을 기다리는 중"), "rooms/" + room.optInt("id") + "/hunt/",
                        () -> openHunt(room, mission, target, false));
        }
        if (host(room) && !"closed".equals(state)) {
            if (draft) small(body, "타겟을 여러 각도에서 촬영하면 미션이 열려요.");
            body.addView(button(draft ? "타겟 촬영하기" : "타겟 다시 등록", draft, () -> new AlertDialog.Builder(this)
                    .setTitle("어느 부분을 촬영할까요?")
                    .setItems(new String[]{"타겟 전체", "가까운 부위"}, (dialog, which) ->
                            openCapture(room, mission, true, which == 1))
                    .show()));
            if (!draft) body.addView(button("미션 설정", false, () -> openSettings(room,mission)));
            if (!draft && canInvite(room)) body.addView(button("팀원 초대", false, () -> inviteTeam(room)));
        }
        if (host(room) && !room.optBoolean("closed")) {
            Button remove = button("미션 삭제", false, () -> new AlertDialog.Builder(this)
                    .setTitle("미션을 삭제할까요?").setNegativeButton("취소", null)
                    .setPositiveButton("삭제", (dialog, which) -> call(
                            () -> api.post("missions/" + mission.optInt("id") + "/remove/", new JSONObject()),
                            result -> room(room))).show());
            remove.setBackgroundTintList(ColorStateList.valueOf(0xffad2437));
            remove.setTextColor(android.graphics.Color.WHITE);
            LinearLayout.LayoutParams end=new LinearLayout.LayoutParams(-2,-2);
            end.gravity=Gravity.END;body.addView(remove,end);
        }
        if (draft) return;
        heading(body, "촬영 기록");
        if (host(room)) body.addView(button("확인 대기만 보기", false, () -> pendingReviews(room, mission)));
        attempts(body, room, mission, false);
    }

    private void pendingReviews(JSONObject room, JSONObject mission) {
        back = () -> mission(room, mission);
        LinearLayout root = page();
        top(root, "방장 확인 대기", "뒤로", back);
        LinearLayout body = body(root);
        heading(body, mission.optString("name"));
        attempts(body, room, mission, true);
    }

    private void attempts(LinearLayout body, JSONObject room, JSONObject mission, boolean pendingOnly) {
        String route = "missions/" + mission.optString("id") + "/attempts/" + (pendingOnly ? "?pending_review=1" : "");
        TextView loading = small(body, "촬영 기록을 불러오는 중이에요.");
        Runnable list = pendingOnly ? () -> pendingReviews(room, mission) : () -> mission(room, mission);
        request(() -> api.list(route), records -> {
            body.removeView(loading);
            if (records.length() == 0) small(body, pendingOnly ? "확인할 인증이 없어요." : "아직 촬영 기록이 없어요.");
            for (int i = 0; i < records.length(); i++) {
                JSONObject item = records.optJSONObject(i);
                if (item != null) card(body, item.optString("username"), status(item.optString("status")),
                        () -> attempt(room, item, list));
            }
        }, problem -> {
            loading.setText(errorMessage(problem));
            body.addView(button("다시 불러오기", false, list));
        }, false);
    }

    private void attempt(JSONObject room, JSONObject attempt, Runnable list) {
        back = list;
        LinearLayout root = page();
        top(root, "촬영 기록", "뒤로", back);
        LinearLayout body = body(root);
        heading(body, attempt.optString("username"));
        small(body, status(attempt.optString("status")));
        showResultDetails(body, attempt);
        evidence(body, attempt);
        if (host(room) && "review".equals(attempt.optString("status"))) {
            actionRow(body, "승인", () -> review(attempt, true, list), "거절", () -> review(attempt, false, list));
        }
    }

    private void review(JSONObject attempt, boolean approved, Runnable list) {
        call(() -> api.post("attempts/" + attempt.optString("id") + "/review/", object("approved", approved)),
                result -> list.run());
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
        top(root, "촬영 기록", "내 미션방", this::rooms);
        LinearLayout body = body(root);
        body.addView(button("새로고침", false, this::images));
        call(() -> api.list("images/"), records -> {
            if (records.length() == 0) small(body, "아직 촬영 기록이 없어요.");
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
        request(() -> api.image(url), image::setImageBitmap, problem -> {
            body.removeView(image);
            small(body, errorMessage(problem));
        }, false);
    }

    ImageView thumbnailView(JSONObject mission) {
        ImageView view = new ImageView(this);
        view.setScaleType(ImageView.ScaleType.CENTER_CROP);
        view.setBackgroundColor(LINE);
        view.setContentDescription(mission.optString("name") + " 기준 사진");
        MissionApi current = api;
        int version = pageVersion;
        thumbnails.execute(() -> {
            if (version != pageVersion) return;
            try {
                android.graphics.Bitmap photo = current.image(mission.getString("reference_image_url") + "?size=thumb");
                runOnUiThread(() -> { if (version == pageVersion && !isDestroyed()) view.setImageBitmap(photo); });
            } catch (Exception error) {
                runOnUiThread(() -> view.setVisibility(View.GONE));
            }
        });
        return view;
    }

    void referencePhoto(LinearLayout body, JSONObject mission) {
        ImageView view = new ImageView(this);
        view.setScaleType(ImageView.ScaleType.FIT_CENTER);
        view.setBackgroundColor(INK);
        view.setContentDescription("방장이 등록한 목표 사진");
        LinearLayout.LayoutParams frame = new LinearLayout.LayoutParams(-1, dp(190));
        frame.bottomMargin = dp(6);
        body.addView(view, frame);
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
        openCapture(room, mission, registering, closeup, false);
    }

    private void openCapture(JSONObject room, JSONObject mission, boolean registering, boolean closeup, boolean treasure) {
        Runnable ready = () -> {
            if (mission.optBoolean("gps_enabled")) {
                withLocation(Math.min(30, mission.optInt("radius_m", 50)),
                        location -> startCapture(room, mission, registering, closeup, location, treasure));
            } else {
                startCapture(room, mission, registering, closeup, null, treasure);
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
        int where = pageVersion;
        Runnable retry = () -> {
            if (where == pageVersion) withLocation(maximumAccuracy, send);
        };
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            locationPermissionAction = retry;
            locationPermissionDeniedAction = () -> {
                if (where == pageVersion) showLocationHelp("앱의 위치 권한에서 ‘정확한 위치’를 허용한 뒤 다시 확인해 주세요.", true, retry);
            };
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION},
                    REQUEST_LOCATION);
            return;
        }
        if (locationTask != null) return;
        notifyUser("현재 위치를 확인하고 있습니다.");
        locationTask = new CurrentLocation(this, maximumAccuracy, (location, problem) -> {
            locationTask = null;
            if (where != pageVersion) return;
            if (location == null) showLocationHelp(problem, false, retry);
            else send.accept(location);
        });
        locationTask.start();
    }

    private void showLocationHelp(String reason, boolean permission, Runnable retry) {
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("현재 위치를 확인할 수 없어요")
                .setMessage(reason)
                .setNegativeButton("돌아가기", null)
                .setNeutralButton(permission ? "앱 설정" : "위치 설정", null)
                .setPositiveButton("다시 확인", (d, which) -> retry.run())
                .show();
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v -> {
            Intent settings = permission
                    ? new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", getPackageName(), null))
                    : new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS);
            try {
                startActivity(settings);
            } catch (ActivityNotFoundException e) {
                notifyUser(permission ? "휴대폰 설정에서 이 앱의 위치 권한을 확인해 주세요." : "휴대폰 설정에서 위치를 켜 주세요.");
            }
        });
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

    private void startCapture(JSONObject room, JSONObject mission, boolean registering, boolean closeup, Location location, boolean treasure) {
        if (capture != null) return;
        if (hunt != null) { hunt.close(); hunt = null; }
        captureBack = notice -> room(room, notice);
        back = () -> {
            CaptureScreen current = capture;
            if (current == null) return;
            current.requestLeave(() -> {
                if (current != capture) return;
                exitCapture();
                if (current.awaitingResult()) room(room, current.interruptedNotice());
                else mission(room, mission);
            });
        };
        capture = new CaptureScreen(this, api, network, mission, registering, closeup, location,
                outcome -> {
                    exitCapture();
                    result(room, mission, registering, closeup, outcome, treasure);
                }, back, () -> { exitCapture(); images(); });
        String usbKey = iceUrl.isEmpty() ? login.usbRelayKey(api.endpoint()) : "";
        if (iceUrl.isEmpty() && usbKey.isEmpty() && mission.optBoolean("has_capture_relay")) {
            CaptureScreen current=capture;
            String route="rooms/"+room.optInt("id")+"/missions/"+mission.optInt("id")+"/"
                    +(registering?"register":"verify")+"/relay/";
            request(() -> api.get(route), relay -> {
                if(capture==current) current.start(relay.optString("urls"),relay.optString("username"),relay.optString("credential"));
            }, error -> {
                if(capture==current){exitCapture();room(room,errorMessage(error));}
            },false);
        } else if (usbKey.isEmpty()) {
            capture.start(iceUrl, iceUsername, iceCredential);
        } else {
            capture.start("turn:127.0.0.1:3479?transport=tcp", "mission", usbKey);
        }
    }

    private void result(JSONObject room, JSONObject mission, boolean registering, boolean closeup, JSONObject outcome, boolean treasure) {
        String code = outcome.optString("status");
        back = () -> room(room);
        LinearLayout root = page();
        top(root, mission.optString("name"), "미션 목록", back);
        LinearLayout body = body(root);
        heading(body, treasure && "approved".equals(code) ? "보물 발견!" : status(code));
        if (registering && "registered".equals(code)) {
            if (!outcome.isNull("image_url")) {
                try { mission.put("reference_image_url", outcome.getString("image_url")); }
                catch (JSONException ignored) { /* The registration remains available in the room. */ }
            }
            if (outcome.optInt("target_id") > 0) {
                try { mission.put("target_id",outcome.getInt("target_id")); }
                catch(JSONException e){ throw new IllegalStateException(e); }
                body.addView(button("미션 설정", true, () -> openSettings(room,mission)));
            }
            if (outcome.optInt("target_id") > 0) body.addView(button("다음 · 위치 등록 또는 건너뛰기", true,
                    () -> openHunt(room, mission, outcome.optInt("target_id"), true)));
            if (canInvite(room)) {
                small(body, "팀원이 초대 코드로 들어와 이 미션을 촬영할 수 있어요.");
                body.addView(button("팀원 초대", true, () -> inviteTeam(room)));
            } else {
                body.addView(button("미션으로 돌아가기", true, () -> room(room)));
            }
        }
        showResultDetails(body, outcome);
        if ("retry".equals(code) || "failed".equals(code) || "rejected".equals(code) || "expired".equals(code) || "cancelled".equals(code)) {
            body.addView(button("다시 촬영하기", true, () -> openCapture(room, mission, registering, closeup, treasure)));
        }
        evidence(body, outcome);
    }

    private void showResultDetails(LinearLayout body, JSONObject outcome) {
        JSONObject object = outcome.optJSONObject("object_result");
        JSONObject location = outcome.optJSONObject("location_result");
        String objectReason = showCondition(body, "타겟 판정", object);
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

    private String scheduleSummary(JSONObject mission) {
        if(mission.optBoolean("completed")) return "인증 완료";
        String label=mission.optString("schedule_label","상시 인증");
        if(mission.isNull("days_until")) return label;
        int days=mission.optInt("days_until");
        return (days==0?"D-Day":"D-"+days)+" · "+label;
    }

    private String placeSummary(JSONObject mission) {
        String label=mission.optString("place_name");
        if(label.isEmpty())label="지도에 핀 저장됨";
        if(!mission.has("camera_heading"))return label;
        String[] compass={"북","북동","동","남동","남","남서","서","북서"};
        double degrees=mission.optDouble("camera_heading");
        return label+" · "+compass[(int)Math.round(degrees/45)%8]+" "+Math.round(degrees)%360+"°";
    }

    private void openSettings(JSONObject room, JSONObject mission) {
        LinearLayout layout=page();
        hunt=new HuntScreen(this,api,network,mission,mission.optInt("target_id"),true,room.optInt("id"),
                ignored -> room(room));
        layout.addView(hunt.view,new LinearLayout.LayoutParams(-1,-1));
        back=()->{if(hunt!=null)hunt.back();};
    }

    private void openHunt(JSONObject room, JSONObject mission, int target, boolean edit) {
        LinearLayout layout = page();
        hunt = new HuntScreen(this, api, network, mission, target, edit, takePhoto -> {
            if (takePhoto) {
                openCapture(room, mission, false, false, true);
            } else room(room);
        });
        layout.addView(hunt.view, new LinearLayout.LayoutParams(-1, -1));
        back = () -> { if (hunt != null) hunt.back(); };
    }

    void huntFix(double accuracyLimit, Consumer<Location> success, Consumer<String> failure) {
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            int page = pageVersion;
            locationPermissionAction = () -> { if (page == pageVersion) huntFix(accuracyLimit, success, failure); };
            locationPermissionDeniedAction = () -> failure.accept("위치 권한이 꺼져 있어요. 설정에서 정확한 위치를 허용하세요.");
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION}, REQUEST_LOCATION);
            return;
        }
        if (locationTask != null) { failure.accept("위치를 측정 중이에요."); return; }
        locationTask = new CurrentLocation(this, accuracyLimit, (fix, problem) -> {
            locationTask = null;
            if (fix == null) failure.accept(problem); else success.accept(fix);
        });
        locationTask.start();
    }

    @Override protected void onStop() {
        super.onStop();
        if (hunt != null) hunt.pause();
        if (locationTask != null) {
            locationTask.close();
            locationTask = null;
        }
        if (capture != null) {
            String notice = capture.interruptedNotice();
            Consumer<String> next = captureBack;
            exitCapture();
            if (!isFinishing() && next != null) {
                next.accept(notice);
            }
        }
    }

    @Override protected void onDestroy() {
        if (hunt != null) { hunt.close(); hunt = null; }
        exitCapture();
        if (locationTask != null) locationTask.close();
        network.shutdown();
        thumbnails.shutdownNow();
        super.onDestroy();
    }

    @Override public void onBackPressed() {
        back.run();
    }

    private <T> void call(Callable<T> work, Consumer<T> success) {
        call(work, success, failure -> notifyUser(errorMessage(failure)));
    }

    private <T> void call(Callable<T> work, Consumer<T> success, Consumer<Exception> failure) {
        request(work, success, failure, true);
    }

    private <T> void request(Callable<T> work, Consumer<T> success, Consumer<Exception> failure, boolean exclusive) {
        if (exclusive && busy) return;
        if (exclusive) busy = true;
        int target = pageVersion;
        network.execute(() -> {
            try {
                T result = work.call();
                runOnUiThread(() -> {
                    if (!isDestroyed() && target == pageVersion) {
                        if (exclusive) busy = false;
                        success.accept(result);
                    }
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (isDestroyed() || target != pageVersion) return;
                    if (exclusive) busy = false;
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
        if (hunt != null) { hunt.close(); hunt = null; }
        pageVersion++;
        busy = false;
        if (locationTask != null) {
            locationTask.close();
            locationTask = null;
        }
        LinearLayout window = new LinearLayout(this);
        window.setBackgroundColor(PAGE);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setBackgroundColor(PAGE);
        window.addView(layout, new LinearLayout.LayoutParams(-1, -1));
        window.setOnApplyWindowInsetsListener((view, insets) -> {
            window.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(window);
        window.requestApplyInsets();
        return layout;
    }

    private LinearLayout body(LinearLayout root) {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(20), dp(14), dp(20), dp(20));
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
        row.setBackgroundColor(PAGE);
        row.setPadding(dp(20), dp(6), dp(12), dp(6));
        row.setMinimumHeight(dp(58));
        boolean brand = action.equals("계정") || action.equals("연결 설정");
        if (brand) {
            ImageView mark = new ImageView(this);
            mark.setImageResource(R.drawable.ic_paw_stamp);
            mark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
            LinearLayout.LayoutParams markSize = new LinearLayout.LayoutParams(dp(30), dp(30));
            markSize.rightMargin = dp(10);
            row.addView(mark, markSize);
        } else {
            TextView arrow = label("‹", 32, INK);
            arrow.setGravity(Gravity.CENTER);
            arrow.setContentDescription(action);
            arrow.setOnClickListener(v -> navigation.run());
            row.addView(arrow,new LinearLayout.LayoutParams(dp(44), dp(48)));
        }
        TextView heading = label(title, 23, INK);
        heading.setPadding(0, 0, dp(8), 0);
        bold(heading);
        row.addView(heading, new LinearLayout.LayoutParams(0, -2, 1));
        Button utility = new Button(this, null, android.R.attr.borderlessButtonStyle);
        utility.setText(action);
        utility.setTextColor(INK);
        utility.setAllCaps(false);
        utility.setMinHeight(dp(48));
        utility.setMinWidth(dp(48));
        utility.setOnClickListener(v -> navigation.run());
        if (brand) row.addView(utility);
        root.addView(row, new LinearLayout.LayoutParams(-1, -2));
        View rule = new View(this);
        rule.setBackgroundColor(LINE);
        root.addView(rule, new LinearLayout.LayoutParams(-1,dp(1)));
    }

    private LinearLayout panel(LinearLayout parent, int color) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable surface = new GradientDrawable();
        surface.setColor(color);
        surface.setCornerRadius(dp(12));
        surface.setStroke(dp(1), LINE);
        box.setBackground(surface);
        box.setPadding(dp(16),dp(14),dp(16),dp(14));
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(-1,-2);
        size.topMargin = dp(10);
        parent.addView(box,size);
        return box;
    }

    private void divider(LinearLayout parent) {
        View line = new View(this);
        line.setBackgroundColor(LINE);
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(-1,dp(1));
        size.setMargins(0,dp(10),0,dp(8));
        parent.addView(line,size);
    }

    private void stat(LinearLayout row,String caption,String number) {
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        row.addView(column,new LinearLayout.LayoutParams(0,-2,1));
        column.addView(label(caption,12,MUTED));
        TextView value = label(number,17,INK);
        bold(value);
        column.addView(value);
    }

    private void rankingRow(LinearLayout table,String rank,String name,String score,boolean mine) {
        LinearLayout row = new LinearLayout(this);
        row.setPadding(dp(8),dp(7),dp(8),dp(7));
        if (mine) row.setBackgroundColor(0xfffff4eb);
        row.addView(label(rank,14,MUTED),new LinearLayout.LayoutParams(dp(46),-2));
        row.addView(label(name,15,INK),new LinearLayout.LayoutParams(0,-2,1));
        row.addView(label(score,14,INK));
        table.addView(row);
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
        button.setTextSize(15);
        button.setTypeface(appFont, Typeface.BOLD);
        button.setLetterSpacing(0f);
        button.setStateListAnimator(null);
        button.setTextColor(new ColorStateList(BUTTON_STATES, new int[]{Color.WHITE, 0xff606b6e, emphasized ? Color.WHITE : INK}));
        GradientDrawable surface = new GradientDrawable();
        surface.setColor(new ColorStateList(BUTTON_STATES, new int[]{INK, 0xffe4e7e6, emphasized ? ACCENT : Color.WHITE}));
        surface.setStroke(dp(1), emphasized ? Color.TRANSPARENT : LINE);
        surface.setCornerRadius(dp(7));
        RippleDrawable ripple = new RippleDrawable(ColorStateList.valueOf(0x2918292f), surface, null);
        button.setBackground(new InsetDrawable(ripple, 0, dp(3), 0, dp(3)));
        button.setPadding(dp(12), dp(6), dp(12), dp(6));
        button.setOnClickListener(view -> click.run());
        return button;
    }

    TextView label(String value, int size, int color) {
        TextView label = new TextView(this);
        label.setTypeface(appFont);
        label.setText(value);
        label.setTextSize(size);
        label.setTextColor(color);
        return label;
    }

    private void heading(LinearLayout body, String text) {
        boolean first = body.getChildCount() == 0;
        TextView label = label(text, first ? 27 : 19, INK);
        bold(label);
        label.setPadding(0, dp(first ? 5 : 22), 0, dp(10));
        body.addView(label);
    }

    private TextView small(LinearLayout body, String text) {
        TextView label = label(text, 14, MUTED);
        label.setPadding(0, dp(4), 0, dp(8));
        body.addView(label);
        return label;
    }

    private void bold(TextView text) {
        text.setTypeface(appFont, Typeface.BOLD);
    }

    private void card(LinearLayout body, String title, String details, Runnable click) {
        card(body, title, details, click, null);
    }

    private View card(LinearLayout body, String title, String details, Runnable click, ImageView thumb) {
        LinearLayout card = new LinearLayout(this);
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setPadding(dp(2), dp(14), dp(2), dp(14));
        if (thumb != null) {
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(dp(72), dp(54));
            params.setMarginEnd(dp(12));
            card.addView(thumb, params);
        }
        LinearLayout lines = new LinearLayout(this);
        lines.setOrientation(LinearLayout.VERTICAL);
        card.addView(lines, new LinearLayout.LayoutParams(0, -2, 1));
        TextView name = label(title, 17, INK);
        bold(name);
        lines.addView(name);
        TextView state = label(details, 13, MUTED);
        state.setPadding(0, dp(3), 0, 0);
        lines.addView(state);
        if (click != null) {
            ImageView disclosure = new ImageView(this);
            disclosure.setImageResource(R.drawable.ic_row_disclosure);
            disclosure.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
            card.addView(disclosure, new LinearLayout.LayoutParams(dp(20), dp(20)));
            card.setBackground(new RippleDrawable(ColorStateList.valueOf(0x1618292f), null, null));
            card.setOnClickListener(view -> click.run());
            card.setFocusable(true);
        }
        body.addView(card);
        View rule = new View(this);
        rule.setBackgroundColor(LINE);
        body.addView(rule, new LinearLayout.LayoutParams(-1, dp(1)));
        return card;
    }

    private EditText input(LinearLayout root, String label, String value, int type) {
        TextView caption = label(label, 14, INK);
        caption.setPadding(0, dp(12), 0, dp(4));
        root.addView(caption);
        EditText field = new EditText(this);
        field.setId(View.generateViewId());
        caption.setLabelFor(field.getId());
        field.setText(value);
        field.setSingleLine(true);
        field.setInputType(type);
        field.setTypeface(appFont);
        field.setTextColor(INK);
        field.setTextSize(16);
        field.setMinHeight(dp(48));
        field.setPadding(dp(12), dp(8), dp(12), dp(8));
        GradientDrawable background = new GradientDrawable();
        background.setColor(Color.WHITE);
        background.setCornerRadius(dp(6));
        background.setStroke(dp(1), new ColorStateList(new int[][]{{android.R.attr.state_focused}, {}}, new int[]{INK, LINE}));
        field.setBackground(background);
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

    private static String missionStatus(String code) {
        switch (code) {
            case "active": return "참여 가능";
            case "closed": return "종료";
            default: return "타겟 등록 전";
        }
    }

    private static String status(String code) {
        switch (code) {
            case "registered": return "타겟 등록 완료";
            case "approved": return "인증 완료";
            case "rejected": return "인증 조건 불일치";
            case "review": return "방장 확인 대기";
            case "retry": return "추가 확인 필요";
            case "failed": return "촬영을 처리하지 못했습니다";
            case "unconfirmed": return "저장 결과 미확인";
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
