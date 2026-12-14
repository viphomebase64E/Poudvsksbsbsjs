package kz.inurasi.contrast;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.File;
import java.util.List;
import java.util.Locale;

/**
 * Лаунчер Contrast: выбор СВОЕГО PKG через SAF → проверка → установка → PLAY.
 *
 * Визуальный стиль — свой (нуар/ар-деко Contrast), не копия Ice Age 3:
 * собственные цвета, заголовок-монограмма, лаконичные карточки. Из Ice Age 3
 * взята только техника: рисование UI кодом, строки-циклы настроек, фоновые
 * потоки установки с колбэками на главный поток.
 *
 * Процесс пользователя (промпт, раздел 3): SELECT GAME → SAF → автоматическая
 * проверка (Title ID/Content ID/размер/MD5) → подготовка файлов → PLAY.
 */
public class ContrastLauncherActivity extends Activity {

    // ---- Палитра Contrast: тёмный нуар, золото, слоновая кость -------------
    private static final int COL_BG_TOP = 0xFF14121A;
    private static final int COL_BG_BOT = 0xFF1D1926;
    private static final int COL_CARD = 0xFF221C2E;
    private static final int COL_TEXT = 0xFFF2ECDD;
    private static final int COL_DIM = 0xFF9B8FA8;
    private static final int COL_GOLD = 0xFFD8B45A;
    private static final int COL_VIOLET = 0xFF7B5CB8;
    private static final int COL_RING = 0x33D8B45A;
    private static final int COL_GOOD = 0xFF79B98A;
    private static final int COL_BAD = 0xFFC25B4E;

    private File ext, gameDir, iniFile, logFile;
    private TextView statusLine, checkLine, phaseLine, gameTitle;
    private ProgressBar progress;
    private Button selectBtn, playBtn;
    private boolean installing = false;
    private static final int REQ_PICK_PKG = 201;
    private static final int REQ_PICK_RAP = 202;
    /** Личный .rap владельца (D17): память + files/exdata (0600), не логи. */
    private byte[] rapBytes;

    private float dp(float v) {
        return getResources().getDisplayMetrics().density * v;
    }

    private GradientDrawable pill(int fill, float radiusDp, int strokeDp, int strokeColor) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(dp(radiusDp));
        if (strokeDp > 0) {
            g.setStroke((int) dp(strokeDp), strokeColor);
        }
        return g;
    }

    private LinearLayout card(LinearLayout parent, String title) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(pill(COL_CARD, 16, 1, COL_RING));
        int p = (int) dp(14);
        box.setPadding(p, p, p, p);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, (int) dp(10), 0, 0);
        parent.addView(box, lp);
        TextView head = new TextView(this);
        head.setText(title.toUpperCase());
        head.setTextColor(COL_GOLD);
        head.setTextSize(12);
        head.setLetterSpacing(0.18f);
        box.addView(head);
        return box;
    }

    private TextView row(LinearLayout parent, String label, View.OnClickListener click) {
        TextView t = new TextView(this);
        t.setText(label);
        t.setTextColor(COL_TEXT);
        t.setTextSize(15);
        int v = (int) dp(11);
        t.setPadding(0, v, 0, v);
        if (click != null) {
            t.setBackground(pill(0x11000000, 10, 0, 0));
            t.setOnClickListener(click);
        }
        parent.addView(t, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        return t;
    }

    private void stylePrimary(Button b) {
        b.setTextColor(0xFF1A1420);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setAllCaps(false);
        b.setBackground(pill(COL_GOLD, 28, 0, 0));
        int v = (int) dp(15);
        b.setPadding(0, v, 0, v);
    }

    private void styleGhost(Button b) {
        b.setTextColor(COL_GOLD);
        b.setAllCaps(false);
        b.setBackground(pill(0x00000000, 26, 1, COL_GOLD));
        int v = (int) dp(13);
        b.setPadding(0, v, 0, v);
    }

    // ---- жизненный цикл ------------------------------------------------------

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        ext = getExternalFilesDir(null);
        gameDir = ext == null ? null : new File(ext, "game");
        iniFile = ext == null ? null : new File(ext, ContrastGame.INI_FILE);
        logFile = ext == null ? null : new File(ext, "logs/last_run_err.txt");
        rapBytes = ext == null ? null : readRapFile();
        buildUi();
        if (ext == null) {
            setStatus("Внешнее хранилище недоступно.", COL_BAD);
            playBtn.setEnabled(false);
            selectBtn.setEnabled(false);
            return;
        }
        refreshStatus();
    }

    /** Есть ли уже подготовленные файлы игры. */
    private boolean gameReady() {
        return ebootElf().isFile();
    }

    /** EBOOT.BIN — распакованный, но ещё зашифрованный (до D8). */
    private File ebootBin() {
        return new File(gameDir, "PS3_GAME/USRDIR/EBOOT.BIN");
    }

    /** EBOOT.elf — расшифрованный (D8), его грузит нативный рантайм. */
    private File ebootElf() {
        return new File(gameDir, "PS3_GAME/USRDIR/EBOOT.elf");
    }

    private void refreshStatus() {
        if (ebootElf().isFile()) {
            setStatus("Игра подготовлена: " + gameDir.getAbsolutePath(), COL_GOOD);
            checkLine.setText("Файл проверен при установке. «Проверить файлы» — повторно.");
            playBtn.setEnabled(true);
        } else if (ebootBin().isFile()) {
            setStatus("Установлено. Для запуска нужен пароль (RAP).", COL_GOLD);
            checkLine.setText("Нажмите PLAY и введите пароль — лицензию владельца (файл .rap).");
            playBtn.setEnabled(true);
        } else {
            setStatus("Файл игры не выбран.", COL_DIM);
            checkLine.setText("Нужен ваш PKG Contrast (NPUB31364).");
            playBtn.setEnabled(false);
        }
    }

    private void setStatus(String text, int color) {
        statusLine.setText(text);
        statusLine.setTextColor(color);
    }

    // ---- UI -------------------------------------------------------------------

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackground(pill(COL_BG_TOP, 0, 0, 0));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) dp(16);
        root.setPadding(pad, pad, pad, pad);
        root.setBackground(new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM, new int[]{COL_BG_TOP, COL_BG_BOT}));
        scroll.addView(root, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        setContentView(scroll);

        // Заголовок: монограмма + имя игры
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        root.addView(header, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        android.widget.ImageView logo = new android.widget.ImageView(this);
        logo.setImageResource(R.drawable.contrast_logo);
        int logoSize = (int) dp(56);
        header.addView(logo, new LinearLayout.LayoutParams(logoSize, logoSize));
        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        int titlePad = (int) dp(12);
        titles.setPadding(titlePad, 0, 0, 0);
        header.addView(titles, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        gameTitle = new TextView(this);
        gameTitle.setText("CONTRAST");
        gameTitle.setTextColor(COL_GOLD);
        gameTitle.setTextSize(26);
        gameTitle.setLetterSpacing(0.22f);
        gameTitle.setTypeface(Typeface.DEFAULT_BOLD);
        titles.addView(gameTitle);
        TextView sub = new TextView(this);
        sub.setText("PlayStation 3 · NPUB31364 · Android Port");
        sub.setTextColor(COL_DIM);
        sub.setTextSize(12);
        sub.setLetterSpacing(0.08f);
        titles.addView(sub);

        // Карточка «Игра»
        LinearLayout game = card(root, "Игра");
        statusLine = new TextView(this);
        statusLine.setTextSize(15);
        game.addView(statusLine);
        checkLine = new TextView(this);
        checkLine.setTextColor(COL_DIM);
        checkLine.setTextSize(13);
        game.addView(checkLine);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(1000);
        progress.setVisibility(View.GONE);
        game.addView(progress, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        phaseLine = new TextView(this);
        phaseLine.setTextColor(COL_DIM);
        phaseLine.setTextSize(13);
        game.addView(phaseLine);

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1);
        blp.setMargins(0, (int) dp(12), (int) dp(6), 0);
        LinearLayout.LayoutParams blp2 = new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1);
        blp2.setMargins((int) dp(6), (int) dp(12), 0, 0);
        game.addView(buttons);
        selectBtn = new Button(this);
        selectBtn.setText("SELECT GAME");
        styleGhost(selectBtn);
        buttons.addView(selectBtn, blp);
        playBtn = new Button(this);
        playBtn.setText("PLAY");
        stylePrimary(playBtn);
        buttons.addView(playBtn, blp2);
        selectBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                pickGameFile();
            }
        });
        playBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                onBtnPlay();
            }
        });

        // Карточка «Графика»
        LinearLayout gfx = card(root, "Графика");
        final TextView scaleRow = row(gfx, "", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                cycleRenderScale();
            }
        });
        final TextView qualityRow = row(gfx, "", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                cycleQuality();
            }
        });
        final TextView fpsRow = row(gfx, "", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                toggleFps();
            }
        });
        renderRows.put("scale", scaleRow);
        renderRows.put("quality", qualityRow);
        renderRows.put("fps", fpsRow);

        // Карточка «Управление»
        LinearLayout padCard = card(root, "Управление");
        final TextView sizeRow = row(padCard, "", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                cycleButtonSize();
            }
        });
        final TextView opacityRow = row(padCard, "", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                cycleOpacity();
            }
        });
        final TextView layoutRow = row(padCard, "", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                toggleLayout();
            }
        });
        renderRows.put("size", sizeRow);
        renderRows.put("opacity", opacityRow);
        renderRows.put("layout", layoutRow);
        row(padCard, "Геймпад: подключается по Bluetooth,\nкнопки сопоставляются автоматически", null)
                .setTextColor(COL_DIM);

        // Карточка «Диагностика»
        LinearLayout diag = card(root, "Диагностика");
        row(diag, "Проверить файлы игры", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                verifyFiles();
            }
        });
        row(diag, "Лог последнего запуска", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showLog();
            }
        });
        TextView version = row(diag, "Версия: " + appVersion(), null);
        version.setTextColor(COL_DIM);

        renderSettings();
    }

    private final java.util.Map<String, TextView> renderRows = new java.util.HashMap<>();

    // ---- настройки (contrast.ini) ---------------------------------------------

    private static final String[] SCALES = {"100%", "85%", "75%", "50%"};
    private static final String[] SCALE_VALUES = {"1.00", "0.85", "0.75", "0.50"};
    private static final String[] QUALITY = {"Низкое", "Стандарт", "Красивое"};
    private static final String[] QUALITY_SCALE = {"0.50", "0.75", "1.00"};
    private static final String[] BTN_SIZES = {"100%", "115%", "130%", "85%"};
    private static final String[] OPACITIES = {"100%", "75%", "50%"};
    private static final String[] LAYOUTS = {"простая", "полная"};

    private int indexOf(String value, String[] list, int fallback) {
        for (int i = 0; i < list.length; i++) {
            if (list[i].equals(value)) {
                return i;
            }
        }
        return fallback;
    }

    private void renderSettings() {
        String scale = ContrastGame.get(iniFile, "RSX_SCALE", "0.75");
        renderRows.get("scale").setText("Масштаб рендера: "
                + SCALES[indexOf(scale, SCALE_VALUES, 2)]);
        String quality = ContrastGame.get(iniFile, "IC_QUALITY", "1");
        renderRows.get("quality").setText("Качество: "
                + QUALITY[indexOf(quality, new String[]{"0", "1", "2"}, 1)]);
        String fps = ContrastGame.get(iniFile, "IA3_FPS", "1");
        renderRows.get("fps").setText("Счётчик FPS: " + ("1".equals(fps) ? "вкл" : "выкл"));
        String size = ContrastGame.get(iniFile, "IA3_TOUCH_SCALE", "100%");
        renderRows.get("size").setText("Размер кнопок: "
                + BTN_SIZES[indexOf(size, BTN_SIZES, 0)]);
        String opacity = ContrastGame.get(iniFile, "IA3_TOUCH_OPACITY", "100%");
        renderRows.get("opacity").setText("Прозрачность кнопок: "
                + OPACITIES[indexOf(opacity, OPACITIES, 0)]);
        String layout = ContrastGame.get(iniFile, "IC_TOUCH_LAYOUT", "простая");
        renderRows.get("layout").setText("Раскладка: "
                + LAYOUTS[indexOf(layout, LAYOUTS, 0)]);
    }

    private void cycleRenderScale() {
        String scale = ContrastGame.get(iniFile, "RSX_SCALE", "0.75");
        int next = (indexOf(scale, SCALE_VALUES, 2) + 1) % SCALE_VALUES.length;
        ContrastGame.set(iniFile, "RSX_SCALE", SCALE_VALUES[next]);
        renderSettings();
    }

    private void cycleQuality() {
        String quality = ContrastGame.get(iniFile, "IC_QUALITY", "1");
        int next = (indexOf(quality, new String[]{"0", "1", "2"}, 1) + 1) % QUALITY.length;
        ContrastGame.set(iniFile, "IC_QUALITY", Integer.toString(next));
        // Качество реально задаёт масштаб рендера — тот же ключ RSX_SCALE
        ContrastGame.set(iniFile, "RSX_SCALE", QUALITY_SCALE[next]);
        renderSettings();
    }

    private void toggleFps() {
        String fps = ContrastGame.get(iniFile, "IA3_FPS", "1");
        ContrastGame.set(iniFile, "IA3_FPS", "1".equals(fps) ? "0" : "1");
        renderSettings();
    }

    private void cycleButtonSize() {
        String size = ContrastGame.get(iniFile, "IA3_TOUCH_SCALE", "100%");
        int next = (indexOf(size, BTN_SIZES, 0) + 1) % BTN_SIZES.length;
        ContrastGame.set(iniFile, "IA3_TOUCH_SCALE", BTN_SIZES[next]);
        renderSettings();
    }

    private void cycleOpacity() {
        String opacity = ContrastGame.get(iniFile, "IA3_TOUCH_OPACITY", "100%");
        int next = (indexOf(opacity, OPACITIES, 0) + 1) % OPACITIES.length;
        ContrastGame.set(iniFile, "IA3_TOUCH_OPACITY", OPACITIES[next]);
        renderSettings();
    }

    private void toggleLayout() {
        String layout = ContrastGame.get(iniFile, "IC_TOUCH_LAYOUT", "простая");
        int next = (indexOf(layout, LAYOUTS, 0) + 1) % LAYOUTS.length;
        ContrastGame.set(iniFile, "IC_TOUCH_LAYOUT", LAYOUTS[next]);
        renderSettings();
    }

    // ---- выбор файла и установка ----------------------------------------------

    private void pickGameFile() {
        if (installing) {
            return;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{
                "application/octet-stream", "application/x-playstation-package", "*/*"});
        startActivityForResult(intent, REQ_PICK_PKG);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        final Uri uri = data.getData();
        if (requestCode == REQ_PICK_RAP) {
            byte[] rap = readRapBytes(uri);
            if (rap == null) {
                setStatus("Не удалось прочитать .rap (нужно ровно 16 байт).", COL_BAD);
                return;
            }
            rapBytes = rap;
            writeRapFile();
            runDecryptFlow(true);
            return;
        }
        if (requestCode != REQ_PICK_PKG) {
            return;
        }
        String name = queryDisplayName(uri);
        if (name != null && !name.toLowerCase().endsWith(".pkg")) {
            setStatus("Это не PKG-файл (" + name + ").", COL_BAD);
            return;
        }
        startInstall(uri, name == null ? "game.pkg" : name);
    }

    private String queryDisplayName(Uri uri) {
        try {
            android.database.Cursor cursor = getContentResolver().query(
                    uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
            if (cursor != null) {
                try {
                    if (cursor.moveToFirst()) {
                        return cursor.getString(0);
                    }
                } finally {
                    cursor.close();
                }
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    private void startInstall(final Uri uri, final String displayName) {
        installing = true;
        playBtn.setEnabled(false);
        progress.setVisibility(View.VISIBLE);
        progress.setProgress(0);
        phaseLine.setText("Проверяю файл…");
        setStatus("Файл: " + displayName, COL_TEXT);
        checkLine.setText("Разбор контейнера…");
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    final PkgInstaller.PkgInfo info =
                            PkgInstaller.inspect(ContrastLauncherActivity.this, uri, displayName);
                    final List<String> problems = PkgInstaller.quickVerify(info);
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            if (!problems.isEmpty()) {
                                installing = false;
                                progress.setVisibility(View.GONE);
                                setStatus("Файл не принят: " + problems.get(0), COL_BAD);
                                checkLine.setText("Выберите свой PKG Contrast (NPUB31364).");
                                return;
                            }
                            checkLine.setText("Проверки пройдены: " + info.titleId
                                    + " · " + info.contentId);
                            runInstallation(uri);
                        }
                    });
                } catch (Exception err) {
                    final String message = err.getMessage() == null
                            ? err.toString() : err.getMessage();
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            installing = false;
                            progress.setVisibility(View.GONE);
                            setStatus("Не удалось прочитать PKG: " + message, COL_BAD);
                        }
                    });
                }
            }
        }, "contrast-inspect").start();
    }

    private void runInstallation(Uri uri) {
        // Раскладка PS3: корень PKG == содержимое PS3_GAME (D12), поэтому
        // записи USRDIR/… ложатся в game/PS3_GAME/USRDIR/… — ровно там, где
        // нативный boot берёт EBOOT (android_main.cpp).
        PkgInstaller.installAsync(this, uri, new File(gameDir, "PS3_GAME"), true, new PkgInstaller.Listener() {
            private String phase = "";

            @Override
            public void onPhase(String message) {
                phase = message;
                phaseLine.setText(message);
            }

            @Override
            public void onProgress(long done, long total) {
                if (total > 0) {
                    progress.setProgress((int) (1000L * done / total));
                    phaseLine.setText(phase + "  " + (done / (1024 * 1024))
                            + "/" + (total / (1024 * 1024)) + " МБ");
                }
            }

            @Override
            public void onDone(String summary) {
                installing = false;
                progress.setVisibility(View.GONE);
                phaseLine.setText(summary);
                refreshStatus();
            }

            @Override
            public void onError(String message) {
                installing = false;
                progress.setVisibility(View.GONE);
                setStatus("Ошибка: " + message, COL_BAD);
                phaseLine.setText("Можно повторить: файлы не готовы целиком, "
                        + "повторная установка продолжит с места обрыва.");
            }
        });
    }

    // ---- пароль (RAP, D17) и D8-расшифровка ----------------------------------

    private void onBtnPlay() {
        if (ebootElf().isFile()) {
            File rk = PkgInstaller.rifkeyFile(gameDir);
            if (rk.isFile() && rk.length() == 16) {
                startActivity(new Intent(ContrastLauncherActivity.this, ContrastActivity.class));
            } else if (rapBytes != null && rapBytes.length == 16) {
                // EBOOT расшифрован, но RIF-ключ для EDAT игры (D21) нужен тоже.
                runDecryptFlow(true);
            } else {
                showRapDialog();
            }
        } else if (ebootBin().isFile()) {
            showRapDialog();
        } else {
            setStatus("Сначала установите игру (SELECT GAME).", COL_DIM);
        }
    }

    /** Диалог пароля: hex-ввод или выбор файла .rap (своя лицензия, D17). */
    private void showRapDialog() {
        final android.widget.EditText input = new android.widget.EditText(this);
        input.setHint("32 hex-символа пароля (ваш .rap)");
        input.setSingleLine(true);
        final android.app.AlertDialog dialog = new android.app.AlertDialog.Builder(this)
                .setTitle("Пароль (RAP)")
                .setMessage("Личный файл лицензии владельца (16 байт). "
                        + "Используется только для расшифровки вашей копии (D17).")
                .setView(input)
                .setPositiveButton("Применить", null)
                .setNeutralButton("Файл .rap…", null)
                .setNegativeButton("Отмена", null)
                .create();
        dialog.show();
        dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                byte[] rap = parseRapHex(input.getText().toString());
                if (rap == null) {
                    input.setError("Нужно 32 hex-символа (16 байт)");
                    return;
                }
                dialog.dismiss();
                rapBytes = rap;
                writeRapFile();
                runDecryptFlow(true);
            }
        });
        dialog.getButton(android.app.AlertDialog.BUTTON_NEUTRAL).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                dialog.dismiss();
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                startActivityForResult(intent, REQ_PICK_RAP);
            }
        });
    }

    /** D8: расшифровка EBOOT.BIN → EBOOT.elf, затем (опционально) запуск. */
    private void runDecryptFlow(final boolean startAfter) {
        if (installing || rapBytes == null || rapBytes.length != 16) {
            setStatus("Нужен пароль (RAP) — 16 байт.", COL_BAD);
            return;
        }
        installing = true;
        progress.setVisibility(View.VISIBLE);
        PkgInstaller.Listener after = new PkgInstaller.Listener() {
            @Override
            public void onPhase(String message) {
                phaseLine.setText(message);
            }

            @Override
            public void onProgress(long done, long total) {
            }

            @Override
            public void onDone(String summary) {
                installing = false;
                progress.setVisibility(View.GONE);
                phaseLine.setText(summary);
                refreshStatus();
                if (startAfter) {
                    startActivity(new Intent(ContrastLauncherActivity.this, ContrastActivity.class));
                }
            }

            @Override
            public void onError(String message) {
                installing = false;
                progress.setVisibility(View.GONE);
                setStatus(message, COL_BAD);
                phaseLine.setText("Можно повторить: введите пароль ещё раз (PLAY).");
            }
        };
        if (ebootElf().isFile()) {
            // EBOOT уже расшифрован — нужен только RIF-ключ для EDAT (D21).
            PkgInstaller.ensureRifkeyAsync(gameDir, rapBytes, after);
        } else {
            PkgInstaller.decryptEbootAsync(gameDir, rapBytes, after);
        }
    }

    private static byte[] parseRapHex(String text) {
        String s = text.trim().toLowerCase(Locale.US).replace(" ", "").replace("0x", "");
        if (s.length() != 32) {
            return null;
        }
        byte[] out = new byte[16];
        for (int i = 0; i < 16; i++) {
            int hi = Character.digit(s.charAt(i * 2), 16);
            int lo = Character.digit(s.charAt(i * 2 + 1), 16);
            if (hi < 0 || lo < 0) {
                return null;
            }
            out[i] = (byte) ((hi << 4) | lo);
        }
        return out;
    }

    private File rapFile() {
        return new File(ext, "exdata/" + ContrastGame.CONTENT_ID + ".rap");
    }

    private byte[] readRapBytes(Uri uri) {
        try {
            java.io.InputStream in = getContentResolver().openInputStream(uri);
            try {
                byte[] buf = new byte[17];
                int n = 0, got;
                while (n < buf.length && (got = in.read(buf, n, buf.length - n)) > 0) {
                    n += got;
                }
                return n == 16 ? java.util.Arrays.copyOf(buf, 16) : null;
            } finally {
                in.close();
            }
        } catch (Exception e) {
            return null;
        }
    }

    private byte[] readRapFile() {
        File f = rapFile();
        if (!f.isFile() || f.length() != 16) {
            return null;
        }
        try {
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            try {
                byte[] buf = new byte[16];
                int n = 0, got;
                while (n < 16 && (got = in.read(buf, n, 16 - n)) > 0) {
                    n += got;
                }
                return n == 16 ? buf : null;
            } finally {
                in.close();
            }
        } catch (Exception e) {
            return null;
        }
    }

    private void writeRapFile() {
        if (ext == null || rapBytes == null || rapBytes.length != 16) {
            return;
        }
        try {
            File f = rapFile();
            //noinspection ResultOfMethodCallIgnored
            f.getParentFile().mkdirs();
            java.io.FileOutputStream out = new java.io.FileOutputStream(f);
            try {
                out.write(rapBytes);
            } finally {
                out.close();
            }
            try {
                android.system.Os.chmod(f.getAbsolutePath(), 0600);
            } catch (Exception ignored) {
            }
        } catch (Exception ignored) {
        }
    }

    // ---- диагностика -----------------------------------------------------------

    private String appVersion() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception unknown) {
            return "?";
        }
    }

    private void verifyFiles() {
        if (gameDir == null || installing || !(ebootBin().isFile() || ebootElf().isFile())) {
            setStatus("Сначала установите игру (SELECT GAME).", COL_DIM);
            return;
        }
        progress.setVisibility(View.VISIBLE);
        PkgInstaller.verifyInstalledAsync(new File(gameDir, "PS3_GAME"), new PkgInstaller.Listener() {
            @Override
            public void onPhase(String message) {
                phaseLine.setText(message);
            }

            @Override
            public void onProgress(long done, long total) {
                if (total > 0) {
                    progress.setProgress((int) (1000L * done / total));
                }
            }

            @Override
            public void onDone(String summary) {
                progress.setVisibility(View.GONE);
                setStatus(summary, COL_GOOD);
            }

            @Override
            public void onError(String message) {
                progress.setVisibility(View.GONE);
                setStatus(message, COL_BAD);
            }
        });
    }

    private void showLog() {
        String tail = PkgInstaller.tailLog(logFile, 40);
        phaseLine.setText(tail == null ? "Логов пока нет." : "Лог: см. ниже");
        if (tail != null) {
            android.app.AlertDialog dialog = new android.app.AlertDialog.Builder(this)
                    .setTitle("Лог последнего запуска")
                    .setMessage(tail)
                    .setPositiveButton("Закрыть", null)
                    .create();
            dialog.show();
        }
    }
}
