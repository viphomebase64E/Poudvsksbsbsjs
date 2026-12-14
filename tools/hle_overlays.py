"""Verified, fail-closed overlays for the pinned ps3recomp HLE runtime.

The toolkit is checked out at a fixed commit by the Recomp workflow, rather
than vendored here.  Keep each source edit content-addressed and refuse to
apply it to an unreviewed upstream revision.  The Stage 2 inventory may count
an overlay NID only after its guest-facing fixture and generated registration
have both been verified.
"""
from __future__ import annotations

import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class HleOverlayError(RuntimeError):
    """An overlay did not match its pinned source or failed verification."""


@dataclass(frozen=True)
class FileOverlay:
    """One exact source transformation, guarded by pre- and post-image hashes.

    ``content`` marks a new-file overlay: the file must not exist yet (or must
    already sit at its hashed content) and is created verbatim instead of
    being patched.
    """

    path: str
    base_sha256: str = ""
    patched_sha256: str = ""
    replacements: tuple[tuple[str, str], ...] = ()
    content: str | None = None
    # False for overlays whose host build needs headers no toolchain-free
    # runner has (e.g. cellPad.c includes SDL2): the patched-sha check still
    # guards them, and the real compile gate is the Android build itself.
    compile: bool = True


PAMF_NID = "28B4E2C1"
PAMF_SYMBOL = "cellPamfReaderSetStreamWithTypeAndIndex"

_PAMF_ERROR_BLOCK_OLD = """#define CELL_PAMF_ERROR_INVALID_ARG          0x80610301
#define CELL_PAMF_ERROR_INVALID_HEADER       0x80610302
#define CELL_PAMF_ERROR_STREAM_NOT_FOUND     0x80610303
#define CELL_PAMF_ERROR_EP_NOT_FOUND         0x80610304
#define CELL_PAMF_ERROR_NOT_AVAILABLE        0x80610305"""
_PAMF_ERROR_BLOCK_NEW = """#define CELL_PAMF_ERROR_STREAM_NOT_FOUND     0x80610501
#define CELL_PAMF_ERROR_INVALID_PAMF         0x80610502
#define CELL_PAMF_ERROR_INVALID_HEADER       CELL_PAMF_ERROR_INVALID_PAMF /* local compatibility name */
#define CELL_PAMF_ERROR_INVALID_ARG          0x80610503
#define CELL_PAMF_ERROR_EP_NOT_FOUND         0x80610507
#define CELL_PAMF_ERROR_NOT_AVAILABLE        0x80610508"""

_PAMF_PROTOTYPE_OLD = (
    "s32 cellPamfReaderSetStreamWithTypeAndChannel(CellPamfReader* reader, "
    "u8 streamType, u32 channel);"
)
_PAMF_PROTOTYPE_NEW = _PAMF_PROTOTYPE_OLD + (
    "\ns32 cellPamfReaderSetStreamWithTypeAndIndex(CellPamfReader* reader, "
    "u8 streamType, u8 streamIndex);"
)

_PAMF_FUNCTION_ANCHOR = (
    "s32 cellPamfReaderSetStreamWithTypeAndChannel(CellPamfReader* reader, "
    "u8 streamType, u32 channel)\n{"
)
_PAMF_FUNCTION_INSERT = """/* Select the zero-based stream of the requested SDK type. The index is
 * relative to streams of that type, while currentStream remains absolute. */
s32 cellPamfReaderSetStreamWithTypeAndIndex(CellPamfReader* reader, u8 streamType, u8 streamIndex)
{
    reader = pamf_get(reader);
    if (!reader)
        return (s32)CELL_PAMF_ERROR_INVALID_ARG;

    if (streamIndex >= reader->numStreams)
        return (s32)CELL_PAMF_ERROR_INVALID_ARG;

    u32 found = 0;
    for (u32 i = 0; i < reader->numStreams; i++) {
        if (get_stream_sdk_type(reader, i) != (s32)streamType)
            continue;
        if (found++ != streamIndex)
            continue;
        reader->currentStream = (u8)i;
        return CELL_OK;
    }
    return (s32)CELL_PAMF_ERROR_STREAM_NOT_FOUND;
}

""" + _PAMF_FUNCTION_ANCHOR

HLE_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/codec/cellPamf.h",
        base_sha256="afb0ef97e1af921dcd3a5e6978ef32b56f8c665bd613783c8441f4a23ae9e51c",
        patched_sha256="11c9d634b9cd989984d872448d8757a7c29d7b294cff8bb3aa908da318c20e84",
        replacements=(
            (_PAMF_ERROR_BLOCK_OLD, _PAMF_ERROR_BLOCK_NEW),
            (_PAMF_PROTOTYPE_OLD, _PAMF_PROTOTYPE_NEW),
        ),
    ),
    FileOverlay(
        path="libs/codec/cellPamf.c",
        base_sha256="f06b2b7c27324be6b8513bd90fb5cebc328079f626a58058857d106bc0c17261",
        patched_sha256="2d4f19fbc581b995fb9e0950ed3ca820de02a255d29698070672cd8952bf93f4",
        replacements=((_PAMF_FUNCTION_ANCHOR, _PAMF_FUNCTION_INSERT),),
    ),
)

# ---------------------------------------------------------------------------
# cellL10n verified overlay (firmware ABI; RPCS3 Modules/cellL10n @6868dfc2).
#
# The pinned ps3recomp cellL10n.c was never guest-callable: its handlers took
# host pointers, used invented L10N_* codepage numbering, wrong error codes
# (0x8061xxxx instead of the L10nResult enum), and gen_hle_nids.py's
# registration scan only matches cell/sys/sce-prefixed names, so none of the
# firmware cellL10n symbols were ever registered.  The game imports exactly
# three cellL10n symbols (all three are unresolved in Recomp runs):
#   UCS2stoUTF8s (2AD091C6), l10n_convert_str (A298CAD2),
#   l10n_get_converter (CC1633CC).
# The overlay re-implements them with the firmware contract (packed converter
# id, L10nResult codes, in/out length pointers) against guest EAs through the
# eight-GPR adapter, and widens the registration scan to exactly these three
# names - other pinned cellL10n handlers keep host-pointer ABIs and must not
# be registered until they are verified the same way.
# ---------------------------------------------------------------------------

L10N_UCS2STOUTF8S_NID = "2AD091C6"
L10N_CONVERT_STR_NID = "A298CAD2"
L10N_GET_CONVERTER_NID = "CC1633CC"
L10N_UCS2STOUTF8S = "UCS2stoUTF8s"
L10N_CONVERT_STR = "l10n_convert_str"
L10N_GET_CONVERTER = "l10n_get_converter"

_L10N_HEADER_PROTOTYPE_STR_OLD = """s32 l10n_convert_str(s32 src_code, const void* src, u32* src_len,
                     s32 dst_code, void* dst, u32* dst_len);"""
_L10N_HEADER_PROTOTYPE_STR_NEW = """s32 l10n_convert_str(s32 cd, const void* src, u32* src_len,
                     void* dst, u32* dst_len);"""
_L10N_HEADER_PROTOTYPE_UCS2_OLD = """s32 UCS2toUTF8(const u16* ucs2, u32 ucs2_len,
               u8* utf8, u32* utf8_len);"""
_L10N_HEADER_PROTOTYPE_UCS2_NEW = _L10N_HEADER_PROTOTYPE_UCS2_OLD + """
s32 UCS2stoUTF8s(const u16* src, u32* src_len,
                 u8* dst, u32* dst_len);"""

_L10N_GET_CONVERTER_OLD = """s32 l10n_get_converter(u32 src_encoding, u32 dst_encoding)
{
    /* We support UTF-family conversions natively */
    if (src_encoding <= L10N_UCS2 && dst_encoding <= L10N_UCS2)
        return CELL_OK;

    /* ASCII <-> UTF-8 is trivial */
    if ((src_encoding == L10N_ASCII && dst_encoding == L10N_UTF8) ||
        (src_encoding == L10N_UTF8 && dst_encoding == L10N_ASCII))
        return CELL_OK;

    /* ISO-8859-1 <-> UTF conversions */
    if (src_encoding == L10N_ISO_8859_1 && dst_encoding <= L10N_UCS2)
        return CELL_OK;
    if (src_encoding <= L10N_UCS2 && dst_encoding == L10N_ISO_8859_1)
        return CELL_OK;

    printf("[cellL10n] get_converter: unsupported %u -> %u\\n",
           src_encoding, dst_encoding);
    return (s32)CELL_L10N_ERROR_NOT_SUPPORTED;
}"""

_L10N_FW_BLOCK_NEW = """/* ---------------------------------------------------------------------------
 * Firmware-ABI converter interface (verified overlay; DECISIONS.md D9).
 *
 * Firmware cellL10n (RPCS3 Modules/cellL10n @6868dfc2):
 *  - l10n_get_converter(src, dst) returns the packed converter id
 *    (src << 16) | dst with no validation;
 *  - l10n_convert_str(cd, src, src_len, dst, dst_len) unpacks cd the same
 *    way, converts between firmware CodePages, reports bytes written (or
 *    required when dst is NULL) through *dst_len, leaves *src_len untouched,
 *    and returns the L10nResult enum (ConversionOK=0, SRCIllegal=1,
 *    DSTExhausted=2, ConverterUnknown=3);
 *  - UCS2stoUTF8s(src, src_len, dst, dst_len) converts *src_len UCS-2 units
 *    into UTF-8; on success *dst_len = bytes written, on SRCIllegal or
 *    DSTExhausted *src_len holds the remaining unit count.
 *
 * Handlers receive guest EAs through the generic eight-GPR adapter and the
 * guest is big-endian, so every multi-byte access goes through the byte
 * helpers below instead of host pointer casts.
 */
#define L10N_RESULT_CONVERSION_OK     0
#define L10N_RESULT_SRC_ILLEGAL       1
#define L10N_RESULT_DST_EXHAUSTED     2
#define L10N_RESULT_CONVERTER_UNKNOWN 3

#define L10N_FW_UTF8            0u
#define L10N_FW_UTF16           1u
#define L10N_FW_UTF32           2u
#define L10N_FW_UCS2            3u
#define L10N_FW_UCS4            4u
#define L10N_FW_ISO_8859_1      5u

extern uint8_t* vm_base;

static u16 l10n_rd16(const u8* p) { return (u16)((p[0] << 8) | p[1]); }
static void l10n_wr16(u8* p, u16 v) { p[0] = (u8)(v >> 8); p[1] = (u8)v; }
static u32 l10n_rd32(const u8* p)
{
    return ((u32)p[0] << 24) | ((u32)p[1] << 16) | ((u32)p[2] << 8) | (u32)p[3];
}
static void l10n_wr32(u8* p, u32 v)
{
    p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v;
}

/* One UCS-2 unit to UTF-8, faithful to firmware UCS2toUTF8: surrogate halves
 * are illegal in UCS-2 and produce zero. */
static s32 l10n_ucs2_to_utf8(u16 ucs2, u8* out)
{
    if ((ucs2 & 0xF800u) == 0xD800u) return 0;
    if (ucs2 < 0x80u) { out[0] = (u8)ucs2; return 1; }
    if (ucs2 < 0x800u) {
        out[0] = (u8)(0xC0u | (ucs2 >> 6));
        out[1] = (u8)(0x80u | (ucs2 & 0x3Fu));
        return 2;
    }
    out[0] = (u8)(0xE0u | (ucs2 >> 12));
    out[1] = (u8)(0x80u | ((ucs2 >> 6) & 0x3Fu));
    out[2] = (u8)(0x80u | (ucs2 & 0x3Fu));
    return 3;
}

/* Decode one codepoint of a firmware codepage from a big-endian guest buffer.
 * Returns bytes consumed (0 = illegal sequence). */
static u32 l10n_fw_decode(u32 code, const u8* p, u32 avail, u32* cp)
{
    switch (code) {
    case L10N_FW_UTF8: {
        u8 b;
        if (avail == 0) return 0;
        b = p[0];
        if (b < 0x80u) { *cp = b; return 1; }
        if ((b & 0xE0u) == 0xC0u) {
            if (avail < 2 || (p[1] & 0xC0u) != 0x80u) return 0;
            *cp = ((u32)(b & 0x1Fu) << 6) | (p[1] & 0x3Fu);
            return 2;
        }
        if ((b & 0xF0u) == 0xE0u) {
            if (avail < 3 || (p[1] & 0xC0u) != 0x80u ||
                (p[2] & 0xC0u) != 0x80u) return 0;
            *cp = ((u32)(b & 0x0Fu) << 12) | ((u32)(p[1] & 0x3Fu) << 6) |
                  (p[2] & 0x3Fu);
            return 3;
        }
        if ((b & 0xF8u) == 0xF0u) {
            if (avail < 4 || (p[1] & 0xC0u) != 0x80u ||
                (p[2] & 0xC0u) != 0x80u || (p[3] & 0xC0u) != 0x80u) return 0;
            *cp = ((u32)(b & 0x07u) << 18) | ((u32)(p[1] & 0x3Fu) << 12) |
                  ((u32)(p[2] & 0x3Fu) << 6) | (p[3] & 0x3Fu);
            return 4;
        }
        return 0;
    }
    case L10N_FW_UTF16: {
        u16 w;
        if (avail < 2) return 0;
        w = l10n_rd16(p);
        if ((w & 0xFC00u) == 0xDC00u) return 0;             /* lone low surrogate */
        if ((w & 0xFC00u) != 0xD800u) { *cp = w; return 2; }
        if (avail < 4) return 0;
        {
            u16 lo = l10n_rd16(p + 2);
            if ((lo & 0xFC00u) != 0xDC00u) return 0;
            *cp = 0x10000u + (((u32)(w - 0xD800u) << 10) | (u32)(lo - 0xDC00u));
            return 4;
        }
    }
    case L10N_FW_UCS2: {
        u16 w;
        if (avail < 2) return 0;
        w = l10n_rd16(p);
        if ((w & 0xF800u) == 0xD800u) return 0;             /* UCS-2 has no surrogates */
        *cp = w;
        return 2;
    }
    case L10N_FW_UTF32:
    case L10N_FW_UCS4: {
        u32 v;
        if (avail < 4) return 0;
        v = l10n_rd32(p);
        if (v > 0x10FFFFu || (v >= 0xD800u && v <= 0xDFFFu)) return 0;
        *cp = v;
        return 4;
    }
    case L10N_FW_ISO_8859_1:
        if (avail < 1) return 0;
        *cp = p[0];
        return 1;
    default:
        return 0;
    }
}

/* Encode one codepoint into a firmware codepage (big-endian units).
 * Returns bytes produced (0 = codepoint not representable). */
static u32 l10n_fw_encode(u32 code, u32 cp, u8* out)
{
    switch (code) {
    case L10N_FW_UTF8:
        if (cp < 0x80u) { out[0] = (u8)cp; return 1; }
        if (cp < 0x800u) {
            out[0] = (u8)(0xC0u | (cp >> 6));
            out[1] = (u8)(0x80u | (cp & 0x3Fu));
            return 2;
        }
        if (cp < 0x10000u) {
            if ((cp & 0xF800u) == 0xD800u) return 0;
            out[0] = (u8)(0xE0u | (cp >> 12));
            out[1] = (u8)(0x80u | ((cp >> 6) & 0x3Fu));
            out[2] = (u8)(0x80u | (cp & 0x3Fu));
            return 3;
        }
        if (cp <= 0x10FFFFu) {
            out[0] = (u8)(0xF0u | (cp >> 18));
            out[1] = (u8)(0x80u | ((cp >> 12) & 0x3Fu));
            out[2] = (u8)(0x80u | ((cp >> 6) & 0x3Fu));
            out[3] = (u8)(0x80u | (cp & 0x3Fu));
            return 4;
        }
        return 0;
    case L10N_FW_UTF16:
        if (cp < 0x10000u) {
            if ((cp & 0xF800u) == 0xD800u) return 0;
            l10n_wr16(out, (u16)cp);
            return 2;
        }
        if (cp <= 0x10FFFFu) {
            u32 v = cp - 0x10000u;
            l10n_wr16(out, (u16)(0xD800u | (v >> 10)));
            l10n_wr16(out + 2, (u16)(0xDC00u | (v & 0x3FFu)));
            return 4;
        }
        return 0;
    case L10N_FW_UCS2:
        if (cp < 0x10000u && (cp & 0xF800u) != 0xD800u) {
            l10n_wr16(out, (u16)cp);
            return 2;
        }
        return 0;
    case L10N_FW_UTF32:
    case L10N_FW_UCS4:
        if (cp <= 0x10FFFFu) { l10n_wr32(out, cp); return 4; }
        return 0;
    case L10N_FW_ISO_8859_1:
        if (cp <= 0xFFu) { out[0] = (u8)cp; return 1; }
        return 0;
    default:
        return 0;
    }
}

/* iconv-style conversion between firmware codepages: converts the whole
 * source, reports bytes written (or required when dst is NULL), never
 * advances the source, and is unit-atomic on the destination. */
static s32 l10n_fw_convert(u32 src_code, const u8* src, u32 src_bytes,
                           u32 dst_code, u8* dst, u32 dst_cap, u32* out_written)
{
    u32 written = 0;
    u32 pos = 0;

    switch (src_code) {
    case L10N_FW_UTF8:
    case L10N_FW_UTF16:
    case L10N_FW_UTF32:
    case L10N_FW_UCS2:
    case L10N_FW_UCS4:
    case L10N_FW_ISO_8859_1:
        break;
    default:
        return L10N_RESULT_CONVERTER_UNKNOWN;
    }
    switch (dst_code) {
    case L10N_FW_UTF8:
    case L10N_FW_UTF16:
    case L10N_FW_UTF32:
    case L10N_FW_UCS2:
    case L10N_FW_UCS4:
    case L10N_FW_ISO_8859_1:
        break;
    default:
        return L10N_RESULT_CONVERTER_UNKNOWN;
    }
    if (!src && src_bytes)
        return L10N_RESULT_SRC_ILLEGAL;

    while (pos < src_bytes) {
        u32 cp = 0;
        u32 consumed = l10n_fw_decode(src_code, src + pos, src_bytes - pos, &cp);
        u8 enc[8];
        u32 produced;
        if (consumed == 0) {
            *out_written = written;
            return L10N_RESULT_SRC_ILLEGAL;
        }
        produced = l10n_fw_encode(dst_code, cp, enc);
        if (produced == 0) {
            *out_written = written;
            return L10N_RESULT_SRC_ILLEGAL;
        }
        if (dst) {
            if (dst_cap - written < produced) {
                *out_written = written;
                return L10N_RESULT_DST_EXHAUSTED;
            }
            memcpy(dst + written, enc, produced);
        }
        written += produced;
        pos += consumed;
    }
    *out_written = written;
    return L10N_RESULT_CONVERSION_OK;
}

s32 l10n_get_converter(u32 src_encoding, u32 dst_encoding)
{
    /* Firmware packs the two codepages into the converter id with no
     * validation (RPCS3 Modules/cellL10n @6868dfc2). */
    return (s32)((src_encoding << 16) | dst_encoding);
}

s32 UCS2stoUTF8s(const u16* src, u32* src_len, u8* dst, u32* dst_len)
{
    u32 src_len_ea = (u32)(uintptr_t)src_len;
    u32 dst_len_ea = (u32)(uintptr_t)dst_len;
    u32 src_ea = (u32)(uintptr_t)src;
    u32 dst_ea = (u32)(uintptr_t)dst;
    const u8* sb;
    u8* db;
    u32 len = 0, dst_pos = 0, src_pos;
    u32 src_units, dst_cap;
    u8 tmp[4];

    if (!vm_base || !src_len_ea || !dst_len_ea)
        return L10N_RESULT_CONVERTER_UNKNOWN;
    src_units = l10n_rd32(vm_base + src_len_ea);
    dst_cap = l10n_rd32(vm_base + dst_len_ea);
    if (src_units == 0u) {
        l10n_wr32(vm_base + dst_len_ea, 0);
        return L10N_RESULT_CONVERSION_OK;
    }
    if (!src_ea)
        return L10N_RESULT_SRC_ILLEGAL;
    sb = vm_base + src_ea;
    db = dst_ea ? vm_base + dst_ea : NULL;
    for (src_pos = 0; src_pos < src_units; src_pos++) {
        s32 utf8_size = l10n_ucs2_to_utf8(l10n_rd16(sb + 2u * src_pos), tmp);
        if (utf8_size == 0) {
            l10n_wr32(vm_base + src_len_ea, src_units - src_pos);
            l10n_wr32(vm_base + dst_len_ea, len);
            return L10N_RESULT_SRC_ILLEGAL;
        }
        len += (u32)utf8_size;
        if (db) {
            if (dst_cap < len) {
                l10n_wr32(vm_base + src_len_ea, src_units - src_pos);
                l10n_wr32(vm_base + dst_len_ea, len - (u32)utf8_size);
                return L10N_RESULT_DST_EXHAUSTED;
            }
            for (s32 i = 0; i < utf8_size; i++)
                db[dst_pos++] = tmp[i];
        }
    }
    l10n_wr32(vm_base + dst_len_ea, len);
    return L10N_RESULT_CONVERSION_OK;
}"""

_L10N_CONVERT_STR_OLD = """s32 l10n_convert_str(s32 src_code, const void* src, u32* src_len,
                     s32 dst_code, void* dst, u32* dst_len)
{
    if (!src || !src_len || !dst || !dst_len)
        return (s32)CELL_L10N_ERROR_INVALID_PARAM;

    u32 out_len = *dst_len;
    s32 rc = l10n_convert((u32)src_code, src, *src_len,
                          (u32)dst_code, dst, out_len, dst_len);
    return rc;
}"""

_L10N_CONVERT_STR_NEW = """s32 l10n_convert_str(s32 cd, const void* src, u32* src_len,
                     void* dst, u32* dst_len)
{
    u32 src_len_ea = (u32)(uintptr_t)src_len;
    u32 dst_len_ea = (u32)(uintptr_t)dst_len;
    u32 src_ea = (u32)(uintptr_t)src;
    u32 dst_ea = (u32)(uintptr_t)dst;
    u32 src_bytes, dst_cap, written = 0;
    s32 result;

    if (!vm_base || !src_len_ea || !dst_len_ea)
        return L10N_RESULT_CONVERTER_UNKNOWN;
    src_bytes = l10n_rd32(vm_base + src_len_ea);
    dst_cap = l10n_rd32(vm_base + dst_len_ea);
    if (!src_ea && src_bytes) {
        l10n_wr32(vm_base + dst_len_ea, 0);
        return L10N_RESULT_SRC_ILLEGAL;
    }
    result = l10n_fw_convert((u32)(cd >> 16), src_ea ? vm_base + src_ea : NULL,
                             src_bytes, cd & 0xFFFFu,
                             dst_ea ? vm_base + dst_ea : NULL,
                             dst_ea ? dst_cap : 0, &written);
    /* ConverterUnknown leaves *dst_len untouched, exactly like RPCS3's
     * _ConvertStr early return; the other results report bytes written. */
    if (result != L10N_RESULT_CONVERTER_UNKNOWN)
        l10n_wr32(vm_base + dst_len_ea, written);
    return result;
}"""

_L10N_NIDS_REGEXP_OLD = """    r"^(?!static)[A-Za-z_][\\w \\t\\*]*?\\b(_?(?:cell|sys|sce|_sys)\\w+)\\s*\\([^;]*?\\)\\s*\\{","""
_L10N_NIDS_REGEXP_NEW = """    r"^(?!static)[A-Za-z_][\\w \\t\\*]*?\\b(_?(?:cell|sys|sce|_sys)\\w+|l10n_convert_str|l10n_get_converter|UCS2stoUTF8s)\\s*\\([^;]*?\\)\\s*\\{","""

L10N_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/font/cellL10n.h",
        base_sha256="cb1c0a26c10f4cdb1375ea467d22023716760b0f2a4926332923fa07b40be65e",
        patched_sha256="e18145b4b97a8771d7eab1c22ebc8ceaaa87ac87097ede60fd5aaca8149b06f3",
        replacements=(
            (_L10N_HEADER_PROTOTYPE_STR_OLD, _L10N_HEADER_PROTOTYPE_STR_NEW),
            (_L10N_HEADER_PROTOTYPE_UCS2_OLD, _L10N_HEADER_PROTOTYPE_UCS2_NEW),
        ),
    ),
    FileOverlay(
        path="libs/font/cellL10n.c",
        base_sha256="d24948d079a7bef73acd467ec28f285a639588da9c755219e7d728bd6fb11edc",
        patched_sha256="686266223a09c9d78ee2dd5ce51ae6b402dec5f755f38581eea697417f5d11e6",
        replacements=(
            (_L10N_GET_CONVERTER_OLD, _L10N_FW_BLOCK_NEW),
            (_L10N_CONVERT_STR_OLD, _L10N_CONVERT_STR_NEW),
        ),
    ),
    FileOverlay(
        path="tools/gen_hle_nids.py",
        base_sha256="13bd9d45bc43de32205da72f87ae25748705983a6b5c89e2a0cd94414ddfa76a",
        patched_sha256="fdbfe541a58047830f6cc501cd815c4aff47df4df9b567ea14860af002cc6a36",
        replacements=((_L10N_NIDS_REGEXP_OLD, _L10N_NIDS_REGEXP_NEW),),
    ),
)


@dataclass(frozen=True)
class OverlaySpec:
    """One audited overlay: its guarded edits plus everything the runtime
    verifier needs to prove guest behavior and generated registration."""

    name: str
    overlays: tuple[FileOverlay, ...]
    fixture: str                    # workspace-relative guest-behavior fixture
    source_define: str              # -D name that hands the fixture its source
    source_path: str                # patched source the fixture #includes
    module: str                     # gen_hle_nids.py module (PRX library name)
    registrations: tuple[tuple[str, str], ...]  # audited (NID, symbol) pairs


# ---------------------------------------------------------------------------
# Pinned-lifter overlay: mcrfs record form.
#
# The pinned ppu_lifter.py matched the mcrfs mnemonic with an exact string
# comparison, so the record form "mcrfs." (rc=1) fell through to the TODO
# path -- the EBOOT contains two such words and the strict gate failed with
# TODO=2.  Matching on mn.rstrip(".") lifts both forms; the generic record
# append in _translate already copies FPSCR[FX FEX VX OX] into CR1 for
# op63/rc words, which is exactly the Book I mcrfs. semantics.
# ---------------------------------------------------------------------------

LIFTER_MCRFS_EMIT_OLD = """        if mn == "mcrfs" and raw is not None:"""
LIFTER_MCRFS_EMIT_NEW = """        if mn.rstrip(".") == "mcrfs" and raw is not None:"""

LIFTER_MCRFS_RAW = 0xFC000080          # canonical mcrfs bf=0, bfa=0
LIFTER_MCRFS_RECORD_RAW = 0xFC000081   # its rc=1 record form

LIFTER_MCRFS_RAW = 0xFC000080          # canonical mcrfs bf=0, bfa=0
LIFTER_MCRFS_RECORD_RAW = 0xFC000081   # its rc=1 record form

LIFTER_FALLTHROUGH_REGISTER_OLD = (
    "        if not _last_line_is_terminator(func.body_lines):\n"
    "            func.fallthrough_to = end\n"
)
LIFTER_FALLTHROUGH_REGISTER_NEW = (
    "        if not _last_line_is_terminator(func.body_lines):\n"
    "            func.fallthrough_to = end\n"
    "            # A main-function fallthrough whose continuation is not an emitted\n"
    "            # function start (an alignment/data gap after this function) used\n"
    "            # to reach emit time unresolved and halt the thread with a\n"
    '            # "missing continuation" marker.  Register it exactly like the\n'
    "            # capped-tail continuations do: generate_mid_function_entries then\n"
    "            # lifts a window-guarded, span-capped gap-resident func_<cont> for\n"
    "            # the fallthrough trampoline to land on.  Defined continuations are\n"
    "            # filtered from the pass (all_refs subtracts `defined`), so this\n"
    "            # only ever lifts a genuinely uncovered address.\n"
    "            self._register_continuation(func)\n"
)

LIFTER_FALLTHROUGH_REPAIR_OLD = (
    "        if _by_addr.get(_e) is None:\n"
    "            continue                      # gap holds no decodable code\n"
    "        _k = _bis.bisect_right(_starts, _e)\n"
    "        _nxt = _starts[_k] if _k < len(_starts) else None\n"
    "        if _nxt is None or _nxt <= _e:\n"
    "            continue\n"
    "        _fbmap[_e] = _nxt\n"
)
LIFTER_FALLTHROUGH_REPAIR_NEW = (
    "        _k = _bis.bisect_right(_starts, _e)\n"
    "        _nxt = _starts[_k] if _k < len(_starts) else None\n"
    "        if _nxt is not None and _nxt <= _e:\n"
    "            continue\n"
    "        if _nxt is None:\n"
    "            # Trailing bound: no function starts after the continuation. Cap\n"
    "            # the synthesized tail at the code window instead of skipping it:\n"
    "            # the emit fallback would otherwise halt the thread with a\n"
    '            # "missing continuation" marker on a function that really does\n'
    "            # fall off its bound (this title's mcrfs-pair helper). Guarded and\n"
    "            # span-capped like every other repair; a tail past the last\n"
    "            # function start runs to the code window edge, where the data-word\n"
    "            # classifier keeps rodata from becoming bogus instructions.\n"
    "            if args.code_end is None or _e >= args.code_end:\n"
    "                continue\n"
    "            _nxt = min(_e + _MAX_MID_TAIL, args.code_end)\n"
    "        _fbmap[_e] = _nxt\n"
)

LIFTER_FALLTHROUGH_EMIT_OLD = (
    '            if target:\n'
    '                lines.append(f"        {{ g_trampoline_fn = (void(*)(void*)){target}; return; }}")\n'
    "            else:\n"
    '                print(f"  WARNING: {func.name} has no continuation at "\n'
    '                      f"0x{func.fallthrough_to:08X}; emitting halt", flush=True)\n'
    '                lines.append(f"        /* missing continuation 0x{func.fallthrough_to:08X}: halt */ return;")\n'
)
LIFTER_FALLTHROUGH_EMIT_NEW = (
    '            if target:\n'
    '                lines.append(f"        {{ g_trampoline_fn = (void(*)(void*)){target}; return; }}")\n'
    "            elif getattr(self, \"code_hi\", None) is not None \\\n"
    "                    and func.fallthrough_to >= self.code_hi:\n"
    "                # Continuation at/after the code-window edge: nothing valid\n"
    "                # executes there, so halting is correct behavior -- not a\n"
    '                # "missing continuation" (reserved for an in-window address no\n'
    "                # function covers). Keeps repair-synthesized tails that run to\n"
    "                # the window edge from tripping the strict emit-time gate.\n"
    "                lines.append(\n"
    '                    f"        /* fallthrough past code window "\n'
    '                    f"0x{func.fallthrough_to:08X}: halt */ return;")\n'
    "            else:\n"
    '                print(f"  WARNING: {func.name} has no continuation at "\n'
    '                      f"0x{func.fallthrough_to:08X}; emitting halt", flush=True)\n'
    '                lines.append(f"        /* missing continuation 0x{func.fallthrough_to:08X}: halt */ return;")\n'
)

LIFTER_SPR_TB_OLD = (
    "            if spr_field is None:\n"
    '                return f"/* {mn} {insn.operands}: unsupported SPR -- no-op */;"\n'
)
LIFTER_SPR_TB_NEW = (
    "            # TBL/TBU (SPR 268/269) are the registers the mftb/mftbu aliases\n"
    "            # below read: the PowerPC architecture defines mftb as mfspr TBL\n"
    "            # and mftbu as mfspr TBU. The raw encodings therefore produce the\n"
    "            # same runtime clock reads the aliases emit (one global monotonic\n"
    "            # timebase; see the mftb comment further down). A WRITE to the\n"
    "            # time base is not a user-mode operation on the Cell PPU, so\n"
    "            # mtspr 268/269 stays unsupported and keeps failing the gate\n"
    "            # loudly instead of being silently dropped.\n"
    '            if s in ("TBL", "268"):\n'
    '                if mn == "mfspr":\n'
    '                    return f"ctx->gpr[{g}] = ppu_timebase_now();"\n'
    '                return f"/* {mn} {insn.operands}: unsupported SPR -- no-op */;"\n'
    '            if s in ("TBU", "269"):\n'
    '                if mn == "mfspr":\n'
    '                    return f"ctx->gpr[{g}] = (ppu_timebase_now() >> 32);"\n'
    '                return f"/* {mn} {insn.operands}: unsupported SPR -- no-op */;"\n'
    "            if spr_field is None:\n"
    '                return f"/* {mn} {insn.operands}: unsupported SPR -- no-op */;"\n'
)

LIFTER_FILE_OVERLAYS = (
    FileOverlay(
        path="tools/ppu_lifter.py",
        base_sha256="471c73de98e35df4255cdab7bd6a4bb7cab59c70164565d0453a6281f384947d",
        patched_sha256="771085b9cc6ecf787f1ef75c79e02d53f3bc3823bef75fb1b43cca579d1c4041",
        replacements=(
            (LIFTER_MCRFS_EMIT_OLD, LIFTER_MCRFS_EMIT_NEW),
            (LIFTER_FALLTHROUGH_REGISTER_OLD, LIFTER_FALLTHROUGH_REGISTER_NEW),
            (LIFTER_FALLTHROUGH_REPAIR_OLD, LIFTER_FALLTHROUGH_REPAIR_NEW),
            (LIFTER_FALLTHROUGH_EMIT_OLD, LIFTER_FALLTHROUGH_EMIT_NEW),
            (LIFTER_SPR_TB_OLD, LIFTER_SPR_TB_NEW),
        ),
    ),
)


# ---------------------------------------------------------------------------
# Android SDK overlays (Stage 3): none for the current toolkit pin.  The
# pinned toolkit is now the soyjxck fork of sp00nznet/ps3recomp
# (7c346c0a92ba33eaed138d50af35bc02c787aa61, 438 commits past e85647a3), which
# absorbed every fix these overlays carried: cellFiber builds for Android on
# the aarch64 fiber backend by default (no bionic ucontext), win32_compat
# applies affinity through the thread's kernel tid, cellAudio's stream model
# keeps the queue capped (audio_backend_room), and pad input crosses through
# the public cellPad_set_host_input hook (android_main.cpp registers the
# TouchControls state there -- no cellPad patch needed).  The overlay
# mechanism stays: a future bionic/toolkit gap re-introduces an entry here
# with its verified base->patched sha pair.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# cellFs (runtime/ppu/ppu_fs.cpp) verified overlay: the two silent CELL_OK
# placeholders in the fs registry become real host-backed implementations.
# cellFsRmdir mirrors cellFsUnlink's guest/host translation and errno mapping;
# cellFsUtime models the SDK CellFsUtimbuf (two big-endian s64 seconds) with
# host utime/_utime. Registered already by ppu_fs_register; this overlay fixes
# BEHAVIOR, and hle_runtime_inventory audits the registry afterwards.
# ---------------------------------------------------------------------------
FS_INCLUDE_OLD = (
    '#include "sdata_decrypt.h"   /* SDATA/EDAT (NPD) decryption for cellFsSdataOpen */\n'
)
FS_INCLUDE_NEW = (
    '#include "sdata_decrypt.h"   /* SDATA/EDAT (NPD) decryption for cellFsSdataOpen */\n'
    "#ifdef _WIN32\n"
    "#include <sys/utime.h>    /* _utime/_utimbuf for cellFsUtime */\n"
    "#else\n"
    "#include <utime.h>        /* utime/utimbuf for cellFsUtime */\n"
    "#endif\n"
)
FS_RMDIR_OLD = (
    "static void cellFsRmdir(ppu_context* ctx)  { ctx->gpr[3] = CELL_OK; }\n"
)
FS_RMDIR_NEW = (
    "static void cellFsRmdir(ppu_context* ctx)\n"
    "{\n"
    "    /* Real rmdir over the mapped game directory -- the previous one-line\n"
    "     * CELL_OK lied to the title: callers (save-data rotation, cache\n"
    "     * refresh) then believed the directory was gone while it stayed on\n"
    "     * disk, and the next create raced against the leftover tree. */\n"
    "    const uint32_t address = (uint32_t)ctx->gpr[3];\n"
    "    if (!address) { ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)CELL_EINVAL; return; }\n"
    "    if (ppu_vm_size && address >= ppu_vm_size) {\n"
    "        ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)CELL_EFAULT; return;\n"
    "    }\n"
    "    char guest[1024], host[1100];\n"
    "    guest_strcpy(guest, address, sizeof guest);\n"
    "    host_path(host, sizeof host, guest);\n"
    "#ifdef _WIN32\n"
    "    const int result = _rmdir(host);\n"
    "#else\n"
    "    const int result = rmdir(host);\n"
    "#endif\n"
    "    uint32_t error = CELL_OK;\n"
    "    if (result != 0) {\n"
    "        switch (errno) {\n"
    "        case ENOENT:    error = CELL_ENOENT; break;\n"
    "        case ENOTDIR:   error = CELL_ENOTDIR; break;\n"
    "        case EACCES:    error = CELL_EACCES; break;\n"
    "        case EPERM:     error = CELL_EPERM; break;\n"
    "        case EBUSY:     error = CELL_EBUSY; break;\n"
    "        case ENOTEMPTY: error = CELL_ENOTEMPTY; break;\n"
    "        case EEXIST:    error = CELL_EEXIST; break;\n"
    "        default:        error = CELL_EIO; break;\n"
    "        }\n"
    "    }\n"
    "    ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)error;\n"
    "}\n"
)
FS_UTIME_OLD = (
    "static void cellFsUtime(ppu_context* ctx) { ctx->gpr[3] = CELL_OK; }   /* timestamps are not modelled */\n"
)
FS_UTIME_NEW = (
    "static void cellFsUtime(ppu_context* ctx)\n"
    "{\n"
    "    /* cellFsUtime(path, CellFsUtimbuf*): the SDK struct is two big-endian\n"
    "     * s64 seconds (actime, modtime; sys_fs.h, 16 bytes). Timestamps ARE\n"
    "     * modelled now -- the old one-line CELL_OK told the title its stamp\n"
    "     * landed while the host file kept its real mtime, so save browsers\n"
    "     * sorted by \"modified\" against files that never moved. */\n"
    "    const uint32_t address = (uint32_t)ctx->gpr[3];\n"
    "    const uint32_t timep   = (uint32_t)ctx->gpr[4];\n"
    "    if (!address || !timep) { ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)CELL_EFAULT; return; }\n"
    "    if (ppu_vm_size && (address >= ppu_vm_size || timep + 16ull > ppu_vm_size)) {\n"
    "        ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)CELL_EFAULT; return;\n"
    "    }\n"
    "    char guest[1024], host[1100];\n"
    "    guest_strcpy(guest, address, sizeof guest);\n"
    "    host_path(host, sizeof host, guest);\n"
    "    const int64_t atime = (int64_t)vm_read64(timep);\n"
    "    const int64_t mtime = (int64_t)vm_read64(timep + 8);\n"
    "#ifdef _WIN32\n"
    "    struct _utimbuf ut;\n"
    "    ut.actime  = (time_t)atime;\n"
    "    ut.modtime = (time_t)mtime;\n"
    "    const int result = _utime(host, &ut);\n"
    "#else\n"
    "    struct utimbuf ut;\n"
    "    ut.actime  = (time_t)atime;\n"
    "    ut.modtime = (time_t)mtime;\n"
    "    const int result = utime(host, &ut);\n"
    "#endif\n"
    "    uint32_t error = CELL_OK;\n"
    "    if (result != 0) {\n"
    "        switch (errno) {\n"
    "        case ENOENT:  error = CELL_ENOENT; break;\n"
    "        case ENOTDIR: error = CELL_ENOTDIR; break;\n"
    "        case EACCES:  error = CELL_EACCES; break;\n"
    "        case EPERM:   error = CELL_EPERM; break;\n"
    "        default:      error = CELL_EIO; break;\n"
    "        }\n"
    "    }\n"
    "    ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)error;\n"
    "}\n"
)

# ---------------------------------------------------------------------------
# sysPrxForUser remainder (round-8 batch): real sys_prx_load_module* (HLE
# module system per docs/SYSCALLS.md 480-494), real mmapper map/unmap/free
# over the flat-VM bookkeeping, sys_spu_image_close and the SPU-printf
# callback registration. ppu_fs.cpp gains ps3_fs_fd_path() for the _by_fd
# variants. ABIs from RPCS3 sys_prx_.cpp/sys_mmapper_.cpp/sys_spu_.cpp,
# errors from the LV2 enum (ErrorCodes.h, lv2/sys_prx.h).
# ---------------------------------------------------------------------------
FS_FD_PATH_ANCHOR_OLD = (
    'static DIR*  g_dirs[FS_MAX];\n'
)
FS_FD_PATH_NEW = (
    'static DIR*  g_dirs[FS_MAX];\n'
    '\n'
    '/* Guest path recorded at open (g_fd_path above), for the sys_prx_load_module\n'
    ' * _by_fd variants (round-8 sysPrx batch). Returns NULL for unknown fds. */\n'
    'extern "C" const char* ps3_fs_fd_path(int fd)\n'
    '{\n'
    '    if (fd < 0 || fd >= FS_MAX || !g_files[fd]) return nullptr;\n'
    '    return g_fd_path[fd];\n'
    '}\n'
)
SYSPRX_IMPL_ANCHOR_OLD = (
    '/* A handful of CRT helpers the early boot tends to hit; accept and continue. */\n'
)
SYSPRX_IMPL_NEW = (
    '/* ---------------------------------------------------------------------------\n'
    ' * sysPrxForUser remainder (round-8 batch): the module/memory/spu-printf\n'
    ' * imports Contrast still resolves unresolved. PRX management is the HLE\n'
    ' * module system (docs/SYSCALLS.md, syscalls 480-494: "PRX management is\n'
    ' * handled by the HLE module system rather than true LLE module loading",\n'
    ' * sys_prx_load_module resolves to ps3_find_module()). ABIs are the RPCS3\n'
    ' * sys_prx_.cpp / sys_mmapper_.cpp / sys_spu_.cpp signatures; error codes are\n'
    ' * the LV2 enum (RPCS3 Emu/Cell/lv2/sys_prx.h: CELL_PRX_ERROR_*; ErrorCodes.h:\n'
    ' * CELL_EINVAL/EBADF/ESRCH). Module ids are real runtime handles -- registry\n'
    ' * slot + 1 for registered modules, then stable per-name handles for the\n'
    ' * firmware libraries the HLE links implicitly. Nothing is fabricated.\n'
    ' * -----------------------------------------------------------------------*/\n'
    '#include "ps3emu/module.h"   /* ps3_find_module, g_ps3_module_registry */\n'
    '\n'
    '#define CELL_PRX_ERROR_INVAL          0x80011324u\n'
    '#define CELL_PRX_ERROR_UNKNOWN_MODULE 0x8001112Eu\n'
    '#define CELL_EINVAL 0x80010002u\n'
    '#define CELL_EBADF  0x8001002Au\n'
    '#define CELL_ESRCH  0x80010005u\n'
    '\n'
    '/* mmapper map bookkeeping over the flat VM (s_mm_sizes lives above): which\n'
    ' * mem_id is mapped at which flat-VM address, so unmap/free are real. */\n'
    'static uint32_t s_mm_map_addr[256];\n'
    'static uint32_t s_mm_map_id[256];\n'
    '\n'
    '/* Stable per-name module handles for the implicit firmware libraries. Ids\n'
    ' * continue the mmapper numbering space (0x2000+) and are process-unique. */\n'
    'static char     s_prx_name[64][64];\n'
    'static uint32_t s_prx_id[64];\n'
    'static uint32_t s_prx_count = 0;\n'
    'static uint32_t s_prx_next_id = 0x2000;\n'
    '\n'
    'extern "C" const char* ps3_fs_fd_path(int fd);\n'
    '\n'
    'static int32_t prx_virtual_handle(const char* name)\n'
    '{\n'
    '    for (uint32_t i = 0; i < s_prx_count; i++)\n'
    '        if (strcmp(s_prx_name[i], name) == 0) return (int32_t)s_prx_id[i];\n'
    '    if (s_prx_count >= 64) return (int32_t)CELL_ESRCH;\n'
    '    uint32_t id = s_prx_next_id++;\n'
    '    strncpy(s_prx_name[s_prx_count], name, sizeof s_prx_name[0] - 1);\n'
    '    s_prx_name[s_prx_count][sizeof s_prx_name[0] - 1] = 0;\n'
    '    s_prx_id[s_prx_count] = id;\n'
    '    s_prx_count++;\n'
    '    return (int32_t)id;\n'
    '}\n'
    '\n'
    "/* load -> the module registry (docs/SYSCALLS.md 480). Match the guest path's\n"
    ' * basename against ps3_find_module(), with and without the .sprx suffix. */\n'
    'static int32_t prx_load_by_name(const char* base)\n'
    '{\n'
    '    ps3_module* m = ps3_find_module(base);\n'
    '    if (!m) {\n'
    '        size_t n = strlen(base);\n'
    '        if (n > 5 && strcmp(base + n - 5, ".sprx") == 0) {\n'
    '            char stripped[64];\n'
    '            if (n - 5 < sizeof stripped) {\n'
    '                memcpy(stripped, base, n - 5);\n'
    '                stripped[n - 5] = 0;\n'
    '                m = ps3_find_module(stripped);\n'
    '            }\n'
    '        }\n'
    '    }\n'
    '    if (m) {\n'
    '        for (uint32_t k = 0; k < g_ps3_module_registry.count; k++)\n'
    '            if (g_ps3_module_registry.modules[k] == m) return (int32_t)(k + 1);\n'
    '    }\n'
    '    return prx_virtual_handle(base);\n'
    '}\n'
    '\n'
    'static int32_t prx_load_by_path_ea(uint32_t path_ea)\n'
    '{\n'
    '    if (!path_ea) return (int32_t)CELL_PRX_ERROR_INVAL;\n'
    '    char path[192];\n'
    '    strncpy(path, (const char*)(vm_base + path_ea), sizeof path - 1);\n'
    '    path[sizeof path - 1] = 0;\n'
    "    const char* base = strrchr(path, '/');\n"
    '    base = base ? base + 1 : path;\n'
    '    if (!base[0]) return (int32_t)CELL_PRX_ERROR_INVAL;\n'
    '    return prx_load_by_name(base);\n'
    '}\n'
    '\n'
    'static int32_t prx_load_by_fd(int32_t fd)\n'
    '{\n'
    '    const char* path = ps3_fs_fd_path(fd);\n'
    '    if (!path || !path[0]) return (int32_t)CELL_EBADF;\n'
    "    const char* base = strrchr(path, '/');\n"
    '    base = base ? base + 1 : path;\n'
    '    return prx_load_by_name(base);\n'
    '}\n'
    '\n'
    '/* sys_prx_load_module(path, flags, pOpt) */\n'
    'static void sys_prx_load_module(ppu_context* ctx)\n'
    '{\n'
    '    ctx->gpr[3] = (uint32_t)prx_load_by_path_ea((uint32_t)ctx->gpr[3]);\n'
    '}\n'
    '/* sys_prx_load_module_by_fd(fd, offset, flags, pOpt) -- the HLE model\n'
    ' * resolves by name; the image offset is where the PRX sits in the file. */\n'
    'static void sys_prx_load_module_by_fd(ppu_context* ctx)\n'
    '{\n'
    '    ctx->gpr[3] = (uint32_t)prx_load_by_fd((int32_t)ctx->gpr[3]);\n'
    '}\n'
    '/* sys_prx_load_module_on_memcontainer(path, mem_ct, flags, pOpt) -- the flat\n'
    ' * VM makes the memory container a formality for the name registry. */\n'
    'static void sys_prx_load_module_on_memcontainer(ppu_context* ctx)\n'
    '{\n'
    '    ctx->gpr[3] = (uint32_t)prx_load_by_path_ea((uint32_t)ctx->gpr[3]);\n'
    '}\n'
    'static void sys_prx_load_module_on_memcontainer_by_fd(ppu_context* ctx)\n'
    '{\n'
    '    ctx->gpr[3] = (uint32_t)prx_load_by_fd((int32_t)ctx->gpr[3]);\n'
    '}\n'
    '\n'
    '/* sys_mmapper_map_memory(u32 addr, u32 mem_id, u64 flags): the flat VM\n'
    ' * already backs the address (see the note above sys_mmapper_allocate_memory);\n'
    ' * record the id so unmap/free stay real. Unknown id -> CELL_ESRCH. */\n'
    'static void sys_mmapper_map_memory(ppu_context* ctx)\n'
    '{\n'
    '    uint32_t addr   = (uint32_t)ctx->gpr[3];\n'
    '    uint32_t mem_id = (uint32_t)ctx->gpr[4];\n'
    '    if (!ps3_mmapper_block_size(mem_id)) { ctx->gpr[3] = CELL_ESRCH; return; }\n'
    '    for (int i = 0; i < 256; i++) {\n'
    '        if (!s_mm_map_id[i]) {\n'
    '            s_mm_map_id[i] = mem_id;\n'
    '            s_mm_map_addr[i] = addr;\n'
    '            if (getenv("PS3_MEMTRACE"))\n'
    '                fprintf(stderr, "[mmapper] map_memory(addr=0x%X id=0x%X) slot %d\\n", addr, mem_id, i);\n'
    '            ctx->gpr[3] = 0;\n'
    '            return;\n'
    '        }\n'
    '    }\n'
    '    ctx->gpr[3] = CELL_ESRCH;\n'
    '}\n'
    '/* sys_mmapper_unmap_memory(u32 addr, u32* mem_id): return the mapped id. */\n'
    'static void sys_mmapper_unmap_memory(ppu_context* ctx)\n'
    '{\n'
    '    uint32_t addr = (uint32_t)ctx->gpr[3];\n'
    '    uint32_t out  = (uint32_t)ctx->gpr[4];\n'
    '    for (int i = 0; i < 256; i++) {\n'
    '        if (s_mm_map_id[i] && s_mm_map_addr[i] == addr) {\n'
    '            uint32_t id = s_mm_map_id[i];\n'
    '            s_mm_map_id[i] = 0;\n'
    '            s_mm_map_addr[i] = 0;\n'
    '            if (out) vm_write32(out, id);\n'
    '            if (getenv("PS3_MEMTRACE"))\n'
    '                fprintf(stderr, "[mmapper] unmap_memory(addr=0x%X) -> id 0x%X\\n", addr, id);\n'
    '            ctx->gpr[3] = 0;\n'
    '            return;\n'
    '        }\n'
    '    }\n'
    '    ctx->gpr[3] = CELL_ESRCH;\n'
    '}\n'
    '/* sys_mmapper_free_memory(u32 mem_id): release the block and its maps. */\n'
    'static void sys_mmapper_free_memory(ppu_context* ctx)\n'
    '{\n'
    '    uint32_t mem_id = (uint32_t)ctx->gpr[3];\n'
    '    uint32_t i = mem_id - 0x1000u;\n'
    '    if (i >= 256 || !s_mm_sizes[i]) { ctx->gpr[3] = CELL_ESRCH; return; }\n'
    '    s_mm_sizes[i] = 0;\n'
    '    for (int k = 0; k < 256; k++)\n'
    '        if (s_mm_map_id[k] == mem_id) { s_mm_map_id[k] = 0; s_mm_map_addr[k] = 0; }\n'
    '    if (getenv("PS3_MEMTRACE"))\n'
    '        fprintf(stderr, "[mmapper] free_memory(id=0x%X)\\n", mem_id);\n'
    '    ctx->gpr[3] = 0;\n'
    '}\n'
    '\n'
    '/* sys_spu_image_close(sys_spu_image* img): the flat runtime keeps no SPU\n'
    ' * image resources (docs/SYSCALLS.md: sys_spu_image_open/close are "defined\n'
    ' * but minimally implemented"), so close validates the handle only. */\n'
    'static void sys_spu_image_close(ppu_context* ctx)\n'
    '{\n'
    '    uint32_t img = (uint32_t)ctx->gpr[3];\n'
    '    if (!img) { ctx->gpr[3] = CELL_EINVAL; return; }\n'
    '    ctx->gpr[3] = 0;\n'
    '}\n'
    '\n'
    '/* _sys_spu_printf_initialize(agcb, dgcb, atcb, dtcb): register the four\n'
    ' * SPU-printf callbacks (RPCS3 sys_spu_.cpp keeps the same four globals).\n'
    ' * finalize() drops them. */\n'
    'static uint64_t s_spu_printf_cb[4];\n'
    'static void sys_spu_printf_initialize(ppu_context* ctx)\n'
    '{\n'
    '    for (int i = 0; i < 4; i++) s_spu_printf_cb[i] = ctx->gpr[3 + i];\n'
    '    ctx->gpr[3] = 0;\n'
    '}\n'
    'static void sys_spu_printf_finalize(ppu_context* ctx)\n'
    '{\n'
    '    for (int i = 0; i < 4; i++) s_spu_printf_cb[i] = 0;\n'
    '    ctx->gpr[3] = 0;\n'
    '}\n'
    '\n'
    '/* A handful of CRT helpers the early boot tends to hit; accept and continue. */\n'
)
SYSPRX_REG_ANCHOR_OLD = (
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_mmapper_map_memory"),     "sys_mmapper_map_memory",     crt_ok);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_mmapper_unmap_memory"),   "sys_mmapper_unmap_memory",   crt_ok);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_mmapper_free_memory"),    "sys_mmapper_free_memory",    crt_ok);\n'
    '}\n'
)
SYSPRX_REG_NEW = (
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_mmapper_map_memory"),     "sys_mmapper_map_memory",     sys_mmapper_map_memory);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_mmapper_unmap_memory"),   "sys_mmapper_unmap_memory",   sys_mmapper_unmap_memory);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_mmapper_free_memory"),    "sys_mmapper_free_memory",    sys_mmapper_free_memory);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_prx_load_module"),        "sys_prx_load_module",        sys_prx_load_module);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_prx_load_module_by_fd"),  "sys_prx_load_module_by_fd",  sys_prx_load_module_by_fd);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_prx_load_module_on_memcontainer"), "sys_prx_load_module_on_memcontainer", sys_prx_load_module_on_memcontainer);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_prx_load_module_on_memcontainer_by_fd"), "sys_prx_load_module_on_memcontainer_by_fd", sys_prx_load_module_on_memcontainer_by_fd);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("sys_spu_image_close"),        "sys_spu_image_close",        sys_spu_image_close);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("_sys_spu_printf_initialize"), "_sys_spu_printf_initialize", sys_spu_printf_initialize);\n'
    '    ps3_hle_register_ctx(ps3_compute_nid("_sys_spu_printf_finalize"),   "_sys_spu_printf_finalize",   sys_spu_printf_finalize);\n'
    '}\n'
)


FS_FILE_OVERLAYS = (
    FileOverlay(
        path="runtime/ppu/ppu_fs.cpp",
        base_sha256="3fb3b32d1dafda42c6aa7bb0271cd6e221e439291c967d7a646441d244e884d1",
        patched_sha256="e0cadbfc9847e54a34d0e8ddfbdafd1bb42c3aa7500bcccff3b1431aca9f5498",
        replacements=(
            (FS_INCLUDE_OLD, FS_INCLUDE_NEW),
            (FS_RMDIR_OLD, FS_RMDIR_NEW),
            (FS_UTIME_OLD, FS_UTIME_NEW),
            (FS_FD_PATH_ANCHOR_OLD, FS_FD_PATH_NEW),
        ),
    ),
)

# ---------------------------------------------------------------------------
# libnet (libs/network/sysNet.c) verified overlay: the one libnet export the
# host-socket table never grew -- sys_net_get_sockinfo (3B27C780), implemented
# to the SDK contract (cell/libnet.h struct + diagnostics wrapper return
# count semantics + SYS_NET_STATE_* table) and registered in the ps3_net_host
# table alongside the other real BSD handlers. The 17 remaining Contrast net
# imports already live in that table; hle_runtime_inventory audits it now.
# ---------------------------------------------------------------------------
NET_IMPL_ANCHOR_OLD = (
    '/* ---------------------------------------------------------------------------\n'
    ' * Registration: libnet export names -> ctx handlers\n'
    ' * -----------------------------------------------------------------------*/\n'
)
NET_IMPL_NEW = (
    '/* ---------------------------------------------------------------------------\n'
    ' * Registration: libnet export names -> ctx handlers\n'
    ' * -----------------------------------------------------------------------*/\n'
    '/* ---------------------------------------------------------------------------\n'
    ' * sys_net_get_sockinfo(s, p, n): socket table introspection.\n'
    ' *\n'
    " * SDK contract (cell/libnet.h + the SDK's own diagnostics wrapper): fills up\n"
    ' * to n sys_net_sockinfo_t entries and returns the count of entries written;\n'
    ' * s == -1 enumerates every open socket, a valid s fills p[0] only, and an\n'
    ' * invalid s fails with SYS_NET_EBADF. The struct is nine BE int32 fields\n'
    ' * (s, proto, recv/send_queue_length, local_adr/port, remote_adr/port, state);\n'
    ' * the PPU is big-endian, so the ports are plain numbers and the in_addr\n'
    ' * fields keep network order -- the same value inet_addr returns.\n'
    ' *\n'
    ' * state uses the SDK SYS_NET_STATE_* table (cell/libnet.h): LISTEN for a\n'
    ' * listening socket, ESTABLISHED once a peer is connected, OPENED after bind,\n'
    " * CREATED before that. Queue lengths are the host's FIONREAD / SIOCOUTQ\n"
    ' * counts; a platform without SIOCOUTQ reports 0 rather than inventing one.\n'
    ' * -----------------------------------------------------------------------*/\n'
    '#define SYS_NET_STATE_UNKNOWN      0\n'
    '#define SYS_NET_STATE_CLOSED       1\n'
    '#define SYS_NET_STATE_CREATED      2\n'
    '#define SYS_NET_STATE_OPENED       3\n'
    '#define SYS_NET_STATE_LISTEN       4\n'
    '#define SYS_NET_STATE_SYN_SENT     5\n'
    '#define SYS_NET_STATE_SYN_RECEIVED 6\n'
    '#define SYS_NET_STATE_ESTABLISHED  7\n'
    '\n'
    'int32_t sys_net_get_sockinfo(int32_t s, void* p, int32_t n)\n'
    '{\n'
    '    if (!p) return fail(SYS_NET_EINVAL);\n'
    '    if (s != -1 && !valid_socket(s)) return fail(SYS_NET_EBADF);\n'
    '    const int first = (s == -1) ? 1 : s;\n'
    '    const int last  = (s == -1) ? SYS_NET_MAX_SOCKETS - 1 : s;\n'
    '    const uint32_t base = EA(p);\n'
    '    int32_t written = 0;\n'
    '    for (int i = first; i <= last && written < n; i++) {\n'
    '        if (!s_sockets[i].in_use) continue;\n'
    '        const host_socket_t hfd = s_sockets[i].host_fd;\n'
    '        struct sockaddr_in local, remote;\n'
    '        memset(&local, 0, sizeof local);\n'
    '        memset(&remote, 0, sizeof remote);\n'
    '        socklen_t len = sizeof local;\n'
    '        const int have_local = (getsockname(hfd, (struct sockaddr*)&local, &len) != HOST_SOCKET_ERROR);\n'
    '        len = sizeof remote;\n'
    '        const int have_remote = (getpeername(hfd, (struct sockaddr*)&remote, &len) != HOST_SOCKET_ERROR);\n'
    '        int recvq = 0, sendq = 0;\n'
    '#ifdef _WIN32\n'
    '        u_long q = 0;\n'
    '        if (ioctlsocket(hfd, FIONREAD, &q) == 0) recvq = (int)q;\n'
    '#else\n'
    '        if (ioctl(hfd, FIONREAD, &recvq) != 0) recvq = 0;\n'
    '#ifdef SIOCOUTQ\n'
    '        if (ioctl(hfd, SIOCOUTQ, &sendq) != 0) sendq = 0;\n'
    '#endif\n'
    '#endif\n'
    '        int state = SYS_NET_STATE_CREATED;\n'
    '        if (s_sockets[i].listening)     state = SYS_NET_STATE_LISTEN;\n'
    '        else if (have_remote)           state = SYS_NET_STATE_ESTABLISHED;\n'
    '        else if (have_local && (local.sin_port || local.sin_addr.s_addr))\n'
    '                                        state = SYS_NET_STATE_OPENED;\n'
    '        const uint32_t e = base + (uint32_t)written * 36u;\n'
    '        vm_write32(e +  0, (uint32_t)i);                                  /* s */\n'
    '        vm_write32(e +  4, (uint32_t)(s_sockets[i].stream ? 6 : 17));      /* proto: TCP/UDP */\n'
    '        vm_write32(e +  8, (uint32_t)recvq);                              /* recv_queue_length */\n'
    '        vm_write32(e + 12, (uint32_t)sendq);                              /* send_queue_length */\n'
    '        vm_write32(e + 16, (uint32_t)local.sin_addr.s_addr);              /* local_adr (network order) */\n'
    '        vm_write32(e + 20, (uint32_t)ntohs(local.sin_port));              /* local_port */\n'
    '        vm_write32(e + 24, (uint32_t)remote.sin_addr.s_addr);             /* remote_adr */\n'
    '        vm_write32(e + 28, (uint32_t)ntohs(remote.sin_port));             /* remote_port */\n'
    '        vm_write32(e + 32, (uint32_t)state);                              /* state */\n'
    '        written++;\n'
    '    }\n'
    '    return written;\n'
    '}\n'
    '\n'
)
NET_SHIM_ANCHOR_OLD = (
    'static void h_h_errno_loc(ppu_context* ctx) { RET_U(scratch(&s_h_errno_ea, 4)); }\n'
)
NET_SHIM_NEW = (
    'static void h_h_errno_loc(ppu_context* ctx) { RET_U(scratch(&s_h_errno_ea, 4)); }\n'
    'static void h_get_sockinfo(ppu_context* ctx) { RET_S(sys_net_get_sockinfo(S32(3), PTR(4), S32(5))); }\n'
)
NET_TAB_ANCHOR_OLD = (
    '        { "_sys_net_errno_loc", h_errno_loc },\n'
)
NET_TAB_NEW = (
    '        { "_sys_net_errno_loc", h_errno_loc },\n'
    '        { "sys_net_get_sockinfo", h_get_sockinfo },\n'
)

NET_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/network/sysNet.c",
        base_sha256="7c54e98317ff131101378895c7a5118ff2a759821500d4f92a046822f77c60e3",
        patched_sha256="9a669d677436e580bd2c97c243f80e8c9fb22478dce3e5acec4ae68e191b87cf",
        replacements=(
            (NET_IMPL_ANCHOR_OLD, NET_IMPL_NEW),
            (NET_SHIM_ANCHOR_OLD, NET_SHIM_NEW),
            (NET_TAB_ANCHOR_OLD, NET_TAB_NEW),
        ),
    ),
)

SDK_ANDROID_FILE_OVERLAYS = ()   # upstream (soyjxck fork) absorbed the fiber/affinity/pad-touch/audio fixes



# ---------------------------------------------------------------------------
# cellSail verified overlay (RPCS3 Modules/cellSail.cpp @6868dfc2).
#
# The pinned cellSail.c implements a different 32-symbol subset (player
# lifecycle keyed by the pinned handle table) and leaves the 24 symbols this
# title imports unimplemented, so the generated table never registers them.
# The overlay ports RPCS3's exact guest semantics for those 24 symbols and
# aligns the six existing handlers whose guest-visible state the new handlers
# share: both AdapterInitialize bodies now perform RPCS3's state checks,
# callback copies and initialized/registered flag writes instead of zeroing;
# both PlayerSet*Adapter handlers record the adapter RPCS3-style; Add/Remove
# Descriptor maintain pSelf->descriptors so GetDescriptorCount observes them;
# RemoveDescriptor returns the new count, as RPCS3 does.  The replacements
# below were derived mechanically from the verified base->patched diff and are
# applied in order; their sequence reproduces the patched sha256 exactly.
# ---------------------------------------------------------------------------

CELLSAIL_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/codec/cellSail.c",
        base_sha256="d2c091d2169895defcfe92e087ac0c3c4cb4ec8bde8d1aea26d5199edff870b1",
        patched_sha256="8e20312fa035c7c76348b84af75fb831f1f8cb156807ad95071951a5bd867029",
        replacements=(
            (
            r"""#include <stdlib.h>   /* getenv -- Clang errors on the implicit declaration MSVC allows */
#include "../guest_struct.h"   /* GUEST_EA, guest_struct_load/store */

/* Internal state */
""",
            r"""#include <stdlib.h>   /* getenv -- Clang errors on the implicit declaration MSVC allows */
#include "../guest_struct.h"   /* GUEST_EA, guest_struct_load/store */
/* Verified overlay (DECISIONS.md D9): firmware SDK guest-field offsets and
 * error codes for the RPCS3-verified cellSail handlers in this file.  The
 * firmware error numbering differs from the local cellSail.h defines:
 * CELL_SAIL_ERROR_INVALID_ARG = 0x80610701, CELL_SAIL_ERROR_INVALID_STATE =
 * 0x80610702.
 *
 * CellSailSoundAdapter    { b8 initialized@0; b8 registered@1;
 *                           ptr pMakeup@4; ptr pCleanup@8;
 *                           ptr pFormatChanged@12; ptr arg@16; u32 index@20;
 *                           CellSailAudioFormat format@24 (24 bytes) }
 * CellSailGraphicsAdapter { b8 initialized@0; b8 registered@1;
 *                           ptr pMakeup@4; ptr pCleanup@8;
 *                           ptr pFormatChanged@12; ptr pAlloc@16; ptr pFree@20;
 *                           ptr arg@24; CellSailVideoFormat format@28
 *                           (32 bytes); s32 index@60 }
 * CellSailPlayer          { ...; s32 descriptors@72;
 *                           ptr registeredDescriptors[2]@76; b8 paused@84;
 *                           b8 booted@85; ptr sAdapter@88; ptr gAdapter@92 } */
#define SAIL_FW_INVALID_ARG       0x80610701u
#define SAIL_FW_INVALID_STATE     0x80610702u
#define SAIL_SOUND_FORMAT_OFF     24u
#define SAIL_SOUND_FORMAT_WORDS   6u
#define SAIL_SOUND_INDEX_OFF      20u
#define SAIL_GRAPHICS_FORMAT_OFF  28u
#define SAIL_GRAPHICS_FORMAT_WORDS 8u
#define SAIL_GRAPHICS_INDEX_OFF   60u
#define SAIL_PLAYER_DESCRIPTORS_OFF 72u
#define SAIL_PLAYER_SADAPTER_OFF  88u
#define SAIL_PLAYER_GADAPTER_OFF  92u
/* Adapter state flags are single bytes (RPCS3 bool fields): initialized at
 * offset 0, registered at offset 1, accessed with vm_read8/vm_write8. */


/* Internal state */
""",
            ),
            (
            r"""s32 cellSailPlayerSetSoundAdapter(CellSailPlayerHandle handle, u32 index, void* adapter)
{
    (void)index; (void)adapter;
    u32 self_ea = (u32)handle;
    for (int i = 0; i < CELL_SAIL_PLAYER_MAX; i++)
        if (s_sail_players[i].in_use && s_sail_players[i].self_ea == self_ea)
            return CELL_OK;
    return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
}
""",
            r"""s32 cellSailPlayerSetSoundAdapter(CellSailPlayerHandle handle, u32 index, void* adapter)
{
    u32 self_ea = (u32)handle;
    u32 adapter_ea = (u32)(uintptr_t)adapter;
    for (int i = 0; i < CELL_SAIL_PLAYER_MAX; i++)
        if (s_sail_players[i].in_use && s_sail_players[i].self_ea == self_ea) {
            /* RPCS3 Modules/cellSail.cpp @6868dfc2: pSelf->sAdapter = pAdapter,
             * pAdapter->index = index, pAdapter->registered = true.  The index
             * range check against pSelf->attribute is not reproduced: the
             * pinned cellSailPlayerInitialize2 zeroes the attribute block, so
             * it would reject every non-zero index. */
            if (adapter_ea && vm_base) {
                vm_write32(adapter_ea + SAIL_SOUND_INDEX_OFF, index);
                vm_write8(adapter_ea + 1, 1);   /* pAdapter->registered = true */
                vm_write32(self_ea + SAIL_PLAYER_SADAPTER_OFF, adapter_ea);
            }
            return CELL_OK;
        }
    return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
}
""",
            ),
            (
            r"""s32 cellSailPlayerSetGraphicsAdapter(CellSailPlayerHandle handle, u32 index, void* adapter)
{
    (void)index; (void)adapter;
    u32 self_ea = (u32)handle;
    for (int i = 0; i < CELL_SAIL_PLAYER_MAX; i++)
        if (s_sail_players[i].in_use && s_sail_players[i].self_ea == self_ea)
            return CELL_OK;
    return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
}
""",
            r"""s32 cellSailPlayerSetGraphicsAdapter(CellSailPlayerHandle handle, u32 index, void* adapter)
{
    u32 self_ea = (u32)handle;
    u32 adapter_ea = (u32)(uintptr_t)adapter;
    for (int i = 0; i < CELL_SAIL_PLAYER_MAX; i++)
        if (s_sail_players[i].in_use && s_sail_players[i].self_ea == self_ea) {
            /* RPCS3 Modules/cellSail.cpp @6868dfc2: pSelf->gAdapter = pAdapter,
             * pAdapter->index = index, pAdapter->registered = true.  The index
             * range check against pSelf->attribute is not reproduced: the
             * pinned cellSailPlayerInitialize2 zeroes the attribute block, so
             * it would reject every non-zero index. */
            if (adapter_ea && vm_base) {
                vm_write32(adapter_ea + SAIL_GRAPHICS_INDEX_OFF, index);
                vm_write8(adapter_ea + 1, 1);   /* pAdapter->registered = true */
                vm_write32(self_ea + SAIL_PLAYER_GADAPTER_OFF, adapter_ea);
            }
            return CELL_OK;
        }
    return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
}
""",
            ),
            (
            r"""                                  CellSailDescriptorHandle desc)
{
    (void)handle;
    printf("[cellSail] AddDescriptor(player=%u, desc=%u)\n", handle, desc);
    if (desc >= MAX_DESCRIPTORS || !s_descs[desc].in_use)
        return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
    return CELL_OK;
}
""",
            r"""                                  CellSailDescriptorHandle desc)
{
    printf("[cellSail] AddDescriptor(player=%u, desc=%u)\n", handle, desc);
    if (desc >= MAX_DESCRIPTORS || !s_descs[desc].in_use)
        return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
    /* RPCS3 Modules/cellSail.cpp @6868dfc2 bumps pSelf->descriptors (max 3)
     * so cellSailPlayerGetDescriptorCount observes the registration. */
    if (vm_base && handle) {
        u32 count = vm_read32((u32)handle + SAIL_PLAYER_DESCRIPTORS_OFF);
        if (count < 3)
            vm_write32((u32)handle + SAIL_PLAYER_DESCRIPTORS_OFF, count + 1);
    }
    return CELL_OK;
}
""",
            ),
            (
            r"""                                     CellSailDescriptorHandle desc)
{
    (void)handle;
    if (desc >= MAX_DESCRIPTORS || !s_descs[desc].in_use)
        return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
    return CELL_OK;
}
""",
            r"""                                     CellSailDescriptorHandle desc)
{
    if (desc >= MAX_DESCRIPTORS || !s_descs[desc].in_use)
        return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
    /* RPCS3 Modules/cellSail.cpp @6868dfc2 decrements pSelf->descriptors and
     * RETURNS the new count in the error_code slot. */
    if (vm_base && handle) {
        u32 count = vm_read32((u32)handle + SAIL_PLAYER_DESCRIPTORS_OFF);
        if (count > 0) {
            count--;
            vm_write32((u32)handle + SAIL_PLAYER_DESCRIPTORS_OFF, count);
        }
        return (s32)count;
    }
    return CELL_OK;
}
""",
            ),
            (
            r"""
/* cellSailSoundAdapterInitialize(pSelf, pCallbacks, pArg) -- NID 0x3D0D3B72.
 * Same reasoning: zero it rather than leave the guest reading stale memory. */
s32 cellSailSoundAdapterInitialize(u32 pSelf, u32 pCallbacks, u32 pArg)
{
    printf("[cellSail] SoundAdapterInitialize(self=0x%08X funcs=0x%08X)\n",
           pSelf, pCallbacks);
    if (!pSelf) return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
    sail_zero_guest(pSelf, SAIL_ADAPTER_CLEAR);
    return CELL_OK;
}
""",
            r"""
/* cellSailSoundAdapterInitialize(pSelf, pCallbacks, pArg) -- NID 0x3D0D3B72.
 * RPCS3 Modules/cellSail.cpp @6868dfc2: reject an already-initialized or
 * registered adapter with the firmware INVALID_STATE code, copy the three
 * callback OPDs and the user argument, mark the adapter initialized and
 * unregistered.  (The previous body zeroed 0x100 guest bytes instead, which
 * left initialized=0 and made the verified Finalize/GetFrame state machine
 * below reject every later call.) */
s32 cellSailSoundAdapterInitialize(u32 pSelf, u32 pCallbacks, u32 pArg)
{
    printf("[cellSail] SoundAdapterInitialize(self=0x%08X funcs=0x%08X)\n",
           pSelf, pCallbacks);
    if (!pSelf) return (s32)SAIL_FW_INVALID_ARG;
    if (!vm_base) return CELL_OK;
    if (vm_read8(pSelf) || vm_read8(pSelf + 1))
        return (s32)SAIL_FW_INVALID_STATE;
    if (pCallbacks) {
        vm_write32(pSelf + 4,  vm_read32(pCallbacks));      /* pMakeup */
        vm_write32(pSelf + 8,  vm_read32(pCallbacks + 4));  /* pCleanup */
        vm_write32(pSelf + 12, vm_read32(pCallbacks + 8));  /* pFormatChanged */
    }
    vm_write32(pSelf + 16, pArg);                           /* arg */
    vm_write8(pSelf, 1);                                    /* initialized = true */
    vm_write8(pSelf + 1, 0);                                /* registered = false */
    return CELL_OK;
}
""",
            ),
            (
            r"""s32 cellSailGraphicsAdapterInitialize(u32 pSelf, u32 pCallbacks, u32 pArg)
{
    (void)pArg;
    printf("[cellSail] GraphicsAdapterInitialize(self=0x%08X funcs=0x%08X)\n",
           pSelf, pCallbacks);
    if (!pSelf) return (s32)CELL_SAIL_ERROR_INVALID_ARGUMENT;
    sail_zero_guest(pSelf, SAIL_ADAPTER_CLEAR);
    return CELL_OK;
}
""",
            r"""s32 cellSailGraphicsAdapterInitialize(u32 pSelf, u32 pCallbacks, u32 pArg)
{
    printf("[cellSail] GraphicsAdapterInitialize(self=0x%08X funcs=0x%08X)\n",
           pSelf, pCallbacks);
    if (!pSelf) return (s32)SAIL_FW_INVALID_ARG;
    if (!vm_base) return CELL_OK;
    if (vm_read8(pSelf) || vm_read8(pSelf + 1))
        return (s32)SAIL_FW_INVALID_STATE;
    if (pCallbacks) {
        vm_write32(pSelf + 4,  vm_read32(pCallbacks));      /* pMakeup */
        vm_write32(pSelf + 8,  vm_read32(pCallbacks + 4));  /* pCleanup */
        vm_write32(pSelf + 12, vm_read32(pCallbacks + 8));  /* pFormatChanged */
        vm_write32(pSelf + 16, vm_read32(pCallbacks + 12)); /* pAlloc */
        vm_write32(pSelf + 20, vm_read32(pCallbacks + 16)); /* pFree */
    }
    vm_write32(pSelf + 24, pArg);                           /* arg */
    /* RPCS3 marks a freshly initialized graphics adapter registered. */
    vm_write8(pSelf, 1);                                    /* initialized = true */
    vm_write8(pSelf + 1, 1);                                /* registered = true */
    return CELL_OK;
}
""",
            ),
            (
            r"""    vm_write32((u32)alloc_ea + 8, (u32)(uintptr_t)pArg);
    return CELL_OK;
}
""",
            r"""    vm_write32((u32)alloc_ea + 8, (u32)(uintptr_t)pArg);
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * Verified no-ops (RPCS3 UNIMPLEMENTED_FUNC + return CELL_OK @6868dfc2).
 * Guest state is never touched.
 * -----------------------------------------------------------------------*/

s32 cellSailDescriptorSetEs(void) { return CELL_OK; }
s32 cellSailPlayerInitialize(void) { return CELL_OK; }
s32 cellSailGraphicsAdapterPtsToTimePosition(void) { return CELL_OK; }
s32 cellSailGraphicsAdapterUpdateAvSync(void) { return CELL_OK; }
s32 cellSailPlayerReplaceEventHandler(void) { return CELL_OK; }
s32 cellSailSoundAdapterPtsToTimePosition(void) { return CELL_OK; }
s32 cellSailMp4MovieGetMovieInfo(void) { return CELL_OK; }
s32 cellSailDescriptorOpen(void) { return CELL_OK; }
s32 cellSailMp4MovieGetTrackByTypeAndIndex(void) { return CELL_OK; }
s32 cellSailAviMovieGetStreamByTypeAndIndex(void) { return CELL_OK; }
s32 cellSailSoundAdapterUpdateAvSync(void) { return CELL_OK; }
s32 cellSailGraphicsAdapterGetFrame(u32 pSelf, u32 pInfo)
{
    (void)pSelf; (void)pInfo;  /* RPCS3: no state checks, frame info untouched */
    return CELL_OK;
}
s32 cellSailFutureGet(u32 pSelf, u64 timeout, u32 pResult)
{
    (void)pSelf; (void)timeout; (void)pResult;
    return CELL_OK;
}
s32 cellSailFutureInitialize(u32 pSelf) { (void)pSelf; return CELL_OK; }
s32 cellSailFutureFinalize(u32 pSelf) { (void)pSelf; return CELL_OK; }
s32 cellSailFutureSet(u32 pSelf, s32 result)
{
    (void)pSelf; (void)result;
    return CELL_OK;
}
s32 cellSailPlayerSetPaused(u32 pSelf, s32 paused)
{
    (void)pSelf; (void)paused;  /* RPCS3 does not write the paused flag */
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * Adapter state machine (RPCS3 @6868dfc2).
 * -----------------------------------------------------------------------*/

static s32 sail_overlay_adapter_finalize(u32 pSelf)
{
    if (!vm_base || !pSelf)
        return (s32)SAIL_FW_INVALID_STATE;
    if (!vm_read8(pSelf))                        /* !initialized */
        return (s32)SAIL_FW_INVALID_STATE;
    if (vm_read8(pSelf + 1))                     /* registered */
        return (s32)SAIL_FW_INVALID_STATE;
    return CELL_OK;
}

s32 cellSailSoundAdapterFinalize(u32 pSelf)
{
    return sail_overlay_adapter_finalize(pSelf);
}

s32 cellSailGraphicsAdapterFinalize(u32 pSelf)
{
    return sail_overlay_adapter_finalize(pSelf);
}

s32 cellSailSoundAdapterGetFrame(u32 pSelf, u32 samples, u32 pInfo)
{
    (void)pInfo;  /* RPCS3 leaves the frame info untouched */
    if (!vm_base || !pSelf)
        return (s32)SAIL_FW_INVALID_STATE;
    if (!vm_read8(pSelf))                        /* !initialized */
        return (s32)SAIL_FW_INVALID_STATE;
    if (vm_read8(pSelf + 1))                     /* registered */
        return (s32)SAIL_FW_INVALID_STATE;
    if (samples > 2048)
        return (s32)SAIL_FW_INVALID_ARG;
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * Format copies: *pFormat = pSelf->format, reserved fields included.
 * -----------------------------------------------------------------------*/

s32 cellSailSoundAdapterGetFormat(u32 pSelf, u32 pFormat)
{
    u32 i;
    if (!vm_base || !pSelf || !pFormat)
        return CELL_OK;
    for (i = 0; i < SAIL_SOUND_FORMAT_WORDS; i++)
        vm_write32(pFormat + 4u * i,
                   vm_read32(pSelf + SAIL_SOUND_FORMAT_OFF + 4u * i));
    return CELL_OK;
}

s32 cellSailGraphicsAdapterGetFormat(u32 pSelf, u32 pFormat)
{
    u32 i;
    if (!vm_base || !pSelf || !pFormat)
        return CELL_OK;
    for (i = 0; i < SAIL_GRAPHICS_FORMAT_WORDS; i++)
        vm_write32(pFormat + 4u * i,
                   vm_read32(pSelf + SAIL_GRAPHICS_FORMAT_OFF + 4u * i));
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * Player (RPCS3 @6868dfc2).
 * -----------------------------------------------------------------------*/

s32 cellSailPlayerGetDescriptorCount(u32 pSelf)
{
    if (!vm_base || !pSelf)
        return 0;
    return (s32)vm_read32(pSelf + SAIL_PLAYER_DESCRIPTORS_OFF);
}

s32 cellSailPlayerFinalize(u32 pSelf)
{
    u32 sAdapter, gAdapter;
    if (!vm_base || !pSelf)
        return CELL_OK;
    /* RPCS3: clears the registered flag of both adapters the player keeps. */
    sAdapter = vm_read32(pSelf + SAIL_PLAYER_SADAPTER_OFF);
    if (sAdapter)
        vm_write8(sAdapter + 1, 0);     /* sAdapter->registered = false */
    gAdapter = vm_read32(pSelf + SAIL_PLAYER_GADAPTER_OFF);
    if (gAdapter)
        vm_write8(gAdapter + 1, 0);     /* gAdapter->registered = false */
    return CELL_OK;
}
""",
            ),
        ),
    ),
)


# ---------------------------------------------------------------------------
# cellResc verified overlay (RPCS3 Modules/cellResc.cpp @6868dfc2).
#
# The title imports cellRescSetWaitFlip (NID 0x0D3C22CE); the pinned cellResc.c
# does not implement it.  RPCS3 implements it as an unconditional no-op that
# returns CELL_OK, so the overlay appends exactly that handler and the
# generated table registers it under its firmware NID.
# ---------------------------------------------------------------------------

CELLRESC_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/cellResc.c",
        base_sha256="0d35bc91090d6b8dd5765c9fced4e5a2252f92e4d081a36aa99c065ac1096c93",
        patched_sha256="5426ea2a9dd8b2d9ba06c0a8d91541d4c482ff7845e5985246294c7930daa91c",
        replacements=(
            (
            r"""    s_aspect_v = vertical;
    return CELL_OK;
}
""",
            r"""    s_aspect_v = vertical;
    return CELL_OK;
}

/* cellRescSetWaitFlip(con) -- NID 0x0D3C22CE. RPCS3 Modules/cellResc.cpp
 * @6868dfc2 implements this as an unconditional no-op returning CELL_OK (the
 * real firmware synchronizes with RSX here; the emulator never waits). */
s32 cellRescSetWaitFlip(void* con)
{
    (void)con;
    return CELL_OK;
}
""",
            ),
        ),
    ),
)

# ---------------------------------------------------------------------------
# cellGcmSys verified overlay (RPCS3 Modules/cellGcmSys.cpp @6868dfc2).
#
# The title imports _cellGcmFunc15 (NID 0x3A33C1FD); the pinned cellGcmSys.c
# does not implement it.  RPCS3 implements it as an empty void function
# (firmware-internal helper), so the overlay appends exactly that handler.
# ---------------------------------------------------------------------------

CELLGCM_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/cellGcmSys.c",
        base_sha256="310a367559fa53d35068b0a035e4c2b068971c303da3f5c372484b5c612e7211",
        patched_sha256="23199489b7bd99c7525fa60e375c8d4a29519a1caa5c7311b77eb9f6eb0c7d81",
        replacements=(
            (
            r"""    s_fifo_calloff = 0;
}
""",
            r"""    s_fifo_calloff = 0;
}

/* _cellGcmFunc15(context) -- NID 0x3A33C1FD. RPCS3 Modules/cellGcmSys.cpp
 * @6868dfc2 implements this as an empty void function (firmware-internal
 * helper; the emulator performs no work). */
void _cellGcmFunc15(void* context)
{
    (void)context;
}
""",
            ),
        ),
    ),
)

# ---------------------------------------------------------------------------
# cellSaveData verified overlay (RPCS3 Modules/cellSaveData.cpp @6868dfc2).
#
# The title imports cellSaveDataListAutoSave (NID 0x4DD03A4E); the pinned
# cellSaveData.c implements ListAutoLoad but not ListAutoSave.  RPCS3 routes
# ListAutoSave through the same savedata_op as ListAutoLoad with only the
# direction flag flipped (SAVEDATA_OP_LIST_AUTO_SAVE), so the overlay appends
# a handler delegating to the pinned savedata_list_auto(1, ...) and shadows it
# with a ctx handler that supplies the ninth argument (userdata) from the
# caller's parameter save area, mirroring the pinned ListAutoLoad/User* ctx
# wrappers.  cellSaveData.c carries CRLF lines: the anchors below are
# byte-exact (no newline normalization).
# ---------------------------------------------------------------------------

SAVEDATA_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/system/cellSaveData.c",
        base_sha256="0da583998f4f9d8136a538be4808307b9eca9eba080f1994d51e81319e5bf436",
        patched_sha256="08906d24bc6ba92b8782a566664c9698e680bc25a8f6b9332e7cef024bb75966",
        replacements=(
            (
            r"""
extern void ps3_hle_register_ctx(uint32_t nid, const char* name, void (*fn)(ppu_context*));

/* PPC64 ELFv1: back chain, CR, LR, 2 reserved, TOC = 48 bytes, then the
""",
            r"""
extern void ps3_hle_register_ctx(uint32_t nid, const char* name, void (*fn)(ppu_context*));
void ps3_savedata_list_auto_save(ppu_context* ctx); /* appended below */

/* PPC64 ELFv1: back chain, CR, LR, 2 reserved, TOC = 48 bytes, then the
""",
            ),
            (
            r"""    ps3_hle_register_ctx(0x0E091C36u, "cellSaveDataUserListAutoSave",
                         hle_cellSaveDataUserListAutoSave);
}

""",
            r"""    ps3_hle_register_ctx(0x0E091C36u, "cellSaveDataUserListAutoSave",
                         hle_cellSaveDataUserListAutoSave);
    /* ListAutoSave takes nine arguments like ListAutoLoad; the ctx handler
     * reads the ninth from the caller's parameter save area (the generated
     * 8-arg registration cannot). */
    ps3_hle_register_ctx(0x4DD03A4Eu, "cellSaveDataListAutoSave",
                         ps3_savedata_list_auto_save);
}

""",
            ),
            (
            r"""    return cellSaveDataAutoLoad(version, dirName, errDialog, setBuf,
                                funcStat, funcFile, container, NULL);
}
""",
            r"""    return cellSaveDataAutoLoad(version, dirName, errDialog, setBuf,
                                funcStat, funcFile, container, NULL);
}

/* cellSaveDataListAutoSave -- NID 0x4DD03A4E. RPCS3 Modules/cellSaveData.cpp
 * @6868dfc2: identical to cellSaveDataListAutoLoad except the direction flag
 * (SAVEDATA_OP_LIST_AUTO_SAVE), i.e. the pinned savedata_list_auto(1, ...).
 * funcFixed picks the directory, then the stat/file callbacks run on it. */
s32 cellSaveDataListAutoSave(u32 version, u32 errDialog,
                             CellSaveDataSetList* setList, CellSaveDataSetBuf* setBuf,
                             CellSaveDataFixedCallback funcFixed,
                             CellSaveDataStatCallback funcStat,
                             CellSaveDataFileCallback funcFile,
                             u32 container, void* userdata)
{
    return savedata_list_auto(1, version, errDialog, setList, setBuf, funcFixed,
                              funcStat, funcFile, container, userdata);
}

/* ListAutoSave's ninth argument is in the guest parameter save area, exactly
 * like ListAutoLoad's (ps3_savedata_list_auto_load above). */
void ps3_savedata_list_auto_save(ppu_context* ctx)
{
    ctx->gpr[3] = (uint64_t)(int64_t)cellSaveDataListAutoSave(
        (u32)ctx->gpr[3], (u32)ctx->gpr[4],
        (CellSaveDataSetList*)(uintptr_t)(u32)ctx->gpr[5],
        (CellSaveDataSetBuf*)(uintptr_t)(u32)ctx->gpr[6],
        (CellSaveDataFixedCallback)(uintptr_t)(u32)ctx->gpr[7],
        (CellSaveDataStatCallback)(uintptr_t)(u32)ctx->gpr[8],
        (CellSaveDataFileCallback)(uintptr_t)(u32)ctx->gpr[9],
        (u32)ctx->gpr[10], (void*)(uintptr_t)savedata_arg9(ctx));
}
""",
            ),
        ),
    ),
)




# ---------------------------------------------------------------------------
# sysPrxForUser verified overlay (RPCS3 Modules/sysPrxForUser.cpp and lv2
# sys_prx.cpp @6868dfc2).
#
# The title imports _sys_process_atexitspawn (0x2C847572), _sys_process_at_Exitspawn
# (0x96328741) and sys_prx_register_library (0x42B23552).  The pinned runtime
# shadowed the atexit pair with a boot-time crt_ok ctx stub (return 0, hook
# dropped) and had no library registration at all.  The overlay ports RPCS3's
# real semantics: the atexit handlers keep the FIRST registered hook in HLE
# inject-area guest slots (0x4800/0x4804, RPCS3 vm::gvar equivalents), and
# sys_prx_register_library validates the library pointer (CELL_EFAULT on NULL
# or out-of-range, lv2 vm::check_addr) and records the header EA.  The second
# file removes the crt_ok shadow so the generated table resolves those NIDs.
# ---------------------------------------------------------------------------

SYSPRX_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/system/sysPrxForUser.c",
        base_sha256="463546f9b063be0e7cf59d3987d984f6fa25fc75c6c2c403839d4e03cae30ae7",
        patched_sha256="fd8c1ed1acdbebd7b1ee02ccf9e7ed4a8ce873474cb5fd8d57ae57121036aa6b",
        replacements=(
            (
            r"""    memset(yz_g2h(buf), 0, 256);
    return CELL_OK;
}
""",
            r"""    memset(yz_g2h(buf), 0, 256);
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * Atexit spawn + PRX library registration (RPCS3 Modules/sysPrxForUser.cpp and
 * lv2 sys_prx.cpp @6868dfc2)
 * -----------------------------------------------------------------------*/

/* RPCS3 keeps the atexit hooks in vm::gvar<vm::ptr<void()>> guest variables.
 * The pinned recompiler has no module-variable loader, so the two hook slots
 * live in the HLE inject area at 0x4800/0x4804 -- inside the 0x4000..0x5000
 * gap between cellGcmSys's io/ea offset tables, which nothing else claims. */
#define ATEXITSPAWN_GVAR_EA   (VM_HLE_INJECT_BASE + 0x4800u)
#define AT_EXITSPAWN_GVAR_EA  (VM_HLE_INJECT_BASE + 0x4804u)

/* _sys_process_atexitspawn -- NID 0x2C847572; RPCS3: store func only if the
 * slot is still empty (the first registration wins). */
void _sys_process_atexitspawn(void (*func)(void))
{
    printf("[sysPrxForUser] _sys_process_atexitspawn(func=0x%08X)\n",
           (u32)(uintptr_t)func);
    if (!vm_read32(ATEXITSPAWN_GVAR_EA))
        vm_write32(ATEXITSPAWN_GVAR_EA, (u32)(uintptr_t)func);
}

/* _sys_process_at_Exitspawn -- NID 0x96328741; same contract, own slot. */
void _sys_process_at_Exitspawn(void (*func)(void))
{
    printf("[sysPrxForUser] _sys_process_at_Exitspawn(func=0x%08X)\n",
           (u32)(uintptr_t)func);
    if (!vm_read32(AT_EXITSPAWN_GVAR_EA))
        vm_write32(AT_EXITSPAWN_GVAR_EA, (u32)(uintptr_t)func);
}

/* sys_prx_register_library -- NID 0x42B23552 (lv2 _sys_prx_register_library).
 * RPCS3 validates the pointer (CELL_EFAULT), snapshots the 28-byte library
 * header and hands it to ppu_manual_load_imports_exports, which associates
 * the exports with any initialized PRX carrying the same header.  The pinned
 * recompiler resolves PRX exports at load time (prx_resolve_export), so the
 * association half has no equivalent here; the header EA is recorded so the
 * registration is real and inspectable, and bad pointers fail honestly. */
#define SYSPRX_LIBRARY_HEADER_SIZE 0x1Cu

static u32 s_registered_libraries[8];
static u32 s_registered_library_count;

s32 sys_prx_register_library(const void* library)
{
    u32 ea = (u32)(uintptr_t)library;
    printf("[sysPrxForUser] sys_prx_register_library(library=0x%08X)\n", ea);
    if (!ea || ea >= ppu_vm_size)
        return CELL_EFAULT;                     /* vm::check_addr -> CELL_EFAULT */
    if (s_registered_library_count < 8)
        s_registered_libraries[s_registered_library_count++] = ea;
    return CELL_OK;
}
""",
            ),
        ),
    ),
    FileOverlay(
        path="runtime/ppu/ppu_sysprx.cpp",
        base_sha256="162db66a7c9190ad3ca04664c8da34366a1e6449e1d5cd625609779c495112df",
        patched_sha256="72b5e8d72e407f94b09a1c39cad012b78d7b8d9a4ae1afc819f59399eed54209",
        replacements=(
            (
            r"""    ps3_hle_register_ctx(ps3_compute_nid("sys_time_get_system_time"), "sys_time_get_system_time", sys_time_get_system_time);
    ps3_hle_register_ctx(ps3_compute_nid("sys_process_is_stack"),     "sys_process_is_stack",     sys_process_is_stack);
    /* Atexit registration: nothing to do at boot, just succeed. */
    ps3_hle_register_ctx(ps3_compute_nid("_sys_process_atexitspawn"), "_sys_process_atexitspawn", crt_ok);
    ps3_hle_register_ctx(ps3_compute_nid("_sys_process_at_Exitspawn"),"_sys_process_at_Exitspawn",crt_ok);

    /* Lightweight mutex family (guards global/singleton init in the CRT). */
""",
            r"""    ps3_hle_register_ctx(ps3_compute_nid("sys_time_get_system_time"), "sys_time_get_system_time", sys_time_get_system_time);
    ps3_hle_register_ctx(ps3_compute_nid("sys_process_is_stack"),     "sys_process_is_stack",     sys_process_is_stack);
    /* Atexit registration moved to libs/system/sysPrxForUser.c: the real
     * handlers store the hook in the HLE inject area (RPCS3 g_ppu_atexitspawn
     * semantics) and the generated table registers them under their NIDs. */

    /* Lightweight mutex family (guards global/singleton init in the CRT). */
""",
            ),
            (SYSPRX_IMPL_ANCHOR_OLD, SYSPRX_IMPL_NEW),
            (SYSPRX_REG_ANCHOR_OLD, SYSPRX_REG_NEW),
        ),
    ),
)



# ---------------------------------------------------------------------------
# cellMsgDialog + sceNpTrophy verified overlays (RPCS3 @6868dfc2).
#
# cellMsgDialogOpenErrorCode (0x3E22CB4B): the pinned module has no
# implementation.  RPCS3 maps the code through the localized error table,
# formats the code after the text as "(%08x)" (lowercase), and opens the
# dialog with SE_TYPE_ERROR | BUTTON_TYPE_OK; unknown codes fall back to
# "An error has occurred.".  The overlay carries the full 61-code table from
# rpcs3qt localized_emu.h @6868dfc2 and copies the formatted message into the
# HLE inject area (0x4900) for Open2's guest string pointer.
#
# sceNpTrophyAbortHandle (0x48BD97C7): the pinned module had no abort
# tracking.  RPCS3 rejects out-of-range ids with INVALID_ARGUMENT, unknown
# ids are the unknown-handle error, and a live handle is marked aborted; the
# aborted handle then fails RegisterContext with ERROR_ABORT (the pinned
# header's SDK-block numbering 0x805516xx is kept, with INVALID_HANDLE for the
# unknown case, matching the module's existing convention).
# ---------------------------------------------------------------------------

MSGDIALOG_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/system/cellMsgDialog.c",
        base_sha256="1b15598ae406491addb434d805e2d6261228eefc3b9017423fcb1f2389ab438e",
        patched_sha256="1981ea72c68cd7bae77ef7fc016f0718ef8c849106652a897511266023df0038",
        replacements=(
            (
            r"""    }
}
""",
            r"""    }
}

/* ---------------------------------------------------------------------------
 * cellMsgDialogOpenErrorCode (RPCS3 Modules/cellMsgDialog.cpp @6868dfc2)
 * -----------------------------------------------------------------------*/

#include "../../runtime/memory/vm.h"   /* VM_HLE_INJECT_BASE: guest string buffer */

/* RPCS3 maps the code through the localized error table (rpcs3qt
 * localized_emu.h @6868dfc2), formats the code after the text as "(%08x)"
 * (get_localized_string(string_id, "%08x", errorCode) -- lowercase hex), and
 * opens the dialog with SE_TYPE_ERROR | BUTTON_TYPE_OK.  Open2 reads its
 * message through a guest pointer, so the formatted string is copied into the
 * HLE inject area (0x4900, inside the unclaimed 0x4000..0x5000 gap). */
#define MSGDIALOG_ERROR_MSG_EA (VM_HLE_INJECT_BASE + 0x4900u)
#define MSGDIALOG_ERROR_MSG_MAX 256u

static const struct { u32 code; const char* text; } s_msgdialog_error_texts[] = {
    { 0x80010001u, "The resource is temporarily unavailable.\n(%0)" },
    { 0x80010002u, "Invalid argument or flag.\n(%0)" },
    { 0x80010003u, "The feature is not yet implemented.\n(%0)" },
    { 0x80010004u, "Memory allocation failed.\n(%0)" },
    { 0x80010005u, "The resource with the specified identifier does not exist.\n(%0)" },
    { 0x80010006u, "The file does not exist.\n(%0)" },
    { 0x80010007u, "The file is in an unrecognized format / The file is not a valid ELF file.\n(%0)" },
    { 0x80010008u, "Resource deadlock is avoided.\n(%0)" },
    { 0x80010009u, "Operation not permitted.\n(%0)" },
    { 0x8001000Au, "The device or resource is busy.\n(%0)" },
    { 0x8001000Bu, "The operation is timed out.\n(%0)" },
    { 0x8001000Cu, "The operation is aborted.\n(%0)" },
    { 0x8001000Du, "Invalid memory access.\n(%0)" },
    { 0x8001000Fu, "State of the target thread is invalid.\n(%0)" },
    { 0x80010010u, "Alignment is invalid.\n(%0)" },
    { 0x80010011u, "Shortage of the kernel resources.\n(%0)" },
    { 0x80010012u, "The file is a directory.\n(%0)" },
    { 0x80010013u, "Operation cancelled.\n(%0)" },
    { 0x80010014u, "Entry already exists.\n(%0)" },
    { 0x80010015u, "Port is already connected.\n(%0)" },
    { 0x80010016u, "Port is not connected.\n(%0)" },
    { 0x80010017u, "Failure in authorizing SELF. Program authentication fail.\n(%0)" },
    { 0x80010018u, "The file is not MSELF.\n(%0)" },
    { 0x80010019u, "System version error.\n(%0)" },
    { 0x8001001Au, "Fatal system error occurred while authorizing SELF. SELF auth failure.\n(%0)" },
    { 0x8001001Bu, "Math domain violation.\n(%0)" },
    { 0x8001001Cu, "Math range violation.\n(%0)" },
    { 0x8001001Du, "Illegal multi-byte sequence in input.\n(%0)" },
    { 0x8001001Eu, "File position error.\n(%0)" },
    { 0x8001001Fu, "Syscall was interrupted.\n(%0)" },
    { 0x80010020u, "File too large.\n(%0)" },
    { 0x80010021u, "Too many links.\n(%0)" },
    { 0x80010022u, "File table overflow.\n(%0)" },
    { 0x80010023u, "No space left on device.\n(%0)" },
    { 0x80010024u, "Not a TTY.\n(%0)" },
    { 0x80010025u, "Broken pipe.\n(%0)" },
    { 0x80010026u, "Read-only filesystem.\n(%0)" },
    { 0x80010027u, "Illegal seek.\n(%0)" },
    { 0x80010028u, "Arg list too long.\n(%0)" },
    { 0x80010029u, "Access violation.\n(%0)" },
    { 0x8001002Au, "Invalid file descriptor.\n(%0)" },
    { 0x8001002Bu, "Filesystem mounting failed.\n(%0)" },
    { 0x8001002Cu, "Too many files open.\n(%0)" },
    { 0x8001002Du, "No device.\n(%0)" },
    { 0x8001002Eu, "Not a directory.\n(%0)" },
    { 0x8001002Fu, "No such device or IO.\n(%0)" },
    { 0x80010030u, "Cross-device link error.\n(%0)" },
    { 0x80010031u, "Bad Message.\n(%0)" },
    { 0x80010032u, "In progress.\n(%0)" },
    { 0x80010033u, "Message size error.\n(%0)" },
    { 0x80010034u, "Name too long.\n(%0)" },
    { 0x80010035u, "No lock.\n(%0)" },
    { 0x80010036u, "Not empty.\n(%0)" },
    { 0x80010037u, "Not supported.\n(%0)" },
    { 0x80010038u, "File-system specific error.\n(%0)" },
    { 0x80010039u, "Overflow occurred.\n(%0)" },
    { 0x8001003Au, "Filesystem not mounted.\n(%0)" },
    { 0x8001003Bu, "Not SData.\n(%0)" },
    { 0x8001003Cu, "Incorrect version in sys_load_param.\n(%0)" },
    { 0x8001003Du, "Pointer is null.\n(%0)" },
    { 0x8001003Eu, "Pointer is null.\n(%0)" },
    { 0u, "An error has occurred.\n(%0)" }  /* default: any code outside the table */
};

s32 cellMsgDialogOpenErrorCode(u32 errorCode, CellMsgDialogCallback callback,
                               void* userdata, void* extParam)
{
    const char* text = NULL;
    for (int i = 0; i < (int)(sizeof(s_msgdialog_error_texts) /
                              sizeof(s_msgdialog_error_texts[0])); i++) {
        if (s_msgdialog_error_texts[i].code == errorCode) {
            text = s_msgdialog_error_texts[i].text;
            break;
        }
    }
    if (!text)
        text = s_msgdialog_error_texts[
            sizeof(s_msgdialog_error_texts) / sizeof(s_msgdialog_error_texts[0]) - 1].text;

    /* The localized strings carry Qt's "%0" placeholder where the formatted
     * code goes (get_localized_string(string_id, "%08x", errorCode) + .arg).
     * Strip the "(%0)" tail and append the code the same way. */
    char base[MSGDIALOG_ERROR_MSG_MAX];
    snprintf(base, sizeof(base), "%s", text);
    size_t blen = strlen(base);
    if (blen >= 4 && memcmp(base + blen - 4, "(%0)", 4) == 0)
        base[blen - 4] = '\0';
    char msg[MSGDIALOG_ERROR_MSG_MAX];
    snprintf(msg, sizeof(msg), "%s(%08x)", base, errorCode);

    u32 ea = MSGDIALOG_ERROR_MSG_EA;
    size_t len = strlen(msg);
    if (len >= MSGDIALOG_ERROR_MSG_MAX) len = MSGDIALOG_ERROR_MSG_MAX - 1;
    memcpy(vm_base + ea, msg, len + 1);

    printf("[cellMsgDialog] OpenErrorCode(0x%08X) -> '%s'\n", errorCode, msg);
    return cellMsgDialogOpen2(
        (CellMsgDialogType)(CELL_MSGDIALOG_TYPE_SE_TYPE_ERROR |
                            CELL_MSGDIALOG_TYPE_BUTTON_TYPE_OK),
        (const char*)(uintptr_t)ea, callback, userdata, extParam);
}
""",
            ),
        ),
    ),
)

NPTROPHY_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/network/sceNpTrophy.c",
        base_sha256="fefdd352e21ff6d5e7a7e7a06717afb2fa9eceb854531edba04ac7f109fc9a12",
        patched_sha256="c0a54e89a1430a075db647dd005554f208a3523b0e85702f8d81f2f7596685d1",
        replacements=(
            (
            r"""typedef struct {
    int in_use;
} TrophyHandle;

""",
            r"""typedef struct {
    int in_use;
    int is_aborted;   /* RPCS3 trophy_handle_t: once aborted it is dead */
} TrophyHandle;

""",
            ),
            (
            r"""        !s_handles[handle].in_use)
        return SCE_NP_TROPHY_ERROR_INVALID_HANDLE;

    if (s_contexts[context].registered)
""",
            r"""        !s_handles[handle].in_use)
        return SCE_NP_TROPHY_ERROR_INVALID_HANDLE;
    /* RPCS3 @6868dfc2: an aborted handle cannot be used anymore. */
    if (s_handles[handle].is_aborted)
        return SCE_NP_TROPHY_ERROR_ABORT;

    if (s_contexts[context].registered)
""",
            ),
            (
            r"""           context, pct);
    return CELL_OK;
}
""",
            r"""           context, pct);
    return CELL_OK;
}

/* ---------------------------------------------------------------------------
 * sceNpTrophyAbortHandle (RPCS3 Modules/sceNpTrophy.cpp @6868dfc2)
 * -----------------------------------------------------------------------*/

/* RPCS3: a handle outside the firmware id range (1..4 here) is rejected with
 * INVALID_ARGUMENT before anything else; an in-range id with no live handle
 * is unknown; otherwise the handle is marked aborted ("once it is aborted it
 * cannot be used anymore").  The pinned header numbers trophy errors from the
 * official SDK block (0x805516xx) and has no UNKNOWN_HANDLE entry, so the
 * unknown case reports the module's existing INVALID_HANDLE convention rather
 * than RPCS3's internal 0x80022911 numbering; the init check stays out, as in
 * RPCS3, where it is commented out pending verification. */
s32 sceNpTrophyAbortHandle(SceNpTrophyHandle handle)
{
    printf("[sceNpTrophy] AbortHandle(handle=%d)\n", handle);
    if (handle <= 0 || handle > SCE_NP_TROPHY_MAX_HANDLES)
        return SCE_NP_TROPHY_ERROR_INVALID_ARGUMENT;
    if (!s_handles[handle].in_use)
        return SCE_NP_TROPHY_ERROR_INVALID_HANDLE;
    s_handles[handle].is_aborted = 1;
    return CELL_OK;
}
""",
            ),
        ),
    ),
)


OVERLAY_SPECS = (
    OverlaySpec(
        name="cellPamf",
        overlays=HLE_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_pamf_type_index.c",
        source_define="CELL_PAMF_SOURCE",
        source_path="libs/codec/cellPamf.c",
        module="cellPamf",
        registrations=((PAMF_NID, PAMF_SYMBOL),),
    ),
    OverlaySpec(
        name="cellL10n",
        overlays=L10N_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_l10n_trio.c",
        source_define="CELL_L10N_SOURCE",
        source_path="libs/font/cellL10n.c",
        module="cellL10n",
        registrations=(
            (L10N_UCS2STOUTF8S_NID, L10N_UCS2STOUTF8S),
            (L10N_CONVERT_STR_NID, L10N_CONVERT_STR),
            (L10N_GET_CONVERTER_NID, L10N_GET_CONVERTER),
        ),
    ),
    OverlaySpec(
        name="cellSail",
        overlays=CELLSAIL_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_sail_core.c",
        source_define="CELL_SAIL_SOURCE",
        source_path="libs/codec/cellSail.c",
        module="cellSail",
        registrations=(
            ("0247C69E", "cellSailGraphicsAdapterGetFrame"),
            ("0D0C2F0C", "cellSailDescriptorSetEs"),
            ("17932B26", "cellSailPlayerInitialize"),
            ("1872331B", "cellSailGraphicsAdapterPtsToTimePosition"),
            ("18B4629D", "cellSailPlayerFinalize"),
            ("3A2D806C", "cellSailFutureGet"),
            ("44A20E79", "cellSailGraphicsAdapterUpdateAvSync"),
            ("47632810", "cellSailPlayerReplaceEventHandler"),
            ("4AE979DF", "cellSailSoundAdapterPtsToTimePosition"),
            ("4CC54F8E", "cellSailFutureInitialize"),
            ("5783A454", "cellSailMp4MovieGetMovieInfo"),
            ("752F8585", "cellSailPlayerGetDescriptorCount"),
            ("76488BB1", "cellSailGraphicsAdapterFinalize"),
            ("7EB8D6B5", "cellSailSoundAdapterGetFrame"),
            ("9553AF65", "cellSailFutureFinalize"),
            ("A37FED15", "cellSailFutureSet"),
            ("C044FAB1", "cellSailDescriptorOpen"),
            ("C2D90EC9", "cellSailMp4MovieGetTrackByTypeAndIndex"),
            ("D1462438", "cellSailSoundAdapterFinalize"),
            ("D1D55A90", "cellSailPlayerSetPaused"),
            ("DDEBD2A5", "cellSailAviMovieGetStreamByTypeAndIndex"),
            ("EEC22809", "cellSailSoundAdapterUpdateAvSync"),
            ("F25F197D", "cellSailSoundAdapterGetFormat"),
            ("FFD58AA4", "cellSailGraphicsAdapterGetFormat"),
        ),
    ),
    OverlaySpec(
        name="cellResc",
        overlays=CELLRESC_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_resc_setwaitflip.c",
        source_define="CELL_RESC_SOURCE",
        source_path="libs/video/cellResc.c",
        module="cellResc",
        registrations=(("0D3C22CE", "cellRescSetWaitFlip"),),
    ),
    OverlaySpec(
        name="cellGcmSys",
        overlays=CELLGCM_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_gcm_func15.c",
        source_define="CELL_GCMSYS_SOURCE",
        source_path="libs/video/cellGcmSys.c",
        module="cellGcmSys",
        registrations=(("3A33C1FD", "_cellGcmFunc15"),),
    ),
    OverlaySpec(
        name="cellSaveData",
        overlays=SAVEDATA_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_savedata_list_auto.c",
        source_define="CELL_SAVEDATA_SOURCE",
        source_path="libs/system/cellSaveData.c",
        module="cellSaveData",
        registrations=(("4DD03A4E", "cellSaveDataListAutoSave"),),
    ),
    OverlaySpec(
        name="sysPrxForUser",
        overlays=SYSPRX_FILE_OVERLAYS,
        fixture="tools/fixtures/test_sysprx_atexit_libreg.c",
        source_define="CELL_SYSPRX_SOURCE",
        source_path="libs/system/sysPrxForUser.c",
        module="sysPrxForUser",
        registrations=(
            ("2C847572", "_sys_process_atexitspawn"),
            ("96328741", "_sys_process_at_Exitspawn"),
            ("42B23552", "sys_prx_register_library"),
        ),
    ),    OverlaySpec(
        name="cellMsgDialog",
        overlays=MSGDIALOG_FILE_OVERLAYS,
        fixture="tools/fixtures/test_cell_msgdialog_open_error_code.c",
        source_define="CELL_MSGDIALOG_SOURCE",
        source_path="libs/system/cellMsgDialog.c",
        module="cellMsgDialog",
        registrations=(("3E22CB4B", "cellMsgDialogOpenErrorCode"),),
    ),
    OverlaySpec(
        name="sceNpTrophy",
        overlays=NPTROPHY_FILE_OVERLAYS,
        fixture="tools/fixtures/test_sce_np_trophy_abort.c",
        source_define="CELL_NPTROPHY_SOURCE",
        source_path="libs/network/sceNpTrophy.c",
        module="sceNpTrophy",
        registrations=(("48BD97C7", "sceNpTrophyAbortHandle"),),
    ),
)

# Every NID whose guest behavior and generated registration the verifier has
# proven.  The recompile inventory counts exactly these as resolved handlers.
HLE_OVERLAY_NIDS = frozenset(
    nid for spec in OVERLAY_SPECS for nid, _symbol in spec.registrations
)

# ---------------------------------------------------------------------------
# The Android runtime SDK's overlay set (the soyjxck fork @7c346c0a, checked
# out beside the lift pin and compiled by android/build_so.sh).  The same
# title-required handler code the NID overlays add to the lift pin's sources
# must also be in the runtime the NDK build compiles: the generated
# ppu_hle_nids.cpp (from the Stage 2 artifact) registers those handlers.
# The fork's copies differ from the pin's (438 commits), so this set carries
# the fork's own content hashes -- same replacement pairs, re-hashed
# fail-closed.  Entries the fork absorbed outright are NOT re-patched:
# sceNpTrophy.c already carries the whole AbortHandle firmware surface
# (TrophyHandle.aborted, sceNpTrophyAbortHandle, the aborted-context
# refusal), and gen_hle_nids.py/ppu_lifter.py are lift-side tools the NDK
# build never compiles.
# ---------------------------------------------------------------------------
RUNTIME_SDK_SHA256 = {
    "libs/codec/cellPamf.h":
        ("afb0ef97e1af921dcd3a5e6978ef32b56f8c665bd613783c8441f4a23ae9e51c",
         "11c9d634b9cd989984d872448d8757a7c29d7b294cff8bb3aa908da318c20e84"),
    "libs/codec/cellPamf.c":
        ("f06b2b7c27324be6b8513bd90fb5cebc328079f626a58058857d106bc0c17261",
         "2d4f19fbc581b995fb9e0950ed3ca820de02a255d29698070672cd8952bf93f4"),
    "libs/font/cellL10n.h":
        ("cb1c0a26c10f4cdb1375ea467d22023716760b0f2a4926332923fa07b40be65e",
         "e18145b4b97a8771d7eab1c22ebc8ceaaa87ac87097ede60fd5aaca8149b06f3"),
    "libs/font/cellL10n.c":
        ("d24948d079a7bef73acd467ec28f285a639588da9c755219e7d728bd6fb11edc",
         "686266223a09c9d78ee2dd5ce51ae6b402dec5f755f38581eea697417f5d11e6"),
    "libs/codec/cellSail.c":
        ("d2c091d2169895defcfe92e087ac0c3c4cb4ec8bde8d1aea26d5199edff870b1",
         "8e20312fa035c7c76348b84af75fb831f1f8cb156807ad95071951a5bd867029"),
    "libs/video/cellResc.c":
        ("0d35bc91090d6b8dd5765c9fced4e5a2252f92e4d081a36aa99c065ac1096c93",
         "5426ea2a9dd8b2d9ba06c0a8d91541d4c482ff7845e5985246294c7930daa91c"),
    "libs/video/cellGcmSys.c":
        ("4db4797c050142452dad43bcf27dc951ed1d79288c3f6eccc99e5e5b3b88da89",
         "eaae89f074160fbbd8d0e78b76499ef877454364ff7008f5e36e15df1ad560a4"),
    "libs/system/cellSaveData.c":
        ("47156d0cdf95b027116480f73632219cf3045908a69b2fc2e91f549698303b31",
         "14eab65ab35532f6349bfaa89c5bf83c739953103a491f5a51f8cd78457fd315"),
    "libs/system/sysPrxForUser.c":
        ("463546f9b063be0e7cf59d3987d984f6fa25fc75c6c2c403839d4e03cae30ae7",
         "fd8c1ed1acdbebd7b1ee02ccf9e7ed4a8ce873474cb5fd8d57ae57121036aa6b"),
    "runtime/ppu/ppu_sysprx.cpp":
        ("1fc6b94928e73f9af6ac2d648b256eb28f2ee6133573373e36d3079a047df5c2",
         "6684290d106ae33200f7b9766a3797be1cdb9b593fe6f6ec726f87eb6aacbfe6"),
    "libs/system/cellMsgDialog.c":
        ("da3b51c997b619bfeee5d63b742a3f2a401e55842c42d4399bbc169d49298fe6",
         "91981766f3ce5307e3d33c786894e2e60edf41bc2c8259a51cf21ed745ef8d4c"),
}

RUNTIME_FILE_OVERLAYS = tuple(
    FileOverlay(path=overlay.path,
                base_sha256=RUNTIME_SDK_SHA256[overlay.path][0],
                patched_sha256=RUNTIME_SDK_SHA256[overlay.path][1],
                replacements=overlay.replacements)
    for _spec in OVERLAY_SPECS
    for overlay in _spec.overlays
    if overlay.path in RUNTIME_SDK_SHA256
)

# The fork replaced the pin's cellOvis (an invented API: Init/Term/Create/
# Destroy/Invalidate over a fake handle) with the real libovis one -- and the
# certified Stage 2 table registers the firmware-shaped imports the pin's
# stub answered. The compat pair below appends that exact stub surface beside
# the real API (verified against the fork's headers: gcc -fsyntax-only clean;
# the HLE dispatcher passes pointer arguments through as raw guest EAs, so
# the pin's (u32)(uintptr_t) handle write lands on the same guest word).
RUNTIME_COMPAT_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/misc/cellOvis.h",
        base_sha256="70c38cf689d3aa621dfc9e8c93e0159a383a176d5584101769f26b45d6857bb7",
        patched_sha256="690d802ca9d83e9626597b31d1b6db339670f6eec5e251fd62abbd4e00b80d29",
        replacements=(
            (
"""/* Functions -- the real libovis signatures. Note GetOverlayTableSize RETURNS
""",
"""/* The title's HLE table (the Stage 2 artifact) registers the firmware-shaped
 * overlay surface below: CellOvisHandle and the init/create/destroy calls it
 * imports. This build keeps the real libovis API above and answers those
 * calls exactly as the certified pin's stub did (cellOvis.c, tail). */
typedef u32 CellOvisHandle;

#define CELL_OVIS_ERROR_NOT_INITIALIZED     0x80410701
#define CELL_OVIS_ERROR_ALREADY_INITIALIZED 0x80410702
#define CELL_OVIS_ERROR_INVALID_ARGUMENT    0x80410703

/* Functions -- the real libovis signatures. Note GetOverlayTableSize RETURNS
""",
            ),
        ),
    ),
    FileOverlay(
        path="libs/misc/cellOvis.c",
        base_sha256="ffe8a43e3ad10c446332c2d487b86a7b750ad2ba51e7c25997bf4e99dc3099c9",
        patched_sha256="732bb26fedc686bd526fb3185d821361db2abca7911d317da3ce436149b6907c",
        replacements=(
            (
"""void cellOvisInvalidateOverlappedSegments(u32 r, u32 num)
{
    (void)r; (void)num;
}
""",
"void cellOvisInvalidateOverlappedSegments(u32 r, u32 num)\n{\n    (void)r; (void)num;\n}\n\n/* ---------------------------------------------------------------------------\n * The firmware-shaped calls the title's HLE table registers: the certified\n * pin's stub surface, answered exactly as it answered them. The fork\n * replaced the pin's invented API with the real libovis one above (the\n * firmware has no init and GetOverlayTableSize RETURNS the size), but the\n * generated ppu_hle_nids.cpp still registers the firmware-shaped imports,\n * so they are defined here beside the real ones. The HLE dispatcher hands\n * pointer arguments through as the raw guest EAs, so the pin's\n * (u32)(uintptr_t) handle write lands on the same guest word here.\n * -------------------------------------------------------------------------*/\n#include \"../../runtime/ppu/ppu_memory.h\"   /* vm_write32: guest EA -> host */\n\nstatic int s_ovis_initialized = 0;\nstatic u32 s_ovis_next_handle = 1;\n\ns32 cellOvisInit(void)\n{\n    printf(\"[cellOvis] Init()\\n\");\n    if (s_ovis_initialized)\n        return (s32)CELL_OVIS_ERROR_ALREADY_INITIALIZED;\n    s_ovis_initialized = 1;\n    s_ovis_next_handle = 1;\n    return CELL_OK;\n}\n\ns32 cellOvisTerm(void)\n{\n    printf(\"[cellOvis] Term()\\n\");\n    s_ovis_initialized = 0;\n    return CELL_OK;\n}\n\ns32 cellOvisCreateOverlay(const void* table, u32 tableSize, CellOvisHandle* handle)\n{\n    (void)table; (void)tableSize;\n    if (!s_ovis_initialized) return (s32)CELL_OVIS_ERROR_NOT_INITIALIZED;\n    if (!handle) return (s32)CELL_OVIS_ERROR_INVALID_ARGUMENT;\n    vm_write32((u32)(uintptr_t)handle, s_ovis_next_handle++);\n    return CELL_OK;\n}\n\ns32 cellOvisDestroyOverlay(CellOvisHandle handle)\n{\n    (void)handle;\n    if (!s_ovis_initialized) return (s32)CELL_OVIS_ERROR_NOT_INITIALIZED;\n    return CELL_OK;\n}\n\ns32 cellOvisInvalidateOverlay(CellOvisHandle handle)\n{\n    (void)handle;\n    if (!s_ovis_initialized) return (s32)CELL_OVIS_ERROR_NOT_INITIALIZED;\n    return CELL_OK;\n}\n",
            ),
        ),
    ),
)

# ---------------------------------------------------------------------------
# Android pre-rotation of the Vulkan present (verified on TECNO Spark Go 1,
# Mali-G57): an Android landscape window reports currentTransform
# ROTATE_90/270, but the fork's vk_record_window_blit drew the guest frame
# upright into the swapchain image -- the compositor rotated the content
# again and the whole game showed up sideways. The overlay records the
# surface transform at swapchain creation, falls back to IDENTITY when a
# driver reports a landscape extent it cannot pre-rotate into, and encodes
# the pre-rotation in the present blit's dst rectangle. PS3RECOMP_VK_ROT
# overrides the auto choice if a driver disagrees.
# ---------------------------------------------------------------------------

VK_ROTATION_FILE_OVERLAY = FileOverlay(
    path="libs/video/rsx_vulkan_backend.c",
    base_sha256="eafe295943bcd21f4ee00f4159edac84d1f3b727816d1e17452909e3f8bb8223",
    patched_sha256="e9e8a2f4b54b55479a0e6bde51316b7761ac28d83003dc4a5c7df1570d5025ec",
    compile=False,   # needs <vulkan/vulkan.h>: no toolchain-free runner has it; the NDK build is the compile gate
    replacements=(
        (
         """    VkExtent2D       sc_extent;
""",
         """    VkExtent2D       sc_extent;
    /* Android pre-rotation: the panel's natural orientation is portrait, so a
     * landscape window reports currentTransform ROTATE_90/270 and the app must
     * draw pre-rotated into the swapchain image -- or the compositor rotates
     * the un-rotated content again and the frame shows up sideways. 0 = none. */
    int              sc_rot;
""",
        ),
        (
         """    if (!ext.width || !ext.height) return 1;   /* minimized: no drawable area, try again once it is shown */
""",
         """    if (!ext.width || !ext.height) return 1;   /* minimized: no drawable area, try again once it is shown */

    /* Pre-rotation (see sc_rot): with currentTransform ROTATE_90/270 the app
     * draws pre-rotated content into the naturally-portrait buffer. That needs
     * the extent in the panel's natural orientation -- taller than wide for a
     * landscape title. A driver reporting a landscape extent with a 90/270
     * transform cannot hold pre-rotated landscape content: present unrotated
     * (IDENTITY) and let the compositor do the rotation instead.
     * PS3RECOMP_VK_ROT=90|270|180 forces a direction if a driver disagrees. */
    u32 rot = 0;
    if (caps.currentTransform == VK_SURFACE_TRANSFORM_ROTATE_90_BIT_KHR) rot = 90;
    if (caps.currentTransform == VK_SURFACE_TRANSFORM_ROTATE_270_BIT_KHR) rot = 270;
    { const char* rotv = getenv("PS3RECOMP_VK_ROT");
      if (rotv && *rotv) { int f = atoi(rotv); rot = (f == 90 || f == 180 || f == 270) ? (u32)f : 0; } }
    if ((rot == 90 || rot == 270) && ext.width > ext.height) rot = 0;
    VkSurfaceTransformFlagBitsKHR pre = rot ? caps.currentTransform
                                            : VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
""",
        ),
        (
         """.preTransform = caps.currentTransform, .compositeAlpha = alpha,""",
         """.preTransform = pre, .compositeAlpha = alpha,""",
        ),
        (
         """    s_vk.sc_extent = ext;
    s_vk.sc_count = n;
    VK_LOG("window swapchain %ux%u, %u images, format %d\\n", ext.width, ext.height, n, (int)fmt.format);
""",
         """    s_vk.sc_extent = ext;
    s_vk.sc_rot = (int)rot;
    s_vk.sc_count = n;
    VK_LOG("window swapchain %ux%u, %u images, format %d, pre-rot %u (transform %d)\\n",
           ext.width, ext.height, n, (int)fmt.format, rot, (int)caps.currentTransform);
""",
        ),
        (
         """static vk_rect vk_window_fit(void)
{
    const u32 dw = s_vk.sc_extent.width, dh = s_vk.sc_extent.height;
""",
         """static vk_rect vk_window_fit_in(u32 dw, u32 dh)
{
""",
        ),
        (
         """    return r;
}

/* Record the blit of the offscreen target into swapchain image `idx`""",
         """    return r;
}

static vk_rect vk_window_fit(void)
{
    return vk_window_fit_in(s_vk.sc_extent.width, s_vk.sc_extent.height);
}

/* Record the blit of the offscreen target into swapchain image `idx`""",
        ),
        (
         """    const vk_rect fit = vk_window_fit();
    if (fit.w != s_vk.sc_extent.width || fit.h != s_vk.sc_extent.height) {
        /* The bars. The clear and the blit write disjoint pixels, so they need no barrier between them. */
        static const VkClearColorValue black = { { 0.0f, 0.0f, 0.0f, 1.0f } };
        pvkCmdClearColorImage(cb, s_vk.sc_images[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &black, 1,
                              &b.subresourceRange);
    }
    VkImageBlit blit = {
        .srcSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
        .srcOffsets = { { 0, 0, 0 }, { (int32_t)s_vk.width, (int32_t)s_vk.height, 1 } },
        .dstSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
        .dstOffsets = { { (int32_t)fit.x, (int32_t)fit.y, 0 },
                        { (int32_t)(fit.x + fit.w), (int32_t)(fit.y + fit.h), 1 } },
    };
    pvkCmdBlitImage(cb, s_vk.color.img, VK_IMAGE_LAYOUT_GENERAL,
                    s_vk.sc_images[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                    1, &blit, VK_FILTER_LINEAR);""",
         """    if (s_vk.sc_rot == 90 || s_vk.sc_rot == 180 || s_vk.sc_rot == 270) {
        /* Pre-rotated present: fit the frame into the upright canvas first
         * (a 90/270 buffer holds the panel's portrait orientation, so the
         * upright canvas is its width/height swapped), then map it into
         * buffer coordinates with the rotation baked into the blit's dst
         * rectangle: swapping the blit's axes turns the content 90 degrees
         * and running one dst axis against the src direction flips it. */
        const u32 bw = s_vk.sc_extent.width, bh = s_vk.sc_extent.height;
        const u32 uw = (s_vk.sc_rot == 90 || s_vk.sc_rot == 270) ? bh : bw;
        const u32 uh = (s_vk.sc_rot == 90 || s_vk.sc_rot == 270) ? bw : bh;
        const vk_rect fit = vk_window_fit_in(uw, uh);
        if (fit.w != uw || fit.h != uh) {
            /* The bars. The clear and the blit write disjoint pixels, so they need no barrier between them. */
            static const VkClearColorValue black = { { 0.0f, 0.0f, 0.0f, 1.0f } };
            pvkCmdClearColorImage(cb, s_vk.sc_images[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &black, 1,
                                  &b.subresourceRange);
        }
        VkImageBlit blit = {
            .srcSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
            .srcOffsets = { { 0, 0, 0 }, { (int32_t)s_vk.width, (int32_t)s_vk.height, 1 } },
            .dstSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
        };
        if (s_vk.sc_rot == 90) {
            /* clockwise: frame top-left -> buffer top-right -- the same turn
             * the engine path's present (VK_ENGINE_ROTATION_FILE_OVERLAY)
             * makes, so both Android paths agree */
            blit.dstOffsets[0].x = (int32_t)(bw - fit.y - fit.h);
            blit.dstOffsets[0].y = (int32_t)fit.x;
            blit.dstOffsets[1].x = (int32_t)(bw - fit.y);
            blit.dstOffsets[1].y = (int32_t)(fit.x + fit.w);
        } else if (s_vk.sc_rot == 270) {
            /* counter-clockwise: frame top-left -> buffer bottom-left */
            blit.dstOffsets[0].x = (int32_t)fit.y;
            blit.dstOffsets[0].y = (int32_t)(bh - fit.x);
            blit.dstOffsets[1].x = (int32_t)(fit.y + fit.h);
            blit.dstOffsets[1].y = (int32_t)(bh - fit.x - fit.w);
        } else {
            blit.dstOffsets[0].x = (int32_t)(bw - fit.x - fit.w);
            blit.dstOffsets[0].y = (int32_t)(bh - fit.y - fit.h);
            blit.dstOffsets[1].x = (int32_t)(bw - fit.x);
            blit.dstOffsets[1].y = (int32_t)(bh - fit.y);
        }
        pvkCmdBlitImage(cb, s_vk.color.img, VK_IMAGE_LAYOUT_GENERAL,
                        s_vk.sc_images[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                        1, &blit, VK_FILTER_LINEAR);
    } else {
        const vk_rect fit = vk_window_fit();
        if (fit.w != s_vk.sc_extent.width || fit.h != s_vk.sc_extent.height) {
            /* The bars. The clear and the blit write disjoint pixels, so they need no barrier between them. */
            static const VkClearColorValue black = { { 0.0f, 0.0f, 0.0f, 1.0f } };
            pvkCmdClearColorImage(cb, s_vk.sc_images[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &black, 1,
                                  &b.subresourceRange);
        }
        VkImageBlit blit = {
            .srcSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
            .srcOffsets = { { 0, 0, 0 }, { (int32_t)s_vk.width, (int32_t)s_vk.height, 1 } },
            .dstSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
            .dstOffsets = { { (int32_t)fit.x, (int32_t)fit.y, 0 },
                            { (int32_t)(fit.x + fit.w), (int32_t)(fit.y + fit.h), 1 } },
        };
        pvkCmdBlitImage(cb, s_vk.color.img, VK_IMAGE_LAYOUT_GENERAL,
                        s_vk.sc_images[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                        1, &blit, VK_FILTER_LINEAR);
    }""",
        ),
    ),
)

RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, VK_ROTATION_FILE_OVERLAY)
# ---------------------------------------------------------------------------
# Android pre-rotation of the ENGINE's Vulkan present (the active Android
# path: PS3RECOMP_VULKAN_ENGINE_SDL -> rsx_vulkan_engine.c, which includes
# this file). An Android landscape window reports currentTransform
# ROTATE_90/270; drawing upright into the buffer shows the game sideways
# (verified on TECNO Spark Go 1, Mali-G57). The overlay decides the
# pre-rotation at swap-chain creation, lays the present out on the upright
# canvas and encodes the turn into the blit's destination rectangle,
# falling back to IDENTITY when a driver reports a landscape extent it
# cannot pre-rotate into. PS3RECOMP_VK_ROT=90|270|180 overrides.
# ---------------------------------------------------------------------------

# The engine present pre-rotation (see the note in the first pair) plus the
# driver pipeline cache wiring (init after the device, save at shutdown): one
# overlay per file, fail-closed on the fork's own content hashes.
VK_ENGINE_ROTATION_FILE_OVERLAY = FileOverlay(
    path="libs/video/rsx_vulkan_encode.inc",
    base_sha256="e8182f4fea7aac7373f7fe04c3d9f874aab73655f6563e708565efa2a763e8f2",
    patched_sha256="bc0f089afe9063391db5faa8792be0b34e581315e5232ce7c0ec4c16848e5dd5",
    compile=False,   # included by rsx_vulkan_engine.c (SDL3 + Vulkan headers); the NDK/host build is the compile gate
    replacements=(
        (
         """    ci.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
    ci.preTransform = caps.currentTransform;
    ci.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
""",
         """    ci.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
    /* Android pre-rotation: a landscape window on a portrait panel reports
     * currentTransform ROTATE_90/270, and with that transform the compositor
     * rotates the buffer again before scanout. Drawing the frame upright into
     * the buffer therefore shows it sideways. Draw pre-rotated instead: the
     * blit's destination rectangle carries the rotation (see the present
     * below). A driver that reports a landscape extent together with a 90/270
     * transform cannot hold pre-rotated landscape content -- present upright
     * (IDENTITY) and let the compositor rotate. PS3RECOMP_VK_ROT=90|270|180
     * forces a direction when a driver disagrees with the auto choice. */
    { u32 rot = 0;
      const char* rotv = getenv("PS3RECOMP_VK_ROT");
      if (caps.currentTransform == VK_SURFACE_TRANSFORM_ROTATE_90_BIT_KHR) rot = 90;
      if (caps.currentTransform == VK_SURFACE_TRANSFORM_ROTATE_270_BIT_KHR) rot = 270;
      if (rotv && *rotv) { const int f = atoi(rotv); rot = (f == 90 || f == 180 || f == 270) ? (u32)f : 0;
                           s_rot_env = (f == 90 || f == 180 || f == 270) ? f : 0; }
      else s_rot_env = 0;
      if ((rot == 90 || rot == 270) && caps.currentExtent.width > caps.currentExtent.height) rot = 0;
      s_swap_rot = (int)rot;
      ci.preTransform = rot ? caps.currentTransform : VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    }
    ci.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
""",
        ),
        (
         """    s_swap_fmt = sf.format; s_swap_ext = caps.currentExtent;
    s_swap_n = 8;
""",
         """    s_swap_fmt = sf.format; s_swap_ext = caps.currentExtent;
    if (!s_headless)   /* every create: a recreated chain may report a different transform -- that is what a suddenly sideways frame needs named */
        fprintf(stderr, "[rsx engine/vulkan] swap chain %ux%u, pre-rot %d (surface transform %d)%s\\n",
                s_swap_ext.width, s_swap_ext.height, s_swap_rot, (int)caps.currentTransform,
                s_swap_rot ? "" : " -- the compositor rotates");
    s_swap_n = 8;
""",
        ),
        (
         """                float lvp[4]; int lrect[4];
                const int part = rsx_present_layout(src->w, src->h, s_swap_ext.width, s_swap_ext.height, lvp, lrect);
""",
         """                /* Pre-rotated (s_swap_rot): the frame lays out on the upright
                 * canvas -- the buffer's width and height swapped for a 90/270
                 * turn -- and the blit's destination rectangle below maps that
                 * placement into buffer coordinates with the rotation in it. */
                /* The driver cache file: written while the game runs, not
                 * only at shutdown -- a phone user swipes the app away and
                 * the shutdown path never comes. Every 10 s when new
                 * pipelines appeared; the create and the save share the
                 * cache lock. */
                { static double s_pso_last_save = 0.0;
                  if (s_pso_cache && s_pso_new > 0) {
                      const double now_ms = eng_now_ms();
                      if (now_ms - s_pso_last_save > 10000.0) {
                          s_pso_last_save = now_ms;
                          eng_pso_cache_save(1);
                      }
                  } }
                const u32 bw = s_swap_ext.width, bh = s_swap_ext.height;
                const u32 uw = (s_swap_rot == 90 || s_swap_rot == 270) ? bh : bw;
                const u32 uh = (s_swap_rot == 90 || s_swap_rot == 270) ? bw : bh;
                float lvp[4]; int lrect[4];
                const int part = rsx_present_layout(src->w, src->h, uw, uh, lvp, lrect);
""",
        ),
        (
         """                bl.dstOffsets[0].x = lrect[0]; bl.dstOffsets[0].y = lrect[1];
                bl.dstOffsets[1].x = lrect[0] + lrect[2]; bl.dstOffsets[1].y = lrect[1] + lrect[3]; bl.dstOffsets[1].z = 1;
""",
         """                if (s_swap_rot == 90) {
                    /* the content turns clockwise: frame top-left -> buffer top-right */
                    bl.dstOffsets[0].x = (int32_t)(bw - lrect[1] - lrect[3]);
                    bl.dstOffsets[0].y = (int32_t)lrect[0];
                    bl.dstOffsets[1].x = (int32_t)(bw - lrect[1]);
                    bl.dstOffsets[1].y = (int32_t)(lrect[0] + lrect[2]); bl.dstOffsets[1].z = 1;
                } else if (s_swap_rot == 270) {
                    /* counter-clockwise: frame top-left -> buffer bottom-left */
                    bl.dstOffsets[0].x = (int32_t)lrect[1];
                    bl.dstOffsets[0].y = (int32_t)(bh - lrect[0] - lrect[2]);
                    bl.dstOffsets[1].x = (int32_t)(lrect[1] + lrect[3]);
                    bl.dstOffsets[1].y = (int32_t)(bh - lrect[0]); bl.dstOffsets[1].z = 1;
                } else if (s_swap_rot == 180) {
                    bl.dstOffsets[0].x = (int32_t)(bw - lrect[0] - lrect[2]);
                    bl.dstOffsets[0].y = (int32_t)(bh - lrect[1] - lrect[3]);
                    bl.dstOffsets[1].x = (int32_t)(bw - lrect[0]);
                    bl.dstOffsets[1].y = (int32_t)(bh - lrect[1]); bl.dstOffsets[1].z = 1;
                } else {
                    bl.dstOffsets[0].x = lrect[0]; bl.dstOffsets[0].y = lrect[1];
                    bl.dstOffsets[1].x = lrect[0] + lrect[2]; bl.dstOffsets[1].y = lrect[1] + lrect[3];
                    bl.dstOffsets[1].z = 1;
                }
""",
        ),
        (
         """    if (s_display == od && s_win_w == ow && s_win_h == oh && s_vsync == ov && !hdr_new) return;""",
         """    { /* The panel's rotation row: PS3RECOMP_VK_ROT changed -- the swap chain
         * must be remade even though nothing else changed (the create below
         * re-reads the value and the present maps through the new turn). */
      const char* rotv = getenv("PS3RECOMP_VK_ROT");
      const int f = (rotv && *rotv) ? atoi(rotv) : 0;
      const int want = (f == 90 || f == 180 || f == 270) ? f : 0;
      if (want != s_rot_env) s_rot_env = want;
      else if (s_display == od && s_win_w == ow && s_win_h == oh && s_vsync == ov && !hdr_new) return;
    }""",
        ),
        (
         """        const VkResult pr = vkQueuePresentKHR(s_queue, &pi);
        if (pr == VK_ERROR_OUT_OF_DATE_KHR || pr == VK_SUBOPTIMAL_KHR) {
            vkDeviceWaitIdle(s_dev);
            eng_swapchain_create();
        }""",
         """        const VkResult pr = vkQueuePresentKHR(s_queue, &pi);
        if (pr == VK_ERROR_OUT_OF_DATE_KHR) {
            vkDeviceWaitIdle(s_dev);
            eng_swapchain_create();
        } else if (pr == VK_SUBOPTIMAL_KHR) {
            /* The presentation went through; the driver only prefers other
             * parameters, and the spec says the chain keeps presenting.
             * Recreating here remade the chain on most frames on Mali --
             * g10 counted 289 remakes inside a few hundred frames, each a
             * device wait that unpipelines everything -- so it is the next
             * true OUT_OF_DATE that remakes it instead. */
            static u32 sub_n;
            if (++sub_n % 60 == 1)
                fprintf(stderr, "[rsx engine/vulkan] present SUBOPTIMAL, chain kept (%u so far)\\n", sub_n);
        }""",
        ),
        (
         """    } else if (present_surface && !s_headless && s_swap) {
        vkDeviceWaitIdle(s_dev);
        eng_swapchain_create();
    }""",
         """    } else if (present_surface && !s_headless && s_swap) {
        static u32 acq_n;
        if (++acq_n % 60 == 1)
            fprintf(stderr, "[rsx engine/vulkan] acquire out of date, chain remade (%u so far)\\n", acq_n);
        vkDeviceWaitIdle(s_dev);
        eng_swapchain_create();
    }""",
        ),
        (
         """static int eng_swapchain_create(void);
static void eng_dump_frame(u32 surface);""",
         """/* The pre-rotation the current swap chain was created with (0 = none): the
 * present lays the frame on the upright canvas and encodes the turn into the
 * blit's destination rectangle (see eng_swapchain_create). This stands beside
 * the forward declaration, ABOVE eng_submit's use -- the definition of
 * eng_swapchain_create comes only after it. */
static int s_swap_rot;
static int s_rot_env;   /* the PS3RECOMP_VK_ROT value the current swap chain was created with (0 = auto) */
static int eng_swapchain_create(void);
static void eng_dump_frame(u32 surface);""",
        ),
        (
         """#define VK_LOAD_D(n) n = (PFN_##n)vkGetDeviceProcAddr(s_dev, #n);
    VK_DEVICE_FNS(VK_LOAD_D)
#undef VK_LOAD_D
    eng_stats_install();""",
         """#define VK_LOAD_D(n) n = (PFN_##n)vkGetDeviceProcAddr(s_dev, #n);
    VK_DEVICE_FNS(VK_LOAD_D)
#undef VK_LOAD_D
    eng_stats_install();
    /* The pipeline cache needs the loaded device functions, so it comes
     * here -- after VK_DEVICE_FNS(VK_LOAD_D) -- not right after
     * vkCreateDevice, where an earlier version of this overlay crashed
     * calling vkCreatePipelineCache through a NULL pointer. */
    eng_pso_cache_init();""",
        ),
        (
         """        memset(s_blk, 0, sizeof s_blk); s_nblk = 0;
        vkDestroyDevice(s_dev, NULL);""",
         """        memset(s_blk, 0, sizeof s_blk); s_nblk = 0;
        eng_pso_cache_save(1);
        if (s_pso_cache) { vkDestroyPipelineCache(s_dev, s_pso_cache, NULL); s_pso_cache = VK_NULL_HANDLE; }
        vkDestroyDevice(s_dev, NULL);""",
        ),
    ),
)

# The engine's driver pipeline cache (rsx_vulkan_engine.c): see the block
# comment in the replacement -- Mali/PowerVR recompile every pipeline each
# launch; demons-souls-recomp measured the fix's shape on Android (58 ms a
# pipeline -> 0.2 ms warm, 21 -> 0 hitches in a walk). Default on for
# __ANDROID__, RSX_VK_PIPELINE_CACHE=0 turns it off.
VK_ENGINE_PSOCACHE_FILE_OVERLAY = FileOverlay(
    path="libs/video/rsx_vulkan_engine.c",
    base_sha256="48b5dca38789d178d3c3a661c6cbbd8c71bc45b54c569cc55c8a0a6856a08c8c",
    patched_sha256="6244324e3a8bdd143bdc7344c9cfade6f810aa9773f384b9611a3e84c3b338fc",
    compile=False,   # compiled by the NDK/host build with SDL3 + Vulkan headers; CI compiles it too
    replacements=(
        (
         """    X(vkCreateGraphicsPipelines) X(vkDestroyPipeline) X(vkCreateQueryPool) X(vkDestroyQueryPool) \\
    X(vkCmdBeginRendering)""",
         """    X(vkCreateGraphicsPipelines) X(vkDestroyPipeline) X(vkCreateQueryPool) X(vkDestroyQueryPool) \\
    X(vkCreatePipelineCache) X(vkGetPipelineCacheData) X(vkDestroyPipelineCache) \\
    X(vkCmdBeginRendering)""",
        ),
        (
         """static VkDevice s_dev;
static VkQueue s_queue; static u32 s_qfam;""",
         """static VkDevice s_dev;
/* ---- the driver's pipeline cache (RSX_VK_PIPELINE_CACHE) ------------------ */
/* Mali, PowerVR and friends keep no disk cache of compiled pipelines: every
 * launch recompiled the same programs -- about 58 ms a pipeline, felt as
 * hitches while new scenes come up and seconds of warm-up CPU (the demons
 * souls port measured exactly this shape on Android; a cached pipeline
 * builds in 0.2 ms). The engine keeps its own VkPipelineCache: created at
 * device init from $PS3RECOMP_SPIRV_CACHE/vkpipelines.<vendor>-<device>-<dr
 * iver>.bin when the file's driver UUID matches, handed to every pipeline
 * build (the one vkCreateGraphicsPipelines call, serialised on the cache
 * lock because the warm-up threads build concurrently), and written back
 * atomically -- every 256 new pipelines, and once at shutdown. On by
 * default on Android; RSX_VK_PIPELINE_CACHE=0 turns it off. */
static VkPipelineCache s_pso_cache;
static long s_pso_new;
static char s_pso_cache_path[512];
#ifdef _WIN32
static SRWLOCK s_pso_lock = SRWLOCK_INIT;
#define PSO_LOCK()   AcquireSRWLockExclusive(&s_pso_lock)
#define PSO_UNLOCK() ReleaseSRWLockExclusive(&s_pso_lock)
#else
static pthread_mutex_t s_pso_lock = PTHREAD_MUTEX_INITIALIZER;
#define PSO_LOCK()   pthread_mutex_lock(&s_pso_lock)
#define PSO_UNLOCK() pthread_mutex_unlock(&s_pso_lock)
#endif

static void eng_pso_le32(u8* p, u32 v) { p[0] = (u8)v; p[1] = (u8)(v >> 8); p[2] = (u8)(v >> 16); p[3] = (u8)(v >> 24); }

/* A cache file only helps while its driver is the same one: the version-one
 * header carries vendor/device/UUID, and a mismatched seed is discarded. */
static void eng_pso_cache_path(void)
{
    const char* base = getenv("PS3RECOMP_SPIRV_CACHE");
    if (!base || !*base) return;
    snprintf(s_pso_cache_path, sizeof s_pso_cache_path,
             "%s/vkpipelines.%u-%u-%u.bin", base, s_props.vendorID, s_props.deviceID,
             s_props.driverVersion);
}

static void eng_pso_cache_init(void)
{
    int on = 0;
#ifdef __ANDROID__
    on = 1;
#endif
    const char* e = getenv("RSX_VK_PIPELINE_CACHE");
    if (e) on = e[0] == '1';
    if (!on || !s_dev) return;
    eng_pso_cache_path();
    if (!s_pso_cache_path[0]) return;
    u8* seed = NULL;
    size_t seed_n = 0;
    FILE* f = fopen(s_pso_cache_path, "rb");
    if (f) {
        fseek(f, 0, SEEK_END); const long n = ftell(f); fseek(f, 0, SEEK_SET);
        if (n >= 32 && n <= (64L << 20)) {
            seed = (u8*)malloc((size_t)n);
            if (seed && fread(seed, 1, (size_t)n, f) == (size_t)n) {
                u8 v[4], d[4];
                eng_pso_le32(v, s_props.vendorID); eng_pso_le32(d, s_props.deviceID);
                if (seed[4] != 1 ||                       /* headerVersion one */
                    memcmp(seed + 8,  v, 4) || memcmp(seed + 12, d, 4) ||
                    memcmp(seed + 16, s_props.pipelineCacheUUID, VK_UUID_SIZE)) seed_n = 0;
                else seed_n = (size_t)n;
            }
        }
        fclose(f);
    }
    VkPipelineCacheCreateInfo ci = { VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO };
    ci.pInitialData = seed_n ? seed : NULL;
    ci.initialDataSize = seed_n;
    if (vkCreatePipelineCache(s_dev, &ci, NULL, &s_pso_cache) != VK_SUCCESS) {
        ci.pInitialData = NULL; ci.initialDataSize = 0;
        if (vkCreatePipelineCache(s_dev, &ci, NULL, &s_pso_cache) != VK_SUCCESS)
            s_pso_cache = VK_NULL_HANDLE;
    }
    free(seed);
    if (s_pso_cache)
        fprintf(stderr, "[rsx engine/vulkan] pipeline cache: %s (%u bytes seed)\\n",
                s_pso_cache_path, (unsigned)seed_n);
}

static void eng_pso_cache_save(int force)
{
    if (!s_pso_cache || !s_pso_cache_path[0]) return;
    if (!force && s_pso_new < 256) return;    /* not enough new to be worth a write */
    PSO_LOCK();
    const long new_now = s_pso_new;
    s_pso_new = 0;
    size_t n = 0;
    if (vkGetPipelineCacheData(s_dev, s_pso_cache, &n, NULL) == VK_SUCCESS && n >= 32) {
        void* blob = malloc(n);
        if (blob && vkGetPipelineCacheData(s_dev, s_pso_cache, &n, blob) == VK_SUCCESS && n >= 32) {
            char tmp[560];
            snprintf(tmp, sizeof tmp, "%s.tmp", s_pso_cache_path);
            FILE* f = fopen(tmp, "wb");
            if (f) {
                const size_t w = fwrite(blob, 1, n, f);
                fclose(f);
                if (w == n) {
#ifdef _WIN32
                    remove(s_pso_cache_path);   /* rename will not replace there */
#endif
                    if (rename(tmp, s_pso_cache_path) == 0)
                        fprintf(stderr, "[rsx engine/vulkan] pipeline cache saved (%u bytes, %ld new)\\n",
                                (unsigned)n, new_now);
                } else remove(tmp);
            }
        }
        free(blob);
    }
    PSO_UNLOCK();
}

static void eng_pso_cache_note_new(void)
{
    if (!s_pso_cache) return;
    s_pso_new++;
    if (s_pso_new >= 256) eng_pso_cache_save(1);
}
static VkQueue s_queue; static u32 s_qfam;
""",
        ),
        (
         """    VkPipeline pso = VK_NULL_HANDLE;
    const VkResult r = vkCreateGraphicsPipelines(s_dev, VK_NULL_HANDLE, 1, &gi, NULL, &pso);
    if (r != VK_SUCCESS) {
        static int n = 0;
        if (n < 16 && ++n) fprintf(stderr, "[rsx engine/vulkan] pipeline failed: %d\\n", (int)r);
        return VK_NULL_HANDLE;
    }
    return pso;""",
         """    VkPipeline pso = VK_NULL_HANDLE;
    /* The driver cache (see its note above), serialised with the save lock:
     * the warm-up threads build concurrently and a VkPipelineCache wants one
     * writer. */
    PSO_LOCK();
    const VkResult r = vkCreateGraphicsPipelines(s_dev, s_pso_cache, 1, &gi, NULL, &pso);
    PSO_UNLOCK();
    if (r != VK_SUCCESS) {
        static int n = 0;
        if (n < 16 && ++n) fprintf(stderr, "[rsx engine/vulkan] pipeline failed: %d\\n", (int)r);
        return VK_NULL_HANDLE;
    }
    eng_pso_cache_note_new();
    return pso;""",
        ),
    ),
)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, VK_ENGINE_ROTATION_FILE_OVERLAY)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, VK_ENGINE_PSOCACHE_FILE_OVERLAY)

AUDIO_QUEUE_FILE_OVERLAY = FileOverlay(
    path="libs/audio/cellAudio.c",
    base_sha256="58b026308ed925e5a7894387b2fc2accaf66dd5b48579509625db708b5db6f52",
    patched_sha256="d8f785bc80010a109cb4917044c5bef7d8a30933371e0d14366024df676a9e37",
    compile=False,   # compiled inside the runtime build; the sha check is the gate here
    replacements=(
        (
         """    int target = 8;
    { const char* e = getenv("AUDIO_QUEUE_BLOCKS"); if (e && atoi(e) > 0) target = atoi(e); }""",
         """    int target = 8;
    { const char* e = getenv("AUDIO_QUEUE_BLOCKS"); if (e && atoi(e) > 0) target = atoi(e); }
    /* PS3_AUDIO_BUF_MS is real on this path too: the queue depth in ms
     * (5.33 ms a block). The 8-block default ran dry on Android whenever
     * the guest hitched past ~43 ms -- g11 measured frame worsts at 110 ms
     * in game -- and that is heard as the frozen, crackling sound the
     * round-9 report names. 160 ms (30 blocks) swallows them. */
    { const char* e = getenv("PS3_AUDIO_BUF_MS"); const long ms = e ? atol(e) : 0;
      if (ms >= 20 && ms <= 500)
          target = (int)((long long)ms * CELL_AUDIO_SAMPLE_RATE / (1000ll * CELL_AUDIO_BLOCK_SAMPLES)); }""",
        ),
        (
         """    int rate_on = getenv("AUDIO_RATE") ? 1 : 0;""",
         """    int rate_on = getenv("AUDIO_RATE") ? 1 : 0;
    { const char* e = getenv("AUDIO_RATE");
      if (e && e[0] == '0') rate_on = 0;
#if defined(__ANDROID__)
      else if (!e) rate_on = 1;   /* the dry counter is how a device log proves the audio fix */
#endif
    }""",
        ),
        (
'    struct timespec r0 = t0; unsigned rn = 0, dry = 0;',
"    struct timespec r0 = t0; unsigned rn = 0, dry = 0;\n    /* g14 follow-up: the phone reports the sound dying completely after a\n     * while, yet the exported log ends healthy -- blocks/s exact, dry 0,\n     * the queue at its 160 ms target. Everything up to the SDL stream is\n     * alive; what stopped is the DEVICE taking from it. That happens when\n     * Android pauses the stream (the app lost focus for one of the\n     * reported millisecond screen flashes) or the AAudio device goes away\n     * and SDL's reopen lands paused: the queue sits full forever, nothing\n     * in the old code ever nudged it, and the phone stays silent. Track\n     * how long the device has taken nothing and kick it. */\n    int stall_ms = 0, stall_healed = 0;",
        ),
        (
'        } else if (audio_backend_room() >= 0) {   /* a device is open */\n            const u32 queued = audio_backend_queued_samples();\n            if (queued >= (u32)target * CELL_AUDIO_BLOCK_SAMPLES) { usleep(1000); continue; }\n            if (queued == 0 && blocks > (unsigned long long)target) dry++;',
'        } else if (audio_backend_room() >= 0) {   /* a device is open */\n            const u32 queued = audio_backend_queued_samples();\n            if (queued >= (u32)target * CELL_AUDIO_BLOCK_SAMPLES) {\n                stall_ms += 1;\n#if AUDIO_BACKEND_SDL\n                /* 1.5 s of a full queue: the system paused us -- resume.\n                 * 5 s and every 5 s after: the stream itself is rotten\n                 * (a dead AAudio device, a reopen that landed paused) --\n                 * build a fresh one, same format, resumed. Each step\n                 * logs, so the next device log names the exact sickness. */\n                if (stall_ms == 1500) {\n                    fprintf(stderr, "[audio-dev] output stalled %.1f s (queued %u, dev %u, paused %d) -- resume\\n",\n                            stall_ms / 1000.0, queued,\n                            SDL_GetAudioStreamDevice(s_sdl_audio_stream),\n                            s_sdl_audio_stream ? (int)SDL_AudioStreamDevicePaused(s_sdl_audio_stream) : -1);\n                    SDL_ResumeAudioStreamDevice(s_sdl_audio_stream);\n                    stall_healed = 1;\n                } else if (stall_ms >= 5000 && stall_ms % 5000 == 0) {\n                    fprintf(stderr, "[audio-dev] output still stalled %d ms -- rebuilding the stream\\n", stall_ms);\n                    SDL_DestroyAudioStream(s_sdl_audio_stream);\n                    s_sdl_audio_stream = NULL;\n                    if (audio_backend_init() != 0)\n                        fprintf(stderr, "[audio-dev] rebuild failed: %s\\n", SDL_GetError());\n                    stall_healed = 1;\n                }\n#endif\n                usleep(1000);\n                continue;\n            }\n#if AUDIO_BACKEND_SDL\n            if (stall_ms) {\n                if (stall_healed)\n                    fprintf(stderr, "[audio-dev] output recovered after %d ms (queued %u, dev %u, paused %d)\\n",\n                            stall_ms, queued, SDL_GetAudioStreamDevice(s_sdl_audio_stream),\n                            s_sdl_audio_stream ? (int)SDL_AudioStreamDevicePaused(s_sdl_audio_stream) : -1);\n                stall_ms = 0; stall_healed = 0;\n            }\n#endif\n            if (queued == 0 && blocks > (unsigned long long)target) dry++;',
        ),
        (
'        } else {\n            struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);',
'        } else {\n#if AUDIO_BACKEND_SDL\n            /* No device at all: a stream that failed to open or a rebuild\n             * that did. Keep mixing on the clock (the game runs) and try\n             * the stream again every 5 s instead of staying silent. */\n            { static int retry_ms = 0;\n              if (++retry_ms >= 5000) { retry_ms = 0;\n                  fprintf(stderr, "[audio-dev] no output device -- retrying the stream\\n");\n                  audio_backend_init(); } }\n#endif\n            struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);',
        ),
        (
'                fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples\\n",\n                        rn / el, dry, audio_backend_queued_samples());',
'#if AUDIO_BACKEND_SDL\n                fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples, dev %u paused %d\\n",\n                        rn / el, dry, audio_backend_queued_samples(),\n                        SDL_GetAudioStreamDevice(s_sdl_audio_stream),\n                        s_sdl_audio_stream ? (int)SDL_AudioStreamDevicePaused(s_sdl_audio_stream) : -1);\n#else\n                fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples\\n",\n                        rn / el, dry, audio_backend_queued_samples());\n#endif',
        ),
        (
'static void audio_backend_wait(void) { SDL_Delay(1); }',
"static void audio_backend_wait(void) { SDL_Delay(1); }\n\n/* Test hook (audio_selftest / CI): the harness must pause the LOGICAL\n * device behind our stream the way Android's focus loss does -- physical\n * ids cannot be paused, and the stream is private. Returns the SDL3 audio\n * stream the SDL backend mixed into, or NULL (other backends). */\nvoid* cellAudio_test_stream(void)\n{\n#if AUDIO_BACKEND_SDL\n    return (void*)s_sdl_audio_stream;\n#else\n    return NULL;\n#endif\n}",
        ),
        (
'        { static int pk_on = -1; if (pk_on < 0) pk_on = getenv("AUDIO_PEAK") ? 1 : 0;\n          if (pk_on) {\n              const float pk = audio_mix_peak(); if (pk > peak) peak = pk;\n              if (++peak_blocks % 188 == 0) { fprintf(stderr, "[audio-peak] %lu s: peak %.4f\\n", peak_blocks / 188, peak); peak = 0.0f; }\n          } }',
'        { static int pk_on = -1;\n          if (pk_on < 0) { const char* e = getenv("AUDIO_PEAK"); if (e) pk_on = (e[0] == \'0\') ? 0 : 1;\n#if defined(__ANDROID__)\n            else pk_on = 1;   /* the loudness meter is how a device log proves the game still produces audio */\n#endif\n            if (pk_on < 0) pk_on = 0; }\n          if (pk_on) {\n              const float pk = audio_mix_peak(); if (pk > peak) peak = pk;\n              if (++peak_blocks % 188 == 0) { fprintf(stderr, "[audio-peak] %lu s: peak %.4f\\n", peak_blocks / 188, peak); peak = 0.0f; }\n          } }',
        ),
        (
'    int clock_paced = 0;\n    { const char* e = getenv("AUDIO_PACE"); if (e && e[0] == \'c\') clock_paced = 1; }',
'    int clock_paced = 0;\n    { const char* e = getenv("AUDIO_PACE"); if (e && e[0] == \'c\') clock_paced = 1;\n#if defined(__ANDROID__)\n      else if (!e) clock_paced = 1;   /* AAudio pulls 960-frame bursts: pacing on the\n                                       * queue fires the guest\'s one-deep notify queue\n                                       * in bursts of three, FMOD drops the surplus,\n                                       * writes fall behind consumption and the mix\n                                       * reads stale ring blocks -- the garble g16\n                                       * named. The clock keeps one notify per\n                                       * 5.33 ms period, as the PS3 does; audio_pace.h\n                                       * is the Windows cure, same disease.\n                                       * AUDIO_PACE=q returns to the queue. */\n#endif\n    }',
        ),
        (
'            const u32 queued_blocks = has_device\n                ? audio_backend_queued_samples() / CELL_AUDIO_BLOCK_SAMPLES : 0;',
'            const u32 queued_blocks = has_device\n                ? audio_backend_queued_samples() / CELL_AUDIO_BLOCK_SAMPLES : 0;\n#if AUDIO_BACKEND_SDL\n            /* The clock branch\'s self-heal: a paused device (Android\'s focus\n             * loss) pins the queue at the HI watermark, which SKIPs look\n             * exactly like a healthy drift guard -- watch SDL\'s own pause\n             * flag every ~0.5 s instead of guessing from the queue. */\n            { static int wd = 0, paused_ms = 0;\n              if (++wd >= 94) { wd = 0;\n                  if (s_sdl_audio_stream && SDL_AudioStreamDevicePaused(s_sdl_audio_stream)) {\n                      paused_ms += 500;\n                      if (paused_ms == 500)\n                          fprintf(stderr, "[audio-dev] device paused (queued %u blk) -- resume\\n", queued_blocks);\n                      SDL_ResumeAudioStreamDevice(s_sdl_audio_stream);\n                      if (paused_ms >= 5000 && paused_ms % 5000 == 0) {\n                          fprintf(stderr, "[audio-dev] still paused %d ms -- rebuilding the stream\\n", paused_ms);\n                          SDL_DestroyAudioStream(s_sdl_audio_stream);\n                          s_sdl_audio_stream = NULL;\n                          if (audio_backend_init() != 0)\n                              fprintf(stderr, "[audio-dev] rebuild failed: %s\\n", SDL_GetError());\n                      }\n                  } else if (paused_ms) {\n                      fprintf(stderr, "[audio-dev] pause cleared after %d ms\\n", paused_ms);\n                      paused_ms = 0;\n                  }\n              } }\n#endif',
        ),
        (
'        { static int s_gaps = -1; if (s_gaps < 0) s_gaps = getenv("AUDIO_GAPS") ? 1 : 0;',
'        { static int s_gaps = -1;\n          if (s_gaps < 0) { const char* e = getenv("AUDIO_GAPS"); if (e) s_gaps = (e[0] == \'0\') ? 0 : 1;\n#if defined(__ANDROID__)\n            else s_gaps = 1;   /* blocks the game did not write in time are heard as\n                                * the garble; the counter is how the log proves or\n                                * clears the notify-drop theory (g16) */\n#endif\n            if (s_gaps < 0) s_gaps = 0; }',
        ),
        (
'              static unsigned cap = 0; if (!cap) { const char* e = getenv("AUDIO_GAPS"); cap = (e && atoi(e) > 1) ? (unsigned)atoi(e) : 400u; }',
'              static unsigned cap = 0;\n              if (!cap) { const char* e = getenv("AUDIO_GAPS");\n#if defined(__ANDROID__)\n                  cap = (e && atoi(e) > 1) ? (unsigned)atoi(e) : 40u;\n#else\n                  cap = (e && atoi(e) > 1) ? (unsigned)atoi(e) : 400u;\n#endif\n              }',
        ),
        (
'#if AUDIO_BACKEND_SDL\n                fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples, dev %u paused %d\\n",\n                        rn / el, dry, audio_backend_queued_samples(),\n                        SDL_GetAudioStreamDevice(s_sdl_audio_stream),\n                        s_sdl_audio_stream ? (int)SDL_AudioStreamDevicePaused(s_sdl_audio_stream) : -1);\n#else\n                fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples\\n",\n                        rn / el, dry, audio_backend_queued_samples());\n#endif',
'#if AUDIO_BACKEND_SDL\n                { static unsigned long long gg0, gb0;\n                  fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples, gaps %llu (%llu blk), dev %u paused %d\\n",\n                          rn / el, dry, audio_backend_queued_samples(),\n                          g_audio_gaps - gg0, g_audio_gap_blocks - gb0,\n                          SDL_GetAudioStreamDevice(s_sdl_audio_stream),\n                          s_sdl_audio_stream ? (int)SDL_AudioStreamDevicePaused(s_sdl_audio_stream) : -1);\n                  gg0 = g_audio_gaps; gb0 = g_audio_gap_blocks; }\n#else\n                fprintf(stderr, "[audio-rate] %.1f blocks/s (real time 187.5), queue ran dry %u times, queued %u samples\\n",\n                        rn / el, dry, audio_backend_queued_samples());\n#endif',
        ),
        (
'static void audio_dump_mix(void)\n{\n    static FILE* wf = (FILE*)-1;\n    if (wf == (FILE*)-1) { const char* e = getenv("AUDIO_WAV"); wf = e ? fopen(e, "wb") : NULL; }\n    if (wf) fwrite(s_mix_buffer, sizeof(float), CELL_AUDIO_BLOCK_SAMPLES * 2, wf);\n}',
'static void audio_dump_mix(void)\n{\n    /* Round 15: the mix capture is a settings-panel action (Захват звука),\n     * so AUDIO_WAV is re-read every ~2 s instead of once at the first\n     * block -- a new path starts a fresh file, unsetting closes it. */\n    static FILE* wf = NULL;\n    static char wf_path[512] = "";\n    static int since_check = 0;\n    if (++since_check >= 37) {                       /* 37 blocks ≈ 2 s */\n        since_check = 0;\n        const char* e = getenv("AUDIO_WAV");\n        const int want = e && e[0] && strlen(e) < sizeof wf_path;\n        if (want && strcmp(wf_path, e) != 0) {\n            if (wf) fclose(wf);\n            wf = fopen(e, "wb");\n            snprintf(wf_path, sizeof wf_path, "%s", e);\n        } else if (!want && wf) {\n            fclose(wf); wf = NULL; wf_path[0] = 0;\n        }\n    }\n    if (wf) fwrite(s_mix_buffer, sizeof(float), CELL_AUDIO_BLOCK_SAMPLES * 2, wf);\n}',
        ),
        (
'        { static FILE* rf = (FILE*)-1;\n          if (rf == (FILE*)-1) { const char* e = getenv("AUDIO_PORT_RAW"); rf = e ? fopen(e, "wb") : NULL; }\n          if (rf && p != 0) {\n              u32 hdr[2] = { (u32)p, block_idx };\n              fwrite(hdr, 4, 2, rf);\n              for (u32 k = 0; k < CELL_AUDIO_BLOCK_SAMPLES * nch; k++) {\n                  float f = ld_be_f32(&src[k]); fwrite(&f, 4, 1, rf); }\n          } }',
'        { /* Round 15: re-read every ~2 s like the mix capture, and take\n           * port 0 too when AUDIO_PORT_RAW0=1 -- the game\'s voice output\n           * (FMOD\'s mixed stereo) is port 0, and B-022\'s buzz is a defect\n           * in what it WRITES, so the capture has to include it. */\n          static FILE* rf = NULL;\n          static int take0 = -1;\n          static int since_check = 0;\n          if (++since_check >= 37) { since_check = 0;\n              const char* e = getenv("AUDIO_PORT_RAW");\n              if (e && e[0]) {\n                  if (!rf) rf = fopen(e, "wb");\n                  const char* e0 = getenv("AUDIO_PORT_RAW0");\n                  take0 = e0 && e0[0] == \'1\';\n              } else if (rf) { fclose(rf); rf = NULL; take0 = -1; }\n          }\n          if (rf && (p != 0 || take0 == 1)) {\n              u32 hdr[2] = { (u32)p, block_idx };\n              fwrite(hdr, 4, 2, rf);\n              for (u32 k = 0; k < CELL_AUDIO_BLOCK_SAMPLES * nch; k++) {\n                  float f = ld_be_f32(&src[k]); fwrite(&f, 4, 1, rf); }\n          } }',
        ),
    ),
)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, AUDIO_QUEUE_FILE_OVERLAY)

SPU_TASKSYS_DIAG_FILE_OVERLAY = FileOverlay(
    path="runtime/spu/spu_channels.c",
    base_sha256="267712893074a6eb80cbf9a31b0805af26178ef187b6ef29513d04d35d260657",
    patched_sha256="997858f89f1bded33ab0445413f020771221736850f2bef6ea84842d72f73125",
    compile=False,
    replacements=(
        (
'    { static int s_sa = -1; if (s_sa < 0) s_sa = getenv("YDKJ_SYSCALL_ARG") ? 1 : 0;\n      if (s_sa) { static int _n = 0; if (PS3_LOG_FIRST(_n, 40)) {',
'    { static int s_sa = -1;\n      if (s_sa < 0) { const char* e = getenv("YDKJ_SYSCALL_ARG"); if (e) s_sa = (e[0] == \'0\') ? 0 : 1;\n#if defined(__ANDROID__)\n        else s_sa = 1;   /* B-022: the unknown num=0 SPURS task needs its LS argument\n                          * named from a device log; the 40-line budget keeps the\n                          * log readable */\n#endif\n        if (s_sa < 0) s_sa = 0; }\n      if (s_sa) { static int _n = 0; if (PS3_LOG_FIRST(_n, 40)) {',
        ),
    ),
)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, SPU_TASKSYS_DIAG_FILE_OVERLAY)

# B-022 round 17: the device capture proved the buzz is in the PCM the guest
# WRITES to port 0 (ring healthy, mix byte-exact, SPU idle) -- so the next
# fork is data-vs-code: hash every byte the game reads, per fd, digest logged
# at close; recomp.yml hashes the ISO's own files as the reference side.
SYS_FS_DIGEST_FILE_OVERLAY = FileOverlay(
    path="runtime/ppu/ppu_fs.cpp",
    base_sha256="dd16e7da6d6a1bb38bdb74abd0d180cb34c15b8fd737d3f032cd9901af662593",
    patched_sha256="46a20b9f8642702ab4d46f7b7a5a6d3043fe8030b9a9b368c0a71785b32b5f33",
    compile=False,   # g++ -fsyntax-only clean (stub ppu_recomp.h); logic harness vs hashlib PASS
    replacements=(
        (
        'static void cellFsOpen(ppu_context* ctx)\n{\n    char gpath[1024], hpath[1100];',
        '/* --- AUDIO_FS_DIGEST (B-022): SHA-256 of everything the game reads --------\n * The device capture (ia3-diag) proved the elephant-voice buzz is in the PCM\n * the guest itself WRITES into the port-0 ring: the ring is healthy, the mix\n * equals port 0 byte-exactly, the SPU is idle during play, the file reads\n * complete -- so the garble is inside the content the guest computes from its\n * banks. A bank corrupted on the phone (bad download/copy) would decode to\n * exactly that. Hash every byte read, per fd, and log the digest at close:\n * matching the digests against the ISO\'s own file hashes (recomp.yml emits\n * them) decides data-vs-code in one step. Android defaults on; \'0\' disables. */\nstruct FsDigest { uint32_t h[8]; uint64_t bits; uint8_t buf[64]; uint32_t fill; int active; };\nstatic FsDigest g_fs_digest[FS_MAX];\n\nstatic inline uint32_t dg_ror(uint32_t x, int r) { return (x >> r) | (x << (32 - r)); }\n\nstatic void fs_sha256_init(FsDigest* d)\n{\n    static const uint32_t H0[8] = { 0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,\n                                    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19 };\n    memcpy(d->h, H0, sizeof H0);\n    d->bits = 0; d->fill = 0; d->active = 1;\n}\n\nstatic void fs_sha256_block(FsDigest* d, const uint8_t* p)\n{\n    static const uint32_t K[64] = {\n        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,\n        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,\n        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,\n        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,\n        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,\n        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,\n        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,\n        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2 };\n    uint32_t w[64];\n    for (int i = 0; i < 16; i++)\n        w[i] = ((uint32_t)p[i*4] << 24) | ((uint32_t)p[i*4+1] << 16) |\n               ((uint32_t)p[i*4+2] << 8) | (uint32_t)p[i*4+3];\n    for (int i = 16; i < 64; i++) {\n        uint32_t s0 = dg_ror(w[i-15], 7) ^ dg_ror(w[i-15], 18) ^ (w[i-15] >> 3);\n        uint32_t s1 = dg_ror(w[i-2], 17) ^ dg_ror(w[i-2], 19) ^ (w[i-2] >> 10);\n        w[i] = w[i-16] + s0 + w[i-7] + s1;\n    }\n    uint32_t a=d->h[0],b=d->h[1],c=d->h[2],dd=d->h[3],e=d->h[4],f=d->h[5],g=d->h[6],h=d->h[7];\n    for (int i = 0; i < 64; i++) {\n        uint32_t S1 = dg_ror(e,6) ^ dg_ror(e,11) ^ dg_ror(e,25);\n        uint32_t ch = (e & f) ^ (~e & g);\n        uint32_t t1 = h + S1 + ch + K[i] + w[i];\n        uint32_t S0 = dg_ror(a,2) ^ dg_ror(a,13) ^ dg_ror(a,22);\n        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);\n        uint32_t t2 = S0 + maj;\n        h=g; g=f; f=e; e=dd+t1; dd=c; c=b; b=a; a=t1+t2;\n    }\n    d->h[0]+=a; d->h[1]+=b; d->h[2]+=c; d->h[3]+=dd;\n    d->h[4]+=e; d->h[5]+=f; d->h[6]+=g; d->h[7]+=h;\n}\n\nstatic void fs_sha256_update(FsDigest* d, const uint8_t* p, size_t n)\n{\n    if (!d->active) return;\n    d->bits += (uint64_t)n * 8;\n    while (n) {\n        uint32_t take = (uint32_t)(64 - d->fill < n ? 64 - d->fill : n);\n        memcpy(d->buf + d->fill, p, take);\n        d->fill += take; p += take; n -= take;\n        if (d->fill == 64) { fs_sha256_block(d, d->buf); d->fill = 0; }\n    }\n}\n\nstatic void fs_sha256_final(FsDigest* d, uint8_t out[32])\n{\n    uint64_t bits = d->bits;\n    uint8_t pad = 0x80, z = 0;\n    fs_sha256_update(d, &pad, 1);\n    d->bits = bits;\n    while (d->fill != 56) fs_sha256_update(d, &z, 1);\n    d->bits = bits;\n    uint8_t lenb[8];\n    for (int i = 0; i < 8; i++) lenb[i] = (uint8_t)(bits >> (56 - i*8));\n    memcpy(d->buf + 56, lenb, 8);\n    fs_sha256_block(d, d->buf);\n    d->fill = 0;\n    for (int i = 0; i < 8; i++) {\n        out[i*4]   = (uint8_t)(d->h[i] >> 24);\n        out[i*4+1] = (uint8_t)(d->h[i] >> 16);\n        out[i*4+2] = (uint8_t)(d->h[i] >> 8);\n        out[i*4+3] = (uint8_t)(d->h[i]);\n    }\n    d->active = 0;\n}\n\nstatic void audio_fs_digest_open(int fd)\n{\n    if (fd < 0 || fd >= FS_MAX) return;\n    memset(&g_fs_digest[fd], 0, sizeof g_fs_digest[fd]);\n}\n\nstatic void audio_fs_digest_update(int fd, const void* p, size_t n)\n{\n    if (fd < 0 || fd >= FS_MAX || !p || !n) return;\n    FsDigest* d = &g_fs_digest[fd];\n    if (!d->active) fs_sha256_init(d);\n    fs_sha256_update(d, (const uint8_t*)p, n);\n}\n\nstatic void audio_fs_digest_close(int fd)\n{\n    if (fd < 0 || fd >= FS_MAX || !g_fs_digest[fd].active) return;\n    FsDigest* d = &g_fs_digest[fd];\n    uint64_t bytes = d->bits / 8;\n    uint8_t o[32]; char hex[65];\n    static const char* HG = "0123456789abcdef";\n    fs_sha256_final(d, o);\n    for (int i = 0; i < 32; i++) { hex[i*2] = HG[o[i] >> 4]; hex[i*2+1] = HG[o[i] & 15]; }\n    hex[64] = 0;\n    fprintf(stderr, "[fs] sha256 fd=%d path=\'%s\' bytes=%llu digest=%s\\n",\n            fd, g_fd_path[fd], (unsigned long long)bytes, hex);\n}\n\nstatic void cellFsOpen(ppu_context* ctx)\n{\n    char gpath[1024], hpath[1100];',
        ),
        (
        '    if (fd >= 0 && fd < FS_MAX) { strncpy(g_fd_path[fd], gpath, sizeof g_fd_path[fd]-1); g_fd_path[fd][sizeof g_fd_path[fd]-1]=0; }\n',
        '    if (fd >= 0 && fd < FS_MAX) { strncpy(g_fd_path[fd], gpath, sizeof g_fd_path[fd]-1); g_fd_path[fd][sizeof g_fd_path[fd]-1]=0; }\n    audio_fs_digest_open(fd);\n',
        ),
        (
        '    size_t n = fread(vm_base + buf, 1, (size_t)nbytes, f);   /* raw bytes, no swap */\n',
        '    size_t n = fread(vm_base + buf, 1, (size_t)nbytes, f);   /* raw bytes, no swap */\n    { /* AUDIO_FS_DIGEST: feed the read into the fd\'s running digest (B-022). */\n      static int s_dg = -1;\n      if (s_dg < 0) { const char* e = getenv("AUDIO_FS_DIGEST");\n#if defined(__ANDROID__)\n                      s_dg = (e && e[0] == \'0\') ? 0 : 1;   /* on unless explicitly disabled */\n#else\n                      s_dg = (e && e[0] == \'1\') ? 1 : 0;   /* opt-in elsewhere */\n#endif\n      }\n      if (s_dg && n) audio_fs_digest_update(fd, vm_base + buf, n); }\n',
        ),
        (
        '            __atomic_store_n(&g_files[fd], (FILE*)nullptr, __ATOMIC_RELEASE);\n            g_fd_usm[fd] = 0; g_fd_dir[fd] = 0;\n',
        '            __atomic_store_n(&g_files[fd], (FILE*)nullptr, __ATOMIC_RELEASE);\n            g_fd_usm[fd] = 0; g_fd_dir[fd] = 0;\n            audio_fs_digest_close(fd);\n',
        ),
    ),
)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, SYS_FS_DIGEST_FILE_OVERLAY)

SYS_WAIT_SEM_THROTTLE_FILE_OVERLAY = FileOverlay(
    path="runtime/syscalls/sys_semaphore.c",
    base_sha256="dc31a8e137169c2ca0ff04e69e0497a0d7f425fe8d11948aa91ccab2534bee65",
    patched_sha256="beb8c2a7919bc6a48343bf8b3c688f3707a50b69d88f8e3a85d87d1a69990947",
    compile=False,
    replacements=(
        (
         """      else if (!st && ps3_log_verbose())
        fprintf(stderr, "[WAIT] semaphore_wait(sem=%u timeout=%llu)\\n", sem_id, (unsigned long long)timeout_us); }""",
         """      /* Verbose throttled to 30 prints: the mixer paces this call at 120 Hz
         * and the audio path adds its own, so an hour of verbose logging
         * here was tens of thousands of synchronous file writes -- g12
         * measured hitches up to 139 ms and a phone-wide jank with the
         * stamp on (the file is flushed every 50 ms). The first 30 keep
         * the diagnostic; PS3_LOG_FIRST holds the counter. */
      else if (!st && ps3_log_verbose() && PS3_LOG_FIRST(_n, 30))
        fprintf(stderr, "[WAIT] semaphore_wait(sem=%u timeout=%llu)\\n", sem_id, (unsigned long long)timeout_us); }""",
        ),
    ),
)

SYS_WAIT_EVT_THROTTLE_FILE_OVERLAY = FileOverlay(
    path="runtime/syscalls/sys_event.c",
    base_sha256="834d10fef7df627826c289bc3a31d9123a2f1e16c412eb008f5c05f6008e70c6",
    patched_sha256="1400b004032f935471fd63c188b6716baa800c7811059cc82414c9754738a029",
    compile=False,
    replacements=(
        (
         """    if (ps3_log_verbose())
        fprintf(stderr, "[WAIT] event_queue_receive(q=%u timeout=%llu) tid=%llu cia=0x%08X lr=0x%08X\\n",
                queue_id, (unsigned long long)timeout_us,
                (unsigned long long)ctx->thread_id, (uint32_t)ctx->cia, (uint32_t)ctx->lr);""",
         """    /* Verbose throttled to 30 prints: the audio mixer receives at 120 Hz
         * here -- unthrottled verbose logging was a synchronous file write
         * several times a frame (g12: 2462 [WAIT] lines in a 200 KB tail,
         * hitches to 139 ms). The first 30 keep the diagnostic. */
    { static int n = 0; if (ps3_log_verbose() && PS3_LOG_FIRST(n, 30))
        fprintf(stderr, "[WAIT] event_queue_receive(q=%u timeout=%llu) tid=%llu cia=0x%08X lr=0x%08X\\n",
                queue_id, (unsigned long long)timeout_us,
                (unsigned long long)ctx->thread_id, (uint32_t)ctx->cia, (uint32_t)ctx->lr); }""",
        ),
    ),
)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, SYS_WAIT_SEM_THROTTLE_FILE_OVERLAY)
RUNTIME_COMPAT_FILE_OVERLAYS = (*RUNTIME_COMPAT_FILE_OVERLAYS, SYS_WAIT_EVT_THROTTLE_FILE_OVERLAY)




def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _plan_new_file_overlay(root: Path, overlay: FileOverlay,
                           pending: list, already_patched: list[str]) -> list:
    """Plan a new-file overlay: create it verbatim or accept the hashed copy."""
    path = root / overlay.path
    content = overlay.content.encode("utf-8")
    content_hash = _sha256(content)
    if overlay.patched_sha256 and content_hash != overlay.patched_sha256:
        raise HleOverlayError(
            f"new-file overlay content hash mismatch for {overlay.path}: sha256={content_hash}")
    if path.exists():
        existing_hash = _sha256(path.read_bytes())
        if existing_hash != content_hash:
            raise HleOverlayError(
                f"new-file overlay refuses to overwrite existing source at "
                f"{overlay.path}: sha256={existing_hash}")
        already_patched.append(overlay.path)
        return pending
    pending.append((path, content, overlay.path))
    return pending


def _apply_file_overlays(root: Path, overlays: Iterable[FileOverlay]) -> tuple[str, ...]:
    """Apply a set of guarded edits, validating all inputs before writing any."""
    overlays = tuple(overlays)
    pending: list[tuple[Path, bytes, str]] = []
    already_patched: list[str] = []

    for overlay in overlays:
        relative = Path(overlay.path)
        if relative.is_absolute() or ".." in relative.parts:
            raise HleOverlayError(f"unsafe overlay path: {overlay.path}")
        path = root / relative
        if overlay.content is not None:
            pending = _plan_new_file_overlay(root, overlay, pending, already_patched)
            continue
        try:
            original = path.read_bytes()
        except OSError as exc:
            raise HleOverlayError(f"overlay source is unavailable ({overlay.path}): {exc}") from exc

        source_hash = _sha256(original)
        if source_hash == overlay.patched_sha256:
            already_patched.append(overlay.path)
            continue
        if source_hash != overlay.base_sha256:
            raise HleOverlayError(
                f"unrecognized ps3recomp source at {overlay.path}: sha256={source_hash}; "
                "refusing to patch an unverified revision"
            )

        try:
            text = original.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HleOverlayError(f"overlay source is not UTF-8 ({overlay.path})") from exc
        for old, new in overlay.replacements:
            matches = text.count(old)
            if matches != 1:
                raise HleOverlayError(
                    f"expected one overlay anchor in {overlay.path}, found {matches}"
                )
            text = text.replace(old, new, 1)
        patched = text.encode("utf-8")
        patched_hash = _sha256(patched)
        if patched_hash != overlay.patched_sha256:
            raise HleOverlayError(
                f"overlay output hash mismatch for {overlay.path}: sha256={patched_hash}"
            )
        pending.append((path, patched, overlay.path))

    # Write temporary siblings and replace atomically. If a process stops
    # between files, the next invocation can safely finish the remaining exact
    # base-to-patch transition.
    for path, patched, relative_name in pending:
        temporary = path.with_name(f".{path.name}.{os.getpid()}.overlay-tmp")
        try:
            temporary.write_bytes(patched)
            os.replace(temporary, path)
        except OSError as exc:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise HleOverlayError(f"could not write verified overlay {relative_name}: {exc}") from exc

    for overlay in overlays:
        path = root / overlay.path
        try:
            final_hash = _sha256(path.read_bytes())
        except OSError as exc:
            raise HleOverlayError(f"could not verify patched source {overlay.path}: {exc}") from exc
        if final_hash != overlay.patched_sha256:
            raise HleOverlayError(f"post-write overlay verification failed for {overlay.path}")

    return tuple(already_patched + [name for _path, _data, name in pending])





# ---------------------------------------------------------------------------
# SPU lifter: .word/data-word classification (round-9).  Words on no executed
# path are data in .text and are skipped; a reached undecodable word stops the
# guest at its own pc exactly like spu_interp.c's default case (console probe:
# join cause 4 / 0x8001000F).  Neither case emits a TODO or an 'unsupported'
# mnemonic.  Direct branches/calls to PCs the function detector never seeded
# (garbage flow from data words) hand the PC to spu_indirect_branch exactly
# like the generated extern stub, without fabricating function entries; the
# strict 'targets have generated entries' gate therefore sees only real code
# flow.  Computed `bi` tail jumps follow their recovered literal target or
# fail safe to a full lift of the bound.
SPU_LIFTER_DATAWORDS_OLD = (
    """        self.unsupported: dict[str, int] = {}"""
)
SPU_LIFTER_DATAWORDS_NEW = (
    """        self.unsupported: dict[str, int] = {}
        self.data_words = 0"""
)
SPU_LIFTER_HELPER_OLD = (
    """
    @staticmethod
    def _branch_target(insn: SPUInstruction):"""
)
SPU_LIFTER_HELPER_NEW = (
    """
    def _reachable_addrs(self, insns, start: int, end: int, extra_seeds=()):
        \"""Control-flow reachability inside [start, end).

        Words on no executed path are data in .text (constant pools, jump
        tables): the guest never decodes them as instructions, so lifting
        them produced garbage code and `.word` TODO noise. Skipped words are
        counted in ``self.data_words``. Mirrors the interpreter's rule that
        control flow only reaches code from an entry or a branch target.
        \"""
        by_addr = {i.addr: i for i in insns if start <= i.addr < end}
        reach: set[int] = set()
        work = [start] + [a for a in extra_seeds if a in by_addr]
        while work:
            a = work.pop()
            while a in by_addr and a not in reach:
                reach.add(a)
                insn = by_addr[a]
                mn = insn.mnemonic
                tgt = self._branch_target(insn)
                nxt = a + 4
                if mn in ("br", "bra"):
                    if tgt is None:
                        break
                    a = tgt
                    continue
                if mn == "bi":
                    jump = getattr(self, "bi_r0_jump", {}).get(a)
                    if jump is not None and start <= jump < end:
                        a = jump
                        continue
                    break
                if mn in ("bisl", "bisled", "biz", "binz", "bihz", "bihnz"):
                    a = nxt  # indirect call / conditional: fall-through survives
                    continue
                if mn == "iret" or mn == ".word":
                    break
                if mn == "stop":
                    if (insn.raw & 0x3FFF) in LV2_RESUMING_STOPS:
                        a = nxt
                        continue
                    break
                if tgt is not None and start <= tgt < end:
                    work.append(tgt)
                a = nxt
        return reach


    @staticmethod
    def _branch_target(insn: SPUInstruction):"""
)
SPU_LIFTER_LOOPFILTER_OLD = (
    """        merged_starts = {a for a in getattr(self, "func_starts", ()) if start < a < end}
        last_insn = None
        for insn in insns:
            if insn.addr < start or insn.addr >= end:
                continue
"""
)
SPU_LIFTER_LOOPFILTER_NEW = (
    """        merged_starts = {a for a in getattr(self, "func_starts", ()) if start < a < end}
        reach = self._reachable_addrs(insns, start, end, merged_starts)
        self.data_words += sum(1 for i in insns
                               if start <= i.addr < end and i.addr not in reach)
        last_insn = None
        for insn in insns:
            if insn.addr < start or insn.addr >= end or insn.addr not in reach:
                continue
"""
)
SPU_LIFTER_CHAINING_OLD = (
    """                and (last_insn.mnemonic not in _TERMINATORS"""
)
SPU_LIFTER_CHAINING_NEW = (
    """                and (last_insn.mnemonic not in (_TERMINATORS | {".word"})"""
)
SPU_LIFTER_BODYINSNS_OLD = (
    """        body_insns = [i for i in insns if start <= i.addr < end]"""
)
SPU_LIFTER_BODYINSNS_NEW = (
    """        body_insns = [i for i in insns if start <= i.addr < end and i.addr in reach]"""
)
SPU_LIFTER_WORDCASE_OLD = (
    """        # ---- fallthrough: unsupported ----
        self.unsupported[mn] = self.unsupported.get(mn, 0) + 1"""
)
SPU_LIFTER_WORDCASE_NEW = (
    """        if mn == ".word":
            # An undecodable word reached by control flow stops the guest at
            # its own pc -- the exact spu_interp.c default case ("A word no
            # table claims stops here, with the stopping pc at the word",
            # console-probe semantics, join cause 4 / 0x8001000F). Not a TODO:
            # the interpreter and the hardware agree there is nothing further
            # to execute at this word.
            self.invalid_ops = getattr(self, "invalid_ops", 0) + 1
            return (f"ctx->pc = {self._pc(addr)}; "
                    f"fprintf(stderr, \\"[spu] unimplemented op {mn} (0x%08X) at LS 0x%05X "
                    f"img=%d\\\\n\\", 0x{insn.raw:08X}u, (unsigned)ctx->pc, ctx->image_id); "
                    f"ctx->status = SPU_STATUS_STOPPED_BY_HALT; "
                    f"spu_halt(ctx); return;")

        # ---- fallthrough: unsupported ----
        self.unsupported[mn] = self.unsupported.get(mn, 0) + 1"""
)
SPU_LIFTER_REPORT_OLD = (
    """            json.dump({"functions": [[f.start_addr, f.end_addr] for f in lifter.functions],
                       "unsupported": lifter.unsupported,"""
)
SPU_LIFTER_REPORT_NEW = (
    """            json.dump({"functions": [[f.start_addr, f.end_addr] for f in lifter.functions],
                       "unsupported": lifter.unsupported,
                       "data_words": lifter.data_words,
                       "invalid_ops": getattr(lifter, "invalid_ops", 0),"""
)
SPU_LIFTER_PRINT_OLD = (
    """    print(f"  {len(lifter.call_targets)} call target(s)")"""
)
SPU_LIFTER_PRINT_NEW = (
    """    print(f"  {len(lifter.call_targets)} call target(s)")
    if lifter.data_words:
        print(f"  {lifter.data_words} data word(s) skipped (unreachable in flow)")
    if getattr(lifter, "invalid_ops", 0):
        print(f"  {lifter.invalid_ops} undecodable word(s) reached -> interpreter-parity stop")"""
)
SPU_LIFTER_BIFAMILY_OLD = (
    """                if mn == "bi":
                    jump = getattr(self, "bi_r0_jump", {}).get(a)
                    if jump is not None and start <= jump < end:
                        a = jump
                        continue
                    break
                if mn in ("bisl", "bisled", "biz", "binz", "bihz", "bihnz"):
                    a = nxt  # indirect call / conditional: fall-through survives
                    continue"""
)
SPU_LIFTER_BIFAMILY_NEW = (
    """                if mn in ("bi", "biz", "binz", "bihz", "bihnz"):
                    jump = self._computed_bi_target(by_addr, a)
                    if a in getattr(self, "bi_r0_jump", ()):
                        # compute_bi_r0_jumps site: a computed tail jump.  Follow
                        # a recoverable literal target; if the target cannot be
                        # recovered (table dispatch, live-in r0) treat every
                        # word of this bound as reachable -- failing safe toward
                        # today's full lift, never skipping real code.
                        if jump is None:
                            work.extend(by_addr)
                        elif start <= jump < end:
                            work.append(jump)
                    if mn != "bi":
                        a = nxt  # conditional: the not-taken path continues
                        continue
                    if jump is not None and start <= jump < end:
                        a = jump
                        continue
                    break
                if mn in ("bisl", "bisled"):
                    a = nxt  # indirect call: the call returns here
                    continue"""
)
SPU_LIFTER_BITARGET_OLD = (
    """
    @staticmethod
    def _branch_target(insn: SPUInstruction):"""
)
SPU_LIFTER_BITARGET_NEW = (
    """
    @staticmethod
    def _computed_bi_target(by_addr, site: int):
        \"""Static successor of a `bi`-family site whose r0 was reloaded with a
        literal address (the compute_bi_r0_jumps rule: the NEAREST preceding
        r0 writer in the same basic block is lqa/lqr/il/ila).  Returns the
        literal target, or None when the target cannot be proven.\"""
        for prev in sorted((a for a in by_addr if a < site), reverse=True):
            w = by_addr[prev]
            if w.mnemonic in ("bi", "br", "bra", "iret", "stop", "stopd"):
                return None          # block boundary: r0 is a live-in
            if w.mnemonic in ("lqa", "lqr", "il", "ila") and (w.raw & 0x7F) == 0:
                tok = w.operands.split(",")[-1].strip()
                try:
                    value = int(tok, 16) if tok.startswith("0x") else int(tok, 0)
                except ValueError:
                    return None
                return value & 0x3FFFF
            if w.mnemonic in ("lqa", "lqr", "il", "ila"):
                return None          # literal load into a different register
            if w.mnemonic not in ("nop", "lnop", "sync", "dsync", "hbr", "hbra",
                                  "hbrr", "hbrf", "hbrrf", "nopi") \\
                    and (w.raw & 0x7F) == 0:
                return None          # nearest real r0 writer is not a literal
        return None


    @staticmethod
    def _branch_target(insn: SPUInstruction):"""
)
SPU_LIFTER_CALLSTUB_OLD = (
    """            if tgt is not None:
                self.call_targets.add(tgt)"""
)
SPU_LIFTER_CALLSTUB_NEW = (
    """            if (tgt is not None and not (func.start_addr <= tgt < func.end_addr)
                    and tgt not in getattr(self, "func_starts", set())):
                # A direct branch/call to a PC the function detector never
                # seeded: every real target is seeded (entry, symbols, all
                # decoded branch targets within the image, jump/fptr tables),
                # so this target is data-derived garbage flow. Hand the PC to
                # spu_indirect_branch exactly like the generated extern stub
                # would ("lands on a registered mid-function entry or halts
                # cleanly") without fabricating a function entry for it.
                return (f"{link} ctx->pc = {self._pc(tgt)}; "
                        f"g_spu_trampoline_fn = spu_indirect_branch; return;")
            if tgt is not None:
                self.call_targets.add(tgt)"""
)
SPU_LIFTER_CONDSTUB_OLD = (
    """            if func.start_addr <= tgt < func.end_addr:
                return f"if ({cond}) goto loc_{tgt:08X};"
            self.branch_targets.add(tgt)"""
)
SPU_LIFTER_CONDSTUB_NEW = (
    """            if func.start_addr <= tgt < func.end_addr:
                return f"if ({cond}) goto loc_{tgt:08X};"
            if tgt not in getattr(self, "func_starts", set()):
                return (f"if ({cond}) {{ ctx->pc = {self._pc(tgt)}; "
                        f"g_spu_trampoline_fn = spu_indirect_branch; return; }}")
            self.branch_targets.add(tgt)"""
)
SPU_LIFTER_UNCONDSTUB_OLD = (
    """        if func.start_addr <= tgt < func.end_addr:
            return f"goto loc_{tgt:08X};"
        self.branch_targets.add(tgt)"""
)
SPU_LIFTER_UNCONDSTUB_NEW = (
    """        if func.start_addr <= tgt < func.end_addr:
            return f"goto loc_{tgt:08X};"
        if tgt not in getattr(self, "func_starts", set()):
            return (f"ctx->pc = {self._pc(tgt)}; "
                    f"g_spu_trampoline_fn = spu_indirect_branch; return;")
        self.branch_targets.add(tgt)"""
)

SPU_LIFTER_FILE_OVERLAYS = (
    FileOverlay(
        path="tools/spu_lifter.py",
        base_sha256="4094e4110b19d7c03e4a10e729cf8edfc19930ef4f3912aa9b0cfaad199b03f8",
        patched_sha256="9972c444797069b6fe87489f4dc1fdc5c4d72c47644c96b3a63a12d7c4ca0020",
        replacements=(
            (SPU_LIFTER_DATAWORDS_OLD, SPU_LIFTER_DATAWORDS_NEW),
            (SPU_LIFTER_HELPER_OLD, SPU_LIFTER_HELPER_NEW),
            (SPU_LIFTER_LOOPFILTER_OLD, SPU_LIFTER_LOOPFILTER_NEW),
            (SPU_LIFTER_CHAINING_OLD, SPU_LIFTER_CHAINING_NEW),
            (SPU_LIFTER_BODYINSNS_OLD, SPU_LIFTER_BODYINSNS_NEW),
            (SPU_LIFTER_WORDCASE_OLD, SPU_LIFTER_WORDCASE_NEW),
            (SPU_LIFTER_REPORT_OLD, SPU_LIFTER_REPORT_NEW),
            (SPU_LIFTER_PRINT_OLD, SPU_LIFTER_PRINT_NEW),
            (SPU_LIFTER_BIFAMILY_OLD, SPU_LIFTER_BIFAMILY_NEW),
            (SPU_LIFTER_BITARGET_OLD, SPU_LIFTER_BITARGET_NEW),
            (SPU_LIFTER_CALLSTUB_OLD, SPU_LIFTER_CALLSTUB_NEW),
            (SPU_LIFTER_CONDSTUB_OLD, SPU_LIFTER_CONDSTUB_NEW),
            (SPU_LIFTER_UNCONDSTUB_OLD, SPU_LIFTER_UNCONDSTUB_NEW),
        ),
    ),
)


def apply_verified_hle_overlays(ps3recomp_root: Path) -> frozenset[str]:
    """Apply every audited overlay and return its verified NID set."""
    root = Path(ps3recomp_root).resolve()
    for spec in OVERLAY_SPECS:
        _apply_file_overlays(root, spec.overlays)
    _apply_file_overlays(root, NET_FILE_OVERLAYS)
    _apply_file_overlays(root, FS_FILE_OVERLAYS)
    _apply_file_overlays(root, LIFTER_FILE_OVERLAYS)
    _apply_file_overlays(root, SPU_LIFTER_FILE_OVERLAYS)
    _apply_file_overlays(root, SDK_ANDROID_FILE_OVERLAYS)
    return HLE_OVERLAY_NIDS


def _tool_command(variable: str, candidates: tuple[str, ...], description: str) -> list[str]:
    configured = os.environ.get(variable)
    if configured:
        parts = shlex.split(configured)
        if parts and shutil.which(parts[0]):
            return parts
        raise HleOverlayError(f"{variable} is set but its {description} cannot be found")
    for candidate in candidates:
        resolved = shutil.which(candidate)
        if resolved:
            return [resolved]
    raise HleOverlayError(f"no {description} is available to test the verified HLE overlay")


def _compiler_command() -> list[str]:
    return _tool_command("CC", ("cc", "clang", "gcc"), "C compiler")


def _cxx_command() -> list[str]:
    return _tool_command("CXX", ("c++", "clang++", "g++"), "C++ compiler")


def verify_hle_overlay_runtime(ps3recomp_root: Path) -> None:
    """Test guest behavior, generated NID registration, and the runtime source path."""
    root = Path(ps3recomp_root).resolve()

    # Every audited source must sit at its verified post-patch state before any
    # behavior test runs.
    for spec in OVERLAY_SPECS:
        for overlay in spec.overlays:
            try:
                patched = (root / overlay.path).read_bytes()
            except OSError as exc:
                raise HleOverlayError(
                    f"{spec.name} overlay files are unavailable: {exc}") from exc
            if _sha256(patched) != overlay.patched_sha256:
                raise HleOverlayError(
                    f"{spec.name} overlay is not at its verified post-patch state "
                    f"({overlay.path})")
    for overlay in SDK_ANDROID_FILE_OVERLAYS:
        try:
            patched = (root / overlay.path).read_bytes()
        except OSError as exc:
            raise HleOverlayError(
                f"the Android SDK overlay file is unavailable: {exc}") from exc
        if _sha256(patched) != overlay.patched_sha256:
            raise HleOverlayError(
                "the Android SDK overlay is not at its verified post-patch state "
                f"({overlay.path})")

    try:
        root_cmake = (root / "CMakeLists.txt").read_text(encoding="utf-8")
        project_cmake = (root / "templates/project/CMakeLists.txt").read_text(encoding="utf-8")
        project_main = (root / "templates/project/main.cpp").read_text(encoding="utf-8")
        hle_runtime = (root / "runtime/ppu/ppu_hle.cpp").read_text(encoding="utf-8")
    except OSError as exc:
        raise HleOverlayError(f"cannot audit ps3recomp runtime wiring: {exc}") from exc

    wiring_checks = (
        ('"libs/codec/*.c"' in root_cmake, "codec HLE C sources are in the runtime source glob"),
        ('"libs/font/*.c"' in root_cmake, "font HLE C sources are in the runtime source glob"),
        ('${HLE_NID_TABLE}' in project_cmake, "generated HLE table is a project source"),
        ('"${PS3RECOMP_DIR}" "${CMAKE_BINARY_DIR}/ps3recomp_sdk"' in project_cmake,
         "project links the pinned ps3recomp runtime"),
        ('"${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp"' in project_cmake,
         "HLE dispatcher is compiled into the game project"),
        ('ppu_hle_init();' in project_main, "project initializes HLE registration during boot"),
        ('ppu_hle_register_all();' in hle_runtime,
         "HLE initialization invokes the generated registration table"),
    )
    missing = [description for passed, description in wiring_checks if not passed]
    if missing:
        raise HleOverlayError("runtime wiring audit failed: " + "; ".join(missing))

    compiler = _compiler_command()
    cxx = _cxx_command()
    generator = root / "tools/gen_hle_nids.py"

    for spec in OVERLAY_SPECS:
        print(f"[overlay-verify] spec {spec.name} ({len(spec.registrations)} NID)",
              file=sys.stderr, flush=True)
        _verify_overlay_guest_behavior(root, spec, compiler, cxx, generator)

    print("[overlay-verify] lifter record probe", file=sys.stderr, flush=True)
    _verify_lifter_record_probe(root)
    _verify_sdk_android_overlays(root, compiler)


def _verify_sdk_android_overlays(root: Path, compiler: list[str]) -> None:
    """Compile every Android SDK overlay source on the host: the __ANDROID__
    branches are inert for non-Android builds, so the host compile proves both
    that the host path is unchanged and that the patched file is valid C."""
    with tempfile.TemporaryDirectory(prefix="sdk-android-overlay-") as temporary_dir:
        for overlay in SDK_ANDROID_FILE_OVERLAYS:
            if not overlay.compile:
                continue
            output = Path(temporary_dir) / (Path(overlay.path).stem + ".o")
            command = compiler + [
                "-std=gnu17", "-I", str(root / "include"),
                "-I", str(root / "runtime/platform"),
                "-I", str(root / Path(overlay.path).parent),
                "-c", str(root / overlay.path), "-o", str(output),
            ]
            try:
                compiled = subprocess.run(command, capture_output=True, text=True,
                                          check=False, timeout=600)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise HleOverlayError(
                    f"could not compile the Android SDK overlay source "
                    f"({overlay.path}): {exc}") from exc
            if compiled.returncode or not output.is_file():
                raise HleOverlayError(
                    f"the Android SDK overlay source did not compile ({overlay.path}): " +
                    (compiled.stdout + compiled.stderr)[-5000:]
                )


def _verify_lifter_record_probe(root: Path) -> None:
    """Probe the patched lifter in the pipeline interpreter: both mcrfs forms
    emit ppu_mcrfs, and the record form additionally copies FPSCR[0:3] into
    CR1 via the generic record append."""
    sys.path.insert(0, str(root / "tools"))
    try:
        import ppu_disasm
        import ppu_lifter
    except Exception as exc:  # capstone missing or lifter broken
        raise HleOverlayError(f"lifter overlay probe could not import ppu_lifter: {exc}") from exc
    finally:
        sys.path.pop(0)
    try:
        lifter = ppu_lifter.PPULifter()
        for raw in (LIFTER_MCRFS_RAW, LIFTER_MCRFS_RECORD_RAW):
            insn = ppu_disasm.decode(raw, 0x1000)
            code = lifter._translate(insn, None)
            if "ppu_mcrfs" not in code:
                raise HleOverlayError(
                    f"lifter overlay probe: raw 0x{raw:08X} did not emit ppu_mcrfs: {code[:200]}")
            if raw & 1 and "0x0F000000u" not in code:
                raise HleOverlayError(
                    f"lifter overlay probe: record form 0x{raw:08X} misses the "
                    f"CR1=FPSCR append: {code[:200]}")
    except HleOverlayError:
        raise
    except Exception as exc:
        raise HleOverlayError(f"lifter overlay probe failed: {exc}") from exc


def _verify_overlay_guest_behavior(root: Path, spec: OverlaySpec,
                                   compiler: list[str], cxx: list[str],
                                   generator: Path) -> None:
    """Prove one overlay end to end: the generated registration tables contain
    exactly one entry per audited (NID, symbol), compile as the same TUs the
    recompile inventory consumes, and the registered handler passes the
    guest-behavior fixture through ppu_hle.cpp's eight-GPR adapter."""
    expected_lines = [
        f'    ps3_hle_register(0x{nid}u, "{symbol}", (void*){symbol});'
        for nid, symbol in spec.registrations
    ]
    fixture = Path(__file__).resolve().parent / spec.fixture.removeprefix("tools/")

    def _progress(step: str) -> None:
        # stderr stays unbuffered even when the pipeline's stdout is a pipe,
        # so a hard runner death still leaves the exact subprocess in the
        # console the CI diagnostics step annotates.
        print(f"[overlay-verify] {spec.name}: {step}", file=sys.stderr, flush=True)

    with tempfile.TemporaryDirectory(prefix=f"{spec.name.lower()}-hle-test-") as temporary_dir:
        temporary = Path(temporary_dir)
        all_table = temporary / "ppu_hle_nids_all.cpp"
        module_table = temporary / f"ppu_hle_nids_{spec.module}.cpp"
        for table, modules in ((all_table, ("--all",)), (module_table, (spec.module,))):
            _progress(f"gen {' '.join(modules)}")
            command = [sys.executable, str(generator), "--out", str(table), *modules]
            try:
                generated = subprocess.run(command, capture_output=True, text=True,
                                           check=False, timeout=300)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise HleOverlayError(f"could not run HLE NID generator: {exc}") from exc
            if generated.returncode or not table.is_file():
                raise HleOverlayError(
                    "HLE NID generator failed for the overlay: " +
                    (generated.stdout + generated.stderr)[-5000:]
                )
            registrations = table.read_text(encoding="utf-8").splitlines()
            for expected in expected_lines:
                if registrations.count(expected) != 1:
                    scope = "all-module" if "--all" in modules else spec.module
                    raise HleOverlayError(
                        f"{scope} HLE table does not contain exactly one "
                        f"registration for the audited {spec.name} handler "
                        f"({expected.strip()})"
                    )

        # Compile the same all-module TU that the recompile inventory consumes.
        all_table_object = temporary / "ppu_hle_nids_all.o"
        compile_all_table = cxx + [
            "-std=c++20", "-c", str(all_table), "-o", str(all_table_object),
        ]
        _progress("c++ all-table")
        try:
            compiled_all = subprocess.run(
                compile_all_table, capture_output=True, text=True, check=False,
                timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HleOverlayError(f"could not compile generated HLE table: {exc}") from exc
        if compiled_all.returncode or not all_table_object.is_file():
            raise HleOverlayError(
                "generated all-module HLE table did not compile: " +
                (compiled_all.stdout + compiled_all.stderr)[-5000:]
            )

        # Link the real generated module registration TU against the patched
        # C implementation and a tiny registration sink. The fixture then calls
        # the registered handler using ppu_hle.cpp's eight-uint64 adapter shape.
        module_table_object = temporary / f"ppu_hle_nids_{spec.module}.o"
        compile_module_table = cxx + [
            "-std=c++20", "-c", str(module_table), "-o", str(module_table_object),
        ]
        _progress(f"c++ {spec.module} table")
        try:
            compiled_module = subprocess.run(
                compile_module_table, capture_output=True, text=True, check=False,
                timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HleOverlayError(
                f"could not compile {spec.name} HLE registration table: {exc}") from exc
        if compiled_module.returncode or not module_table_object.is_file():
            raise HleOverlayError(
                f"{spec.name} HLE registration table did not compile: " +
                (compiled_module.stdout + compiled_module.stderr)[-5000:]
            )

        fixture_object = temporary / f"{fixture.stem}.o"
        source_path = (root / spec.source_path).as_posix()
        # gcc 14 promotes implicit-function-declaration /
        # incompatible-pointer-types / int-conversion to hard errors; promote
        # them explicitly here so a fixture that relies on an implicit
        # declaration fails on every toolchain, not just the newest runner.
        compile_fixture = compiler + [
            "-std=gnu17", "-Werror=implicit-function-declaration",
            "-Werror=incompatible-pointer-types", "-Werror=int-conversion",
            "-I", str(root / "include"),
            f'-D{spec.source_define}="{source_path}"',
            "-c", str(fixture), "-o", str(fixture_object),
        ]
        _progress("cc fixture")
        try:
            compiled_fixture = subprocess.run(
                compile_fixture, capture_output=True, text=True, check=False,
                timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HleOverlayError(
                f"could not compile {spec.name} guest-ABI fixture: {exc}") from exc
        if compiled_fixture.returncode or not fixture_object.is_file():
            raise HleOverlayError(
                f"{spec.name} guest-ABI fixture did not compile: " +
                (compiled_fixture.stdout + compiled_fixture.stderr)[-5000:]
            )

        executable = temporary / (f"{fixture.stem}.exe" if os.name == "nt"
                                  else fixture.stem)
        link = cxx + [
            str(fixture_object), str(module_table_object), "-o", str(executable),
        ]
        _progress("link fixture")
        try:
            linked = subprocess.run(link, capture_output=True, text=True, check=False,
                                    timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HleOverlayError(f"could not link {spec.name} HLE fixture: {exc}") from exc
        if linked.returncode or not executable.is_file():
            raise HleOverlayError(
                f"{spec.name} implementation and generated HLE table did not link: " +
                (linked.stdout + linked.stderr)[-5000:]
            )
        _progress("run fixture")
        try:
            run = subprocess.run([str(executable)], capture_output=True, text=True,
                                 check=False, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HleOverlayError(f"could not run {spec.name} HLE fixture: {exc}") from exc
        if run.returncode:
            raise HleOverlayError(
                f"{spec.name} guest-behavior fixture failed: " +
                (run.stdout + run.stderr)[-5000:]
            )
        if run.stdout:
            print(run.stdout.rstrip())


def apply_runtime_sdk_overlays(ps3recomp_root: Path) -> None:
    """Apply the Android runtime SDK's overlays (fail-closed, fork hashes).

    The NDK build compiles this checkout's HLE sources beside the generated
    ppu_hle_nids.cpp; only the fork-sha overlay set applies here -- the lifter
    and the NID-table generator are lift-side tools, and the handler surface
    the fork absorbed is not patched twice.
    """
    root = Path(ps3recomp_root).resolve()
    _apply_file_overlays(root, SDK_ANDROID_FILE_OVERLAYS)
    _apply_file_overlays(root, RUNTIME_FILE_OVERLAYS)
    _apply_file_overlays(root, RUNTIME_COMPAT_FILE_OVERLAYS)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Apply/test the pinned verified HLE overlays")
    parser.add_argument("ps3recomp", type=Path)
    parser.add_argument("--target", choices=("lift", "android-runtime"), default="lift",
                        help="lift: the pinned toolkit checkout (lifter + NID overlays); "
                             "android-runtime: the fork runtime the NDK build compiles")
    args = parser.parse_args()
    try:
        if args.target == "android-runtime":
            # No fixture suite here: the fork's gen_hle_nids.py has not taken
            # the lift-side NID-mapping patch the suite replays, and the same
            # handler code has already passed its guest-behavior fixtures at
            # Recomp time on the pin. The application itself is the gate --
            # fail-closed on the fork's content hashes -- plus this explicit
            # re-check of every post-patch state.
            apply_runtime_sdk_overlays(args.ps3recomp)
            root = Path(args.ps3recomp).resolve()
            for overlay in (*RUNTIME_FILE_OVERLAYS, *RUNTIME_COMPAT_FILE_OVERLAYS):
                if _sha256((root / overlay.path).read_bytes()) != overlay.patched_sha256:
                    raise HleOverlayError(
                        "the runtime SDK overlay is not at its verified "
                        f"post-patch state ({overlay.path})")
            print("Verified runtime SDK overlays: "
                  + ", ".join(o.path for o in (*RUNTIME_FILE_OVERLAYS,
                                               *RUNTIME_COMPAT_FILE_OVERLAYS)))
            return 0
        nids = apply_verified_hle_overlays(args.ps3recomp)
        verify_hle_overlay_runtime(args.ps3recomp)
    except HleOverlayError as exc:
        print(f"HLE overlay verification failed: {exc}", file=sys.stderr)
        return 2
    print("Verified runtime HLE overlays: " + ", ".join(sorted(nids)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# ---------------------------------------------------------------------------
# Android pre-rotation of the ENGINE's Vulkan present (the active Android
# path: PS3RECOMP_VULKAN_ENGINE_SDL -> rsx_vulkan_engine.c, which includes
# this file). An Android landscape window reports currentTransform
# ROTATE_90/270; drawing upright into the buffer shows the game sideways
# (verified on TECNO Spark Go 1, Mali-G57). The overlay decides the
# pre-rotation at swap-chain creation, lays the present out on the upright
# canvas and encodes the turn into the blit's destination rectangle,
# falling back to IDENTITY when a driver reports a landscape extent it
# cannot pre-rotate into. PS3RECOMP_VK_ROT=90|270|180 overrides.
# ---------------------------------------------------------------------------

