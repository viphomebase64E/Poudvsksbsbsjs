/*
 * Ice Age 3 (ps3recomp) -- Android entry point, adapted from the reference
 * port's android_main.cpp (timboat/demons-souls-recomp @50e2e9a, MIT) to the
 * upstream pinned runtime's environment names.
 *
 * SDLActivity loads libSDL2.so and libmain.so and calls SDL_main on its
 * "SDLThread". This does the device setup and then runs the game's runner
 * (android/native/main.cpp, compiled with main=game_main for this build).
 *
 * Everything lives in the app's external files folder,
 * /sdcard/Android/data/<package>/files (no storage permission needed):
 *
 *   files/game/PS3_GAME/USRDIR/EBOOT.elf   the game, decrypted from your own
 *                                          disc (see android/README.md)
 *   files/hdd0 hdd1 gamedata no_flash      the console's drives and the saves
 *   files/logs/last_run_out.txt, last_run_err.txt   stdout / stderr
 *
 * An optional files/iceage3.ini (KEY=VALUE lines) overrides any setting below.
 * A thread logs VmHWM / VmRSS every 10 s to logcat (tag "IceAge3").
 */
#include <android/log.h>
#include <jni.h>
#include <SDL3/SDL.h>
#include <SDL3/SDL_system.h>   /* SDL_GetAndroidExternalStoragePath */
#include "cellPad.h"           /* cellPad_set_host_input, CellPadHostInput */

#include <dirent.h>
#include <errno.h>
#include <ftw.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <string>

/* D44: the commit this libmain.so was built from, set by
 * android/native/CMakeLists.txt. A device report has to be attributable: the
 * 2026-12-24 crash logs turned out to come from an older install, and nothing
 * in them said so. */
#ifndef CONTRAST_BUILD_ID
#define CONTRAST_BUILD_ID "unknown"
#endif

int game_main(int argc, char** argv);
extern "C" void ia3_host_glue_set_dirs(const char* data_dir, const char* native_lib_dir);

#define TAG "IceAge3"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, TAG, __VA_ARGS__)

// D52: the runtime hands back guest memory the title has freed but keeps
// committed (runtime/syscalls/sys_memory.c). Declared here rather than through
// sys_memory.h: that header pulls the LV2 syscall-table types this file does not
// need, and the symbols are plain exported C functions of the same shared object.
extern "C" uint64_t sys_memory_reap_freed(void);
extern "C" uint32_t sys_memory_reaped_mb(void);   // total handed back, for the panel

namespace {

int rm_entry(const char* path, const struct stat*, int, struct FTW*) { return remove(path); }

int open_entry(const char* path, const struct stat* st, int type, struct FTW*) {
    chmod(path, type == FTW_D || type == FTW_DP ? 0777 : (st->st_mode & 0777) | 0666);
    return 0;
}
void open_up(const std::string& dir) { nftw(dir.c_str(), open_entry, 16, FTW_PHYS); }

void rm_rf(const std::string& dir) { nftw(dir.c_str(), rm_entry, 16, FTW_DEPTH | FTW_PHYS); }

void mkdirs(const std::string& dir) {
    for (size_t i = 1; i <= dir.size(); i++)
        if (i == dir.size() || dir[i] == '/') mkdir(dir.substr(0, i).c_str(), 0775);
}

bool exists(const std::string& p) { struct stat st; return stat(p.c_str(), &st) == 0; }

// iceage3.ini: KEY=VALUE per line, applied before the defaults (which never
// overwrite what it set). '#' / ';' start a comment; "KEY=" with nothing
// unsets.
void apply_ini(const std::string& path) {
    FILE* f = fopen(path.c_str(), "r");
    if (!f) return;
    char line[1024];
    while (fgets(line, sizeof line, f)) {
        char* s = line;
        while (*s == ' ' || *s == '\t') s++;
        if (*s == '#' || *s == ';' || *s == '\n' || *s == '\r' || !*s) continue;
        s[strcspn(s, "\r\n")] = 0;
        char* eq = strchr(s, '=');
        if (!eq) continue;
        *eq = 0;
        setenv(s, eq[1] ? eq + 1 : "", 1);
    }
    fclose(f);
}

// Unset variables are set to "\x01" markers and cleared before the run: a
// pre-existing env from an earlier .ini must not leak into the game.
void def(const char* k, const char* v) { setenv(k, v, 0); }
void clear_unset_markers(void) {
    extern char** environ;
    for (char** e = environ; *e; e++) {
        char* eq = strchr(*e, '=');
        if (eq && eq[1] == '\x01') **e = '_';
    }
}

void rss_kb(long* hwm, long* rss) {
    *hwm = *rss = -1;
    FILE* f = fopen("/proc/self/status", "r");
    if (!f) return;
    char line[256];
    while (fgets(line, sizeof line, f)) {
        if (!strncmp(line, "VmHWM:", 6)) *hwm = atol(line + 6);
        else if (!strncmp(line, "VmRSS:", 6)) *rss = atol(line + 6);
    }
    fclose(f);
}


void* rss_thread(void*) {
    // D52b: the same thread that REPORTS the resident set now also acts on it.
    //
    // The device log of build 26c10990b8 shows the climb this is for:
    //   [mem] VmHWM 743 -> 933 -> 975 -> 1001 -> 1001 -> 1452 MB (VmRSS 1170)
    // and then the process ends mid-frame with no OOM print, no sys_process_exit
    // and no teardown -- Android's low-memory killer, on a 3 GB device
    // (config/contrast.json target_device.ram_gb). The reaper can only drop ranges
    // the title itself has freed, so the trigger is the process's own resident set:
    // act once it passes a third of the device's RAM (990 MB on 3 GB, i.e. below
    // where that log died) and again each time it adds another 64 MB, so a title
    // that keeps growing gets a chance at every step instead of one early shot.
    long total_mb = 0;
    {
        long pages = sysconf(_SC_PHYS_PAGES), ps = sysconf(_SC_PAGESIZE);
        if (pages > 0 && ps > 0) total_mb = (pages / 1024) * (ps / 1024);  // MB, no overflow
    }
    long limit_mb = total_mb > 0 ? total_mb / 3 : 700;
    if (limit_mb > 1200) limit_mb = 1200;      // big devices do not need the nudge
    long last_reap_at = 0;
    for (;;) {
        sleep(10);
        long hwm, rss;
        rss_kb(&hwm, &rss);
        if (hwm < 0) continue;
        fprintf(stderr, "[mem] VmHWM %ld MB, VmRSS %ld MB\n", hwm / 1024, rss / 1024);
        if (rss / 1024 < limit_mb) continue;
        if (last_reap_at && rss / 1024 < last_reap_at + 64) continue;
        const uint64_t reaped = sys_memory_reap_freed();
        long rss2;
        rss_kb(&hwm, &rss2);
        fprintf(stderr, "[mem] pressure: VmRSS %ld MB >= %ld MB (device %ld MB),"
                        " reaper dropped %llu MB idle, now %ld MB\n",
                rss / 1024, limit_mb, total_mb, (unsigned long long)(reaped >> 20), rss2 / 1024);
        last_reap_at = rss / 1024;             // re-arm on the pre-reap size, not the post
    }
    return nullptr;
}

}  // namespace

/* The on-screen controls (TouchControls.java, UI thread) reach the game's pad
 * port 0 through the runtime's public host-input hook
 * (cellPad_set_host_input): one atomic word per field written by the UI
 * thread, read inside cellPad's poll, where they merge with a real
 * controller (buttons OR-ed, a touched stick wins). The hook runs whether or
 * not anything is touched, which also keeps port 0 connected for a
 * touch-only device. */
/* The pad-0 host hook: the touch overlay feeds it through nativeTouchPad, the
 * game polls it every frame. The poll cadence doubles as the on-screen FPS
 * measurement (TouchControls_nativeFps reads it). */
static volatile unsigned s_touch_btns;
static volatile unsigned s_touch_sticks = 0x80808080u;
static volatile int s_ia3_fps;
static volatile int s_ia3_ftms;            /* mean frame interval x10 ms */

static int touch_host_input(void* user, int focused, CellPadHostInput* out)
{
    (void)user; (void)focused;
    /* FPS: polls per second over a 1-second window; the mean poll-to-poll
     * interval over that window is the frame time the player feels (the
     * pad poll is the game's main loop cadence). */
    static long long fps_sec = -1;
    static int fps_count = 0;
    static long long fps_last_ns = 0, fps_acc_ns = 0;
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    const long long now = (long long)ts.tv_sec;
    const long long ns = (long long)ts.tv_sec * 1000000000ll + ts.tv_nsec;
    if (fps_last_ns > 0) fps_acc_ns += ns - fps_last_ns;
    fps_last_ns = ns;
    if (now != fps_sec) {
        if (fps_sec >= 0) {
            s_ia3_fps = fps_count;
            s_ia3_ftms = fps_count > 0
                ? (int)((double)fps_acc_ns / (double)fps_count / 1e5 + 0.5) : 0;
        }
        fps_count = 0;
        fps_acc_ns = 0;
        fps_sec = now;
    }
    fps_count++;
    const unsigned b = __atomic_load_n(&s_touch_btns, __ATOMIC_ACQUIRE);
    const unsigned st = __atomic_load_n(&s_touch_sticks, __ATOMIC_ACQUIRE);
    out->buttons = (unsigned short)(b & 0xFFFFu);
    out->lx = (unsigned char)(st & 255);
    out->ly = (unsigned char)((st >> 8) & 255);
    out->rx = (unsigned char)((st >> 16) & 255);
    out->ry = (unsigned char)((st >> 24) & 255);
    out->l2 = out->r2 = 0;
    /* 1 = the overlay carried input this poll (cellPad's keyboard-vs-pad
     * heuristic); idle ticks say 0 so a real controller stays the one that
     * was "touched last". */
    const int live = (b != 0u) || (st != 0x80808080u);

    /* D53 audit: the on-screen controls were the one part of the input chain
     * nothing in the log could confirm -- last_run_err-11.txt has 2115 lines and
     * not one of them mentions the pad, so "the buttons work" rested on the
     * player's word. One line per ~5 s while a finger is down, and a running
     * count of polls that carried input: a device log can now distinguish a
     * press the UI never sent (0 touched), one the runtime never merged
     * (touched grows, the game ignores it) and a dead hook (no line at all).
     * Nothing here is new behaviour -- this only reports what the return value
     * below already decided. */
    static unsigned long long s_polls = 0, s_touched = 0;
    static long long s_pad_next = 0;
    s_polls++;
    if (live) s_touched++;
    if (live && now >= s_pad_next) {
        s_pad_next = now + 5;
        fprintf(stderr, "[pad] touch -> port 0: btns=0x%04X L=%d,%d R=%d,%d"
                        " (%llu polls, %llu with input)\n",
                b & 0xFFFFu, out->lx, out->ly, out->rx, out->ry, s_polls, s_touched);
    }
    return live;
}

extern "C" JNIEXPORT void JNICALL
Java_kz_inurasi_iceage3_TouchControls_nativeTouchPad(JNIEnv* env, jclass clazz,
                                                     jint buttons, jint sticks)
{
    (void)env; (void)clazz;
    __atomic_store_n(&s_touch_btns, (unsigned)buttons & 0xFFFFu, __ATOMIC_RELEASE);
    __atomic_store_n(&s_touch_sticks, (unsigned)sticks, __ATOMIC_RELEASE);
}

extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_iceage3_TouchControls_nativeFps(JNIEnv* env, jclass clazz)
{
    (void)env; (void)clazz;
    return s_ia3_fps;
}

/* One diagnostics line a second for the overlay chip and the settings
 * panel: RAM now, the internal render size (RSX_SCALE x the game's
 * 1280x720, the same value eng_rescale rebuilds targets at), the frame
 * interval. Everything here is measured or read from the live process --
 * nothing is echoed back from the ini. */
extern "C" JNIEXPORT jstring JNICALL
Java_kz_inurasi_iceage3_TouchControls_nativeStats(JNIEnv* env, jclass clazz)
{
    (void)clazz;
    long hwm, rss;
    rss_kb(&hwm, &rss);
    float f = 0.5f;
    { const char* e = getenv("RSX_SCALE");
      if (e && *e) f = strtof(e, nullptr); }
    if (f < 0.5f || f > 8.0f) f = 0.5f;
    char buf[160];
    // D52: the idle guest memory the runtime has handed back to the OS. A number
    // that grows means the reaper is working; the [mem] pressure line in the log
    // says when it fired.
    snprintf(buf, sizeof buf, "RAM %ld MB | %u x %u | %d ms | idle %u MB",
             rss / 1024, (unsigned)(1280 * f), (unsigned)(720 * f), s_ia3_ftms / 10,
             sys_memory_reaped_mb());
    return env->NewStringUTF(buf);
}

/* The settings panel's display rows apply at once: the value into the
 * process environment (eng_read_scale / the vsync read re-parse it) and the
 * engine's settings-page flag set -- the next pump calls eng_display_
 * reload, which rebuilds the internal targets (RSX_SCALE), the swap
 * chain's present mode (RSX_VSYNC) or its pre-rotation (PS3RECOMP_VK_ROT)
 * on the presenting thread (the fork's own "the settings page changed"
 * path; the rotation change makes eng_display_reload remake the swap
 * chain even when nothing else differs). An empty value unsets. */
extern volatile int g_rsx_display_reload;   /* rsx_draw_engine.c, same .so */

extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_iceage3_TouchControls_nativeApplyDisplay(JNIEnv* env, jclass clazz,
                                                         jstring key, jstring value)
{    (void)clazz;
    if (!key || !value) return 0;
    const char* k = env->GetStringUTFChars(key, nullptr);
    const char* v = env->GetStringUTFChars(value, nullptr);
    jint ok = 0;
    if (k && v) {
        if (!strcmp(k, "RSX_SCALE")) {
            const float f = strtof(v, nullptr);
            if (f >= 0.5f && f <= 8.0f) ok = 1;
        } else if (!strcmp(k, "RSX_VSYNC")) {
            ok = !strcmp(v, "0") || !strcmp(v, "1");
        } else if (!strcmp(k, "PS3RECOMP_VK_ROT")) {
            const int r = atoi(v);
            ok = v[0] == 0 || r == 90 || r == 180 || r == 270;
        }
        if (ok) {
            if (v[0]) setenv(k, v, 1);
            else unsetenv(k);
            g_rsx_display_reload = 1;   /* the next present's pump picks it up */
            fprintf(stderr, "[ia3] settings panel: %s=%s applied live (the engine rebuilds what it names)\n",
                    k, v[0] ? v : "(auto)");
        }
    }
    if (k) env->ReleaseStringUTFChars(key, k);
    if (v) env->ReleaseStringUTFChars(value, v);
    return ok;
}

/* ---- B-022 audio capture (the settings panel's Захват звука row) ----
 *
 * The elephant-line buzz is a defect in what the game WRITES into its
 * audio port, not in the mixer that relays it -- so the capture files
 * (the final mix, and port 0's own blocks) have to be written by
 * cellAudio while the user reproduces the sound. The mixer re-reads
 * these envs every ~2 s (round-15 overlay), so setting them starts a
 * fresh capture file and unsetting closes it; a detached thread stops
 * the capture after the requested seconds. The files land next to the
 * logs (files/audio_capture_*.raw) and the diagnostics ZIP carries
 * them. Raw f32, host-endian: the mix is stereo 48 kHz (ffmpeg -f f32le
 * -ar 48000 -ac 2), port-0 blocks carry a u32 port, u32 block header
 * and are 2ch BE-converted by the writer. */
static std::string s_capture_dir;

static void* audio_capture_stop_timer(void* arg)
{
    int left = (int)(intptr_t)arg;
    while (left > 0) { sleep(1); left--; }
    unsetenv("AUDIO_WAV");
    unsetenv("AUDIO_PORT_RAW");
    unsetenv("AUDIO_PORT_RAW0");
    fprintf(stderr, "[ia3] audio capture finished (audio_capture_mix.raw, audio_capture_port0.raw)\n");
    return nullptr;
}

extern "C" JNIEXPORT void JNICALL
Java_kz_inurasi_iceage3_TouchControls_nativeAudioCapture(JNIEnv* env, jclass clazz, jint seconds)
{
    (void)env; (void)clazz;
    if (s_capture_dir.empty()) return;
    char mix[512], port[512];
    snprintf(mix, sizeof mix, "%s/audio_capture_mix.raw", s_capture_dir.c_str());
    snprintf(port, sizeof port, "%s/audio_capture_port0.raw", s_capture_dir.c_str());
    setenv("AUDIO_WAV", mix, 1);
    setenv("AUDIO_PORT_RAW", port, 1);
    setenv("AUDIO_PORT_RAW0", "1", 1);
    fprintf(stderr, "[ia3] audio capture started (%d s): %s + audio_capture_port0.raw\n", seconds, mix);
    static pthread_t stopper;
    pthread_create(&stopper, nullptr, audio_capture_stop_timer,
                   (void*)(intptr_t)(seconds > 1 ? seconds : 1));
    pthread_detach(stopper);
}

/* D53: the settings panel's «Проверка файлов». It hashes every game file on the
 * device -- gigabytes read through the page cache while a 3 GB phone already runs
 * a PS3 emulator, which is the pressure that ended last_run_err-11.txt between two
 * healthy frame lines. TouchControls.java now yields, runs at background priority
 * and fadvises each file away after reading it; these lines are the marker that
 * makes the A/B readable, because they land in the same last_run_err.txt as the
 * [mem] thread's resident-set lines directly above them.
 *
 * phase: 1 start, 2 running (every 200 files), 3 done, 4 stopped/not found. */
extern "C" JNIEXPORT void JNICALL
Java_kz_inurasi_iceage3_TouchControls_nativeFileCheck(JNIEnv* env, jclass clazz,
                                                      jint phase, jint done, jint total,
                                                      jlong bytes, jint secs)
{
    (void)env; (void)clazz;
    static const char* names[5] = {"?", "start", "running", "done", "stopped"};
    const int ph = (phase >= 1 && phase <= 4) ? (int)phase : 0;
    /* Read the process's own resident set here rather than trusting the 10 s
     * thread: the point of the line is RSS at the moment of the check. */
    long rss = -1;
    { FILE* f = fopen("/proc/self/status", "r");
      if (f) { char line[256];
               while (fgets(line, sizeof line, f)) if (!strncmp(line, "VmRSS:", 6)) rss = atol(line + 6);
               fclose(f); } }
    fprintf(stderr, "[filecheck] %s: %d/%d files, %lld MB hashed, %d s (VmRSS %ld MB)\n",
            names[ph], (int)done, (int)total, (long long)(bytes >> 20), (int)secs, rss / 1024);
    fflush(stderr);
}

/* PPU_WAITPROF records the time guest threads spend inside lv2 syscalls and
 * HLE calls (per thread, call and guest call site); the fork exports
 * ppu_waitprof_report for the host to print it on a clock -- no other caller
 * exists, so without this thread the numbers are gathered and never shown
 * (exactly what the round-6 log looked like). Five seconds matches the
 * fork's own window. */
extern "C" void ppu_waitprof_report(double window_s);

static void* waitprof_timer(void* arg)
{
    (void)arg;
    for (;;) {
        usleep(5000000);
        /* Checked each tick: the def() that sets PPU_WAITPROF runs after
         * this thread starts (def uses overwrite=0 and the ini may set it
         * too), so a one-time read at startup missed it -- the round-7
         * build gathered the wait numbers and printed nothing. */
        const char* wp = getenv("PPU_WAITPROF");
        if (wp && *wp && strcmp(wp, "0")) ppu_waitprof_report(5.0);
    }
    return nullptr;
}

extern "C" int SDL_main(int argc, char** argv)
{
    (void)argc; (void)argv;
    const char* ext = SDL_GetAndroidExternalStoragePath();
    if (!ext || !*ext) {
        LOGE("no external storage path; cannot run");
        return 1;
    }
    const std::string F = ext;
    s_capture_dir = F;
    /* D22: the runtime's host-app hooks (dod3_host_glue.c) answer with the
     * app's folders -- the data dir is where a custom-driver package would
     * live under drivers/<name>/ if RSX_VULKAN_DRIVER is ever set. */
    ia3_host_glue_set_dirs(ext, NULL);

    const std::string logs = F + "/logs";
    mkdirs(F); mkdirs(logs);
    // Previous run's logs survive as *_prev.txt.
    rm_rf(logs + "/last_run_out_prev.txt");
    rm_rf(logs + "/last_run_err_prev.txt");
    rename((logs + "/last_run_out.txt").c_str(), (logs + "/last_run_out_prev.txt").c_str());
    rename((logs + "/last_run_err.txt").c_str(), (logs + "/last_run_err_prev.txt").c_str());
    fflush(stdout); fflush(stderr);
    freopen((logs + "/last_run_out.txt").c_str(), "w", stdout);
    freopen((logs + "/last_run_err.txt").c_str(), "w", stderr);
    setvbuf(stdout, nullptr, _IONBF, 0);
    setvbuf(stderr, nullptr, _IONBF, 0);
    chmod((logs + "/last_run_out.txt").c_str(), 0666);
    chmod((logs + "/last_run_err.txt").c_str(), 0666);
    LOGI("files: %s; game log: %s/last_run_err.txt", F.c_str(), logs.c_str());

    /* D44: first line of every device log names the build, so a report can be
     * tied to a commit (the 2026-12-24 crash logs were from an older install
     * and looked identical to a current one otherwise). Keep this before the
     * runtime's own output. */
    fprintf(stderr, "[build] libmain.so from commit %s\n", CONTRAST_BUILD_ID);
    fflush(stderr);

    // Настройки пишет лаунчер в contrast.ini (iceage3.ini — прежнее имя).
    if (exists(F + "/contrast.ini")) apply_ini(F + "/contrast.ini");
    else apply_ini(F + "/iceage3.ini");

    // D21: личный RIF-ключ владельца (files/exdata/*.rifkey, 16 сырых байт)
    // нужен слою EDAT ($PS3_RIF_KEY = 32 hex) для EDAT лицензии 1/2 игры.
    // Лаунчер выводит его из того же .rap, что и D8 (только ключ владельца).
    // D23: scan exdata/ AND game/exdata/, and report on stderr whether a key
    // is present (LOGI never reaches run logs - the black-screen debugging
    // depended on this line). No key: EDAT stays fail-closed and refuses the
    // files outright instead of serving ciphertext (D23).
    {
        std::string found;
        const char* kDirs[] = { "exdata", "game/exdata" };
        for (const char* dir : kDirs) {
            DIR* dx = opendir((F + "/" + dir).c_str());
            if (!dx) continue;
            struct dirent* e;
            while ((e = readdir(dx)) != nullptr) {
                size_t n = strlen(e->d_name);
                if (n < 7 || strcmp(e->d_name + n - 7, ".rifkey") != 0) continue;
                std::string rp = F + "/" + dir + "/" + e->d_name;
                FILE* rf = fopen(rp.c_str(), "rb");
                if (!rf) continue;
                unsigned char buf[16];
                size_t got = fread(buf, 1, 16, rf);
                fclose(rf);
                if (got != 16) continue;
                char hex[33];
                for (int i = 0; i < 16; i++) snprintf(hex + i * 2, 3, "%02x", buf[i]);
                setenv("PS3_RIF_KEY", hex, 0);
                found = rp;
                break;
            }
            closedir(dx);
            if (!found.empty()) break;
        }
        if (found.empty()) {
            fprintf(stderr, "[D21] WARNING: no RIF key in exdata/ or game/exdata/\n"
                            "[D21] EDAT files will refuse to open (fail-closed, D23) -\n"
                            "[D21] enter the password (RAP) in the launcher (PLAY).\n");
        } else {
            fprintf(stderr, "[D21] RIF key loaded for the EDAT layer: %s\n",
                    found.c_str());
        }
        fflush(stderr);
    }

    // D24: диагностика рантайма — files/contrast.dbg (строки KEY=VALUE).
    // Файл даёт включать отладочные режимы движка БЕЗ пересборки APK
    // (LBP_WS_DRAIN, SPURS_EF_SPU_REPLY, SPU_SYSCALL_IMG, YDKJ_WWATCH и т.д.).
    // Плюс два безопасных (только логи, с ограничителями) трассировщика стартового
    // пути SPU-задач включены по умолчанию: контраст завис именно там (D24).
    {
        const char* kDiag[] = { "SPURS_TASKSET_TRACE", "SPURS_TASK_ARGDUMP" };
        for (const char* d : kDiag) if (!getenv(d)) setenv(d, "1", 0);
        FILE* dbg = fopen((F + "/contrast.dbg").c_str(), "r");
        if (dbg) {
            char line[256];
            while (fgets(line, sizeof line, dbg)) {
                char* eq = strchr(line, '=');
                if (!eq || line[0] == '#' || line[0] == '\n') continue;
                *eq = 0;
                char* nl = strchr(eq + 1, '\n');
                if (nl) *nl = 0;
                setenv(line, eq + 1, 1);
                fprintf(stderr, "[dbg] %s=%s (from contrast.dbg)\n", line, eq + 1);
            }
            fclose(dbg);
            fflush(stderr);
        }
    }

    const std::string eboot = F + "/game/PS3_GAME/USRDIR/EBOOT.elf";
    if (!exists(eboot)) {
        fprintf(stderr, "no %s: install the game in the launcher (SELECT GAME) "
                        "and enter the password (RAP) there — PLAY decrypts "
                        "EBOOT.BIN into EBOOT.elf (D8)\n", eboot.c_str());
        LOGE("no %s", eboot.c_str());
        return 1;
    }

    // The console's drives and the saves (upstream runtime env names).
    def("PS3_HDD0_ROOT", (F + "/hdd0").c_str());
    def("PS3_HDD1_ROOT", (F + "/hdd1").c_str());
    def("PS3_DEV_FLASH", (F + "/no_flash").c_str());
    def("PS3_GAMEDATA_ROOT", (F + "/gamedata").c_str());
    // The disc tree the installer extracts (files/game/PS3_GAME/...). Every
    // filesystem layer resolves /dev_bdvd/PS3_GAME/... against this root:
    // main.cpp derives it for ppu_fs from the EBOOT path, but the sys_fs and
    // cellFs layers read $PS3_VFS_ROOT and keep their default "." without it
    // -- a disc title then stalls forever on its first data file (Ice Age 3
    // retried /dev_bdvd/PS3_GAME/USRDIR/DATA/FILELIST.BIN 483k times, the
    // screen stayed black). PS3_USRDIR_BASE sends the USRDIR/... paths sys_fs
    // builds straight to the PS3_GAME level instead of relying on the
    // strip/insert fallbacks.
    def("PS3_VFS_ROOT", (F + "/game").c_str());
    def("PS3_USRDIR_BASE", (F + "/game/PS3_GAME").c_str());
    // The HDD1 cache goes before every run (a killed run leaves truncated files).
    for (const char* k : {"PS3_HDD0_ROOT", "PS3_HDD1_ROOT", "PS3_DEV_FLASH", "PS3_GAMEDATA_ROOT"}) {
        const char* d = getenv(k);
        if (!d || *d == '\x01') continue;
        if (!strcmp(k, "PS3_HDD1_ROOT")) rm_rf(std::string(d) + "/cache");
        mkdirs(d);
        open_up(d);
    }

    def("PS3_TITLE", "Ice Age 3: Dawn of the Dinosaurs (ps3recomp)");
    def("PS3_NO_SAIL", "1");          // cellSail movies: no FFmpeg in this build yet
    def("PS3_VERBOSE", "0");
    def("PS3_NET_ONLINE", "0");       // offline beta
    def("SPU_INTERP_UNLIFTED", "1");
    /* PS3 scheduling: a created thread with a higher priority (a lower
     * number) preempts its creator until it first blocks, so the creator
     * only runs after the new thread's init is done. The runtime emulates
     * that handshake only with PS3_PRIO_START=1 (wait_first_block,
     * sys_ppu_thread.c): without it the creator races ahead on the host's
     * threads and reads the mixer thread's globals before they are written.
     * Round-3 device log (this game): the main thread called
     * cellAudioSetNotifyEventQueue with r3=0 -- the pre-publish value of the
     * key the mixer thread (prio 99) publishes from its entry -- the audio
     * mixer then notified nothing (0 wakeups, round 2: 16707) and the game
     * skipped its whole SPURS audio setup (0 CreateTaskset vs 15): total
     * silence. The same log shows the flip directly: the mixer thread's
     * queue_create landed after the creator's GetPortConfig in round 3 and
     * before it in round 2 -- a scheduling race, not a guest code change. */
    def("PS3_PRIO_START", "1");
    // The Vulkan renderer: guest programs, a full-screen window, shader cache.
    def("PS3RECOMP_VK_GUEST_PROGRAMS", "1");
    def("PS3RECOMP_VK_WINDOW", "1");
    def("PS3RECOMP_VK_FULLSCREEN", "1");
    def("PS3RECOMP_SPIRV_CACHE", (F + "/cache/spirv").c_str());
    if (getenv("PS3RECOMP_SPIRV_CACHE")) mkdirs(getenv("PS3RECOMP_SPIRV_CACHE"));
    // g13: the phone's one-second hitches (and the audio freezing under them)
    // were Vulkan pipeline compiles -- frame 4119 spent 1052 ms, draws waited
    // 310-350 ms each for their shaders, and the game's threads piled up on
    // guest mutexes behind the walker. The fork already has the cure: it
    // records every pipeline the title shows into <GUEST_DIR>/guest_
    // pipelines.txt, and RSX_GUEST_PREWARM=<dir> rebuilds that whole list
    // through 6 async workers while the game boots, so gameplay draws hit a
    // ready pipeline. Until now neither env existed on Android, so the list
    // was never written (and prewarm had nothing to read). First session
    // records it; from the second session on, boot prewarms. The driver's
    // own VkPipelineCache file (vkpipelines.bin, PS3RECOMP_SPIRV_CACHE) makes
    // even the fresh compiles of repeat runs several times cheaper.
    def("PS3RECOMP_GUEST_DIR", (F + "/cache/guest").c_str());
    if (getenv("PS3RECOMP_GUEST_DIR")) mkdirs(getenv("PS3RECOMP_GUEST_DIR"));
    def("RSX_GUEST_PREWARM", (F + "/cache/guest").c_str());
    // Per-second [RSX FPS] lines in last_run_err.txt (device QA asked for the
    // FPS counter; the overlay also shows one, this backs it in the log).
    def("PS3RECOMP_VK_FPS", "1");
    /* D67: the bug only reproduces on this phone and the log is the only evidence that
     * reaches us (CI artifacts sit on blob hosts this workspace cannot read), so the
     * shipping build carries the probes instead of asking the user to edit a file.
     * Both knobs already exist in the runtime:
     *   PS3_POLLTOP=<seconds>  runtime/syscalls/sys_timer.c histograms EVERY usleep
     *        caller with its guest lr and tid. The run-125 device log showed tid=1 main
     *        busy-polling sys_timer_usleep at site 008D8280 (lr=0x008D82B8) 274 calls/s
     *        at 141 us -- the same site err-12 already had at 645/s -- so the title is
     *        not parked, it is waiting for an answer that never comes, and this names
     *        every such wait for the whole session.
     *   GCM_PUMP_DBG=1         cellGcmSys.c prints one [gcm-pump] line per 20k handler
     *        deliveries (bounded, negligible): vblank/flip delivery beside the [flip]
     *        heartbeat's get/put, which is the pair that shows the FIFO advancing while
     *        nothing is drawn.
     * PS3_WAIT_OBJ=<lr-hex> would additionally name the OBJECT the wait polls, but the
     * fork's dump dereferences r28..r31 with only a LOWER bound (a value past the 4 GB
     * guest window faults the run it is instrumenting), so it stays opt-in: put it in
     * files/contrast.ini to try it. def() is setenv(overwrite=0) and apply_ini runs
     * first, so any key here can be changed or switched off from the ini, no rebuild. */
    def("PS3_POLLTOP", "6");
    def("GCM_PUMP_DBG", "1");
    // Performance defaults for the phone build; iceage3.ini (the launcher's
    // fields) overrides each. RSX_SCALE 0.75 renders at 960x540 and the
    // present upscales -- the same GPU-fill lever the other recomp ports'
    // docs lead with (dod3: 0.5..8; DeS reached its target at 1.0 on faster
    // GPUs). A Mali-class phone is fill-bound at full 720p. RSX_ANISO 2: the
    // engine's unset default is 16x, which costs real texture bandwidth on
    // these GPUs; the console's own filtering was trilinear (dod3's "1").
    def("RSX_SCALE", "0.5");            // GPU-proven: 6 ms/frame at 640x360 vs 28 ms at 960x540, 70 ms at 1080
    def("PS3_AUDIO_BUF_MS", "160");     // the mixer queue in ms (the SDL path honours it since the
                                        // audio overlay): 43 ms ran dry on every >43 ms guest hitch
                                        // -- the frozen, crackling sound. ini/panel may override.
    def("RSX_ANISO", "2");
    // Round-4 diagnosis: the fork's per-frame breakdown for every frame over
    // 34 ms -- walker's GPU wait, texture uploads (create/decode/stage),
    // vertex conversions, pipelines built and their milliseconds, draws and
    // their milliseconds, pipeline states. The device log then names the
    // bottleneck instead of a guess. RSX_HITCH_LOG=0 turns the lines off.
    def("RSX_HITCH_LOG", "34");
    // Round-5 diagnosis: the engine's own per-60-frame split -- encode,
    // submit, fence wait/join, the encoder thread, GPU timestamps, and the
    // counted Vulkan calls. Costs one atomic add per Vulkan call; the next
    // device log names where the frame actually goes. RSX_VK_STATS=0 off.
    def("RSX_VK_STATS", "60");   // "[vk-stats] a frame: ..." in last_run_err.txt
    // Round-6 diagnosis: vk-stats put the whole Vulkan path at 1-7 ms of a
    // 57 ms frame -- the rest is guest-side. The fork's wait profiler names
    // it: time inside lv2 syscalls and HLE calls per thread, call and guest
    // call site every 5 s; =2 also prints the most frequent calls. PPU_
    // WAITPROF=0 turns it off.
    def("PPU_WAITPROF", "2");
    /* D25: a guest-stack dump every 20000th HLE call per thread. A stall is a
     * thread that quietly stops advancing -- its LAST dump names the guest
     * frame it froze in (the Contrast stall froze in the flip pump's wait and
     * the join that waits for it). */
    def("HLE_BT_EVERY", "20000");
    /* D26: the flip chain's own counters. GCM_FLIPCOUNT logs every flip word
     * the FIFO walker decodes; FLIP_DBG logs the title's flip-status polls
     * (both bounded). Together with the "[flip] hb" heartbeat they answer
     * which link of request -> execute -> complete -> handler broke. */
    def("GCM_FLIPCOUNT", "1");
    def("FLIP_DBG", "1");
    // Landscape only.
    SDL_SetHint(SDL_HINT_ORIENTATIONS, "LandscapeLeft LandscapeRight");

    cellPad_set_host_input(touch_host_input, nullptr);
    fprintf(stderr, "[android] files %s\n", F.c_str());
    pthread_t th;
    if (pthread_create(&th, nullptr, rss_thread, nullptr) == 0) pthread_detach(th);

    char arg0[] = "IceAge3Recomp";
    std::string a1 = eboot;
    char* argv2[] = {arg0, a1.data(), nullptr};
    /* The wait profiler's printer: gatherers exist in the runtime, the
     * clock lives here. The thread checks PPU_WAITPROF each tick. */
    { pthread_t t;
      if (pthread_create(&t, nullptr, waitprof_timer, nullptr) == 0)
          pthread_detach(t);
      else fprintf(stderr, "[android] waitprof timer did not start\n"); }

    const int rc = game_main(2, argv2);

    long hwm, rss;
    rss_kb(&hwm, &rss);
    fprintf(stderr, "[mem] at exit: VmHWM %ld MB, VmRSS %ld MB\n", hwm / 1024, rss / 1024);
    LOGI("game exited with %d (VmHWM %ld MB)", rc, hwm / 1024);
    /* The game is done; the runtime's detached helpers (the stdio flusher,
     * the rss reporter) keep running, and the static teardown then destroys
     * mutexes they still lock -- Android's FORTIFY aborts on that ("pthread_
     * mutex_lock called on a destroyed mutex", round-5 log) after the game
     * already finished. Flush the logs and leave without the destructors. */
    fflush(nullptr);
    _exit(rc);
}
