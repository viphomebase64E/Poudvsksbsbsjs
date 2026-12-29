package kz.inurasi.contrastport;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.util.AttributeSet;
import android.view.MotionEvent;
import android.view.View;

import java.util.HashMap;
import java.util.Map;

import kz.inurasi.contrastport.core.PadButtons;
import kz.inurasi.contrastport.core.VirtualStick;

/**
 * Сенсорлық басқару: сол жақта виртуалды стик, оң жақта төрт батырма
 * (Triangle сверху, Cross снизу, Square слева, Circle справа).
 * Күй өзгерген сайын Listener шақырылады.
 */
public class TouchOverlayView extends View {

    public interface Listener {
        void onPadState(double stickX, double stickY, int buttons);
    }

    private static final int STICK = -1;

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final VirtualStick stick = new VirtualStick(1, 0.1);
    private final Map<Integer, Integer> owners = new HashMap<>();

    private Listener listener;
    private int stickPointer = -1;
    private double stickX;
    private double stickY;
    private int buttons;
    private float stickCx, stickCy, stickR;
    private float btnCx, btnCy, btnOffset, btnR;

    public TouchOverlayView(Context context, AttributeSet attrs) {
        super(context, attrs);
    }

    public void setListener(Listener listener) {
        this.listener = listener;
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        float unit = Math.min(w / 4f, h / 2f);
        stickCx = w * 0.25f;
        stickCy = h * 0.5f;
        stickR = unit * 0.8f;
        btnCx = w * 0.75f;
        btnCy = h * 0.5f;
        btnOffset = unit * 0.5f;
        btnR = btnOffset * 0.45f;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(4f);
        paint.setColor(Color.argb(140, 255, 255, 255));
        canvas.drawCircle(stickCx, stickCy, stickR, paint);

        float knobX = stickCx + (float) (stickX * stickR);
        float knobY = stickCy + (float) (stickY * stickR);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(Color.argb(160, 255, 255, 255));
        canvas.drawCircle(knobX, knobY, stickR * 0.35f, paint);

        for (int i = 0; i < 4; i++) {
            int mask = buttonMask(i);
            float[] c = buttonCenter(i);
            boolean down = (buttons & mask) != 0;
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(down ? Color.argb(200, 255, 255, 255) : Color.argb(90, 255, 255, 255));
            canvas.drawCircle(c[0], c[1], btnR, paint);
        }
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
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
                owners.clear();
                stickPointer = -1;
                stickX = 0;
                stickY = 0;
                break;
            default:
                return super.onTouchEvent(e);
        }
        recompute();
        invalidate();
        return true;
    }

    private void onPointerDown(int pointerId, float x, float y) {
        if (x < getWidth() / 2f && stickPointer == -1) {
            stickPointer = pointerId;
            owners.put(pointerId, STICK);
            updateStick(x, y);
            return;
        }
        if (x >= getWidth() / 2f) {
            int hit = hitButton(x, y);
            owners.put(pointerId, hit == -1 ? 0 : buttonMask(hit));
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
        // stick радиусы 1 деп алынады: map() нәтижесі [-1, 1] аралығында
        stickX = v[0];
        stickY = v[1];
    }

    private void recompute() {
        int state = 0;
        for (Map.Entry<Integer, Integer> entry : owners.entrySet()) {
            if (entry.getValue() != STICK) {
                state |= entry.getValue();
            }
        }
        buttons = state;
        if (listener != null) {
            listener.onPadState(stickX, stickY, buttons);
        }
    }

    /** Батырма индексі: 0=Triangle(жоғары), 1=Cross(төмен), 2=Square(сол), 3=Circle(оң). */
    private int hitButton(float x, float y) {
        for (int i = 0; i < 4; i++) {
            float[] c = buttonCenter(i);
            float dx = x - c[0];
            float dy = y - c[1];
            if (dx * dx + dy * dy <= btnR * btnR * 1.6f) {
                return i;
            }
        }
        return -1;
    }

    private float[] buttonCenter(int i) {
        switch (i) {
            case 0: return new float[] {btnCx, btnCy - btnOffset};
            case 1: return new float[] {btnCx, btnCy + btnOffset};
            case 2: return new float[] {btnCx - btnOffset, btnCy};
            default: return new float[] {btnCx + btnOffset, btnCy};
        }
    }

    private int buttonMask(int i) {
        switch (i) {
            case 0: return PadButtons.TRIANGLE;
            case 1: return PadButtons.CROSS;
            case 2: return PadButtons.SQUARE;
            default: return PadButtons.CIRCLE;
        }
    }
}
