package kz.inurasi.contrastport;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.RectF;
import android.util.AttributeSet;
import android.view.MotionEvent;
import android.view.View;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import kz.inurasi.contrastport.core.PadConfig;
import kz.inurasi.contrastport.core.VirtualStick;

/**
 * Сенсорлық басқару қабаты. Раскладка {@link PadConfig} арқылы беріледі:
 * әр батырманың орны, мөлшері және мөлдірлігі жеке.
 *
 * Өңдеу режимінде (setEditMode) батырманы саусақпен сүйреп орнын өзгертуге
 * болады; таңдалған батырма қызғылт-сары жиекпен белгіленеді.
 */
public class TouchOverlayView extends View {

    public interface Listener {
        void onPadState(double stickX, double stickY, int buttons);
    }

    public interface EditListener {
        /** Таңдалған батырма өзгерді (null = ешқайсысы таңдалмаған). */
        void onSelectionChanged(PadConfig.Item item);

        /** Батырма сүйреліп орны өзгерді. */
        void onLayoutChanged();
    }

    /** Бір саусақ неге тиесілі: стик пе, әлде батырма маскасы ма. */
    private static final int OWNER_STICK = -1;

    private static final class Geo {
        final PadConfig.Item item;
        final float cx;
        final float cy;
        final float r;

        Geo(PadConfig.Item item, float cx, float cy, float r) {
            this.item = item;
            this.cx = cx;
            this.cy = cy;
            this.r = r;
        }
    }

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF rect = new RectF();
    private final Map<Integer, Integer> owners = new HashMap<>();
    private final List<Geo> geos = new ArrayList<>();

    private Listener listener;
    private EditListener editListener;
    private PadConfig config = PadConfig.defaults();
    private boolean editMode;
    private String selectedId;
    private String dragId;
    private float dragDx;
    private float dragDy;

    private VirtualStick stick = new VirtualStick(1, 0.12);
    private int stickPointer = -1;
    private double stickX;
    private double stickY;
    private int buttons;
    private float stickCx, stickCy, stickR;
    private float stickZoneTop;

    public TouchOverlayView(Context context, AttributeSet attrs) {
        super(context, attrs);
        setBackgroundColor(Color.TRANSPARENT);
    }

    public TouchOverlayView(Context context) {
        super(context);
        setBackgroundColor(Color.TRANSPARENT);
    }

    public void setListener(Listener listener) {
        this.listener = listener;
    }

    public void setEditListener(EditListener listener) {
        this.editListener = listener;
    }

    public void setConfig(PadConfig cfg) {
        this.config = cfg == null ? PadConfig.defaults() : cfg;
        layoutGeos();
        invalidate();
    }

    public PadConfig config() {
        return config;
    }

    public void setEditMode(boolean on) {
        editMode = on;
        dragId = null;
        if (on) {
            clearTouches();
        }
        invalidate();
    }

    public void select(String id) {
        selectedId = id;
        invalidate();
    }

    public void notifyConfigChanged() {
        layoutGeos();
        invalidate();
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        layoutGeos();
    }

    private void layoutGeos() {
        geos.clear();
        final int w = getWidth();
        final int h = getHeight();
        if (w <= 0 || h <= 0) {
            return;
        }
        final float m = Math.min(w, h);
        for (PadConfig.Item it : config.items()) {
            geos.add(new Geo(it, it.x * w, it.y * h, it.baseRadius * m * it.size));
        }
        Geo sg = geo(PadConfig.STICK_ID);
        if (sg != null) {
            stickCx = sg.cx;
            stickCy = sg.cy;
            stickR = sg.r;
            stick = new VirtualStick(stickR, 0.12);
            stickZoneTop = stickCy - stickR * 1.25f;
        }
    }

    private Geo geo(String id) {
        for (Geo g : geos) {
            if (g.item.id.equals(id)) {
                return g;
            }
        }
        return null;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (geos.isEmpty()) {
            return;
        }
        paint.setTextAlign(Paint.Align.CENTER);

        Geo sg = geo(PadConfig.STICK_ID);
        if (sg != null) {
            drawStick(canvas, sg);
        }
        for (Geo g : geos) {
            if (!g.item.stick) {
                drawButton(canvas, g);
            }
        }
        // Таңдалған батырманың қызғылт-сары жиегі.
        if (editMode && selectedId != null) {
            Geo g = geo(selectedId);
            if (g != null) {
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(Math.max(3f, g.r * 0.09f));
                paint.setPathEffect(null);
                paint.setColor(0xFFFFC857);
                canvas.drawCircle(g.cx, g.cy, g.r * 1.06f, paint);
            }
        }
    }

    private void drawStick(Canvas canvas, Geo g) {
        int alpha = (int) (g.item.alpha * 255f);
        boolean selected = editMode && g.item.id.equals(selectedId);

        paint.setStyle(Paint.Style.FILL);
        paint.setColor(Color.argb((int) (alpha * 0.28f), 18, 22, 30));
        canvas.drawCircle(g.cx, g.cy, g.r, paint);

        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(Math.max(2.5f, g.r * 0.045f));
        paint.setColor(Color.argb((int) (alpha * 0.85f), 255, 255, 255));
        canvas.drawCircle(g.cx, g.cy, g.r, paint);

        // Стик ишкі шеңбері (қозғалыс аймағы).
        paint.setStrokeWidth(Math.max(1.5f, g.r * 0.02f));
        paint.setColor(Color.argb((int) (alpha * 0.35f), 255, 255, 255));
        canvas.drawCircle(g.cx, g.cy, g.r * 0.66f, paint);

        float kx = g.cx + (float) (stickX * g.r * 0.66f);
        float ky = g.cy + (float) (stickY * g.r * 0.66f);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(Color.argb((int) (alpha * 0.9f), 240, 242, 248));
        canvas.drawCircle(kx, ky, g.r * 0.34f, paint);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(Math.max(1.5f, g.r * 0.025f));
        paint.setColor(Color.argb((int) (alpha * 0.5f), 20, 24, 32));
        canvas.drawCircle(kx, ky, g.r * 0.34f, paint);

        if (selected) {
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(Math.max(3f, g.r * 0.06f));
            paint.setColor(0xFFFFC857);
            canvas.drawCircle(g.cx, g.cy, g.r * 1.06f, paint);
        }
    }

    private void drawButton(Canvas canvas, Geo g) {
        int alpha = (int) (g.item.alpha * 255f);
        boolean down = (buttons & g.item.mask) != 0 && !editMode;

        paint.setPathEffect(null);
        if (down) {
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(Color.argb((int) (alpha * 0.92f), 255, 255, 255));
            canvas.drawCircle(g.cx, g.cy, g.r, paint);
        } else {
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(Color.argb((int) (alpha * 0.30f), 16, 20, 28));
            canvas.drawCircle(g.cx, g.cy, g.r, paint);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(Math.max(2f, g.r * 0.05f));
            paint.setColor(Color.argb((int) (alpha * 0.80f), 255, 255, 255));
            canvas.drawCircle(g.cx, g.cy, g.r, paint);
        }

        String label = g.item.label;
        float scale = label.length() > 2 ? 0.60f : (label.length() == 2 ? 0.80f : 0.98f);
        paint.setStyle(Paint.Style.FILL);
        paint.setTextSize(g.r * scale);
        paint.setFakeBoldText(label.length() == 1 || label.length() == 2);
        paint.setColor(down ? Color.argb(240, 16, 20, 28) : Color.argb((int) Math.min(255, alpha * 1.05f), 255, 255, 255));
        Paint.FontMetrics fm = paint.getFontMetrics();
        float baseline = g.cy - (fm.ascent + fm.descent) / 2f;
        canvas.drawText(label, g.cx, baseline, paint);
        paint.setFakeBoldText(false);

        if (editMode) {
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(Math.max(1.5f, g.r * 0.03f));
            paint.setColor(Color.argb(110, 255, 255, 255));
            paint.setPathEffect(new DashPathEffect(new float[] {8f, 6f}, 0f));
            canvas.drawCircle(g.cx, g.cy, g.r * 1.14f, paint);
            paint.setPathEffect(null);
        }
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (geos.isEmpty()) {
            return super.onTouchEvent(e);
        }
        if (editMode) {
            handleEditTouch(e);
            return true;
        }
        int action = e.getActionMasked();
        switch (action) {
            case MotionEvent.ACTION_DOWN:
            case MotionEvent.ACTION_POINTER_DOWN: {
                int idx = e.getActionIndex();
                onPointerDown(e.getPointerId(idx), e.getX(idx), e.getY(idx));
                break;
            }
            case MotionEvent.ACTION_MOVE: {
                if (stickPointer != -1) {
                    int idx = e.findPointerIndex(stickPointer);
                    if (idx >= 0) {
                        updateStick(e.getX(idx), e.getY(idx));
                    }
                }
                break;
            }
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_POINTER_UP: {
                int idx = e.getActionIndex();
                onPointerUp(e.getPointerId(idx));
                break;
            }
            case MotionEvent.ACTION_CANCEL:
                clearTouches();
                break;
            default:
                return super.onTouchEvent(e);
        }
        recompute();
        invalidate();
        return true;
    }

    private void handleEditTouch(MotionEvent e) {
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
            case MotionEvent.ACTION_POINTER_DOWN: {
                int idx = e.getActionIndex();
                float x = e.getX(idx);
                float y = e.getY(idx);
                Geo hit = null;
                for (int i = geos.size() - 1; i >= 0; i--) {
                    Geo g = geos.get(i);
                    if (Math.hypot(x - g.cx, y - g.cy) <= g.r * 1.05f) {
                        hit = g;
                        break;
                    }
                }
                if (hit == null) {
                    dragId = null;
                    if (selectedId != null) {
                        selectedId = null;
                        if (editListener != null) {
                            editListener.onSelectionChanged(null);
                        }
                    }
                } else {
                    selectedId = hit.item.id;
                    dragId = hit.item.id;
                    dragDx = hit.cx - x;
                    dragDy = hit.cy - y;
                    if (editListener != null) {
                        editListener.onSelectionChanged(hit.item);
                    }
                }
                invalidate();
                break;
            }
            case MotionEvent.ACTION_MOVE: {
                if (dragId != null) {
                    int idx = e.findPointerIndex(e.getPointerId(e.getActionIndex()));
                    if (idx < 0) {
                        idx = 0;
                    }
                    PadConfig.Item it = config.get(dragId);
                    if (it != null && getWidth() > 0 && getHeight() > 0) {
                        it.moveTo((e.getX(idx) + dragDx) / getWidth(),
                                (e.getY(idx) + dragDy) / getHeight());
                        layoutGeos();
                        invalidate();
                        if (editListener != null) {
                            editListener.onLayoutChanged();
                        }
                    }
                }
                break;
            }
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_POINTER_UP:
            case MotionEvent.ACTION_CANCEL:
                dragId = null;
                break;
            default:
                break;
        }
    }

    private void clearTouches() {
        owners.clear();
        stickPointer = -1;
        stickX = 0;
        stickY = 0;
    }

    private void onPointerDown(int pointerId, float x, float y) {
        for (int i = geos.size() - 1; i >= 0; i--) {
            Geo g = geos.get(i);
            if (g.item.stick) {
                continue;
            }
            if (Math.hypot(x - g.cx, y - g.cy) <= g.r * 1.02f) {
                owners.put(pointerId, g.item.mask);
                return;
            }
        }
        if (x < getWidth() * 0.5f && y > stickZoneTop && stickPointer == -1) {
            stickPointer = pointerId;
            owners.put(pointerId, OWNER_STICK);
            updateStick(x, y);
        }
    }

    private void onPointerUp(int pointerId) {
        owners.remove(pointerId);
        if (pointerId == stickPointer) {
            stickPointer = -1;
            stickX = 0;
            stickY = 0;
        }
    }

    private void updateStick(float x, float y) {
        double[] v = stick.map(x - stickCx, y - stickCy);
        stickX = v[0];
        stickY = v[1];
    }

    private void recompute() {
        int state = 0;
        for (Map.Entry<Integer, Integer> entry : owners.entrySet()) {
            if (entry.getValue() != OWNER_STICK) {
                state |= entry.getValue();
            }
        }
        buttons = state;
        if (listener != null) {
            listener.onPadState(stickX, stickY, buttons);
        }
    }
}
