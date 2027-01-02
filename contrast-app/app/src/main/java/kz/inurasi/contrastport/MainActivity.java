package kz.inurasi.contrastport;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.provider.OpenableColumns;
import android.util.TypedValue;
import android.view.Choreographer;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.channels.FileChannel;
import java.util.Locale;

import kz.inurasi.contrastport.core.ElfHeader;
import kz.inurasi.contrastport.core.FpsCounter;
import kz.inurasi.contrastport.core.GraphicsSettings;
import kz.inurasi.contrastport.core.HumanSize;
import kz.inurasi.contrastport.core.LaunchGate;
import kz.inurasi.contrastport.core.PadButtons;
import kz.inurasi.contrastport.core.EdatDecryptor;
import kz.inurasi.contrastport.core.PkgExtractor;
import kz.inurasi.contrastport.core.PkgHeader;

/**
 * Бастапқы экран: PKG файлын SAF арқылы таңдау, метадерек тексеру, PLAY қақпасы,
 * сенсорлық және геймпад басқаруы, ойын кезіндегі HUD (FPS көрсеткіші, мәзір).
 *
 * Файлдың деректері шифрсыз оқылмайды, ешқайда жазылмайды және шифр ашылмайды.
 */
public class MainActivity extends Activity {

    private static final int REQ_PICK_PKG = 1;
    private static final int REQ_PICK_ELF = 2;
    private static final int REQ_PICK_DATA = 3;
    private static final String EXPECTED_TITLE_ID = "NPUB31364";
    private static final String PREFS = PortPrefs.PREFS;
    private static final String KEY_URI = "pkg_uri";
    private static final String ELF_NAME = "eboot.elf";
    private static final String NIDS_NAME = "nids.txt";
    private static final String TAG = "Main";

    private final NativeRuntime runtime = new NativeRuntime();
    private boolean elfReady;
    private boolean gameStarted;
    private TouchOverlayView gameTouch;
    private final FpsCounter fps = new FpsCounter(1_000_000_000L);
    private final Handler ui = new Handler(Looper.getMainLooper());

    private TextView statusView;
    private TextView metaView;
    private TextView padView;
    private TextView fpsView;
    private Button playButton;
    private TextView hudFps;

    private boolean canPlay;
    private int frameCount;

    private int touchButtons;
    private double touchX;
    private double touchY;
    private int keyButtons;
    private int hatButtons;
    private float axisX;
    private float axisY;

    private AlertDialog gameMenu;
    private volatile int extractToken;
    private boolean pkgValid;
    private boolean extractDone;
    private boolean pendingStart;
    private boolean busy;

    private final Choreographer.FrameCallback frameCallback = new Choreographer.FrameCallback() {
        @Override
        public void doFrame(long frameTimeNanos) {
            fps.onFrame(frameTimeNanos);
            frameCount++;
            if (frameCount % 15 == 0) {
                double uiFps = fps.fps();
                if (fpsView != null) {
                    fpsView.setText(String.format(Locale.US, "UI FPS: %.1f", uiFps));
                }
                if (hudFps != null) {
                    double render = runtime.fps();
                    double shown = render > 0.5 ? render : uiFps;
                    hudFps.setText(String.format(Locale.US, "FPS: %.0f", shown));
                }
            }
            Choreographer.getInstance().postFrameCallback(this);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        statusView = findViewById(R.id.status);
        metaView = findViewById(R.id.meta);
        padView = findViewById(R.id.pad_state);
        fpsView = findViewById(R.id.fps);
        playButton = findViewById(R.id.play);
        Button layoutButton = findViewById(R.id.layout);
        Button settingsButton = findViewById(R.id.settings);
        layoutButton.setOnClickListener(v -> startActivity(new Intent(this, LayoutEditorActivity.class)));
        settingsButton.setOnClickListener(v -> startActivity(new Intent(this, SettingsActivity.class)));
        TouchOverlayView touch = findViewById(R.id.touch_pad);

        statusView.setText(R.string.status_pick_elf);
        playButton.setEnabled(true);

        playButton.setOnClickListener(v -> startOrPick());

        touch.setConfig(PortPrefs.loadPad(this));
        touch.setListener((x, y, buttons) -> {
            touchX = x;
            touchY = y;
            touchButtons = buttons;
            renderPad();
        });

        PortPrefs.saveDir(this);
        prepareFsRoot();
        PortPrefs.LOG.info(TAG, "қолданба іске қосылды");
        Uri saved = savedUri();
        if (saved != null) {
            inspect(saved);
        }
    }

    /**
     * Ойын деректері үшін бума: Android/data/kz.inurasi.contrastport/files/gamedata.
     * Ішінде PS3_GAME/USRDIR/... (немесе USRDIR мазмұны) болуы керек.
     */
    private void prepareFsRoot() {
        File base = getExternalFilesDir(null);
        if (base == null) {
            base = getFilesDir();
        }
        File dir = new File(base, "gamedata");
        if (!dir.exists()) {
            dir.mkdirs();
        }
        runtime.setFsRoot(dir.getAbsolutePath());
    }

    /** Бір батырмамен: жетіспейтін файлды таңдау немесе ойынды бастау. */
    private void startOrPick() {
        if (gameStarted || busy) {
            return;
        }
        if (!pkgValid) {
            pendingStart = true;
            pickPkg();
            return;
        }
        if (!elfReady) {
            pendingStart = true;
            pickElf();
            return;
        }
        if (!extractDone) {
            if (!busy) {
                Uri saved = savedUri();
                if (saved != null) {
                    inspect(saved);
                }
            }
            pendingStart = true;
            return;
        }
        if (!canPlay) {
            pendingStart = true;
            pickPkg();
            return;
        }
        pendingStart = false;
        startGame();
    }

    private void pickPkg() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("*/*");
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        startActivityForResult(i, REQ_PICK_PKG);
    }

    private void pickElf() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("*/*");
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        startActivityForResult(i, REQ_PICK_ELF);
    }

    /** Ойын деректері бар буманы (PS3_GAME немесе USRDIR) таңдау. */
    private void pickData() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        startActivityForResult(i, REQ_PICK_DATA);
    }

    private File gamedataDir() {
        File base = getExternalFilesDir(null);
        if (base == null) {
            base = getFilesDir();
        }
        File dir = new File(base, "gamedata");
        if (!dir.exists()) {
            dir.mkdirs();
        }
        return dir;
    }

    /** Таңдалған буманың ішіндегін gamedata бумасына көшіреді. */
    private void copyDataTree(Uri treeUri) {
        extractToken++;
        statusView.setText(R.string.status_copying_data);
        playButton.setEnabled(false);
        new Thread(() -> {
            String message;
            try {
                getContentResolver().takePersistableUriPermission(treeUri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
            } catch (SecurityException ignored) {
                // Тұрақты рұқсат берілмесе де, көшіру осы сеанста жүреді.
            }
            long[] counter = new long[2];
            try {
                File dest = gamedataDir();
                String rootId = DocumentsContract.getTreeDocumentId(treeUri);
                copyDocumentChildren(treeUri, rootId, dest, counter);
                if (counter[0] == 0) {
                    message = "Бумада файл табылмады";
                    PortPrefs.LOG.error(TAG, "деректер көшірілмеді: " + treeUri);
                } else {
                    message = "Деректер көшірілді: " + counter[0] + " файл, " + HumanSize.format(counter[1]);
                    PortPrefs.LOG.info(TAG, message + " → " + dest.getAbsolutePath());
                }
            } catch (IOException | RuntimeException e) {
                message = "Көшіру қатесі: " + e.getMessage();
                PortPrefs.LOG.error(TAG, message);
            }
            final String text = message;
            ui.post(() -> {
                statusView.setText(text);
                playButton.setEnabled(true);
            });
        }, "data-copy").start();
    }

    private void copyDocumentChildren(Uri treeUri, String parentId, File dest, long[] counter) throws IOException {
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentId);
        String[] cols = {
                DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE,
        };
        try (Cursor c = getContentResolver().query(children, cols, null, null, null)) {
            if (c == null) {
                return;
            }
            while (c.moveToNext()) {
                String id = c.getString(0);
                String name = c.getString(1);
                String mime = c.getString(2);
                if (id == null || name == null || name.equals(".") || name.equals("..")) {
                    continue;
                }
                if (DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)) {
                    File sub = new File(dest, name);
                    if (!sub.exists() && !sub.mkdirs()) {
                        throw new IOException("Бума құру мүмкін болмады: " + sub);
                    }
                    copyDocumentChildren(treeUri, id, sub, counter);
                } else {
                    if (!dest.exists() && !dest.mkdirs()) {
                        throw new IOException("Бума құру мүмкін болмады: " + dest);
                    }
                    File target = new File(dest, name);
                    Uri doc = DocumentsContract.buildDocumentUriUsingTree(treeUri, id);
                    try (InputStream in = getContentResolver().openInputStream(doc)) {
                        if (in == null) {
                            continue;
                        }
                        try (OutputStream out = new FileOutputStream(target)) {
                            byte[] buf = new byte[1 << 16];
                            int n;
                            while ((n = in.read(buf)) > 0) {
                                out.write(buf, 0, n);
                                counter[1] += n;
                            }
                        }
                    }
                    counter[0]++;
                }
            }
        }
    }

    private Uri savedUri() {
        String s = getSharedPreferences(PREFS, MODE_PRIVATE).getString(KEY_URI, null);
        if (s == null || s.isEmpty()) {
            return null;
        }
        try {
            return Uri.parse(s);
        } catch (RuntimeException e) {
            return null;
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        // Раскладка мен графика басқа экранда өзгеруі мүмкін: қайта оқимыз.
        if (gameTouch != null) {
            gameTouch.setConfig(PortPrefs.loadPad(this));
        }
        applyGraphics();
        Choreographer.getInstance().removeFrameCallback(frameCallback);
        Choreographer.getInstance().postFrameCallback(frameCallback);
    }

    private void applyGraphics() {
        GraphicsSettings g = PortPrefs.loadGfx(this);
        runtime.setGraphics(g.fpsLimit, Math.round(g.renderScale * 100f), g.vsync);
        if (hudFps != null) {
            hudFps.setVisibility(g.showFps ? View.VISIBLE : View.GONE);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        Choreographer.getInstance().removeFrameCallback(frameCallback);
    }

    @Override
    @SuppressWarnings("deprecation")
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            pendingStart = false;
            return;
        }
        Uri uri = data.getData();
        if (requestCode == REQ_PICK_ELF) {
            prepareElf(uri);
            return;
        }
        if (requestCode == REQ_PICK_DATA) {
            copyDataTree(uri);
            return;
        }
        if (requestCode != REQ_PICK_PKG) {
            return;
        }
        try {
            getContentResolver().takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (SecurityException ignored) {
            // Провайдер тұрақты рұқсат бермесе де, файл осы сеанста оқылады.
        }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URI, uri.toString()).apply();
        inspect(uri);
    }

    private void inspect(Uri uri) {
        statusView.setText(R.string.status_checking);
        metaView.setText("");
        playButton.setEnabled(false);
        busy = true;
        canPlay = false;
        pkgValid = false;
        new Thread(() -> {
            String message;
            String meta = "";
            boolean ok = false;
            PkgHeader pkgHeader = null;
            boolean startExtract = false;
            boolean pkgValidResult = false;
            boolean hasEdatResult = false;
            try {
                long length = fileLength(uri);
                PkgHeader header = PkgHeader.parse(readHeader(uri));
                LaunchGate.Result r = LaunchGate.evaluate(header, length, EXPECTED_TITLE_ID, runtime);
                message = r.message;
                meta = "Content ID: " + header.contentId
                        + "\nPKG түрі: " + header.pkgType + (header.isPs3() ? " (PS3)" : "")
                        + "\nЖазбалар саны: " + header.itemCount
                        + "\nФайл өлшемі: " + HumanSize.format(length) + " (" + length + " байт)"
                        + "\nТақырыптағы өлшем: " + HumanSize.format(header.totalSize)
                        + " (" + header.totalSize + " байт)";
                ok = r.canPlay;
                PortPrefs.LOG.info(TAG, "PKG тексерілді: " + header.contentId + " → " + r.message);
                boolean validPkg = header.isPs3() && header.isFinalized()
                        && header.hasTitleId(EXPECTED_TITLE_ID)
                        && length >= 0 && header.sizeMatches(length);
                if (validPkg) {
                    pkgHeader = header;
                    startExtract = true;
                    // EDAT жазбалары бар ма — лицензия кілті қажет болуы мүмкін.
                    try {
                        ParcelFileDescriptor pfd2 = getContentResolver().openFileDescriptor(uri, "r");
                        if (pfd2 != null) {
                            try (FileInputStream fis2 = new ParcelFileDescriptor.AutoCloseInputStream(pfd2)) {
                                hasEdatResult = PkgExtractor.hasEdatEntries(fis2.getChannel(), header);
                            }
                        }
                    } catch (IOException ignored) {
                        hasEdatResult = false;
                    }
                }
                pkgValidResult = validPkg;
            } catch (IOException | IllegalArgumentException e) {
                message = "Қате: " + e.getMessage();
                PortPrefs.LOG.error(TAG, "PKG қатесі: " + e.getMessage());
            }
            final String text = message;
            final String details = meta;
            final boolean allowed = ok;
            final PkgHeader toExtract = pkgHeader;
            final boolean validPkg = pkgValidResult;
            final boolean hasEdat = hasEdatResult;
            ui.post(() -> {
                statusView.setText(text);
                metaView.setText(details);
                canPlay = allowed;
                pkgValid = validPkg;
                extractDone = false;
                busy = false;
                playButton.setEnabled(true);
                if (pendingStart) {
                    if (validPkg) {
                        if (!elfReady) {
                            pickElf();
                        }
                        // ойынды бастау тарқату аяқталғаннан кейін (extractPkg) жүреді
                    } else {
                        pendingStart = false;
                    }
                }
            });
            boolean needLicense = hasEdat && PortPrefs.loadLicense(MainActivity.this).isEmpty();
            if (needLicense) {
                ui.post(() -> showLicenseDialog(uri, toExtract));
            }
            if (startExtract && toExtract != null && !needLicense) {
                extractPkg(uri, toExtract);
            }
        }, "pkg-inspect").start();
    }

    /** Лицензия кілтін (32 hex) сұрап, сақтап, содан кейін PKG тарқатады. */
    private void showLicenseDialog(Uri uri, PkgHeader header) {
        final EditText input = new EditText(this);
        input.setHint("D9CF42D8E7F824C4730304BA54F095DE");
        input.setTextColor(Color.BLACK);
        input.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        new AlertDialog.Builder(this)
                .setTitle("Лицензия кілті (NPDRM)")
                .setMessage("Бұл PKG ішінде қорғалған (EDAT) файлдар бар.\n16 байттық кілтті hex түрінде енгізіңіз (32 таңба).")
                .setView(input)
                .setPositiveButton("Сақтау", (d, w) -> {
                    String hex = input.getText().toString().trim().replace(" ", "").replace("\n", "");
                    if (hex.isEmpty()) {
                        PortPrefs.saveLicense(this, "");
                    } else if (hex.length() == 32 && hex.matches("[0-9A-Fa-f]{32}")) {
                        PortPrefs.saveLicense(this, hex);
                    } else {
                        Toast.makeText(this, "32 hex таңба керек", Toast.LENGTH_SHORT).show();
                        showLicenseDialog(uri, header);
                        return;
                    }
                    if (header != null) {
                        extractPkg(uri, header);
                    }
                })
                .setNegativeButton("Өткізу", (d, w) -> {
                    if (header != null) {
                        extractPkg(uri, header);
                    }
                })
                .setCancelable(false)
                .show();
    }

    /**
     * Таңдалған PKG ішіндегі жай файлдарды gamedata бумасына автоматты шығарады.
     * NPDRM қорғалған жазбалар (EBOOT.BIN, EDAT) шифрлы күйінде қалады.
     */
    private void extractPkg(Uri uri, PkgHeader header) {
        final int token = ++extractToken;
        ui.post(() -> {
            if (token == extractToken) {
                statusView.setText(R.string.status_extracting_pkg);
                playButton.setEnabled(false);
                busy = true;
            }
        });
        new Thread(() -> {
            String message;
            boolean ok = false;
            try {
                ParcelFileDescriptor pfd = getContentResolver().openFileDescriptor(uri, "r");
                if (pfd == null) {
                    throw new IOException("Файлды ашу мүмкін болмады");
                }
                PkgExtractor.Result result;
                long[] lastUpdate = {0L};
                try (FileInputStream fis = new ParcelFileDescriptor.AutoCloseInputStream(pfd)) {
                    FileChannel channel = fis.getChannel();
                    byte[][] klicensee = EdatDecryptor.klicenseeCandidates(PortPrefs.loadLicense(MainActivity.this));
                    result = PkgExtractor.extract(channel, header, gamedataDir(),
                            (name, done, total, bytes, totalBytes) -> {
                                if (token != extractToken) {
                                    return false;
                                }
                                long now = System.currentTimeMillis();
                                if (now - lastUpdate[0] >= 250 || done >= total) {
                                    lastUpdate[0] = now;
                                    String text = String.format(Locale.US,
                                            "Тарқатылуда: %s · %d/%d файл · %s / %s",
                                            name, done, total, HumanSize.format(bytes),
                                            HumanSize.format(totalBytes));
                                    ui.post(() -> {
                                        if (token == extractToken && statusView != null) {
                                            statusView.setText(text);
                                        }
                                    });
                                }
                                return true;
                            }, klicensee);
                }
                if (token != extractToken || result.cancelled) {
                    PortPrefs.LOG.info(TAG, "PKG тарқату тоқтатылды");
                    return;
                }
                StringBuilder sb = new StringBuilder();
                sb.append("Ойын деректері дайын: ").append(result.files).append(" файл, ")
                        .append(HumanSize.format(result.bytes));
                if (result.skipped > 0) {
                    sb.append(", ").append(result.skipped).append(" бұрыннан бар");
                }
                if (result.encrypted > 0) {
                    sb.append(", ").append(result.encrypted).append(" қорғалған жазба өткізілді");
                }
                message = sb.toString();
                ok = true;
                PortPrefs.LOG.info(TAG, "PKG ашылды: " + message);
            } catch (Throwable t) {
                message = "PKG ашу қатесі: " + t;
                PortPrefs.LOG.error(TAG, message);
            }
            final String text = message;
            final boolean extractOk = ok;
            ui.post(() -> {
                if (token != extractToken) {
                    return;
                }
                if (statusView != null) {
                    statusView.setText(text);
                }
                extractDone = extractOk;
                busy = false;
                if (playButton != null) {
                    playButton.setEnabled(true);
                }
                if (!extractOk) {
                    pendingStart = false;
                }
                if (pendingStart) {
                    if (elfReady && pkgValid && canPlay) {
                        pendingStart = false;
                        startGame();
                    } else if (!elfReady) {
                        pickElf();
                    }
                }
            });
        }, "pkg-extract").start();
    }

    /**
     * Таңдалған декодталған EBOOT.ELF файлын қолданбаның жеке бумасына көшіреді
     * (құрылғыдан шықпайды), тақырыбын тексереді және native runtime-қа береді.
     */
    private void prepareElf(Uri uri) {
        statusView.setText(R.string.status_checking);
        playButton.setEnabled(false);
        busy = true;
        elfReady = false;
        canPlay = false;
        PortPrefs.LOG.info(TAG, "ELF дайындалуда: " + uri);
        new Thread(() -> {
            String message;
            boolean ok = false;
            try {
                File target = new File(getFilesDir(), ELF_NAME);
                File tmp = new File(getFilesDir(), ELF_NAME + ".tmp");
                byte[] head = new byte[ElfHeader.SIZE];
                int headLen = 0;
                try (InputStream in = getContentResolver().openInputStream(uri)) {
                    if (in == null) {
                        throw new IOException("Файлды ашу мүмкін болмады");
                    }
                    try (OutputStream out = new FileOutputStream(tmp)) {
                        byte[] buf = new byte[1 << 16];
                        int n;
                        while ((n = in.read(buf)) > 0) {
                            if (headLen < head.length) {
                                int take = Math.min(head.length - headLen, n);
                                System.arraycopy(buf, 0, head, headLen, take);
                                headLen += take;
                            }
                            out.write(buf, 0, n);
                        }
                    }
                }
                if (!tmp.renameTo(target)) {
                    throw new IOException("Файлды сақтау мүмкін болмады");
                }
                ElfHeader header = ElfHeader.parse(head);
                if (!header.isPs3Elf() || !header.hasEntry()) {
                    message = "Бұл PS3 EBOOT.ELF емес (ELF64 big-endian PowerPC64 керек)";
                    PortPrefs.LOG.error(TAG, message);
                } else {
                    File nids = new File(getFilesDir(), NIDS_NAME);
                    ok = runtime.prepare(target.getAbsolutePath(), nids.exists() ? nids.getAbsolutePath() : null);
                    message = ok
                            ? "ELF дайын (кіру 0x" + Long.toHexString(header.entry) + "). " + runtime.statusText()
                            : "ELF жүктелмеді: " + runtime.statusText();
                    if (ok) {
                        PortPrefs.LOG.info(TAG, message);
                        applyGraphics();
                    } else {
                        PortPrefs.LOG.error(TAG, message);
                    }
                }
            } catch (Throwable t) {
                message = "Қате: " + t;
                PortPrefs.LOG.error(TAG, "ELF қатесі: " + t);
            }
            final String text = message;
            final boolean ready = ok;
            ui.post(() -> {
                statusView.setText(text);
                elfReady = ready;
                canPlay = ready && pkgValid;
                busy = false;
                playButton.setEnabled(true);
                if (pendingStart) {
                    if (ready && pkgValid && extractDone && canPlay) {
                        pendingStart = false;
                        startGame();
                    } else if (ready && pkgValid && !extractDone) {
                        // тарқату аяқталуын күтеміз (extractPkg)
                    } else if (ready && !pkgValid) {
                        pickPkg();
                    } else if (!ready) {
                        pendingStart = false;
                    }
                }
            });
        }, "elf-prepare").start();
    }

    /** Ойын экраны: SurfaceView (Vulkan) + сенсорлық басқару қабаты + HUD. */
    private void startGame() {
        if (gameStarted) {
            return;
        }
        gameStarted = true;
        PortPrefs.LOG.info(TAG, "ойын экраны ашылуда");

        FrameLayout root = new FrameLayout(this);

        SurfaceView surface = new SurfaceView(this);
        surface.getHolder().setFormat(PixelFormat.OPAQUE);
        root.addView(surface, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        gameTouch = new TouchOverlayView(this);
        gameTouch.setConfig(PortPrefs.loadPad(this));
        gameTouch.setListener((x, y, buttons) -> {
            touchX = x;
            touchY = y;
            touchButtons = buttons;
            renderPad();
        });
        root.addView(gameTouch, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        hudFps = new TextView(this);
        hudFps.setText("FPS: —");
        hudFps.setTextColor(Color.WHITE);
        hudFps.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        hudFps.setShadowLayer(3f, 0f, 1f, Color.BLACK);
        hudFps.setPadding(dp(14), dp(8), dp(14), dp(8));
        FrameLayout.LayoutParams flp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.TOP | Gravity.START);
        root.addView(hudFps, flp);

        Button menu = new Button(this);
        menu.setText("≡");
        menu.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        menu.setAlpha(0.55f);
        menu.setPadding(0, 0, 0, 0);
        menu.setMinWidth(0);
        menu.setMinimumWidth(0);
        menu.setOnClickListener(v -> showGameMenu());
        FrameLayout.LayoutParams mlp = new FrameLayout.LayoutParams(dp(52), dp(44),
                Gravity.TOP | Gravity.END);
        mlp.topMargin = dp(8);
        mlp.rightMargin = dp(10);
        root.addView(menu, mlp);

        setContentView(root);
        fpsView = null;
        padView = null;
        metaView = null;
        statusView = null;
        playButton = null;
        enterImmersive();
        applyGraphics();

        surface.getHolder().addCallback(new SurfaceHolder.Callback() {
            @Override
            public void surfaceCreated(SurfaceHolder holder) {
                // Күту: surfaceChanged өлшеммен келеді.
            }

            @Override
            public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
                boolean vk = runtime.setSurface(holder.getSurface(), width, height);
                PortPrefs.LOG.info(TAG, "беттік " + width + "x" + height + ": "
                        + (vk ? "Vulkan дайын" : "Vulkan жоқ: " + runtime.statusText()));
                if (!vk) {
                    final String s = runtime.statusText();
                    ui.post(() -> Toast.makeText(MainActivity.this, s, Toast.LENGTH_LONG).show());
                }
                if (runtime.start()) {
                    PortPrefs.LOG.info(TAG, "ойын ядросы іске қосылды");
                } else {
                    PortPrefs.LOG.error(TAG, "ойын ядросы қосылмады: " + runtime.statusText());
                }
            }

            @Override
            public void surfaceDestroyed(SurfaceHolder holder) {
            }
        });
    }

    private void enterImmersive() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
    }

    private void showGameMenu() {
        if (gameMenu != null && gameMenu.isShowing()) {
            return;
        }
        String[] items = {"Жалғастыру", "Басқару раскладкасы", "Графика және баптаулар", "Лог", "Ойыннан шығу"};
        gameMenu = new AlertDialog.Builder(this)
                .setTitle("Мәзір")
                .setItems(items, (d, which) -> {
                    switch (which) {
                        case 1:
                            startActivity(new Intent(this, LayoutEditorActivity.class));
                            break;
                        case 2:
                            startActivity(new Intent(this, SettingsActivity.class));
                            break;
                        case 3:
                            showLogDialog();
                            break;
                        case 4:
                            exitGame();
                            break;
                        default:
                            break;
                    }
                })
                .setNegativeButton("Жабу", null)
                .show();
    }

    private void showLogDialog() {
        String nativeLog = "";
        try {
            nativeLog = runtime.nativeLogText();
        } catch (RuntimeException ignored) {
            // native лог жоқ болса бос қалады.
        }
        String text = "--- native ---\n" + (nativeLog == null ? "" : nativeLog)
                + "\n--- app ---\n" + PortPrefs.LOG.dump();
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10);
        tv.setTextColor(Color.WHITE);
        tv.setTypeface(android.graphics.Typeface.MONOSPACE);
        tv.setTextIsSelectable(true);
        tv.setPadding(dp(12), dp(8), dp(12), dp(8));
        android.widget.ScrollView sv = new android.widget.ScrollView(this);
        sv.addView(tv);
        new AlertDialog.Builder(this)
                .setTitle("Лог")
                .setView(sv)
                .setPositiveButton("Жабу", null)
                .show();
    }

    private void exitGame() {
        PortPrefs.LOG.info(TAG, "ойыннан шығу");
        gameStarted = false;
        gameTouch = null;
        hudFps = null;
        recreate();
    }

    private byte[] readHeader(Uri uri) throws IOException {
        byte[] buf = new byte[PkgHeader.HEADER_SIZE];
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            if (in == null) {
                throw new IOException("Файлды ашу мүмкін болмады");
            }
            int off = 0;
            while (off < buf.length) {
                int n = in.read(buf, off, buf.length - off);
                if (n < 0) {
                    break;
                }
                off += n;
            }
            if (off < buf.length) {
                throw new IllegalArgumentException("Файл тым қысқа: PKG тақырыбы кемінде 0x80 байт болуы керек");
            }
        }
        return buf;
    }

    private long fileLength(Uri uri) {
        try (Cursor c = getContentResolver().query(uri, new String[] {OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) {
                return c.getLong(0);
            }
        } catch (RuntimeException ignored) {
            // Провайдер өлшемді бермесе, -1 қайтарамыз.
        }
        return -1;
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        int mask = PadButtons.maskForKeyCode(event.getKeyCode());
        if (mask != 0 && (event.getAction() == KeyEvent.ACTION_DOWN || event.getAction() == KeyEvent.ACTION_UP)) {
            if (event.getAction() == KeyEvent.ACTION_DOWN) {
                keyButtons |= mask;
            } else {
                keyButtons &= ~mask;
            }
            renderPad();
            return true;
        }
        return super.dispatchKeyEvent(event);
    }

    @Override
    public boolean onGenericMotionEvent(MotionEvent event) {
        int source = event.getSource();
        if ((source & InputDevice.SOURCE_JOYSTICK) != InputDevice.SOURCE_JOYSTICK
                && (source & InputDevice.SOURCE_GAMEPAD) != InputDevice.SOURCE_GAMEPAD) {
            return super.onGenericMotionEvent(event);
        }
        axisX = deadZone(event.getAxisValue(MotionEvent.AXIS_X));
        axisY = deadZone(event.getAxisValue(MotionEvent.AXIS_Y));
        float hatX = event.getAxisValue(MotionEvent.AXIS_HAT_X);
        float hatY = event.getAxisValue(MotionEvent.AXIS_HAT_Y);
        int hat = 0;
        if (hatX > 0.5f) {
            hat |= PadButtons.RIGHT;
        } else if (hatX < -0.5f) {
            hat |= PadButtons.LEFT;
        }
        if (hatY > 0.5f) {
            hat |= PadButtons.DOWN;
        } else if (hatY < -0.5f) {
            hat |= PadButtons.UP;
        }
        hatButtons = hat;
        renderPad();
        return true;
    }

    private static float deadZone(float v) {
        return Math.abs(v) < 0.15f ? 0f : Math.max(-1f, Math.min(1f, v));
    }

    private void renderPad() {
        int buttons = touchButtons | keyButtons | hatButtons;
        boolean touchActive = Math.abs(touchX) > 0.001 || Math.abs(touchY) > 0.001;
        double x = touchActive ? touchX : axisX;
        double y = touchActive ? touchY : axisY;
        runtime.setPad(buttons);
        if (padView != null) {
            padView.setText(String.format(Locale.US, "Стик: %.2f, %.2f · батырмалар: 0x%04X", x, y, buttons));
        }
    }

    @Override
    public void onBackPressed() {
        if (gameStarted) {
            showGameMenu();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        extractToken++;
        ui.removeCallbacksAndMessages(null);
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
