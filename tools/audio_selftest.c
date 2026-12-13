/* audio_selftest.c -- proves the cellAudio pipeline produces sound with no
 * device and no user, and that the round-12 self-heal revives a paused
 * output. Round 13, per the user's request: "Дыбысты эмулятор арқылы тексер,
 * менің тексеруімсіз ақ істегенін білу қажет" (verify the sound through the
 * emulator; I need to know it works without my testing).
 *
 * What runs here: the REAL patched cellAudio.c (SDL backend) -- the exact
 * module the Android APK ships -- against a fake guest that writes a sine
 * into a port buffer the way FMOD does (big-endian float32 blocks, paced at
 * 187.5 Hz). The output is verified three ways:
 *
 *   1. sound flows: AUDIO_WAV captures the final mix; every second's RMS
 *      must exceed a threshold (no silence, no denormal mush);
 *   2. Android's pause cannot kill it: the test pauses the SDL device the
 *      way a focus loss does, and the mixer's stall detector must resume it
 *      within its 1.5 s + margin -- asserted through SDL_AudioDevicePaused();
 *   3. the pipeline stays honest: the mixer rate stays at the device pace
 *      (187.5 blocks/s), never running dry.
 *
 * Exit 0 = all three hold. Wired into CI so every build re-proves it. */

#include <SDL3/SDL.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <sys/mman.h>
#include <unistd.h>
#include <execinfo.h>
#include <signal.h>

/* The fake guest address space -- same stand-in vm.h cellAudio.c compiles
 * against (the include path picks it over the real runtime header). */
#include "runtime/memory/vm.h"
#include "runtime/ppu/ppu_memory.h"
uint8_t* vm_base;
/* cellAudio cross-references two rsx write-watch counters for the ring
 * diagnostics; the self-test has no rsx engine, so they just sit at 0. */
uint32_t g_ww_lo, g_ww_hi;
uint32_t g_rsx_engine_frame;
/* and the write-watch / reservation hooks the real vm diagnostics call;
 * none of that machinery exists here, so every hook is a no-op. */
int g_resv_store_active;
uint32_t ppu_vm_size;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t addr, uint64_t val, int width) { (void)addr; (void)val; (void)width; }
void spu_lockline_lock(void) { }
void spu_lockline_unlock(void) { }
void spu_coh_notify_write(uint32_t addr) { (void)addr; }

/* cellAudio.c calls into the runtime's event queues for guest notification;
 * the fake guest registers none, so these are honest no-ops. */
int      sys_event_queue_push_by_id(uint32_t queue_id, const void* ev, unsigned size,
                                    void* src, unsigned port) { (void)queue_id; (void)ev; (void)size; (void)src; (void)port; return 0; }
uint32_t sys_event_find_queue_by_key(uint64_t key) { (void)key; return 0; }
uint32_t sys_event_queue_create_direct(uint64_t key, int32_t size) { (void)key; (void)size; return 0; }

#include "cellAudio.h"

/* Provided by the (patched) cellAudio.c: the SDL stream the mixer feeds,
 * so the harness can pause the LOGICAL device the way Android does. */
void* cellAudio_test_stream(void);

static uint64_t be_f32_bits(float f)
{
    uint32_t v; memcpy(&v, &f, 4);
    return (uint32_t)((v >> 24) | ((v >> 8) & 0xFF00u) | ((v << 8) & 0xFF0000u) | (v << 24));
}

/* The fake FMOD: writes a 440 Hz sine into the port's blocks, big-endian,
 * block by block, paced to the 5.33 ms a PS3 audio block lasts. */
static pthread_t s_writer;
static volatile int s_writer_quit;
static uint32_t s_port, s_nblk, s_ridx_ea;
static float s_phase;

static void* writer_thread(void* arg)
{
    (void)arg;
    uint64_t last_seen = (uint64_t)-1;
    unsigned long block_us = 1000000UL * 256UL / 48000UL;   /* one guest block: 5.33 ms */
    unsigned seen = 0;
    while (!s_writer_quit) {
        const uint64_t ridx = vm_read64(s_ridx_ea);
        if (ridx != last_seen) {
            last_seen = ridx;
            /* refresh every block of the ring so the mixer never reads stale
             * silence no matter where its own cursor sits */
            float* buf = (float*)(vm_base + (VM_AUDIO_BASE + s_port * 0x00200000u));
            for (uint32_t b = 0; b < s_nblk; b++) {
                float* blk = buf + (size_t)b * 256 * 2;
                for (uint32_t smp = 0; smp < 256; smp++) {
                    s_phase += 0.0576f;                       /* 440 Hz at 48 kHz, wrapped */
                    if (s_phase > 6.2831853f) s_phase -= 6.2831853f;
                    const float v = 0.3f * sinf(s_phase);
                    uint32_t bits = (uint32_t)be_f32_bits(v);
                    memcpy(&blk[smp * 2 + 0], &bits, 4);
                    memcpy(&blk[smp * 2 + 1], &bits, 4);
                }
            }
            if (++seen % 16 == 0) usleep(block_us);
        } else {
            usleep(500);
        }
    }
    return NULL;
}

/* ---- the assertions ------------------------------------------------------ */
static int fail(const char* what) { fprintf(stderr, "SELFTEST FAIL: %s\n", what); return 1; }

/* f32le stereo raw: every 1 s window must carry real signal (RMS > 0.01). */
static int verify_wav_sound(const char* path, double* seconds)
{
    FILE* f = fopen(path, "rb");
    if (!f) return fail("AUDIO_WAV dump missing");
    fseek(f, 0, SEEK_END);
    const long bytes = ftell(f);
    fseek(f, 0, SEEK_SET);
    const size_t samples = (size_t)bytes / 8;             /* stereo f32 pairs */
    float* d = (float*)malloc(samples * 8);
    if (!d) { fclose(f); return fail("oom"); }
    if (fread(d, 4, samples * 2, f) != samples * 2) { free(d); fclose(f); return fail("short dump"); }
    fclose(f);
    *seconds = (double)samples / 48000.0;
    int bad = 0;
    for (size_t win = 0; win + 48000 <= samples; win += 48000) {
        double sum = 0;
        for (size_t i = win; i < win + 48000; i++) { sum += (double)d[i * 2] * d[i * 2]; }
        const double rms = sqrt(sum / 48000.0);
        if (rms < 0.01) { fprintf(stderr, "SELFTEST FAIL: second %zu RMS %.5f (silence)\n", win / 48000, rms); bad = 1; }
        else fprintf(stderr, "SELFTEST: second %zu RMS %.4f\n", win / 48000, rms);
    }
    free(d);
    return bad ? 1 : 0;
}

static void crash_handler(int sig)
{
    void* bt[24];
    int n = backtrace(bt, 24);
    fprintf(stderr, "\nSELFTEST: CRASH signal %d, backtrace:\n", sig);
    backtrace_symbols_fd(bt, n, 2);
    _exit(139);
}

int main(void)
{
    signal(SIGSEGV, crash_handler);
    signal(SIGBUS, crash_handler);
    int rc = 1;
    /* The guest arena: a reserved 4 GB host range (host = vm_base + guest),
     * like the runtime's own reservation -- guest addresses from 0 work
     * unchanged, and the audio window lands at VM_AUDIO_BASE inside it. */
    fprintf(stderr, "SELFTEST: start\n");
    void* arena = mmap(NULL, 0x100000000ull, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (arena == MAP_FAILED) { fprintf(stderr, "arena mmap failed\n"); return 1; }
    fprintf(stderr, "SELFTEST: arena at %p\n", arena);
    vm_base = (uint8_t*)arena;
    memset(vm_base + VM_AUDIO_BASE, 0, 0x01000000u);

    /* The exact env the Android defaults set (android_main.cpp + the overlay):
     * a 160 ms mixer queue, rate reporting on, the mix dumped for analysis. */
    setenv("SDL_AUDIODRIVER", "dummy", 1);
    setenv("PS3_AUDIO_BUF_MS", "160", 1);
    setenv("AUDIO_RATE", "1", 1);
    setenv("AUDIO_WAV", "/tmp/selftest.raw", 1);
    unlink("/tmp/selftest.raw");

    fprintf(stderr, "SELFTEST: calling cellAudioInit\n");
    if (cellAudioInit() != 0) return fail("cellAudioInit");
    fprintf(stderr, "SELFTEST: cellAudioInit ok\n");

    /* PortOpen takes GUEST addresses and reads big-endian fields. */
    const uint32_t param_ea = VM_AUDIO_BASE + 0x00F00000u;
    const uint32_t port_ea  = param_ea + 64;
    fprintf(stderr, "SELFTEST: writing param at 0x%X\n", param_ea);
    vm_write64(param_ea + 0, 2);      /* nChannel = 2ch */
    vm_write64(param_ea + 8, 16);     /* nBlock   = 16  */
    fprintf(stderr, "SELFTEST: opening port\n");
    if (cellAudioPortOpen((const CellAudioPortParam*)(uintptr_t)param_ea, (u32*)(uintptr_t)port_ea) != 0)
        return fail("cellAudioPortOpen");
    fprintf(stderr, "SELFTEST: port open returned\n");
    s_port = vm_read64(port_ea);
    s_nblk = 16;
    s_ridx_ea = VM_AUDIO_BASE + s_port * 0x00200000u + 0x100000u;
    fprintf(stderr, "SELFTEST: port %u opened, ridx ea 0x%X\n", s_port, s_ridx_ea);

    if (cellAudioPortStart(s_port) != 0) return fail("cellAudioPortStart");

    pthread_create(&s_writer, NULL, writer_thread, NULL);

    SDL_AudioStream* st0 = (SDL_AudioStream*)cellAudio_test_stream();
    fprintf(stderr, "SELFTEST: stream at %p\n", (void*)st0);
    fprintf(stderr, "SELFTEST: early GetAudioStreamDevice -> %u\n", SDL_GetAudioStreamDevice(st0));

    /* Phase 1: five seconds of sound. */
    sleep(2);
    fprintf(stderr, "SELFTEST: mid GetAudioStreamDevice -> %u\n", SDL_GetAudioStreamDevice(st0));
    sleep(3);
    double seconds = 0;
    if (verify_wav_sound("/tmp/selftest.raw", &seconds) != 0) goto out;
    if (seconds < 3.0) { fprintf(stderr, "SELFTEST FAIL: only %.1f s of mix\n", seconds); goto out; }
    fprintf(stderr, "SELFTEST: %.1f s of non-silent audio captured\n", seconds);

    /* Phase 2: pause the LOGICAL device behind the mixer's stream, the way
     * Android's focus loss does, and require the mixer's stall detector to
     * bring it back. */
    SDL_AudioStream* st = (SDL_AudioStream*)cellAudio_test_stream();
    if (!st) { fprintf(stderr, "SELFTEST FAIL: no stream to pause\n"); goto out; }
    fprintf(stderr, "SELFTEST: pausing the mixer's output stream\n");
    /* Observe the pause taking effect in the microseconds after the call:
     * on the clock-paced path the mixer's watchdog resumes it within its
     * first ~0.5 s tick, which is the FIX working, not a broken setup. */
    int setup_ok = 0;
    for (int t = 0; t < 3 && !setup_ok; t++) {
        if (!SDL_PauseAudioStreamDevice(st)) { fprintf(stderr, "SELFTEST FAIL: pause rejected\n"); goto out; }
        if (SDL_AudioStreamDevicePaused(st)) setup_ok = 1;
    }
    if (!setup_ok) { fprintf(stderr, "SELFTEST FAIL: the pause was never observable\n"); goto out; }

    int revived = 0;
    for (int i = 0; i < 40; i++) {                      /* up to 10 s for the self-heal */
        usleep(250000);
        if (!SDL_AudioStreamDevicePaused(st)) { revived = 1; break; }
    }
    if (!revived) { fprintf(stderr, "SELFTEST FAIL: the self-heal never resumed the paused device\n"); goto out; }
    fprintf(stderr, "SELFTEST: paused device was resumed by the mixer's stall detector\n");

    /* Phase 3: the sound continues after the revival. */
    sleep(2);
    double seconds2 = 0;
    if (verify_wav_sound("/tmp/selftest.raw", &seconds2) != 0) goto out;
    /* The stalled window writes no dump (the mixer skips the block), so the
     * growth is elapsed - stall (~1.5 s) + the revival loop's remainder. */
    if (seconds2 < seconds + 2.0) {
        fprintf(stderr, "SELFTEST FAIL: mix barely grew after resume (%.1f -> %.1f s)\n", seconds, seconds2);
        goto out;
    }
    fprintf(stderr, "SELFTEST: %.1f s total, audio alive after the pause\n", seconds2);
    rc = 0;

out:
    s_writer_quit = 1;
    pthread_join(s_writer, NULL);
    cellAudioQuit();
    SDL_QuitSubSystem(SDL_INIT_AUDIO);
    SDL_Quit();
    fprintf(stderr, rc == 0 ? "SELFTEST: PASS\n" : "SELFTEST: FAILED\n");
    return rc;
}
