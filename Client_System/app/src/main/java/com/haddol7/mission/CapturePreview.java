package com.haddol7.mission;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.widget.FrameLayout;

import org.json.JSONArray;
import org.json.JSONObject;
import org.webrtc.SurfaceViewRenderer;

import java.util.Collections;
import java.util.List;

/** The renderer and the overlay share the same upright, unmirrored video rectangle. */
final class CapturePreview extends FrameLayout {
    final SurfaceViewRenderer renderer;
    final Overlay overlay;
    private int videoWidth;
    private int videoHeight;

    CapturePreview(Context context) {
        super(context);
        setBackgroundColor(MainActivity.INK);
        renderer = new SurfaceViewRenderer(context);
        overlay = new Overlay(context);
        addView(renderer, new LayoutParams(-1, -1, Gravity.CENTER));
        addView(overlay, new LayoutParams(-1, -1, Gravity.CENTER));
    }

    void videoSize(int width, int height) {
        if (width == videoWidth && height == videoHeight) return;
        videoWidth = width;
        videoHeight = height;
        overlay.hasVideo = width > 0 && height > 0;
        requestLayout();
    }

    @Override protected void onMeasure(int widthSpec, int heightSpec) {
        int width = MeasureSpec.getSize(widthSpec);
        int height = MeasureSpec.getSize(heightSpec);
        if (videoWidth > 0 && videoHeight > 0 && width > 0 && height > 0) {
            float scale = Math.min((float) width / videoWidth, (float) height / videoHeight);
            for (int i = 0; i < getChildCount(); i++) {
                LayoutParams params = (LayoutParams) getChildAt(i).getLayoutParams();
                params.width = Math.round(videoWidth * scale);
                params.height = Math.round(videoHeight * scale);
            }
        }
        super.onMeasure(widthSpec, heightSpec);
    }

    static RectF center() { return new RectF(.2f, .2f, .8f, .8f); }

    static RectF manualRegion(float x0, float y0, float x1, float y1) {
        RectF box = new RectF(Math.min(x0, x1), Math.min(y0, y1), Math.max(x0, x1), Math.max(y0, y1));
        if (box.width() >= .15f && box.height() >= .15f) return box;
        float left = Math.max(0, Math.min(.66f, x0 - .17f));
        float top = Math.max(0, Math.min(.66f, y0 - .17f));
        return new RectF(left, top, left + .34f, top + .34f);
    }

    static RectF readBox(JSONArray coords, boolean xywh) {
        if (coords == null || coords.length() != 4) return null;
        float x = (float) coords.optDouble(0), y = (float) coords.optDouble(1);
        float right = (float) coords.optDouble(2), bottom = (float) coords.optDouble(3);
        if (xywh) { right += x; bottom += y; }
        if (!(x >= 0 && y >= 0 && right > x && bottom > y && right <= 1.0001 && bottom <= 1.0001)) return null;
        return new RectF(x, y, Math.min(1, right), Math.min(1, bottom));
    }

    static final class Choice {
        final int id;
        final RectF box;
        final String name;
        final boolean recommended;
        Choice(int id, RectF box, String name, boolean recommended) {
            this.id = id;
            this.box = box;
            this.name = name;
            this.recommended = recommended;
        }
        String title() { return id + " " + name + (recommended ? " (추천)" : ""); }
        static Choice read(JSONObject raw) {
            if (raw == null) return null;
            int id = raw.optInt("id", -1);
            RectF box = readBox(raw.optJSONArray("box"), false);
            return id < 0 || box == null ? null : new Choice(id, box, raw.optString("label", "타겟"), raw.optBoolean("recommended"));
        }
    }

    interface Touch {
        void candidate(long frame, int id);
        void manual(RectF region);
    }

    static final class Overlay extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final float density;
        private String direction = "";
        private List<Choice> choices = Collections.emptyList();
        private RectF region = center();
        private RectF observedObject;
        private boolean manual;
        private boolean highlighted;
        private boolean dragging;
        private float startX, startY, endX, endY;
        private long frame = -1, downFrame = -1;
        private boolean hasVideo;
        Touch touch;

        Overlay(Context context) {
            super(context);
            density = getResources().getDisplayMetrics().density;
            setContentDescription("카메라 촬영 영역");
        }

        void state(RectF region, boolean highlighted, boolean manual, long frame, List<Choice> choices) {
            this.region = region;
            this.highlighted = highlighted;
            this.manual = manual;
            if (!manual) dragging = false;
            this.frame = frame;
            this.choices = choices;
            setContentDescription(highlighted ? "선택한 타겟 촬영 영역" : manual ? "직접 지정할 촬영 영역" :
                    region != null ? "중앙 촬영 영역" : "후보 촬영 영역");
            invalidate();
        }

        void direction(String value) {
            if (direction.equals(value)) return;
            direction = value;
            invalidate();
        }

        void observedObject(RectF box) {
            observedObject = box;
            invalidate();
        }

        @Override public boolean onTouchEvent(MotionEvent event) {
            if (!hasVideo || touch == null || (!manual && choices.isEmpty())) return false;
            float x = Math.min(1, Math.max(0, event.getX() / getWidth()));
            float y = Math.min(1, Math.max(0, event.getY() / getHeight()));
            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downFrame = frame;
                    startX = endX = x; startY = endY = y;
                    dragging = manual;
                    invalidate();
                    return true;
                case MotionEvent.ACTION_MOVE:
                    endX = x; endY = y;
                    if (dragging) invalidate();
                    return true;
                case MotionEvent.ACTION_UP:
                    performClick();
                    if (manual && dragging) {
                        dragging = false;
                        touch.manual(manualRegion(startX, startY, x, y));
                    } else if (downFrame == frame) {
                        Choice closest = null;
                        for (Choice choice : choices) {
                            if (choice.box.contains(x, y) && (closest == null ||
                                    choice.box.width()*choice.box.height() < closest.box.width()*closest.box.height())) closest = choice;
                        }
                        if (closest != null) touch.candidate(frame, closest.id);
                    }
                    invalidate();
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    dragging = false;
                    invalidate();
                    return true;
                default: return false;
            }
        }

        @Override public boolean performClick() { super.performClick(); return true; }

        @Override protected void onDraw(Canvas canvas) {
            int w = getWidth(), h = getHeight();
            if (!hasVideo || w == 0 || h == 0) return;
            if (observedObject != null) drawBox(canvas, observedObject, 0xff65f4c1, "분석 중인 타겟");
            else if (region != null) drawBox(canvas, region, Color.WHITE, highlighted ? "선택 영역" : "");
            if (dragging) drawBox(canvas, manualRegion(startX, startY, endX, endY), Color.WHITE, "");
            for (Choice c : choices) drawBox(canvas, c.box, c.recommended ? 0xff5de7bc : 0xffffdb68, String.valueOf(c.id));
            String arrow;
            switch (direction) {
                case "left": arrow = "←"; break;
                case "right": arrow = "→"; break;
                case "up": arrow = "↑"; break;
                case "down": arrow = "↓"; break;
                case "closer": arrow = "⊕"; break;
                default: return;
            }
            float size = Math.min(66*density, Math.max(46*density, Math.min(w, h)*.22f));
            float x = w*.50f, y = Math.max(size*.62f + 4*density, h*.22f);
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(Color.WHITE);
            canvas.drawCircle(x, y, size*.62f, paint);
            paint.setColor(0xffa7fbd9);
            canvas.drawCircle(x, y, size*.62f - 2*density, paint);
            paint.setColor(0xff172821);
            paint.setTextSize(size);
            paint.setTextAlign(Paint.Align.CENTER);
            canvas.drawText(arrow, x, y - (paint.ascent()+paint.descent()) / 2f, paint);
        }

        private void drawBox(Canvas canvas, RectF box, int color, String label) {
            float left = box.left * getWidth(), top = box.top * getHeight();
            paint.setColor(color);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(2*density);
            canvas.drawRect(left, top, box.right*getWidth(), box.bottom*getHeight(), paint);
            if (label.isEmpty()) return;
            paint.setStyle(Paint.Style.FILL);
            paint.setTextSize(14*density);
            paint.setTextAlign(Paint.Align.LEFT);
            float labelHeight = 20*density;
            canvas.drawRect(left, top, left + paint.measureText(label) + 8*density, top + labelHeight, paint);
            paint.setColor(Color.BLACK);
            canvas.drawText(label, left + 4*density, top + 15*density, paint);
        }
    }
}
