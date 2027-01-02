package kz.inurasi.contrastport;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

import kz.inurasi.contrastport.core.GraphicsSettings;
import kz.inurasi.contrastport.core.PadConfig;
import kz.inurasi.contrastport.core.SaveArchive;

/**
 * Баптаулар экраны: графика, басқару раскладкасы, сақтауларды экспорттау/импорттау,
 * логты көру/экспорттау.
 */
public class SettingsActivity extends Activity {

    private static final int REQ_LAYOUT_EXPORT = 21;
    private static final int REQ_LAYOUT_IMPORT = 22;
    private static final int REQ_SAVE_EXPORT = 23;
    private static final int REQ_SAVE_IMPORT = 24;
    private static final int REQ_LOG_EXPORT = 25;
    private static final String TAG = "Settings";

    private final NativeRuntime runtime = new NativeRuntime();
    private GraphicsSettings gfx;
    private LinearLayout root;
    private TextView logView;
    private TextView savesView;
    private TextView scaleVal;
    private boolean updating;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        gfx = PortPrefs.loadGfx(this);

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(0xFF10151C);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18), dp(14), dp(18), dp(24));
        scroll.addView(root);
        setContentView(scroll);

        TextView title = new TextView(this);
        title.setText("Баптаулар");
        title.setTextColor(Color.WHITE);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        root.addView(title);

        buildGraphics();
        buildLicense();
        buildLayout();
        buildSaves();
        buildLog();
        LOG("баптаулар экраны ашылды");
    }

    // ---- Графика --------------------------------------------------------

    private void buildGraphics() {
        addHeader("Графика");

        scaleVal = addValueRow("Рендер масштабы");
        SeekBar scale = new SeekBar(this);
        scale.setMax(50);
        scale.setProgress(Math.round((gfx.renderScale - 0.5f) * 100f));
        scaleVal.setText(String.format(Locale.US, "%.0f%%", gfx.renderScale * 100f));
        scale.setOnSeekBarChangeListener(new SimpleSeek() {
            @Override
            public void onProgressChanged(SeekBar bar, int progress, boolean fromUser) {
                if (updating || !fromUser) {
                    return;
                }
                gfx.renderScale = 0.5f + progress / 100f;
                scaleVal.setText(String.format(Locale.US, "%.0f%%", gfx.renderScale * 100f));
                apply();
            }
        });
        root.addView(scale);
        addNote("Төмен масштаб — жоғары жылдамдық. 100% — толық ажыратымдылық.");

        addValueRow("FPS шектеуі");
        Spinner fpsSpin = new Spinner(this);
        final String[] labels = {"Шектеусіз", "30 FPS", "60 FPS", "120 FPS"};
        final int[] values = {0, 30, 60, 120};
        ArrayAdapter<String> ad = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, labels);
        ad.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        fpsSpin.setAdapter(ad);
        int sel = 2;
        for (int i = 0; i < values.length; i++) {
            if (values[i] == gfx.fpsLimit) {
                sel = i;
            }
        }
        final boolean[] spinInit = {true};
        fpsSpin.setSelection(sel);
        fpsSpin.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int pos, long id) {
                if (spinInit[0]) {
                    spinInit[0] = false;
                    return;
                }
                gfx.fpsLimit = values[pos];
                apply();
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {
            }
        });
        root.addView(fpsSpin);

        CheckBox linear = addCheck("Сызықтық сүзгі (linear)", "Ең жақын көрші (nearest) өшірулі кезде", gfx.filter == 1);
        linear.setOnCheckedChangeListener((b, checked) -> {
            if (updating) {
                return;
            }
            gfx.filter = checked ? 1 : 0;
            apply();
        });

        CheckBox vsync = addCheck("VSync", "Кадр экран жаңаруымен синхрондалады", gfx.vsync);
        vsync.setOnCheckedChangeListener((b, checked) -> {
            if (updating) {
                return;
            }
            gfx.vsync = checked;
            apply();
        });

        CheckBox showFps = addCheck("FPS көрсеткіші", "Ойын кезінде экранда FPS көрсету", gfx.showFps);
        showFps.setOnCheckedChangeListener((b, checked) -> {
            if (updating) {
                return;
            }
            gfx.showFps = checked;
            apply();
        });
    }

    private void apply() {
        gfx.normalize();
        PortPrefs.saveGfx(this, gfx);
        runtime.setGraphics(gfx.fpsLimit, Math.round(gfx.renderScale * 100f), gfx.vsync);
        LOG("графика: масштаб=" + Math.round(gfx.renderScale * 100f) + "% fpsLimit=" + gfx.fpsLimit
                + " filter=" + gfx.filter + " vsync=" + gfx.vsync + " showFps=" + gfx.showFps);
    }

    // ---- Лицензия -------------------------------------------------------

    private void buildLicense() {
        addHeader("Лицензия (NPDRM)");
        addNote("16 байттық кілтті hex түрінде енгізіңіз (32 таңба). Кілт құрылғыда ғана сақталады.");
        final EditText input = new EditText(this);
        input.setText(PortPrefs.loadLicense(this));
        input.setHint("D9CF42D8E7F824C4730304BA54F095DE");
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0xFF6B7A8F);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        root.addView(input);
        final TextView status = addNote("");
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.addView(btn("Сақтау", v -> {
            String hex = input.getText().toString().trim().replace(" ", "").replace("\n", "");
            if (hex.isEmpty()) {
                PortPrefs.saveLicense(this, "");
                status.setText("Кілт өшірілді");
                LOG("лицензия кілті өшірілді");
                return;
            }
            if (hex.length() != 32 || !hex.matches("[0-9A-Fa-f]{32}")) {
                status.setText("Қате: 32 hex таңба керек (16 байт)");
                return;
            }
            PortPrefs.saveLicense(this, hex);
            status.setText("Кілт сақталды");
            LOG("лицензия кілті сақталды");
        }));
        root.addView(row);
        if (!PortPrefs.loadLicense(this).isEmpty()) {
            status.setText("Кілт жүктелді");
        }
    }

    // ---- Раскладка ------------------------------------------------------

    private void buildLayout() {
        addHeader("Басқару раскладкасы");
        addNote("Әр батырманың орнын, мөлшерін және мөлдірлігін жеке өзгертуге болады. "
                + "Раскладканы файлға экспорттап, басқа құрылғыға импорттауға болады.");
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.addView(btn("Өңдеу", v -> startActivity(new Intent(this, LayoutEditorActivity.class))));
        row.addView(btn("Экспорт", v -> {
            Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("text/plain");
            i.putExtra(Intent.EXTRA_TITLE, "contrast-pad.txt");
            startActivityForResult(i, REQ_LAYOUT_EXPORT);
        }));
        row.addView(btn("Импорт", v -> {
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivityForResult(i, REQ_LAYOUT_IMPORT);
        }));
        root.addView(row);
    }

    // ---- Сақтаулар ------------------------------------------------------

    private void buildSaves() {
        addHeader("Сақтаулар");
        savesView = addNote("");
        refreshSaves();
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.addView(btn("Экспорт (ZIP)", v -> {
            Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("application/zip");
            i.putExtra(Intent.EXTRA_TITLE, "contrast-save.zip");
            startActivityForResult(i, REQ_SAVE_EXPORT);
        }));
        row.addView(btn("Импорт (ZIP)", v -> {
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivityForResult(i, REQ_SAVE_IMPORT);
        }));
        root.addView(row);
    }

    private void refreshSaves() {
        File dir = PortPrefs.saveDir(this);
        savesView.setText("Бума: " + dir.getAbsolutePath() + "\nФайлдар саны: " + PortPrefs.countFiles(dir));
    }

    // ---- Лог ------------------------------------------------------------

    private void buildLog() {
        addHeader("Лог");
        logView = new TextView(this);
        logView.setTextColor(0xFFCFE3C8);
        logView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextIsSelectable(true);
        ScrollView box = new ScrollView(this);
        box.setBackgroundColor(0xFF070B10);
        box.setPadding(dp(8), dp(8), dp(8), dp(8));
        box.addView(logView);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(170));
        lp.topMargin = dp(6);
        root.addView(box, lp);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.addView(btn("Жаңарту", v -> refreshLog(false)));
        row.addView(btn("Тазалау", v -> {
            PortPrefs.LOG.clear();
            refreshLog(false);
        }));
        row.addView(btn("Экспорт", v -> {
            Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("text/plain");
            i.putExtra(Intent.EXTRA_TITLE, "contrast-log.txt");
            startActivityForResult(i, REQ_LOG_EXPORT);
        }));
        root.addView(row);
        refreshLog(true);
    }

    private void refreshLog(boolean withNative) {
        StringBuilder sb = new StringBuilder();
        if (withNative) {
            try {
                String nativeLog = runtime.nativeLogText();
                if (nativeLog != null && !nativeLog.isEmpty()) {
                    sb.append("--- native ---\n").append(nativeLog).append('\n');
                }
            } catch (RuntimeException ignored) {
                // Native лог қолжетімсіз болса, тек қолданба логы көрсетіледі.
            }
        }
        sb.append("--- app ---\n").append(PortPrefs.LOG.dump());
        logView.setText(sb);
    }

    // ---- SAF нәтижелері -------------------------------------------------

    @Override
    @SuppressWarnings("deprecation")
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        Uri uri = data.getData();
        try {
            switch (requestCode) {
                case REQ_LAYOUT_EXPORT: {
                    PadConfig cfg = PortPrefs.loadPad(this);
                    writeText(uri, cfg.serialize());
                    LOG("раскладка экспортталды: " + uri);
                    toast("Раскладка экспортталды");
                    break;
                }
                case REQ_LAYOUT_IMPORT: {
                    PadConfig cfg = PadConfig.parse(readText(uri));
                    PortPrefs.savePad(this, cfg);
                    LOG("раскладка импортталды: " + uri);
                    toast("Раскладка импортталды");
                    break;
                }
                case REQ_SAVE_EXPORT: {
                    File dir = PortPrefs.saveDir(this);
                    try (OutputStream out = getContentResolver().openOutputStream(uri)) {
                        if (out == null) {
                            throw new IOException("файлды ашу мүмкін болмады");
                        }
                        int n = SaveArchive.zip(dir, out);
                        LOG("сақтау экспортталды: " + n + " жазба → " + uri);
                        toast("Сақтау экспортталды (" + n + " жазба)");
                    }
                    break;
                }
                case REQ_SAVE_IMPORT: {
                    File dir = PortPrefs.saveDir(this);
                    try (InputStream in = getContentResolver().openInputStream(uri)) {
                        if (in == null) {
                            throw new IOException("файлды ашу мүмкін болмады");
                        }
                        int n = SaveArchive.unzip(in, dir);
                        LOG("сақтау импортталды: " + n + " файл → " + dir);
                        toast("Сақтау импортталды (" + n + " файл)");
                    }
                    refreshSaves();
                    break;
                }
                case REQ_LOG_EXPORT: {
                    String text = PortPrefs.LOG.dump();
                    try {
                        text = "--- native ---\n" + runtime.nativeLogText() + "\n--- app ---\n" + text;
                    } catch (RuntimeException ignored) {
                        text = "--- app ---\n" + text;
                    }
                    writeText(uri, text);
                    LOG("лог экспортталды: " + uri);
                    toast("Лог экспортталды");
                    break;
                }
                default:
                    break;
            }
        } catch (IOException e) {
            LOG("қате: " + e.getMessage());
            toast("Қате: " + e.getMessage());
        }
        refreshLog(false);
    }

    private void writeText(Uri uri, String text) throws IOException {
        try (OutputStream out = getContentResolver().openOutputStream(uri)) {
            if (out == null) {
                throw new IOException("файлды ашу мүмкін болмады");
            }
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    private String readText(Uri uri) throws IOException {
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            if (in == null) {
                throw new IOException("файлды ашу мүмкін болмады");
            }
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0 && bos.size() < 1 << 20) {
                bos.write(buf, 0, n);
            }
            return new String(bos.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    // ---- Көмекші --------------------------

    private void addHeader(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(0xFFFFC857);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setPadding(0, dp(18), 0, dp(4));
        root.addView(t);
    }

    private TextView addValueRow(String text) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(Color.WHITE);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        row.addView(t, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        TextView v = new TextView(this);
        v.setTextColor(0xFFFFC857);
        v.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        row.addView(v);
        root.addView(row);
        return v;
    }

    private TextView addNote(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(0xFFB8C4D6);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        t.setPadding(0, dp(2), 0, dp(4));
        root.addView(t);
        return t;
    }

    private CheckBox addCheck(String text, String note, boolean checked) {
        CheckBox c = new CheckBox(this);
        c.setText(text + (note == null ? "" : "  ·  " + note));
        c.setTextColor(Color.WHITE);
        c.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        c.setChecked(checked);
        root.addView(c);
        return c;
    }

    private Button btn(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        b.setPadding(dp(10), 0, dp(10), 0);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        lp.rightMargin = dp(6);
        b.setLayoutParams(lp);
        b.setOnClickListener(l);
        return b;
    }

    private void LOG(String msg) {
        PortPrefs.LOG.info(TAG, msg);
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private abstract static class SimpleSeek implements SeekBar.OnSeekBarChangeListener {
        @Override
        public void onStartTrackingTouch(SeekBar bar) {
        }

        @Override
        public void onStopTrackingTouch(SeekBar bar) {
        }
    }
}
