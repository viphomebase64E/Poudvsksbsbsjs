package kz.inurasi.iceage3;

import android.os.Bundle;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.FrameLayout;

import org.libsdl.app.SDLActivity;

/** SDL's activity: it loads libSDL3.so and libmain.so and runs SDL_main
 *  (android/android_main.cpp) on its own thread. The TouchControls overlay
 *  (Stage 6) sits above SDL's surface and feeds the game's pad port 0. */
public class IceAge3Activity extends SDLActivity {
    private TouchControls touch;

    @Override
    protected String[] getLibraries() {
        return new String[] { "SDL3", "main" };
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // A game: the screen stays on while it is in front.
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        touch = new TouchControls(this);
        FrameLayout root = (FrameLayout) findViewById(android.R.id.content);
        root.addView(touch, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (touch != null) touch.releaseAll();   // nothing pressed while away
    }
}
