package com.haddol7.mission;

import android.app.AlertDialog;
import android.location.Location;
import android.graphics.drawable.GradientDrawable;
import android.text.Html;
import android.text.method.LinkMovementMethod;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.osmdroid.config.Configuration;
import org.osmdroid.tileprovider.tilesource.TileSourceFactory;
import org.osmdroid.util.GeoPoint;
import org.osmdroid.views.MapView;
import org.osmdroid.views.overlay.Marker;
import org.osmdroid.views.overlay.Polygon;

import java.io.File;
import java.util.Locale;

final class MissionMap {
    static AlertDialog show(MainActivity activity, double latitude, double longitude, int radius, Runnable confirm) {
        var settings = Configuration.getInstance();
        settings.setUserAgentValue(activity.getPackageName() + "/PhotoMission");
        File base = new File(activity.getCacheDir(), "mission-map");
        settings.setOsmdroidBasePath(base);
        settings.setOsmdroidTileCache(new File(base, "tiles"));
        LinearLayout panel = new LinearLayout(activity);
        panel.setOrientation(LinearLayout.VERTICAL);
        MapView map = new MapView(activity);
        map.setTileSource(TileSourceFactory.MAPNIK);
        map.setMultiTouchControls(true);
        panel.addView(map, new LinearLayout.LayoutParams(-1, activity.dp(245)));
        GeoPoint center = new GeoPoint(latitude, longitude);
        map.getController().setZoom(17.0);
        map.getController().setCenter(center);
        map.setContentDescription("미션 기준 위치와 허용 반경 " + radius + " m");
        Polygon circle = new Polygon(map);
        circle.setPoints(Polygon.pointsAsCircle(center, radius));
        circle.getFillPaint().setColor(0x33247D6C);
        circle.getOutlinePaint().setColor(0xFF176D59);
        circle.getOutlinePaint().setStrokeWidth(activity.dp(2));
        map.getOverlays().add(circle);
        Marker pin = new Marker(map);
        pin.setPosition(center);
        mark(activity, pin, 0xFF176D59);
        pin.setTitle("미션 기준 위치");
        map.getOverlays().add(pin);
        map.addOnLayoutChangeListener(new android.view.View.OnLayoutChangeListener() {
            public void onLayoutChange(android.view.View v, int l, int t, int r, int b, int ol, int ot, int or, int ob) {
                if (map.getWidth() <= 0 || map.getHeight() <= 0) return;
                map.removeOnLayoutChangeListener(this);
                map.zoomToBoundingBox(circle.getBounds(), false, activity.dp(28), 19.0, null);
                map.getController().setCenter(center);
            }
        });
        TextView legend = activity.label(String.format(Locale.KOREA,
                "미션 기준 위치   %.5f, %.5f\n허용 반경 %d m", latitude, longitude, radius), 15, MainActivity.INK);
        legend.setPadding(activity.dp(16),activity.dp(8),activity.dp(16),0);
        panel.addView(legend);
        TextView attribution = activity.label("", 13, MainActivity.MUTED);
        attribution.setPadding(activity.dp(16),0,0,0);
        attribution.setText(Html.fromHtml("<a href='https://www.openstreetmap.org/copyright'>© OpenStreetMap contributors</a>", 0));
        attribution.setMovementMethod(LinkMovementMethod.getInstance());
        panel.addView(attribution);
        AlertDialog.Builder builder = new AlertDialog.Builder(activity).setTitle("미션 위치 확인").setView(panel);
        if (confirm == null) builder.setPositiveButton("닫기", null).setNeutralButton("내 위치 확인", null);
        else builder.setNegativeButton("돌아가기", null).setPositiveButton("이 위치로 만들기", (d,w) -> confirm.run());
        AlertDialog dialog = builder.create();
        dialog.setOnDismissListener(d -> { map.onPause(); map.onDetach(); });
        dialog.show();
        map.onResume();
        if (confirm == null) {
            Marker me = new Marker(map);
            me.setTitle("내 위치");
            mark(activity, me, 0xFF176BC0);
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v -> activity.withLocation(30, fix -> {
                if (!dialog.isShowing()) return;
                GeoPoint point = new GeoPoint(fix.getLatitude(), fix.getLongitude());
                me.setPosition(point);
                if (!map.getOverlays().contains(me)) map.getOverlays().add(me);
                float[] distance = new float[1];
                Location.distanceBetween(latitude, longitude, point.getLatitude(), point.getLongitude(), distance);
                legend.setText(String.format(Locale.KOREA, "초록: 기준점   파랑: 내 위치\n거리 %.0f m   /   허용 반경 %d m\n내 위치 오차 약 %.0f m",
                        distance[0], radius, fix.getAccuracy()));
                java.util.List<GeoPoint> bounds = new java.util.ArrayList<>(Polygon.pointsAsCircle(center, radius));
                bounds.add(point);
                map.zoomToBoundingBox(org.osmdroid.util.BoundingBox.fromGeoPoints(bounds), false, activity.dp(28), 19.0, null);
                map.invalidate();
            }));
        }
        return dialog;
    }

    private static void mark(MainActivity activity, Marker marker, int color) {
        GradientDrawable dot = new GradientDrawable();
        dot.setShape(GradientDrawable.OVAL);
        dot.setSize(activity.dp(16), activity.dp(16));
        dot.setColor(color);
        dot.setStroke(activity.dp(2), android.graphics.Color.WHITE);
        marker.setIcon(dot);
        marker.setAnchor(Marker.ANCHOR_CENTER, Marker.ANCHOR_CENTER);
    }
}
