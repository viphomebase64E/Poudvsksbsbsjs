package kz.inurasi.contrast;

import android.app.Activity;
import android.content.Intent;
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

    /** Ice Age 3 APK-ның жұмыс істейтін UI қабаты: экраннық геймпад (port 0),
     *  FPS санағы, RAM/разрешение статистикасы, диагностика. Native жағы
     *  (android_main.cpp: Java_kz_inurasi_iceage3_TouchControls_*) libmain.so-да
     *  бұрыннан бар — тек Java оверлейі жетіспеді. */
    private kz.inurasi.iceage3.TouchControls touch;

    @Override
    protected String[] getLibraries() {
        return new String[]{"SDL3", "main"};
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        // D23: RIF-ключ — ДО загрузки libmain. Без него EDAT-слой честно
        // отказывается отдавать шифротекст (fail-closed), но лучше увести
        // пользователя в лаунчер, где пароль (RAP) вводится, чем стартовать
        // в слепую. Старт напрямую (недавние/повтор) — тот путь, на котором
        // Contrast жил без ключа и умирал чёрным экраном.
        try {
            java.io.File files = getExternalFilesDir(null);
            String rifError = PkgInstaller.ensureRifkeyBlocking(
                    files == null ? null : new java.io.File(files, "game"));
            if (rifError != null) {
                android.widget.Toast.makeText(this, "Contrast: " + rifError,
                        android.widget.Toast.LENGTH_LONG).show();
                finish();
                startActivity(new Intent(this, ContrastLauncherActivity.class)
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP));
                return;
            }
        } catch (Throwable ignored) {
            // падать здесь нельзя; нативный слой всё равно fail-closed
        }
        try {
            super.onCreate(savedInstanceState);
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            // TouchControls-ті SDL бетінің үстіне қоямыз (IceAge3Activity-тегі
            // дәл сол схема): экраннық геймпад, FPS санағы, статистика. Ойын
            // батырманы күтсе де («PRESS START»), енді басуға болады.
            touch = new kz.inurasi.iceage3.TouchControls(this);
            FrameLayout root = (FrameLayout) findViewById(android.R.id.content);
            root.addView(touch, new FrameLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT));
        } catch (Throwable missingRuntime) {
            // Рантайм игры ещё не включён в сборку: без библиотек SDL падает.
            showRuntimeMissing(missingRuntime);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (touch != null) touch.releaseAll();   // кеткенде ештеңе басылмаған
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
