/* D22: host-app hooks the runtime's Android merge links against.
 *
 * soyjxck/ps3recomp's Android merges (PR #9-#12) let a title load a custom
 * Adreno Vulkan driver through libadrenotools and scale with SGSR2. Both are
 * driven through four symbols the GAME's platform layer defines -- in
 * Drakengard 3's tree (rsx_vulkan_encode.inc names them
 * src/os/linux/setup_linux.cpp and src/os/android/gpu_drivers.cpp). The
 * reference is unconditional, so the port must define them even though it
 * wants neither feature.
 *
 * Contrast's answers: no custom driver (the loader guard in
 * eng_load_custom_vulkan() bails at the empty folders and falls back to the
 * system's Vulkan loader), no SGSR2 (rsx_upscale_mode() keeps the ordinary
 * upscale path). android_main.cpp registers the app's folders through
 * ia3_host_glue_set_dirs() so a future RSX_VULKAN_DRIVER package has a real
 * data dir to live in.
 */
#include <stddef.h>

static const char* s_data_dir = NULL;
static const char* s_native_lib_dir = NULL;

void ia3_host_glue_set_dirs(const char* data_dir, const char* native_lib_dir)
{
    s_data_dir = data_dir;
    s_native_lib_dir = native_lib_dir;
}

const char* dod3_linux_data_dir(void) { return s_data_dir; }
const char* dod3_android_native_lib_dir(void) { return s_native_lib_dir; }
int dod3_android_sgsr2_supported(void) { return 0; }

/* Only reachable when both folders above are set; answering NULL keeps the
 * promise that a bad driver package never stops the title. */
void* adrenotools_open_libvulkan(int dlopenFlags, int featureFlags,
                                 const char* tmpLibDir, const char* hookLibDir,
                                 const char* customDriverDir,
                                 const char* customDriverName,
                                 const char* fileRedirectDir,
                                 void** userMappingHandle)
{
    (void)dlopenFlags; (void)featureFlags; (void)tmpLibDir; (void)hookLibDir;
    (void)customDriverDir; (void)customDriverName; (void)fileRedirectDir;
    (void)userMappingHandle;
    return NULL;
}
