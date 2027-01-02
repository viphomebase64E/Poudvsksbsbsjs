package kz.inurasi.contrastport;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

import kz.inurasi.contrastport.core.PadConfig;

/**
 * Басқару раскладкасын өңдеу: батырманы сүйреп орнын ауыстыру, әр батырманың
 * мөлшерін және мөлдірлігін жеке реттеу, экспорт/импорт, әдепкіге қайтару.
 */
public class LayoutEditorActivity extends Activity implements TouchOverlayView.EditListener {

    private static final int REQ_EXPORT = 11;
    private static final int REQ_IMPORT = 12;
    private static final String TAG = "Layout";

    private TouchOverlayView overlay;
    private PadConfig config;
    private TextView nameView;
    private TextView sizeVal;
    private TextView alphaVal;
    private SeekBar sizeBar;
    private SeekBar alphaBar;
    private PadConfig.Item selected;
    private boolean updating;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        config = PortPrefs.loadPad(this);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0xFF10151C);

        TextView hint = new TextView(this);
        hint.setText("Батырманы саусақпен сүйреп орнын өзгертіңіз. Төмендегі жүргізуіштермен "
                + "таңдалған батырманың мөлшері мен мөлдірлігін реттеңіз.");
        hint.setTextColor(0xFFB8C4D6);
        hint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        hint.setPadding(dp(14), dp(8), dp(14), dp(4));
        root.addView(hint);

        overlay = new TouchOverlayView(this);
        overlay.setBackgroundColor(0xFF10151C);
        overlay.setConfig(config);
        overlay.setEditMode(true);
        overlay.setEditListener(this);
        root.addView(overlay, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        root.addView(buildPanel());
        setContentView(root);
        LOG("редактор ашылды");
    }

    private LinearLayout buildPanel() {
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(0xE60B0F15);
        panel.setPadding(dp(12), dp(8), dp(12), dp(10));

        nameView = new TextView(this);
        nameView.setText("Батырма таңдалмаған — батырманы түртіңіз");
        nameView.setTextColor(Color.WHITE);
        nameView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        nameView.setGravity(Gravity.CENTER_VERTICAL);
        panel.addView(nameView);

        // Мөлшер жолы.
        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        row1.setGravity(Gravity.CENTER_VERTICAL);
        row1.addView(label("Мөлшер"));
        sizeBar = new SeekBar(this);
        sizeBar.setMax(150);
        sizeBar.setEnabled(false);
        row1.addView(sizeBar, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        sizeVal = valueText("100%");
        row1.addView(sizeVal);
        panel.addView(row1);

        // Мөлдірлік жолы.
        LinearLayout row2 = new LinearLayout(this);
        row2.setOrientation(LinearLayout.HORIZONTAL);
        row2.setGravity(Gravity.CENTER_VERTICAL);
        row2.addView(label("Мөлдірлік"));
        alphaBar = new SeekBar(this);
        alphaBar.setMax(90);
        alphaBar.setEnabled(false);
        row2.addView(alphaBar, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        alphaVal = valueText("75%");
        row2.addView(alphaVal);
        panel.addView(row2);

        sizeBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar bar, int progress, boolean fromUser) {
                if (updating || !fromUser || selected == null) {
                    return;
                }
                selected.setSize(0.5f + progress / 100f);
                sizeVal.setText(String.format(Locale.US, "%.0f%%", selected.size * 100f));
                overlay.notifyConfigChanged();
            }

            @Override
            public void onStartTrackingTouch(SeekBar bar) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar bar) {
                LOG("мөлшер: " + selected.id + " = " + sizeVal.getText());
            }
        });

        alphaBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar bar, int progress, boolean fromUser) {
                if (updating || !fromUser || selected == null) {
                    return;
                }
                selected.setAlpha(0.1f + progress / 100f);
                alphaVal.setText(String.format(Locale.US, "%.0f%%", selected.alpha * 100f));
                overlay.notifyConfigChanged();
            }

            @Override
            public void onStartTrackingTouch(SeekBar bar) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar bar) {
                LOG("мөлдірлік: " + selected.id + " = " + alphaVal.getText());
            }
        });

        HorizontalScrollView hs = new HorizontalScrollView(this);
        LinearLayout row3 = new LinearLayout(this);
        row3.setOrientation(LinearLayout.HORIZONTAL);
        row3.addView(panelButton("Әдепкі", v -> resetSelected()));
        row3.addView(panelButton("Барлығын әдепкі", v -> resetAll()));
        row3.addView(panelButton("Экспорт", v -> exportLayout()));
        row3.addView(panelButton("Импорт", v -> importLayout()));
        row3.addView(panelButton("Сақтау", v -> {
            save();
            toast("Раскладка сақталды");
            finish();
        }));
        row3.addView(panelButton("Артқа", v -> finish()));
        hs.addView(row3);
        panel.addView(hs);
        return panel;
    }

    private TextView label(String s) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(0xFFD6DEEA);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        t.setPadding(0, 0, dp(8), 0);
        return t;
    }

    private TextView valueText(String s) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(Color.WHITE);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        t.setGravity(Gravity.END);
        t.setMinWidth(dp(46));
        return t;
    }

    private Button panelButton(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        b.setPadding(dp(12), 0, dp(12), 0);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setOnClickListener(l);
        return b;
    }

    private void resetSelected() {
        if (selected == null) {
            toast("Алдымен батырманы таңдаңыз");
            return;
        }
        config.resetItem(selected.id);
        syncSliders(selected);
        overlay.notifyConfigChanged();
        LOG("әдепкіге қайтарылды: " + selected.id);
    }

    private void resetAll() {
        config.resetAll();
        syncSliders(selected);
        overlay.notifyConfigChanged();
        LOG("барлық батырма әдепкіге қайтарылды");
        toast("Барлығы әдепкіге қайтарылды");
    }

    private void save() {
        PortPrefs.savePad(this, config);
    }

    private void exportLayout() {
        Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("text/plain");
        i.putExtra(Intent.EXTRA_TITLE, "contrast-pad.txt");
        startActivityForResult(i, REQ_EXPORT);
    }

    private void importLayout() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("*/*");
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        startActivityForResult(i, REQ_IMPORT);
    }

    @Override
    @SuppressWarnings("deprecation")
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        Uri uri = data.getData();
        if (requestCode == REQ_EXPORT) {
            try (OutputStream out = getContentResolver().openOutputStream(uri)) {
                if (out == null) {
                    throw new IOException("файлды ашу мүмкін болмады");
                }
                out.write(config.serialize().getBytes(StandardCharsets.UTF_8));
                LOG("раскладка экспортталды: " + uri);
                toast("Раскладка экспортталды");
            } catch (IOException e) {
                LOG("экспорт қатесі: " + e.getMessage());
                toast("Қате: " + e.getMessage());
            }
        } else if (requestCode == REQ_IMPORT) {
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
                config = PadConfig.parse(new String(bos.toByteArray(), StandardCharsets.UTF_8));
                selected = null;
                overlay.setConfig(config);
                overlay.setEditMode(true);
                overlay.select(null);
                onSelectionChanged(null);
                save();
                LOG("раскладка импортталды: " + uri);
                toast("Раскладка импортталды");
            } catch (IOException e) {
                LOG("импорт қатесі: " + e.getMessage());
                toast("Қате: " + e.getMessage());
            }
        }
    }

    private void syncSliders(PadConfig.Item item) {
        updating = true;
        if (item == null) {
            nameView.setText("Батырма таңдалмаған — батырманы түртіңіз");
            sizeBar.setEnabled(false);
            alphaBar.setEnabled(false);
            sizeVal.setText("—");
            alphaVal.setText("—");
        } else {
            nameView.setText("Батырма: " + item.label + "  (" + item.id + ")");
            sizeBar.setEnabled(true);
            alphaBar.setEnabled(true);
            sizeBar.setProgress(Math.round((item.size - 0.5f) * 100f));
            alphaBar.setProgress(Math.round((item.alpha - 0.1f) * 100f));
            sizeVal.setText(String.format(Locale.US, "%.0f%%", item.size * 100f));
            alphaVal.setText(String.format(Locale.US, "%.0f%%", item.alpha * 100f));
        }
        updating = false;
    }

    @Override
    public void onSelectionChanged(PadConfig.Item item) {
        selected = item;
        syncSliders(item);
    }

    @Override
    public void onLayoutChanged() {
        // Орын ауысты: сақтау onPause-та.
    }

    @Override
    protected void onPause() {
        super.onPause();
        save();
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
}
