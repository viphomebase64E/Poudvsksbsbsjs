package kz.inurasi.contrast;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

import org.libsdl.app.SDLActivity;

/**
 * Игровой экран: SDL-активити вокруг libmain.so (общий рантайм ps3recomp).
 *
 * Статус на этот раунд (см. CONTRAST_STATUS.md): libmain.so с рекомпилированным
 * кодом Contrast подключается сборкой позже (Этап 2/3 по гейту). Если библиотеки
 * ещё нет в APK, здесь показывается честная диагностика вместо падения.
 */
public class ContrastActivity extends SDLActivity {

    @Override
    protected String[] getLibraries() {
        return new String[]{"SDL3", "main"};
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        try {
            super.onCreate(savedInstanceState);
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } catch (Throwable missingRuntime) {
            // Рантайм игры ещё не включён в сборку: без библиотек SDL падает.
            showRuntimeMissing(missingRuntime);
        }
    }

    private void showRuntimeMissing(Throwable cause) {
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        FrameLayout root = new FrameLayout(this);
        TextView text = new TextView(this);
        text.setText("Рантайм игры ещё не включён в эту сборку.\n\n"
                + "Сборка Contrast ожидает рекомпиляцию PPU/SPU своего PKG\n"
                + "(CONTRAST_STATUS.md, Этап 2). После неё здесь запустится игра.\n\n"
                + "Диагностика: " + (cause.getMessage() == null
                ? cause.toString() : cause.getMessage()));
        text.setTextColor(0xFFF2ECDD);
        text.setTextSize(16);
        text.setGravity(Gravity.CENTER);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        text.setPadding(pad, pad, pad, pad);
        root.addView(text, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER));
        setContentView(root);
    }
}
