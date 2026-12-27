package kz.inurasi.iceage3;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.text.TextUtils;

import java.io.File;

/**
 * In-game "Export diagnostics (ZIP)": the share intent carries a content://
 * Uri of a file under the app's external files directory. A provider with
 * grantUriPermissions hands the receiving app (Drive, a messenger) read
 * access without any storage permission and without androidx's FileProvider
 * (the project keeps plain-SDK Java). Only the diagnostics file names below
 * resolve -- nothing else in the app's storage is reachable.
 */
public class DiagProvider extends ContentProvider {

    /** The single file this provider shares: files/ia3-diag.zip. */
    static File diagZip(android.content.Context c) {
        return new File(c.getExternalFilesDir(null), "ia3-diag.zip");
    }

    /**
     * The provider's own URI. D56: built from getPackageName(), because the authority is
     * declared as ${applicationId}.diag in the manifest -- a hardcoded string here would
     * silently point at another app's provider once the applicationId changed.
     */
    static Uri shareUri(android.content.Context c) {
        return Uri.parse("content://" + c.getPackageName() + ".diag/ia3-diag.zip");
    }

    @Override
    public boolean onCreate() { return true; }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws java.io.FileNotFoundException {
        if (uri == null || !TextUtils.equals(uri.getPath(), "/ia3-diag.zip")
                || !"r".equals(mode.substring(0, 1))) return null;
        return ParcelFileDescriptor.open(diagZip(getContext()),
                ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection,
                        String[] selectionArgs, String sortOrder) { return null; }

    @Override
    public String getType(Uri uri) {
        return "application/zip";
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) { return null; }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) { return 0; }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }
}
