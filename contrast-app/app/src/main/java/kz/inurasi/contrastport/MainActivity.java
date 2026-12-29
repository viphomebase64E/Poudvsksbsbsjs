package kz.inurasi.contrastport;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.view.Choreographer;
import android.view.View;
import android.widget.Button;
import android.widget.TextView;
import android.widget.Toast;

import java.io.IOException;
import java.io.InputStream;

import kz.inurasi.contrastport.core.FpsCounter;
import kz.inurasi.contrastport.core.GameRuntime;
import kz.inurasi.contrastport.core.LaunchGate;
import kz.inurasi.contrastport.core.PkgHeader;

/**
 * Бастапқы экран: PKG файлын SAF арқылы таңдау, метадерек тексеру, PLAY қақпасы,
 * сенсорлық басқару тесті және UI FPS көрсеткіші.
 *
 * Файлдың деректері шифрсыз оқылмайды, ешқайда жазылмайды және шифр ашылмайды.
 */
public class MainActivity extends Activity {

    private static final int REQ_PICK_PKG = 1;
    private static final String EXPECTED_TITLE_ID = "NPUB31364";

    private final GameRuntime runtime = new GameRuntime.NotConnected();
    private final FpsCounter fps = new FpsCounter(1_000_000_000L);
    private final Handler ui = new Handler(Looper.getMainLooper());

    private TextView statusView;
    private TextView padView;
    private TextView fpsView;
    private Button pickButton;
    private Button playButton;
    private boolean canPlay;
    private int frameCount;

    private final Choreographer.FrameCallback frameCallback = new Choreographer.FrameCallback() {
        @Override
        public void doFrame(long frameTimeNanos) {
            fps.onFrame(frameTimeNanos);
            frameCount++;
            if (frameCount % 30 == 0) {
                fpsView.setText(String.format(java.util.Locale.US, "UI FPS: %.1f", fps.fps()));
            }
            Choreographer.getInstance().postFrameCallback(this);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        statusView = findViewById(R.id.status);
        padView = findViewById(R.id.pad_state);
        fpsView = findViewById(R.id.fps);
        pickButton = findViewById(R.id.pick_pkg);
        playButton = findViewById(R.id.play);
        TouchOverlayView touch = findViewById(R.id.touch_pad);

        statusView.setText(R.string.status_pick_pkg);
        playButton.setEnabled(false);

        pickButton.setOnClickListener(v -> {
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            startActivityForResult(i, REQ_PICK_PKG);
        });

        playButton.setOnClickListener(v -> {
            if (canPlay) {
                // Ядро қосылғанда осы жерден іске қосу басталады.
                Toast.makeText(this, R.string.toast_no_runtime, Toast.LENGTH_LONG).show();
            }
        });

        touch.setListener((x, y, buttons) -> padView.setText(String.format(
                java.util.Locale.US, "Стик: %.2f, %.2f · батырмалар: 0x%04X", x, y, buttons)));
    }

    @Override
    protected void onResume() {
        super.onResume();
        Choreographer.getInstance().postFrameCallback(frameCallback);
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
        if (requestCode != REQ_PICK_PKG || resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        inspect(data.getData());
    }

    private void inspect(Uri uri) {
        statusView.setText(R.string.status_checking);
        playButton.setEnabled(false);
        canPlay = false;
        new Thread(() -> {
            String message;
            boolean ok = false;
            try {
                long length = fileLength(uri);
                PkgHeader header = PkgHeader.parse(readHeader(uri));
                LaunchGate.Result r = LaunchGate.evaluate(header, length, EXPECTED_TITLE_ID, runtime);
                message = r.message + "\nContent ID: " + header.contentId + "\nӨлшемі: " + length + " байт";
                ok = r.canPlay;
            } catch (IOException | IllegalArgumentException e) {
                message = "Қате: " + e.getMessage();
            }
            final String text = message;
            final boolean allowed = ok;
            ui.post(() -> {
                statusView.setText(text);
                canPlay = allowed;
                playButton.setEnabled(allowed);
            });
        }, "pkg-inspect").start();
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
        }
        return -1;
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        ui.removeCallbacksAndMessages(null);
    }
}
