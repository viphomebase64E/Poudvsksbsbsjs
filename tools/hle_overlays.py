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

# ---------------------------------------------------------------------------
# Stage-2 gate batch: the nine unresolved Contrast PPU imports.
#
# Eight handlers implemented in their HLE libraries (cellPngDecExtCreate,
# cellSpursLFQueueDetachLv2EventQueue, _cellSpursLFQueuePushBody,
# cellStorageDataImport, cellOskDialogSetKeyLayoutOption,
# cellOskDialogSetDeviceMask, sceNpTrophyGetTrophyIcon, cellKbRead) and
# cellFsSdataOpenByFd turned from its CELL_ENOSYS stub into the real MSELF
# member open (ABI/contract per the firmware's fcntl 0x80000009; see the
# handler comments and docs/UNSUPPORTED_INSTRUCTIONS.md). The ppu_fs.cpp and
# sceNpTrophy.c/.h entries chain on the NPTROPHY group above (applied first);
# the rest patch pristine sources. Every pair is anchor-verified (exactly one
# match) and the composition is checked against the patched hash.
PPU_IMPORTS_FILE_OVERLAYS = (
    FileOverlay(
        path='libs/spurs/cellSpurs.c',
        base_sha256='0ed4e46d956614336826b0ecf092b38b84a26db59e31fb18616b6177826b5123',
        patched_sha256='113ef57ccaeee76bc5515d699febdec09f6100a9ac37f582161bfbf47c457fdd',
        replacements=(
            ('FQueueAttachLv2EventQueue(q=0x%08X)\\n", (u32)queue_ea', 'FQueueAttachLv2EventQueue(q=0x%08X)\\n", (u32)queue_ea);\n    return CELL_OK;\n}\n\n/* cellSpursLFQueueDetachLv2EventQueue(CellSpursLFQueue*)\n *\n * The pair of cellSpursLFQueueAttachLv2EventQueue: per the SDK it detaches the\n * LV2 event queue that the attach registered for empty/non-empty notification.\n * The notification side of this queue family has no attested implementation in\n * this runtime -- Attach is a logged no-op upstream (and in the sibling\n * ps3recomp-family ports), the line\'s bs[]/v1 event words are left zero by\n * _cellSpursLFQueueInitialize ("not guessed at"), and nothing reads them. So\n * Detach mirrors Attach exactly: log and accept, with no state to undo. */\ns32 cellSpursLFQueueDetachLv2EventQueue(u64 queue_ea)\n{\n    static int _n = 0;\n    if (PS3_LOG_FIRST(_n, 8)) printf("[cellSpurs] LFQueueDetachLv2EventQueue(q=0x%08X)\\n", (u32)queue_ea);\n    return CELL_OK;\n}\n\n/* _cellSpursLFQueuePushBody(CellSpursLFQueue*, const void*, u32 isBlocking)\n *\n * Single-producer PPU side of the SPURS lock-free queue. The consumer is the\n * recompiled SPU task (the SDK\'s task-side LFQueue reader): it reads the\n * big-endian line with GETLLAR/PUTLLC and its protocol -- disassembled for the\n * title\'s own reader at LS 0x12914..0x129B8 -- is\n *\n *   W0 = pop index word        (line +0x00)\n *   W1 = push index word       (line +0x04)\n *   W3 = ring modulus          (line +0x0C; _cellSpursLFQueueInitialize\n *                               writes `depth` there -- leaving it zero made\n *                               the queue look permanently empty)\n *   size   = +0x10, depth = +0x14, buffer = low word of the u64 at +0x18\n *   empty  = (W1-W0) mod 2*W3 == 0 ; slot = index mod W3\n *\n * which matches the sibling ps3recomp-family LFQueue producer (GoW: Ascension\n * ReComp) word for word, including the one\'s-complement tolerance: the SPU\n * side may transiently store ~index while its lock-line update is in flight,\n * so a negative index word is read back one\'s-complemented.\n *\n * The push therefore: validates, computes used = (push-pop) mod 2*W3, refuses\n * when used >= W3 (the queue holds W3 elements), copies the element to\n * buffer + (push mod W3)*size, and advances push to (push+1) mod 2*W3.\n *\n * Blocking pushes on a full queue: the firmware parks the PPU until the\n * consumer makes room; this runtime has no park side for this queue, so both\n * variants return CELL_SPURS_TASK_ERROR_AGAIN instead of waiting (the sibling\n * port does the same). The empty->non-empty notification (eaSignal/event\n * words) is likewise not implemented -- unattested, see above. */\ns32 _cellSpursLFQueuePushBody(u64 queue_ea, u64 data_ea, u32 isBlocking)\n{\n    (void)isBlocking;\n    if (!queue_ea || !data_ea) return CELL_SPURS_TASK_ERROR_NULL_POINTER;\n\n    const u32 q = (u32)queue_ea;\n\n    /* Raw big-endian reads: the index words and modulus are the SPU task\'s\n     * protocol fields, read here exactly as the consumer decodes them. */\n    #define LFQ_R32(a) ((u32)vm_base[(a)] << 24 | (u32)vm_base[(a)+1] << 16 \\\n                       | (u32)vm_base[(a)+2] << 8 | (u32)vm_base[(a)+3])\n    s32 w0 = (s32)LFQ_R32(q + 0x00);\n    s32 w1 = (s32)LFQ_R32(q + 0x04);\n    s32 w3 = (s32)LFQ_R32(q + 0x0C);\n    u32 sz  = LFQ_R32(q + 0x10);\n    u32 buf = LFQ_R32(q + 0x1C);   /* low word of the BE u64 at +0x18 */\n    #undef LFQ_R32\n\n    if (w3 <= 0 || !sz || !buf) {\n        static int bad_n = 0;\n        if (PS3_LOG_FIRST(bad_n, 16))\n            printf("[cellSpurs] LFQueuePush INVALID q=0x%08X data=0x%08X "\n                   "w3=%d size=%u buffer=0x%08X\\n",\n                   q, (u32)data_ea, w3, sz, buf);\n        return CELL_SPURS_TASK_ERROR_INVAL;\n    }\n\n    /* One\'s-complement tolerance (see the comment above). */\n    const s32 pop  = (w0 < 0) ? ~w0 : w0;\n    const s32 push = (w1 < 0) ? ~w1 : w1;\n    const s32 used = (((push - pop) % (2 * w3)) + 2 * w3) % (2 * w3);\n\n    if (used >= w3) {\n        static int full_n = 0;\n        if (PS3_LOG_FIRST(full_n, 16))\n            printf("[cellSpurs] LFQueuePush FULL q=0x%08X push=%d pop=%d "\n                   "used=%d depth=%d blocking=%u\\n",\n                   q, push, pop, used, w3, isBlocking);\n        return CELL_SPURS_TASK_ERROR_AGAIN;\n    }\n\n    const u32 slot = (u32)(push % w3);\n    memcpy(vm_base + buf + (size_t)slot * sz,\n           vm_base + (u32)data_ea, (size_t)sz);\n\n    const u32 v = (u32)((push + 1) % (2 * w3));\n    vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);\n    vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;\n\n    static int n = 0;\n    if (PS3_LOG_FIRST(n, 16))\n        printf("[cellSpurs] LFQueuePush q=0x%08X slot=%u push %d->%d pop=%d "\n               "used=%d depth=%d size=%u blocking=%u\\n",\n               q, slot, push, (push + 1) % (2 * w3), pop, used, w3, sz,\n               isBlocking'),
            ('used, w3, sz,\n               isBlocking);\n    return CELL_OK;\n}', 'used, w3, sz,\n               isBlocking);\n    /* D24: empty -> non-empty: wake the SPU consumer parked on this queue.\n     * On real firmware the attach registers this notification and a push\n     * delivers it; without it the descriptor sits in the ring while the\n     * consumer sleeps in WAIT_SIGNAL (the Contrast boot stall). */\n    if (used == 0) {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        if (w) { static int _w = 0; if (PS3_LOG_FIRST(_w, 8))\n            fprintf(stderr, "[cellSpurs] LFQueuePush woke %d parked consumer(s) "\n                    "of q=0x%08X (empty->non-empty)\\n", w, q); }\n    }\n    return CELL_OK;\n}'),
        ),
    ),
    FileOverlay(
        path='libs/spurs/cellSpurs.h',
        base_sha256='1a63e53f797d1ced6b110b7ac56afdfbfb0ab3e0c96d58a90a587a67a03f7688',
        patched_sha256='fa78ec9240f931a7fcb0528fbc4e27bd77834be41f0a443191b865870018f898',
        replacements=(
            ('FQueueAttachLv2EventQueue(u64 queue_ea', 'FQueueAttachLv2EventQueue(u64 queue_ea);\ns32 cellSpursLFQueueDetachLv2EventQueue(u64 queue_ea);\ns32 _cellSpursLFQueuePushBody(u64 queue_ea, u64 data_ea, u32 isBlocking'),
        ),
    ),
    FileOverlay(
        path='libs/input/cellKb.c',
        base_sha256='1d0acf256066253f3cc385eb7cc529716ec22dd6e13a5c94714fc21027155306',
        patched_sha256='4a5b6e5b5078ae8949ea68aceeb46e7f86a4b2485215480900a9ba7cc8464913',
        replacements=(
            (')count)', ")count);\n    }\n\n    return CELL_OK;\n}\n\n/* cellKbRead(port_no, data)\n *\n * Reads the keyboard data for a port into the guest CellKbData (led, mkey,\n * len, keycode[]), same data path as cellKbGetData. The SDK pair differs in\n * buffer consumption: cellKbRead consumes what it read so repeated calls do\n * not re-report the same characters (key repeats arrive as fresh codes), while\n * the packet stream must stay readable frame after frame. The host keyboard\n * handler's model -- the sibling PS3 emulators' cellKbRead -- flushes after\n * reading in CELL_KB_RMODE_INPUTCHAR and keeps the buffer in\n * CELL_KB_RMODE_PACKET; that mode-dependent rule is implemented here. */\ns32 cellKbRead(u32 port_no, CellKbData* data)\n{\n    unsigned long long ea = (unsigned int)(uintptr_t)data;\n\n    if (!s_kb_initialized)\n        return CELL_KB_ERROR_UNINITIALIZED;\n\n    if (port_no >= s_kb_max_connect || !data)\n        return CELL_KB_ERROR_INVALID_PARAMETER;\n\n    KbPortState* kb = &s_kb_ports[port_no];\n\n    if (!kb->connected) {\n        vm_write32(ea + 0x00, 0);\n        vm_write32(ea + 0x04, 0);\n        vm_write32(ea + 0x08, 0);\n        return CELL_KB_ERROR_NO_DEVICE;\n    }\n\n    vm_write32(ea + 0x00, kb->led);\n    vm_write32(ea + 0x04, kb->mkey);\n\n    if (kb->rmode == CELL_KB_RMODE_PACKET) {\n        /* Packet mode: report the buffered key events and keep the buffer --\n         * gaming-mode consumers re-read the same packet every frame. */\n        vm_write32(ea + 0x08, (u32)kb->event_count);\n        for (s32 i = 0; i < kb->event_count && i < CELL_KB_MAX_KEYCODES; i++) {\n            u16 code = kb->event_buf[i];\n            if (kb->codetype == CELL_KB_CODETYPE_ASCII)\n                code = kb_raw_to_ascii(code, kb->mkey);\n            vm_write16(ea + 0x0C + (u32)i * 2, code);\n        }\n    } else {\n        /* INPUTCHAR mode: report currently held keys and flush the buffer so\n         * the next call only sees fresh characters. */\n        s32 count = 0;\n        for (int i = 0; i < KB_MAX_TRACKED_KEYS && count < CELL_KB_MAX_KEYCODES; i++) {\n            if (kb->key_state[i]) {\n                u16 code = (u16)i;\n                if (kb->codetype == CELL_KB_CODETYPE_ASCII)\n                    code = kb_raw_to_ascii(code, kb->mkey);\n                vm_write16(ea + 0x0C + (u32)count * 2, code);\n                count++;\n            }\n        }\n        vm_write32(ea + 0x08, (u32)count);\n        kb->event_count = 0"),
        ),
    ),
    FileOverlay(
        path='libs/input/cellKb.h',
        base_sha256='0fec9ac4f0e9b5b99caf9bcbce44c7864c8a921494454dd04967e237f9b25252',
        patched_sha256='cbeb6621d3b061571c0b7b666e21a8342920911a6b1a4dbdcd822f266d4ee6a0',
        replacements=(
            ('2 cellKbGetData', '2 cellKbGetData(u32 port_no, CellKbData* data);\ns32 cellKbRead'),
        ),
    ),
    FileOverlay(
        path='libs/codec/cellPngDec.c',
        base_sha256='7df1bfed294a2d47a65219d54f0e9a99cc55e1354a82201640508b6b1d69def6',
        patched_sha256='384ee59cde64777078206a1520ae2a728bef2f655342f926c523983520903b9d',
        replacements=(
            ('n */\n            return CELL_OK;\n        }\n    }\n\n    return CELL_PNGDEC_ERROR_BUSY', 'n */\n            return CELL_OK;\n        }\n    }\n\n    return CELL_PNGDEC_ERROR_BUSY;\n}\n\n/* cellPngDecExtCreate -- the Ext variant of cellPngDecCreate. The two extra\n * parameters carry the SPURS SPU-decoder setup (spurs context, per-priority\n * contention, maxContention) and the ext out parameter; per the SDK the\n * decoder created is the same one, addressed by the same main handle. This\n * runtime decodes on the CPU (stb_image), so the SPURS decoder configuration\n * is read for the log and otherwise accepted unused -- the decoded output does\n * not depend on which engine produced it. CellPngDecExtThreadOutParam is the\n * SDK\'s reserved word; it is written zero. */\ns32 cellPngDecExtCreate(u32 mainHandle_addr, u32 threadInParam_addr,\n                       u32 threadOutParam_addr, u32 extThreadInParam_addr,\n                       u32 extThreadOutParam_addr)\n{\n    u32 spurs = 0, contention = 0;\n    if (extThreadInParam_addr) {\n        spurs       = (u32)vm_read64(extThreadInParam_addr + 0);\n        contention  = vm_read32(extThreadInParam_addr + 16);\n    }\n    printf("[cellPngDec] ExtCreate(spurs=0x%08X maxContention=%u)\\n",\n           spurs, contention);\n\n    s32 rc = cellPngDecCreate(mainHandle_addr, threadInParam_addr,\n                              threadOutParam_addr);\n    if (rc == CELL_OK && extThreadOutParam_addr)\n        vm_write32(extThreadOutParam_addr + 0, 0);   /* reserved */\n    return rc'),
        ),
    ),
    FileOverlay(
        path='libs/codec/cellPngDec.h',
        base_sha256='40ecb52e2ff276f06bdee08c4bc241e83a7133df443b8ab18014b1557ace1ea5',
        patched_sha256='c61f20512c01592cf94490dc3bb34a06fb89d40ac0309798f82cdc56b8af6fcd',
        replacements=(
            ("typedef struct CellPngDecThreadOutParam {\n    u32 pngCodecVersion;\n} CellPngDecThreadOutParam;\n\n/* Source descriptor -- HOST-side working copy (NOT the guest layout; the guest\n * CellPngDecSrc is marshalled field-by-field in cellPngDecOpen). fileName points\n * at the sub-handle's host path buffer; streamPtr holds the guest address. */\ntypedef struct CellPngDecSrc {\n    u32         srcSelect;          /* CELL_PNGDEC_FILE or CELL_PNGDEC_BUFFER */\n    const char* fileName;           /* host path (if FILE) */\n    u64         fileOffset;         /* Offset within file */\n    u32         fileSize;           /* Size of data */\n    u32         streamPtr;          /* Buffer guest address (if BUFFER) */\n    u32         streamSize;         /* Buffer size */\n} CellPngDecSrc;\n\n/* Image info from header */\ntypedef struct CellPngDecInfo {\n    u32  imageWidth;\n    u32  imageHeight;\n    u32  numComponents;\n    u32  colorSpace;        /* CELL_PNGDEC_GRAYSCALE, _RGB, etc. */\n    u32  bitDepth;\n    u32  interlaceMethod;\n    u32  chunkInformation;\n} CellPngDecInfo;\n\n/* Input parameters for decode */\ntypedef struct CellPngDecInParam {\n    u32  commandPtr;        /* volatile, decode command */\n    u32  outputMode;\n    u32  outputColorSpace;  /* desired output color space */\n    u32  outputBitDepth;\n    u32  outputPackFlag;\n    u32  outputAlphaSelect;\n    u32  outputColorAlpha;\n} CellPngDecInParam;\n\n/* Output parameters after parameter set */\ntypedef struct CellPngDecOutParam {\n    u64  outputWidthByte;\n    u32  outputWidth;\n    u32  outputHeight;\n    u32  outputComponents;\n    u32  outputBitDepth;\n    u32  outputMode;\n    u32  outputColorSpace;\n    u32  useMemorySpace;\n} CellPngDecOutParam;\n\n/* Open info returned by Open */\ntypedef struct CellPngDecOpnInfo {\n    u32  initSpaceAllocated;\n} CellPngDecOpnInfo;\n\n/* Data info returned by DecodeData */\ntypedef struct CellPngDecDataInfo {\n    u32  chunkInformation;\n    u32  numText;\n    u32  numUnknownChunk;\n    u32  status;            /* CELL_PNGDEC_DEC_STATUS_FINISH etc. */\n} CellPngDecDataInfo;\n\n/* ---------------------------------------------------------------------------\n * Functions\n * -----------------------------------------------------------------------*/\n\n/* Pointer parameters are GUEST addresses (u32): the HLE bridge forwards raw\n * gpr values, so these arrive as big-endian guest addresses, not host pointers.\n * Marshalling to/from guest memory happens inside the .c. */\ns32 cellPngDecCreate(u32 mainHandle_addr, u32 threadInParam_addr, u32 threadOutParam_addr);\n", "/* CellPngDecExtThreadInParam guest layout (big-endian, SDK):\n *   +0 spurs(u64)  +8 priority(u8[8])  +16 maxContention(u32)\n * The SPURS SPU-decoder configuration of the Ext API. */\ntypedef struct CellPngDecExtThreadInParam {\n    u64 spurs;\n    u8  priority[8];\n    u32 maxContention;\n} CellPngDecExtThreadInParam;\n\n/* CellPngDecExtThreadOutParam guest layout (big-endian, SDK):\n *   +0 reserved(u32) */\ntypedef struct CellPngDecExtThreadOutParam {\n    u32 reserved;\n} CellPngDecExtThreadOutParam;\n\ntypedef struct CellPngDecThreadOutParam {\n    u32 pngCodecVersion;\n} CellPngDecThreadOutParam;\n\n/* Source descriptor -- HOST-side working copy (NOT the guest layout; the guest\n * CellPngDecSrc is marshalled field-by-field in cellPngDecOpen). fileName points\n * at the sub-handle's host path buffer; streamPtr holds the guest address. */\ntypedef struct CellPngDecSrc {\n    u32         srcSelect;          /* CELL_PNGDEC_FILE or CELL_PNGDEC_BUFFER */\n    const char* fileName;           /* host path (if FILE) */\n    u64         fileOffset;         /* Offset within file */\n    u32         fileSize;           /* Size of data */\n    u32         streamPtr;          /* Buffer guest address (if BUFFER) */\n    u32         streamSize;         /* Buffer size */\n} CellPngDecSrc;\n\n/* Image info from header */\ntypedef struct CellPngDecInfo {\n    u32  imageWidth;\n    u32  imageHeight;\n    u32  numComponents;\n    u32  colorSpace;        /* CELL_PNGDEC_GRAYSCALE, _RGB, etc. */\n    u32  bitDepth;\n    u32  interlaceMethod;\n    u32  chunkInformation;\n} CellPngDecInfo;\n\n/* Input parameters for decode */\ntypedef struct CellPngDecInParam {\n    u32  commandPtr;        /* volatile, decode command */\n    u32  outputMode;\n    u32  outputColorSpace;  /* desired output color space */\n    u32  outputBitDepth;\n    u32  outputPackFlag;\n    u32  outputAlphaSelect;\n    u32  outputColorAlpha;\n} CellPngDecInParam;\n\n/* Output parameters after parameter set */\ntypedef struct CellPngDecOutParam {\n    u64  outputWidthByte;\n    u32  outputWidth;\n    u32  outputHeight;\n    u32  outputComponents;\n    u32  outputBitDepth;\n    u32  outputMode;\n    u32  outputColorSpace;\n    u32  useMemorySpace;\n} CellPngDecOutParam;\n\n/* Open info returned by Open */\ntypedef struct CellPngDecOpnInfo {\n    u32  initSpaceAllocated;\n} CellPngDecOpnInfo;\n\n/* Data info returned by DecodeData */\ntypedef struct CellPngDecDataInfo {\n    u32  chunkInformation;\n    u32  numText;\n    u32  numUnknownChunk;\n    u32  status;            /* CELL_PNGDEC_DEC_STATUS_FINISH etc. */\n} CellPngDecDataInfo;\n\n/* ---------------------------------------------------------------------------\n * Functions\n * -----------------------------------------------------------------------*/\n\n/* Pointer parameters are GUEST addresses (u32): the HLE bridge forwards raw\n * gpr values, so these arrive as big-endian guest addresses, not host pointers.\n * Marshalling to/from guest memory happens inside the .c. */\ns32 cellPngDecCreate(u32 mainHandle_addr, u32 threadInParam_addr, u32 threadOutParam_addr);\n\ns32 cellPngDecExtCreate(u32 mainHandle_addr, u32 threadInParam_addr,\n                       u32 threadOutParam_addr, u32 extThreadInParam_addr,\n                       u32 extThreadOutParam_addr);"),
        ),
    ),
    FileOverlay(
        path='libs/misc/cellOskDialog.c',
        base_sha256='612629a305963b38947b66c1bc32b54ce8527c18abb0484472abc17555461fc5',
        patched_sha256='43579f1e0b32e7f126732ac5cb95303f13f9f9d56b949a23d18ae84d3acedd30',
        replacements=(
            ('---------------------------------------------------------------------------\n * API implementations\n * -----------------------------------------------------------------------*/\n\ns32 cellOskDialogInit(u32 container)\n{\n    (void)container;\n    printf("[cellOskDialog] Init()\\n");\n\n    if (s_osk_initialized)\n        return CELL_OSK_ERROR_ALREADY_INITIALIZED;\n\n    s_osk_initialized = 1;\n    s_osk_loaded = 0;\n    return CELL_OK;\n}\n\ns32 cellOskDialogEnd(void)\n{\n    printf("[cellOskDialog] End()\\n");\n\n    if (!s_osk_initialized)\n        return CELL_OSK_ERROR_NOT_INITIALIZED;\n\n    s_osk_initialized = 0;\n    s_osk_loaded = 0;\n    return CELL_OK;\n}\n\ns32 cellOskDialogLoadAsync(u32 container,\n                           const CellOskDialogParam* dialogParam,\n                           const CellOskDialogInputFieldInfo* inputFieldInfo)\n{\n#ifdef PS3RECOMP_NATIVE_OSK\n    return osk_native_load(GUEST_EA(dialogParam), GUEST_EA(inputFieldInfo));\n#endif\n    (void)container; (void)dialogParam;\n\n    if (!s_osk_initialized)\n        return CELL_OSK_ERROR_NOT_INITIALIZED;\n\n    if (s_osk_loaded)\n        return CELL_OSK_ERROR_DIALOG_ALREADY_LOADED;\n\n    s_osk_loaded = 1;\n\n    u32 info_ea    = GUEST_EA(inputFieldInfo);\n    u32 message_ea = info_ea ? vm_read32(info_ea + OSKIF_O_MESSAGE)   : 0;\n    u32 init_ea    = info_ea ? vm_read32(info_ea + OSKIF_O_INIT_TEXT) : 0;\n\n    static CellOskDialogChar host_init[CELL_OSK_MAX_TEXT_LENGTH + 1];\n    u32 init_len = osk_guest_utf16(init_ea, host_init, CELL_OSK_MAX_TEXT_LENGTH);\n\n    /* Log the prompt if available */\n    if (message_ea) {\n        static CellOskDialogChar host_msg[CELL_OSK_MAX_TEXT_LENGTH + 1];\n        osk_guest_utf16(message_ea, host_msg, CELL_OSK_MAX_TEXT_LENGTH);\n        char prompt[256];\n        osk_utf16_to_ascii(host_msg, prompt, sizeof(prompt) - 1);\n        printf("[cellOskDialog] LoadAsync - Prompt: \\"%s\\"\\n", prompt);\n    } else {\n        printf("[cellOskDialog] LoadAsync - (no prompt)\\n");\n    }', 'Subsequent-dialog configuration (SDK): which key panel the OSK offers and\n * which input devices may feed it. Kept as module state; the values are\n * reported on LoadAsync. Defaults match the SDK: 10-key panel, pad mask. */\nstatic u32 s_key_layout_option = CELL_OSKDIALOG_10KEY_PANEL;\nstatic u32 s_device_mask       = CELL_OSKDIALOG_DEVICE_MASK_PAD;\n\n/* cellOskDialogSetKeyLayoutOption(option)\n *\n * Selects the OSK key panel: CELL_OSKDIALOG_10KEY_PANEL (0x1) and/or\n * CELL_OSKDIALOG_FULLKEY_PANEL (0x2). Per the SDK the valid range is exactly\n * those bits (1..3); anything else -- including 0 -- is rejected with\n * CELL_OSKDIALOG_ERROR_PARAM (the emulators\' cellOskDialog checks the same\n * range). */\ns32 cellOskDialogSetKeyLayoutOption(u32 option)\n{\n    printf("[cellOskDialog] SetKeyLayoutOption(option=0x%X)\\n", option);\n\n    if (option == 0 || option > 3)\n        return (s32)CELL_OSKDIALOG_ERROR_PARAM;\n\n    s_key_layout_option = option;\n    return CELL_OK;\n}\n\n/* cellOskDialogSetDeviceMask(deviceMask)\n *\n * Selects which input devices may feed the OSK. Per the SDK the mask is a\n * superset of the pad\'s bits, i.e. 0x00000000..CELL_OSKDIALOG_DEVICE_MASK_PAD\n * (0xFF); larger values are rejected with CELL_OSKDIALOG_ERROR_PARAM. */\ns32 cellOskDialogSetDeviceMask(u32 deviceMask)\n{\n    printf("[cellOskDialog] SetDeviceMask(mask=0x%X)\\n", deviceMask);\n\n    if (deviceMask > CELL_OSKDIALOG_DEVICE_MASK_PAD)\n        return (s32)CELL_OSKDIALOG_ERROR_PARAM;\n\n    s_device_mask = deviceMask;\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * API implementations\n * -----------------------------------------------------------------------*/\n\ns32 cellOskDialogInit(u32 container)\n{\n    (void)container;\n    printf("[cellOskDialog] Init()\\n");\n\n    if (s_osk_initialized)\n        return CELL_OSK_ERROR_ALREADY_INITIALIZED;\n\n    s_osk_initialized = 1;\n    s_osk_loaded = 0;\n    return CELL_OK;\n}\n\ns32 cellOskDialogEnd(void)\n{\n    printf("[cellOskDialog] End()\\n");\n\n    if (!s_osk_initialized)\n        return CELL_OSK_ERROR_NOT_INITIALIZED;\n\n    s_osk_initialized = 0;\n    s_osk_loaded = 0;\n    return CELL_OK;\n}\n\ns32 cellOskDialogLoadAsync(u32 container,\n                           const CellOskDialogParam* dialogParam,\n                           const CellOskDialogInputFieldInfo* inputFieldInfo)\n{\n#ifdef PS3RECOMP_NATIVE_OSK\n    return osk_native_load(GUEST_EA(dialogParam), GUEST_EA(inputFieldInfo));\n#endif\n    (void)container; (void)dialogParam;\n\n    if (!s_osk_initialized)\n        return CELL_OSK_ERROR_NOT_INITIALIZED;\n\n    if (s_osk_loaded)\n        return CELL_OSK_ERROR_DIALOG_ALREADY_LOADED;\n\n    s_osk_loaded = 1;\n\n    u32 info_ea    = GUEST_EA(inputFieldInfo);\n    u32 message_ea = info_ea ? vm_read32(info_ea + OSKIF_O_MESSAGE)   : 0;\n    u32 init_ea    = info_ea ? vm_read32(info_ea + OSKIF_O_INIT_TEXT) : 0;\n\n    static CellOskDialogChar host_init[CELL_OSK_MAX_TEXT_LENGTH + 1];\n    u32 init_len = osk_guest_utf16(init_ea, host_init, CELL_OSK_MAX_TEXT_LENGTH);\n\n    /* Log the prompt if available */\n    if (message_ea) {\n        static CellOskDialogChar host_msg[CELL_OSK_MAX_TEXT_LENGTH + 1];\n        osk_guest_utf16(message_ea, host_msg, CELL_OSK_MAX_TEXT_LENGTH);\n        char prompt[256];\n        osk_utf16_to_ascii(host_msg, prompt, sizeof(prompt) - 1);\n        printf("[cellOskDialog] LoadAsync - Prompt: \\"%s\\"\\n", prompt);\n    } else {\n        printf("[cellOskDialog] LoadAsync - (no prompt)\\n");\n    }\n    printf("[cellOskDialog] keyLayoutOption=0x%X deviceMask=0x%X\\n",\n           s_key_layout_option, s_device_mask);'),
        ),
    ),
    FileOverlay(
        path='libs/misc/cellOskDialog.h',
        base_sha256='3b69dce76561815a5859c0277c5f5390d6f53ee285bf13629921a9704ec94b5d',
        patched_sha256='86ec54c56053995286f6db3e037ea1801c50c177a99621bbab9d2b88258a3644',
        replacements=(
            ('---------------------------------------------------------------------------\n * Dialog result codes\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_DIALOG_RESULT_OK               0\n#define CELL_OSK_DIALOG_RESULT_CANCELED         1\n#define CELL_OSK_DIALOG_RESULT_ABORT            2\n\n/* ---------------------------------------------------------------------------\n * Input field types\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_OK           0\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_CANCELED     1\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_ABORT        2\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_NO_INPUT_TEXT 3\n\n/* ---------------------------------------------------------------------------\n * Layout modes\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_PANEL_MODE_DEFAULT             0\n#define CELL_OSK_PANEL_MODE_DEFAULT_NO_JP       1\n#define CELL_OSK_PANEL_MODE_ALPHABET_FULL       2\n#define CELL_OSK_PANEL_MODE_NUMERAL_FULL        3\n#define CELL_OSK_PANEL_MODE_NUMERAL             4\n#define CELL_OSK_PANEL_MODE_URL                 5\n#define CELL_OSK_PANEL_MODE_EMAIL               6\n#define CELL_OSK_PANEL_MODE_PASSWORD            7\n\n/* ---------------------------------------------------------------------------\n * Continuous mode\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_CONTINUOUS_MODE_NONE           0\n#define CELL_OSK_CONTINUOUS_MODE_SEND           1\n#define CELL_OSK_CONTINUOUS_MODE_NEWLINE        2\n\n/* ---------------------------------------------------------------------------\n * Max sizes\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_MAX_TEXT_LENGTH                 512\n#define CELL_OSK_MAX_TITLE_LENGTH               64\n\n/* ---------------------------------------------------------------------------\n * Structures\n * -----------------------------------------------------------------------*/\n\n/* UTF-16LE character (PS3 uses big-endian u16, but for HLE we use host) */\ntypedef u16 CellOskDialogChar;\n\ntypedef struct CellOskDialogInputFieldInfo {\n    CellOskDialogChar*  message;        /* prompt text (UTF-16) */\n    CellOskDialogChar*  init_text;      /* initial text (UTF-16) */\n    u32                 limit_length;   /* max input chars */\n} CellOskDialogInputFieldInfo;\n\ntypedef struct CellOskDialogCallbackReturnParam {\n    s32                 result;         /* CELL_OSK_DIALOG_INPUT_FIELD_RESULT_* */\n    u32                 numCharsResultString;\n    CellOskDialogChar*  pResultString;\n} CellOskDialogCallbackReturnParam;\n\ntypedef struct CellOskDialogPoint {\n    float x;\n    float y;\n} CellOskDialogPoint;\n\ntypedef struct CellOskDialogParam {\n    u32                 allowOskPanelFlg;\n    u32                 firstViewPanel;\n    CellOskDialogPoint  controlPoint;\n    s32                 prohibitFlgs;\n} CellOskDialogParam;\n\n/* ---------------------------------------------------------------------------\n * Functions\n * -----------------------------------------------------------------------*/\n\ns32 cellOskDialogInit(u32 container);\ns32 cellOskDialogEnd(void', "cellOskDialogSetKeyLayoutOption / cellOskDialogSetDeviceMask constants and\n * the parameter error those setters return. Values per the SDK's\n * CellOskDialogError/panels enums (the same values the PS3 emulators' cellOskDialog\n * module returns): the setters reject anything outside the documented ranges\n * with CELL_OSKDIALOG_ERROR_PARAM. */\n#define CELL_OSKDIALOG_ERROR_PARAM          0x8002B504\n#define CELL_OSKDIALOG_10KEY_PANEL          0x00000001\n#define CELL_OSKDIALOG_FULLKEY_PANEL        0x00000002\n#define CELL_OSKDIALOG_DEVICE_MASK_PAD      0x000000FF\n\n/* ---------------------------------------------------------------------------\n * Dialog result codes\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_DIALOG_RESULT_OK               0\n#define CELL_OSK_DIALOG_RESULT_CANCELED         1\n#define CELL_OSK_DIALOG_RESULT_ABORT            2\n\n/* ---------------------------------------------------------------------------\n * Input field types\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_OK           0\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_CANCELED     1\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_ABORT        2\n#define CELL_OSK_DIALOG_INPUT_FIELD_RESULT_NO_INPUT_TEXT 3\n\n/* ---------------------------------------------------------------------------\n * Layout modes\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_PANEL_MODE_DEFAULT             0\n#define CELL_OSK_PANEL_MODE_DEFAULT_NO_JP       1\n#define CELL_OSK_PANEL_MODE_ALPHABET_FULL       2\n#define CELL_OSK_PANEL_MODE_NUMERAL_FULL        3\n#define CELL_OSK_PANEL_MODE_NUMERAL             4\n#define CELL_OSK_PANEL_MODE_URL                 5\n#define CELL_OSK_PANEL_MODE_EMAIL               6\n#define CELL_OSK_PANEL_MODE_PASSWORD            7\n\n/* ---------------------------------------------------------------------------\n * Continuous mode\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_CONTINUOUS_MODE_NONE           0\n#define CELL_OSK_CONTINUOUS_MODE_SEND           1\n#define CELL_OSK_CONTINUOUS_MODE_NEWLINE        2\n\n/* ---------------------------------------------------------------------------\n * Max sizes\n * -----------------------------------------------------------------------*/\n#define CELL_OSK_MAX_TEXT_LENGTH                 512\n#define CELL_OSK_MAX_TITLE_LENGTH               64\n\n/* ---------------------------------------------------------------------------\n * Structures\n * -----------------------------------------------------------------------*/\n\n/* UTF-16LE character (PS3 uses big-endian u16, but for HLE we use host) */\ntypedef u16 CellOskDialogChar;\n\ntypedef struct CellOskDialogInputFieldInfo {\n    CellOskDialogChar*  message;        /* prompt text (UTF-16) */\n    CellOskDialogChar*  init_text;      /* initial text (UTF-16) */\n    u32                 limit_length;   /* max input chars */\n} CellOskDialogInputFieldInfo;\n\ntypedef struct CellOskDialogCallbackReturnParam {\n    s32                 result;         /* CELL_OSK_DIALOG_INPUT_FIELD_RESULT_* */\n    u32                 numCharsResultString;\n    CellOskDialogChar*  pResultString;\n} CellOskDialogCallbackReturnParam;\n\ntypedef struct CellOskDialogPoint {\n    float x;\n    float y;\n} CellOskDialogPoint;\n\ntypedef struct CellOskDialogParam {\n    u32                 allowOskPanelFlg;\n    u32                 firstViewPanel;\n    CellOskDialogPoint  controlPoint;\n    s32                 prohibitFlgs;\n} CellOskDialogParam;\n\n/* ---------------------------------------------------------------------------\n * Functions\n * -----------------------------------------------------------------------*/\n\ns32 cellOskDialogInit(u32 container);\ns32 cellOskDialogEnd(void);\ns32 cellOskDialogSetKeyLayoutOption(u32 option);\ns32 cellOskDialogSetDeviceMask(u32 deviceMask"),
        ),
    ),
    FileOverlay(
        path='libs/system/cellSysutil.c',
        base_sha256='3594e90f00d57961f64dfca38c24211b5d9772ba77e0b37eeb7f532f97468969',
        patched_sha256='861905b8d8480efbb499f9dff2ff3a32b35173d6e85b5cd4b529f7d5f2fda8ef',
        replacements=(
            ('ps3emu/guest_call.h"\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <stdint.h>\n#ifdef __APPLE__\n#include <CoreFoundation/CoreFoundation.h>   /* the host UI language */\n#endif\n#include <errno.h>\n#include <sys/stat.h>   /* mkdir -- preparing the /dev_hdd1 cache directory */\n#ifdef _WIN32\n#  include <direct.h>\n#  ifndef mkdir\n#    define mkdir(p, m) _mkdir(p)\n#  endif\n#endif\n\n/* Guest-memory stores — out-params from the recompiled title are guest VM\n * addresses, not host pointers. */\nextern void vm_write8(uint64_t addr, uint8_t v);\nextern void vm_write32(uint64_t addr, uint32_t v);\nextern uint8_t* vm_base;\n\n/* ---------------------------------------------------------------------------\n * Guest callback dispatch hook (set by the game\'s host code at startup).\n * -----------------------------------------------------------------------*/\nps3_guest_caller_fn g_ps3_guest_caller = NULL;\n\n/* ---------------------------------------------------------------------------\n * Internal state\n * -----------------------------------------------------------------------*/\n\ntypedef struct {\n    /* Stored as a guest OPD address rather than a host function pointer:\n     * the recompiled game passes its OPD addr through Register, and the\n     * dispatcher hook resolves the OPD when actually invoking. The\n     * CellSysutilCallback typedef maps to a pointer, so we cast through\n     * uintptr_t at the API boundary. */\n    uint32_t            guest_opd;\n    uint32_t            userdata;     /* guest pointer; opaque to the runtime */\n    int                 registered;\n} SysutilCallbackSlot;\n\nstatic SysutilCallbackSlot s_callbacks[CELL_SYSUTIL_MAX_CALLBACKS];\n\n/* ---------------------------------------------------------------------------\n * Sysutil event queue.\n *\n * The OS would deliver events asynchronously (XMB open/close, drawing\n * begin/end, save-data complete, etc.). Games drain them by calling\n * cellSysutilCheckCallback periodically. We accept queued events from\n * the host side via cellSysutilQueueEvent() and drain them here.\n * -----------------------------------------------------------------------*/\n\ntypedef struct {\n    int      slot;\n    uint32_t status;\n    uint32_t param;\n} SysutilEvent;\n\n#define SYSUTIL_EVENT_QUEUE_SIZE 32\nstatic SysutilEvent s_event_queue[SYSUTIL_EVENT_QUEUE_SIZE];\nstatic int          s_event_head = 0;  /* next read */\nstatic int          s_event_tail = 0;  /* next write */\n\nvoid cellSysutilQueueEvent(int slot, uint32_t status, uint32_t param)\n{\n    int next = (s_event_tail + 1) % SYSUTIL_EVENT_QUEUE_SIZE;\n    if (next == s_event_head) {\n        printf("[cellSysutil] event queue full — dropping status=0x%X\\n", status);\n        return;\n    }\n    s_event_queue[s_event_tail].slot   = slot;\n    s_event_queue[s_event_tail].status = status;\n    s_event_queue[s_event_tail].param  = param;\n    s_event_tail = next;\n}\n\n/* Dialog and other one-shot completions carry their own OPD, rather than a\n * registered sysutil slot. Detach one batch before invoking guest code so a\n * callback may safely enqueue another completion for the next poll. */\n#ifdef _WIN32\n#include <windows.h>\nstatic SRWLOCK s_completion_lock = SRWLOCK_INIT;\n#define COMPLETION_LOCK() AcquireSRWLockExclusive(&s_completion_lock)\n#define COMPLETION_UNLOCK() ReleaseSRWLockExclusive(&s_completion_lock)\n#else\n#include <pthread.h>\nstatic pthread_mutex_t s_completion_lock = PTHREAD_MUTEX_INITIALIZER;\n#define COMPLETION_LOCK() pthread_mutex_lock(&s_completion_lock)\n#define COMPLETION_UNLOCK() pthread_mutex_unlock(&s_completion_lock)\n#endif\n/* MinGW GCC ignores __declspec(thread), so it is for MSVC only. */\n#if defined(_MSC_VER)\n#define COMPLETION_TLS __declspec(thread)\n#else\n#define COMPLETION_TLS _Thread_local\n#endif\n\ntypedef struct GuestCompletion {\n    struct GuestCompletion* next;\n    u32 opd;\n    u64 args[8];\n} GuestCompletion;\nstatic GuestCompletion* s_completion_head;\nstatic GuestCompletion* s_completion_tail;\n\ns32 cellSysutilQueueGuestCallbackArgs(u32 opd, const u64 args[8])\n{\n    if (!opd) return CELL_OK;\n    GuestCompletion* item = malloc(sizeof(*item));\n    if (!item) return (s32)CELL_ENOMEM;\n    item->next = NULL; item->opd = opd; memcpy(item->args, args, sizeof(item->args));\n    COMPLETION_LOCK();\n    if (s_completion_tail) s_completion_tail->next = item;\n    else s_completion_head = item;\n    s_completion_tail = item;\n    COMPLETION_UNLOCK();\n    return CELL_OK;\n}\n\ns32 cellSysutilQueueGuestCallback(u32 opd, u64 arg0, u64 arg1)\n{\n    const u64 args[8] = {arg0, arg1, 0, 0, 0, 0, 0, 0};\n    return cellSysutilQueueGuestCallbackArgs(opd, args);\n}\n\nstatic void drain_guest_completions(void)\n{\n    static COMPLETION_TLS int draining;\n    if (draining || !g_ps3_guest_caller) return;\n    draining = 1;\n    COMPLETION_LOCK();\n    GuestCompletion* item = s_completion_head;\n    s_completion_head = s_completion_tail = NULL;\n    COMPLETION_UNLOCK();\n    while (item) {\n        GuestCompletion* next = item->next;\n        g_ps3_guest_caller(item->opd, item->args[0], item->args[1], item->args[2],\n            item->args[3], item->args[4], item->args[5], item->args[6], item->args[7]);\n        free(item);\n        item = next;\n    }\n    draining = 0;\n}\n\nstatic s32 s_bgm_enabled = 1;\nstatic s32 s_bgm_status = CELL_SYSUTIL_BGMPLAYBACK_STATUS_STOP;\nstatic char s_cache_path[CELL_SYSCACHE_PATH_MAX];\nstatic int s_cache_mounted = 0;\n\nstatic void (*s_disc_change_cb)(void*) = NULL;\nstatic void* s_disc_change_arg = NULL;\n\n/* ---------------------------------------------------------------------------\n * Core callbacks & params\n * -----------------------------------------------------------------------*/\n\ns32 cellSysutilRegisterCallback(s32 slot, CellSysutilCallback func, void* userdata)\n{\n    /* `func` and `userdata` are guest VM addresses; reinterpret without\n     * touching them. NULL func means "unregister this slot" — some games\n     * (notably flOw) call Register with func=NULL as a clear-on-poll. */\n    uint32_t func_addr     = (uint32_t)(uintptr_t)func;\n    uint32_t userdata_addr = (uint32_t)(uintptr_t)userdata;\n\n    printf("[cellSysutil] RegisterCallback(slot=%d, func=0x%08X)\\n",\n           slot, func_addr);\n\n    if (slot < 0 || slot >= CELL_SYSUTIL_MAX_CALLBACKS)\n        return CELL_SYSUTIL_ERROR_NUM;\n\n    if (func_addr == 0) {\n        /* Treat as Unregister — matches observed game behaviour. */\n        s_callbacks[slot].guest_opd  = 0;\n        s_callbacks[slot].userdata   = 0;\n        s_callbacks[slot].registered = 0;\n        return CELL_OK;\n    }\n\n    s_callbacks[slot].guest_opd  = func_addr;\n    s_callbacks[slot].userdata   = userdata_addr;\n    s_callbacks[slot].registered = 1;\n\n    return CELL_OK;\n}\n\ns32 cellSysutilUnregisterCallback(s32 slot)\n{\n    printf("[cellSysutil] UnregisterCallback(slot=%d)\\n", slot);\n\n    if (slot < 0 || slot >= CELL_SYSUTIL_MAX_CALLBACKS)\n        return CELL_SYSUTIL_ERROR_NUM;\n\n    s_callbacks[slot].guest_opd  = 0;\n    s_callbacks[slot].userdata   = 0;\n    s_callbacks[slot].registered = 0;\n\n    return CELL_OK;\n}\n\n/* Whether the title actually pumps sysutil. cellMsgDialog needs to know: it\n * defers a dialog answer to this pump (which is where hardware delivers it) and\n * must not defer into a pump that never runs. */\nstatic int s_pump_seen = 0;\nint cellSysutil_pump_seen(void) { return s_pump_seen; }\n\n/* A native on-screen keyboard host (libs/misc/osk_native.c) installs its pump\n * with its first request, so sysutil never links against the OSK and builds\n * without one are unchanged. The pump turns host completions into queued\n * OSK events, which the drain below then delivers on this same poll. */\nstatic void (*volatile s_osk_pump)(void);\nvoid cellSysutil_set_osk_pump(void (*pump)(void)) { s_osk_pump = pump; }\n\ns32 cellSysutilCheckCallback(void)\n{\n    /* Give a no-button dialog the title has left open past its grace period\n     * its dismissal. Done before the drain so the callback it queues is\n     * delivered on this same poll. */\n    { extern void cellMsgDialog_tick(void); cellMsgDialog_tick(); }\n    /* Turn psnr replies and pushes into queued NP callbacks first, so this\n     * same poll delivers them. A no-op when no psnr server is configured. */\n    { extern void np_psnr_pump(void); np_psnr_pump(); }\n    /* A pending PSN terms-of-service answer (cellSysutilNpEula.c) joins the\n     * completions, so this same poll runs the title\'s callback. */\n    { extern void ps3_np_eula_tick(void); ps3_np_eula_tick(); }\n    { void (*pump)(void) = s_osk_pump; if (pump) pump(); }\n    drain_guest_completions();\n    /* No cellMsgDialog_pump() here: #155 replaced that mechanism with\n     * drain_guest_completions() above, deferring a dialog answer to this poll\n     * instead of pumping it separately. #156 branched before #155 landed, so its\n     * context still names the old call. */\n    {\n      if (!s_pump_seen) {\n          s_pump_seen = 1;\n          printf("[cellSysutil] CheckCallback: the title pumps sysutil%c", 10);\n      }\n    }\n    /* Drain the event queue, dispatching each event into guest code via\n     * the registered ps3_guest_caller hook. Standard PS3 sysutil callback\n     * signature is:\n     *   void cb(uint64_t status, uint64_t param, void* userdata)\n     * which maps to PPC r3=status, r4=param, r5=userdata; r6 is unused.\n     *\n     * Stops when the queue empties OR when no guest caller is installed\n     * (in which case we drop pending events to avoid stalling).\n     */\n    while (s_event_head != s_event_tail) {\n        SysutilEvent e = s_event_queue[s_event_head];\n        s_event_head = (s_event_head + 1) % SYSUTIL_EVENT_QUEUE_SIZE;\n\n        if (e.slot < 0 || e.slot >= CELL_SYSUTIL_MAX_CALLBACKS) continue;\n        if (!s_callbacks[e.slot].registered) continue;\n        if (!s_callbacks[e.slot].guest_opd) continue;\n\n        if (g_ps3_guest_caller) {\n            g_ps3_guest_caller(s_callbacks[e.slot].guest_opd,\n                               (uint64_t)e.status,\n                               (uint64_t)e.param,\n                               (uint64_t)s_callbacks[e.slot].userdata,\n                               0, 0, 0, 0, 0);\n        }\n    }\n    return CELL_OK;\n}\n\n/* value_ea is a GUEST address, and it is spelt as one. It used to be declared\n * s32* and immediately cast back to a guest EA, with a comment explaining that\n * dereferencing it as a host pointer faults -- true, and no help to a caller\n * who reads the declaration instead of the body. A host that translated the\n * argument first, which is what a pointer parameter asks for, handed this the\n * address of a host stack local; the cast truncated it to 32 bits and\n * vm_write32 stored four bytes at whatever guest address that spelt. It varies\n * with stack layout, so it lands somewhere different every run and nowhere\n * near the guest\'s variable, and nothing on the way says a word.\n *\n * A u32 cannot be passed a host pointer by accident. */\n/* The console language the title is told (dub, subtitles, menus), in order:\n * PS3_LANG if set -- a CELL_SYSUTIL_LANG_* number or a code: en, en-gb, ja,\n * fr, es, de, it, nl, pt (Portugal), pt-br, ru, ko, zh-t, zh-s, fi, sv, da,\n * no, pl, tr; else the host\'s UI language (Windows: the user\'s UI LANGID;\n * elsewhere LC_ALL, LC_MESSAGES, LANG); else English (US), the old fixed\n * answer. A title only switches if its data carries that language. */\nstatic int sysutil_ieq(const char* a, const char* b)\n{\n    for (; *a && *b; a++, b++) {\n        char x = *a, y = *b;\n        if (x >= \'A\' && x <= \'Z\') x = (char)(x - \'A\' + \'a\');\n        if (y >= \'A\' && y <= \'Z\') y = (char)(y - \'A\' + \'a\');\n        if (x != y) return 0;\n    }\n    return *a == *b;\n}\n\n/* "pt_BR.UTF-8" -> "pt-br", "zh_TW" -> "zh-t", "nb_NO" -> "no", "fr_FR" -> "fr";\n * "C"/"POSIX"/empty -> "" (no preference). */\nstatic void sysutil_locale_code(const char* loc, char* out, size_t n)\n{\n    out[0] = 0;\n    if (!loc || !*loc || !strcmp(loc, "C") || !strcmp(loc, "POSIX") || n < 6) return;\n    char ll[4] = {0}, cc[4] = {0};\n    size_t i = 0;\n    for (; i < 3 && loc[i] && loc[i] != \'_\' && loc[i] != \'-\' && loc[i] != \'.\' && loc[i] != \'@\'; i++)\n        ll[i] = (char)((loc[i] >= \'A\' && loc[i] <= \'Z\') ? loc[i] - \'A\' + \'a\' : loc[i]);\n    if (loc[i] == \'_\' || loc[i] == \'-\') {\n        size_t j = 0;\n        for (i++; j < 3 && loc[i] && loc[i] != \'.\' && loc[i] != \'@\'; i++, j++)\n            cc[j] = (char)((loc[i] >= \'A\' && loc[i] <= \'Z\') ? loc[i] - \'A\' + \'a\' : loc[i]);\n    }\n    if (!strcmp(ll, "c") || !strcmp(ll, "pos")) { out[0] = 0; return; }   /* C.UTF-8, POSIX */\n    if (!strcmp(ll, "zh")) {\n        const int hant = strstr(loc, "Hant") || strstr(loc, "hant");\n        snprintf(out, n, "%s", (hant || !strcmp(cc, "tw") || !strcmp(cc, "hk") || !strcmp(cc, "mo")) ? "zh-t" : "zh-s");\n    } else if (!strcmp(ll, "nb") || !strcmp(ll, "nn")) {\n        snprintf(out, n, "no");\n    } else if (!strcmp(ll, "pt") && !strcmp(cc, "br")) {\n        snprintf(out, n, "pt-br");\n    } else if (!strcmp(ll, "en") && (!strcmp(cc, "gb") || !strcmp(cc, "au") || !strcmp(cc, "nz") ||\n                                     !strcmp(cc, "ie") || !strcmp(cc, "za") || !strcmp(cc, "in"))) {\n        /* the regions that got the UK English release */\n        snprintf(out, n, "en-gb");\n    } else {\n        snprintf(out, n, "%s", ll);\n    }\n}\n\n/* The host\'s UI language as a PS3_LANG code, or "" when it has none. */\nstatic void sysutil_host_language(char* out, size_t n)\n{\n    out[0] = 0;\n#ifdef _WIN32\n    const LANGID id = GetUserDefaultUILanguage();\n    const unsigned prim = id & 0x3FFu, sub = (unsigned)id >> 10;\n    static const struct { unsigned prim; const char* code; } w[] = {\n        {0x11, "ja"}, {0x09, "en"}, {0x0C, "fr"}, {0x0A, "es"}, {0x07, "de"},\n        {0x10, "it"}, {0x13, "nl"}, {0x16, "pt"}, {0x19, "ru"}, {0x12, "ko"},\n        {0x04, "zh"}, {0x0B, "fi"}, {0x1D, "sv"}, {0x06, "da"}, {0x14, "no"},\n        {0x15, "pl"}, {0x1F, "tr"},\n    };\n    for (unsigned i = 0; i < sizeof w / sizeof w[0]; i++)\n        if (w[i].prim == prim) { snprintf(out, n, "%s", w[i].code); break; }\n    /* UK, Australia, New Zealand, Ireland, South Africa, India: the regions\n     * that got the UK English release */\n    if (prim == 0x09 && (sub == 0x02 || sub == 0x03 || sub == 0x05 || sub == 0x06 ||\n                         sub == 0x07 || sub == 0x10)) snprintf(out, n, "en-gb");\n    if (prim == 0x16 && sub == 0x01) snprintf(out, n, "pt-br");          /* Portuguese (Brazil) */\n    /* Traditional: Taiwan, Hong Kong, Macao and the neutral zh-Hant (0x7C04) */\n    if (prim == 0x04) snprintf(out, n, (sub == 0x01 || sub == 0x03 || sub == 0x05 || sub == 0x1F) ? "zh-t" : "zh-s");\n#else\n    const char* vars[] = { "LC_ALL", "LC_MESSAGES", "LANG" };\n    for (unsigned i = 0; i < 3 && !out[0]; i++) sysutil_locale_code(getenv(vars[i]), out, n);\n#ifdef __APPLE__\n    /* An app started from the Finder has no LANG: ask for the user\'s first\n     * preferred language ("pt-BR", "en-GB", "zh-Hant-TW"...). */\n    if (!out[0]) {\n        CFArrayRef langs = CFLocaleCopyPreferredLanguages();\n        if (langs) {\n            if (CFArrayGetCount(langs) > 0) {\n                char buf[32];\n                CFStringRef l = (CFStringRef)CFArrayGetValueAtIndex(langs, 0);\n                if (CFStringGetCString(l, buf, sizeof buf, kCFStringEncodingUTF8)) {\n                    if (!strncmp(buf, "zh-Hant", 7)) snprintf(out, n, "zh-t");\n                    else if (!strncmp(buf, "zh-Hans", 7)) snprintf(out, n, "zh-s");\n                    else sysutil_locale_code(buf, out, n);\n                }\n            }\n            CFRelease(langs);\n        }\n    }\n#endif\n#endif\n}\n\nstatic s32 sysutil_language(void)\n{\n    static s32 lang = -1;\n    if (lang >= 0) return lang;\n    static const struct { const char* code; s32 id; } k[] = {\n        {"ja", CELL_SYSUTIL_LANG_JAPANESE}, {"en", CELL_SYSUTIL_LANG_ENGLISH_US},\n        {"en-us", CELL_SYSUTIL_LANG_ENGLISH_US}, {"fr", CELL_SYSUTIL_LANG_FRENCH},\n        {"es", CELL_SYSUTIL_LANG_SPANISH}, {"de", CELL_SYSUTIL_LANG_GERMAN},\n        {"it", CELL_SYSUTIL_LANG_ITALIAN}, {"nl", CELL_SYSUTIL_LANG_DUTCH},\n        {"pt", CELL_SYSUTIL_LANG_PORTUGUESE_PT}, {"pt-pt", CELL_SYSUTIL_LANG_PORTUGUESE_PT},\n        {"ru", CELL_SYSUTIL_LANG_RUSSIAN}, {"ko", CELL_SYSUTIL_LANG_KOREAN},\n        {"zh-t", CELL_SYSUTIL_LANG_CHINESE_T}, {"zh-s", CELL_SYSUTIL_LANG_CHINESE_S},\n        {"fi", CELL_SYSUTIL_LANG_FINNISH}, {"sv", CELL_SYSUTIL_LANG_SWEDISH},\n        {"da", CELL_SYSUTIL_LANG_DANISH}, {"no", CELL_SYSUTIL_LANG_NORWEGIAN},\n        {"pl", CELL_SYSUTIL_LANG_POLISH}, {"pt-br", CELL_SYSUTIL_LANG_PORTUGUESE_BR},\n        {"en-gb", CELL_SYSUTIL_LANG_ENGLISH_GB}, {"tr", CELL_SYSUTIL_LANG_TURKISH},\n    };\n    lang = CELL_SYSUTIL_LANG_ENGLISH_US;\n    const char* e = getenv("PS3_LANG");\n    const char* from = "default";\n    if (e && *e) {\n        char* end = NULL;\n        long n = strtol(e, &end, 10);\n        if (end && *end == \'\\0\' && n >= 0 && n <= CELL_SYSUTIL_LANG_TURKISH) { lang = (s32)n; from = "PS3_LANG"; }\n        else {\n            unsigned i;\n            for (i = 0; i < sizeof k / sizeof k[0]; i++)\n                if (sysutil_ieq(e, k[i].code)) { lang = k[i].id; from = "PS3_LANG"; break; }\n            if (i == sizeof k / sizeof k[0])\n                printf("[cellSysutil] PS3_LANG=%s not recognised, using English\\n", e);\n        }\n    } else {\n        char host[8];\n        sysutil_host_language(host, sizeof host);\n        for (unsigned i = 0; host[0] && i < sizeof k / sizeof k[0]; i++)\n            if (sysutil_ieq(host, k[i].code)) { lang = k[i].id; from = "host"; break; }\n    }\n    printf("[cellSysutil] system language %d (%s)\\n", (int)lang, from);\n    return lang;\n}\n\ns32 cellSysutilGetSystemParamInt(s32 id, u32 value_ea)\n{\n    if (!value_ea)\n        return CELL_SYSUTIL_ERROR_VALUE;\n\n    s32 v = 0;\n    switch (id) {\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_LANG:\n        v = sysutil_language();\n        break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_ENTER_BUTTON_ASSIGN:\n        v = CELL_SYSUTIL_ENTER_BUTTON_ASSIGN_CROSS;\n        break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_DATE_FORMAT:    v = 0; break; /* YYYYMMDD */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_TIME_FORMAT:    v = 0; break; /* 24-hour */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_TIMEZONE:       v = 0; break; /* UTC */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_SUMMERTIME:     v = 0; break; /* No DST */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_GAME_PARENTAL_LEVEL:           v = 0; break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_GAME_PARENTAL_LEVEL0_RESTRICT: v = 0; break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_LICENSE_AREA: {\n        /* The console\'s licence area (a game picks region variants of its assets by it). $PS3_LICENSE_AREA (a number,\n         * the CELL_SYSUTIL_LICENSE_AREA_* values) wins; ASSUMPTION: without it, North America. */\n        const char* e = getenv("PS3_LICENSE_AREA");\n        v = (e && *e) ? (s32)atoi(e) : CELL_SYSUTIL_LICENSE_AREA_A;\n        break;\n    }\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_CURRENT_USER_HAS_NP_ACCOUNT:   v = 1; break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_CAMERA_PLFREQ:  v = 0; break; /* 60Hz */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_PAD_RUMBLE:     v = 1; break; /* Rumble on */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_KEYBOARD_TYPE:  v = 0; break; /* US/101 */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_PAD_AUTOOFF:    v = 0; break; /* Disabled */\n    default:\n        printf("[cellSysutil] GetSystemParamInt: unknown id 0x%04X\\n", id);\n        v = 0;\n        break;\n    }\n\n    vm_write32(value_ea, (uint32_t)v);\n    return CELL_OK;\n}\n\n/* buf_ea is a GUEST address, for the same reason and with the same history as\n * the Int form above: the body always treated it as one, and only the\n * declaration said otherwise. */\ns32 cellSysutilGetSystemParamString(s32 id, u32 buf_ea, u32 bufsize)\n{\n    if (!buf_ea || bufsize == 0)\n        return CELL_SYSUTIL_ERROR_VALUE;\n\n    switch (id) {\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_NICKNAME: {\n        const char* s = "ps3recomp_user";\n        u32 i;\n        for (i = 0; s[i] && i < bufsize - 1; i++) vm_write8(buf_ea + i, (uint8_t)s[i]);\n        vm_write8(buf_ea + i, 0);\n        break;\n    }\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_CURRENT_USERNAME: {\n        const char* s = "User";\n        u32 i;\n        for (i = 0; s[i] && i < bufsize - 1; i++) vm_write8(buf_ea + i, (uint8_t)s[i]);\n        vm_write8(buf_ea + i, 0);\n        break;\n    }\n    default:\n        printf("[cellSysutil] GetSystemParamString: unknown id 0x%04X\\n", id);\n        vm_write8(buf_ea, 0);\n        break;\n    }\n\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * BGM playback control\n * -----------------------------------------------------------------------*/\n\ns32 cellSysutilEnableBgmPlayback(void)\n{\n    printf("[cellSysutil] EnableBgmPlayback()\\n");\n    s_bgm_enabled = 1;\n    return CELL_OK;\n}\n\ns32 cellSysutilDisableBgmPlayback(void)\n{\n    printf("[cellSysutil] DisableBgmPlayback()\\n");\n    s_bgm_enabled = 0;\n    s_bgm_status = CELL_SYSUTIL_BGMPLAYBACK_STATUS_STOP;\n    return CELL_OK;\n}\n\ns32 cellSysutilGetBgmPlaybackStatus(s32* status)\n{\n    /* `status` is a GUEST address (YDKJ\'s "FMOD BGM status query thread" passes its\n     * own stack, e.g. 0xD011FF00) -- the old `*status = ...` dereferenced it as a\n     * HOST pointer and segfaulted (same bug the GetSystemParamInt comment above\n     * describes). It is also NOT an s32 out-param: the real API fills a\n     * CellSysutilBgmPlaybackStatus (guest, big-endian):\n     *   +0x00 u8  playerState        +0x01 u8 reserved[7]\n     *   +0x08 char contentId[16]     +0x18 u8 reserved2[8]\n     *   +0x20 s32 currentFadeRatio   +0x24 u8 reserved3[4]     (0x28 bytes)\n     */\n    uint32_t out_ea = (uint32_t)(uintptr_t)status;\n    if (!out_ea)\n        return CELL_SYSUTIL_ERROR_VALUE;\n\n    for (uint32_t o = 0; o < 0x28; o += 4)\n        vm_write32(out_ea + o, 0);\n    vm_write8(out_ea + 0x00, (uint8_t)s_bgm_status);   /* playerState */\n    vm_write32(out_ea + 0x20, 0);                      /* currentFadeRatio */\n    return CELL_OK;\n}\n\ns32 cellSysutilSetBgmPlaybackExtraParam(void* param)\n{\n    (void)param;\n    printf("[cellSysutil] SetBgmPlaybackExtraParam()\\n");\n    return CELL_OK;\n}\n\ns32 cellSysutilEnableBgmPlaybackEx(s32 param)\n{\n    (void)param;\n    printf("[cellSysutil] EnableBgmPlaybackEx(%d)\\n", param);\n    s_bgm_enabled = 1;\n    return CELL_OK;\n}\n\ns32 cellSysutilDisableBgmPlaybackEx(void)\n{\n    printf("[cellSysutil] DisableBgmPlaybackEx()\\n");\n    s_bgm_enabled = 0;\n    s_bgm_status = CELL_SYSUTIL_BGMPLAYBACK_STATUS_STOP;\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * System cache\n * -----------------------------------------------------------------------*/\n\ns32 cellSysCacheMount(char* param)\n{\n    /* The argument is a GUEST EA of CellSysCacheParam:\n     *   +0x00 char cacheId[32]       (IN)\n     *   +0x20 char getCachePath[136] (OUT)\n     *   +0xA8 void* reserved\n     * The old code strncpy\'d through the raw EA as a host char* -> host AV\n     * (LBP: write fault at 0xD00109F0, a guest thread-stack address). */\n    uint32_t ea = (uint32_t)(uintptr_t)param;\n    if (!ea)\n        return CELL_EINVAL;\n\n    char cache_id[33];\n    memcpy(cache_id, vm_base + ea, 32);\n    cache_id[32] = \'\\0\';\n    printf("[cellSysutil] SysCacheMount(id=\'%s\')\\n", cache_id);\n\n    snprintf(s_cache_path, CELL_SYSCACHE_PATH_MAX, "/dev_hdd1/cache/%s", cache_id);\n    size_t n = strlen(s_cache_path);\n    if (n > 135) n = 135;\n    memcpy(vm_base + ea + 0x20, s_cache_path, n);\n    vm_base[ea + 0x20 + n] = \'\\0\';\n    s_cache_mounted = 1;\n\n    /* The guest path above is only half the mount: /dev_hdd1 must also exist as\n     * a WRITABLE host directory, or a title\'s first cache open fails against the\n     * read-only disc root and it never creates its media threads. Create the\n     * cache directory under the same host root ppu_fs.cpp maps /dev_hdd1 to\n     * (PS3_HDD1_ROOT); without that root /dev_hdd1 is not remapped, so there is\n     * nothing to prepare. */\n    { const char* root = getenv("PS3_HDD1_ROOT");\n      if (root && *root) {\n          char hpath[512];\n          snprintf(hpath, sizeof hpath, "%s/cache", root);\n          mkdir(hpath, 0777);\n          snprintf(hpath, sizeof hpath, "%s/cache/%s", root, cache_id);\n          if (mkdir(hpath, 0777) == 0 || errno == EEXIST)\n              printf("[cellSysutil] SysCacheMount: host cache dir %s ready\\n", hpath);\n          else\n              printf("[cellSysutil] SysCacheMount: host cache dir %s NOT created (errno=%d)\\n",\n                     hpath, errno); } }\n\n    return CELL_OK;   /* CELL_SYSCACHE_RET_OK_CLEARED */\n}\n\ns32 cellSysCacheClear(void)\n{\n    printf("[cellSysutil] SysCacheClear()\\n");\n    s_cache_mounted = 0;\n    s_cache_path[0] = \'\\0\';\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * Disc game check\n * -----------------------------------------------------------------------*/\n\n/* cellDiscGameGetBootDiscInfo(CellDiscGameSystemFileParam* getParam)\n *\n * ONE argument, not three. This was declared (u32* type, char* titleId, u32\n * size), so the adapter handed it whatever r4 and r5 happened to hold at the\n * call -- and it wrote a title-id string through r4. In GT5P r4 still holds an\n * unrelated global the guest loaded for the cellDiscGameRegisterDiscChangeCallback\n * call two instructions earlier, so every boot stamped a string into 0x01025510.\n *\n * The real shape is a single out-struct the caller pre-zeroes (this title zeroes\n * 0x20 bytes of it) whose first field is titleId[CELL_DISCGAME_SYSP_TITLEID_SIZE].\n * The return code is what carries disc-vs-HDD: CELL_OK means booted from disc,\n * CELL_DISCGAME_ERROR_NOT_DISCBOOT (0x8002BD02) means not -- GT5P branches on\n * exactly those two values and ignores everything else.\n */\ns32 cellDiscGameGetBootDiscInfo(void* getParam)\n{\n    uint32_t ea = (uint32_t)(uintptr_t)getParam;\n    printf("[cellSysutil] DiscGameGetBootDiscInfo(param=0x%08X)\\n", ea);\n\n    if (ea) {\n        extern const char* cellGame_get_title_id(void);\n        const char* tid = cellGame_get_title_id();\n        if (!tid || !tid[0]) tid = "GAME00000";\n        size_t n = strlen(tid);\n        if (n > CELL_DISCGAME_SYSP_TITLEID_SIZE - 1)\n            n = CELL_DISCGAME_SYSP_TITLEID_SIZE - 1;\n        memcpy(vm_base + ea, tid, n);\n        vm_base[ea + n] = \'\\0\';\n    }\n\n    /* PS3_DISCGAME_BOOT=0 reports NOT_DISCBOOT instead, for a title that is\n     * genuinely installed to HDD. Disc is the default because that is the tree\n     * cellFs actually serves. */\n    { static int s_disc = -1;\n      if (s_disc < 0) { const char* e = getenv("PS3_DISCGAME_BOOT");\n                        s_disc = e ? atoi(e) : 1; }\n      if (!s_disc) {\n          printf("[cellSysutil]   -> NOT_DISCBOOT\\n");\n          return (s32)CELL_DISCGAME_ERROR_NOT_DISCBOOT;\n      } }\n    printf("[cellSysutil]   -> disc boot, titleId=\'%s\'\\n",\n           (const char*)(vm_base + ea));\n    return CELL_OK;\n}\n\ns32 cellDiscGameRegisterDiscChangeCallback(void (*callback)(void*), void* arg)\n{\n    printf("[cellSysutil] DiscGameRegisterDiscChangeCallback()\\n");\n    s_disc_change_cb = callback;\n    s_disc_change_arg = arg;\n    return CELL_OK;\n}\n\ns32 cellDiscGameUnregisterDiscChangeCallback(void)\n{\n    printf("[cellSysutil] DiscGameUnregisterDiscChangeCallback()\\n");\n    s_disc_change_cb = NULL;\n    s_disc_change_arg = NULL;\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * cellSysconf\n *\n * The accessory settings screen (audio devices, Bluetooth headsets) the system\n * overlays on a title. There is no such screen here, so Open finishes at\n * once: callback(CELL_OK, userdata) is queued as if the user had closed it,\n * and it runs on the title\'s next cellSysutilCheckCallback like every other\n * dialog completion, never from inside Open.\n *\n * Abort closes whatever settings screen is up; with none ever left open it is\n * a successful no-op. Resistance: Fall of Man calls it whenever it tears its\n * front end down -- starting the campaign, quitting, entering online play --\n * and it reached the game as an unresolved import.\n * -----------------------------------------------------------------------*/\n\ns32 cellSysconfOpen(u32 type, u32 func, u32 userdata, u32 extparam, u32 id)\n{\n    (void)extparam; (void)id;\n    printf("[cellSysutil] SysconfOpen(type=%u, func=0x%08X) -> closed\\n", type, func);\n    if (func)\n        cellSysutilQueueGuestCallback(func, (u64)CELL_OK, (u64)userdata);\n    return CELL_OK;\n}\n\ns32 cellSysconfAbort(void)\n{\n    printf("[cellSysutil] SysconfAbort()\\n");\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * Misc utilities\n * -----------------------------------------------------------------------*/\n\ns32 cellSysutilGetLicenseArea(void)\n{\n    /* Return \'A\' for America */\n    return \'A\';\n}\n\ns32 cellSysutilIsMeetingApp(void)\n{\n    return 0; /* Not a meeting app */\n}\n\n/* ---------------------------------------------------------------------------\n * Host quit: the window\'s close button, Cmd+Q, a host menu\'s "Quit game".\n *\n * What the console\'s "Quit Game" does first: every registered sysutil\n * callback gets CELL_SYSUTIL_REQUEST_EXITGAME, and the title tidies up and\n * calls sys_process_exit, which ends the process here (exit()). A title that\n * has not done so within PS3_QUIT_GRACE_MS (default 3000) is ended for it,\n * as the console does: once no save is being written (cellSaveData.c\n * ps3_savedata_busy, waited on for up to 10 s), with stdio flushed and the\n * atexit handlers run, exit(0) -- a normal end for whatever launched the\n * game. Runs on its own thread, so the caller (the main thread, the frame\n * clock) returns at once; a second request is ignored.\n * -----------------------------------------------------------------------*/\n#ifdef _WIN32\nstatic DWORD WINAPI host_quit_thread(LPVOID unused)\n#else\n#include <unistd.h>\nstatic void* host_quit_thread(void* unused)\n#endif\n{\n    (void)unused;\n    extern int ps3_savedata_busy(void);   /* cellSaveData.c */\n    int grace = 3000;\n    { const char* e = getenv("PS3_QUIT_GRACE_MS"); if (e && *e) grace = atoi(e); }\n    if (grace < 0) grace = 0;\n    int asked = 0;\n    for (int slot = 0; slot < CELL_SYSUTIL_MAX_CALLBACKS; ++slot) {\n        if (!s_callbacks[slot].registered || !s_callbacks[slot].guest_opd) continue;\n        const u64 args[8] = { CELL_SYSUTIL_REQUEST_EXITGAME, 0, s_callbacks[slot].userdata, 0, 0, 0, 0, 0 };\n        cellSysutilQueueGuestCallbackArgs(s_callbacks[slot].guest_opd, args);\n        asked++;\n    }\n    printf("[quit] REQUEST_EXITGAME to %d sysutil callback(s); waiting up to %d ms for the game\\n",\n           asked, grace);\n    fflush(stdout);\n    const int step = 50;\n    for (int t = 0; t < grace; t += step) {\n#ifdef _WIN32\n        Sleep(step);\n#else\n        usleep(step * 1000);\n#endif\n    }\n    int waited = 0;\n    while (ps3_savedata_busy() && waited < 10000) {\n#ifdef _WIN32\n        Sleep(step);\n#else\n        usleep(step * 1000);\n#endif\n        waited += step;\n    }\n    printf("[quit] the game did not exit on its own; ending it (save in flight: %s, waited %d ms) -> exit 0\\n",\n           ps3_savedata_busy() ? "yes, gave up" : "no", waited);\n    fflush(NULL);\n    exit(0);\n#ifdef _WIN32\n    return 0;\n#else\n    return NULL;\n#endif', 'cellFs.h"\n#include "ps3emu/guest_call.h"\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <stdint.h>\n#ifdef __APPLE__\n#include <CoreFoundation/CoreFoundation.h>   /* the host UI language */\n#endif\n#include <errno.h>\n#include <sys/stat.h>   /* mkdir -- preparing the /dev_hdd1 cache directory */\n#ifdef _WIN32\n#  include <direct.h>\n#  ifndef mkdir\n#    define mkdir(p, m) _mkdir(p)\n#  endif\n#endif\n\n/* Guest-memory stores — out-params from the recompiled title are guest VM\n * addresses, not host pointers. */\nextern void vm_write8(uint64_t addr, uint8_t v);\nextern void vm_write32(uint64_t addr, uint32_t v);\nextern uint8_t vm_read8(uint64_t addr);\nextern uint32_t vm_read32(uint64_t addr);\nextern uint8_t* vm_base;\n\n/* ---------------------------------------------------------------------------\n * Guest callback dispatch hook (set by the game\'s host code at startup).\n * -----------------------------------------------------------------------*/\nps3_guest_caller_fn g_ps3_guest_caller = NULL;\n\n/* ---------------------------------------------------------------------------\n * Internal state\n * -----------------------------------------------------------------------*/\n\ntypedef struct {\n    /* Stored as a guest OPD address rather than a host function pointer:\n     * the recompiled game passes its OPD addr through Register, and the\n     * dispatcher hook resolves the OPD when actually invoking. The\n     * CellSysutilCallback typedef maps to a pointer, so we cast through\n     * uintptr_t at the API boundary. */\n    uint32_t            guest_opd;\n    uint32_t            userdata;     /* guest pointer; opaque to the runtime */\n    int                 registered;\n} SysutilCallbackSlot;\n\nstatic SysutilCallbackSlot s_callbacks[CELL_SYSUTIL_MAX_CALLBACKS];\n\n/* ---------------------------------------------------------------------------\n * Sysutil event queue.\n *\n * The OS would deliver events asynchronously (XMB open/close, drawing\n * begin/end, save-data complete, etc.). Games drain them by calling\n * cellSysutilCheckCallback periodically. We accept queued events from\n * the host side via cellSysutilQueueEvent() and drain them here.\n * -----------------------------------------------------------------------*/\n\ntypedef struct {\n    int      slot;\n    uint32_t status;\n    uint32_t param;\n} SysutilEvent;\n\n#define SYSUTIL_EVENT_QUEUE_SIZE 32\nstatic SysutilEvent s_event_queue[SYSUTIL_EVENT_QUEUE_SIZE];\nstatic int          s_event_head = 0;  /* next read */\nstatic int          s_event_tail = 0;  /* next write */\n\nvoid cellSysutilQueueEvent(int slot, uint32_t status, uint32_t param)\n{\n    int next = (s_event_tail + 1) % SYSUTIL_EVENT_QUEUE_SIZE;\n    if (next == s_event_head) {\n        printf("[cellSysutil] event queue full — dropping status=0x%X\\n", status);\n        return;\n    }\n    s_event_queue[s_event_tail].slot   = slot;\n    s_event_queue[s_event_tail].status = status;\n    s_event_queue[s_event_tail].param  = param;\n    s_event_tail = next;\n}\n\n/* Dialog and other one-shot completions carry their own OPD, rather than a\n * registered sysutil slot. Detach one batch before invoking guest code so a\n * callback may safely enqueue another completion for the next poll. */\n#ifdef _WIN32\n#include <windows.h>\nstatic SRWLOCK s_completion_lock = SRWLOCK_INIT;\n#define COMPLETION_LOCK() AcquireSRWLockExclusive(&s_completion_lock)\n#define COMPLETION_UNLOCK() ReleaseSRWLockExclusive(&s_completion_lock)\n#else\n#include <pthread.h>\nstatic pthread_mutex_t s_completion_lock = PTHREAD_MUTEX_INITIALIZER;\n#define COMPLETION_LOCK() pthread_mutex_lock(&s_completion_lock)\n#define COMPLETION_UNLOCK() pthread_mutex_unlock(&s_completion_lock)\n#endif\n/* MinGW GCC ignores __declspec(thread), so it is for MSVC only. */\n#if defined(_MSC_VER)\n#define COMPLETION_TLS __declspec(thread)\n#else\n#define COMPLETION_TLS _Thread_local\n#endif\n\ntypedef struct GuestCompletion {\n    struct GuestCompletion* next;\n    u32 opd;\n    u64 args[8];\n} GuestCompletion;\nstatic GuestCompletion* s_completion_head;\nstatic GuestCompletion* s_completion_tail;\n\ns32 cellSysutilQueueGuestCallbackArgs(u32 opd, const u64 args[8])\n{\n    if (!opd) return CELL_OK;\n    GuestCompletion* item = malloc(sizeof(*item));\n    if (!item) return (s32)CELL_ENOMEM;\n    item->next = NULL; item->opd = opd; memcpy(item->args, args, sizeof(item->args));\n    COMPLETION_LOCK();\n    if (s_completion_tail) s_completion_tail->next = item;\n    else s_completion_head = item;\n    s_completion_tail = item;\n    COMPLETION_UNLOCK();\n    return CELL_OK;\n}\n\ns32 cellSysutilQueueGuestCallback(u32 opd, u64 arg0, u64 arg1)\n{\n    const u64 args[8] = {arg0, arg1, 0, 0, 0, 0, 0, 0};\n    return cellSysutilQueueGuestCallbackArgs(opd, args);\n}\n\nstatic void drain_guest_completions(void)\n{\n    static COMPLETION_TLS int draining;\n    if (draining || !g_ps3_guest_caller) return;\n    draining = 1;\n    COMPLETION_LOCK();\n    GuestCompletion* item = s_completion_head;\n    s_completion_head = s_completion_tail = NULL;\n    COMPLETION_UNLOCK();\n    while (item) {\n        GuestCompletion* next = item->next;\n        g_ps3_guest_caller(item->opd, item->args[0], item->args[1], item->args[2],\n            item->args[3], item->args[4], item->args[5], item->args[6], item->args[7]);\n        free(item);\n        item = next;\n    }\n    draining = 0;\n}\n\nstatic s32 s_bgm_enabled = 1;\nstatic s32 s_bgm_status = CELL_SYSUTIL_BGMPLAYBACK_STATUS_STOP;\nstatic char s_cache_path[CELL_SYSCACHE_PATH_MAX];\nstatic int s_cache_mounted = 0;\n\nstatic void (*s_disc_change_cb)(void*) = NULL;\nstatic void* s_disc_change_arg = NULL;\n\n/* ---------------------------------------------------------------------------\n * Core callbacks & params\n * -----------------------------------------------------------------------*/\n\ns32 cellSysutilRegisterCallback(s32 slot, CellSysutilCallback func, void* userdata)\n{\n    /* `func` and `userdata` are guest VM addresses; reinterpret without\n     * touching them. NULL func means "unregister this slot" — some games\n     * (notably flOw) call Register with func=NULL as a clear-on-poll. */\n    uint32_t func_addr     = (uint32_t)(uintptr_t)func;\n    uint32_t userdata_addr = (uint32_t)(uintptr_t)userdata;\n\n    printf("[cellSysutil] RegisterCallback(slot=%d, func=0x%08X)\\n",\n           slot, func_addr);\n\n    if (slot < 0 || slot >= CELL_SYSUTIL_MAX_CALLBACKS)\n        return CELL_SYSUTIL_ERROR_NUM;\n\n    if (func_addr == 0) {\n        /* Treat as Unregister — matches observed game behaviour. */\n        s_callbacks[slot].guest_opd  = 0;\n        s_callbacks[slot].userdata   = 0;\n        s_callbacks[slot].registered = 0;\n        return CELL_OK;\n    }\n\n    s_callbacks[slot].guest_opd  = func_addr;\n    s_callbacks[slot].userdata   = userdata_addr;\n    s_callbacks[slot].registered = 1;\n\n    return CELL_OK;\n}\n\ns32 cellSysutilUnregisterCallback(s32 slot)\n{\n    printf("[cellSysutil] UnregisterCallback(slot=%d)\\n", slot);\n\n    if (slot < 0 || slot >= CELL_SYSUTIL_MAX_CALLBACKS)\n        return CELL_SYSUTIL_ERROR_NUM;\n\n    s_callbacks[slot].guest_opd  = 0;\n    s_callbacks[slot].userdata   = 0;\n    s_callbacks[slot].registered = 0;\n\n    return CELL_OK;\n}\n\n/* Whether the title actually pumps sysutil. cellMsgDialog needs to know: it\n * defers a dialog answer to this pump (which is where hardware delivers it) and\n * must not defer into a pump that never runs. */\nstatic int s_pump_seen = 0;\nint cellSysutil_pump_seen(void) { return s_pump_seen; }\n\n/* A native on-screen keyboard host (libs/misc/osk_native.c) installs its pump\n * with its first request, so sysutil never links against the OSK and builds\n * without one are unchanged. The pump turns host completions into queued\n * OSK events, which the drain below then delivers on this same poll. */\nstatic void (*volatile s_osk_pump)(void);\nvoid cellSysutil_set_osk_pump(void (*pump)(void)) { s_osk_pump = pump; }\n\ns32 cellSysutilCheckCallback(void)\n{\n    /* Give a no-button dialog the title has left open past its grace period\n     * its dismissal. Done before the drain so the callback it queues is\n     * delivered on this same poll. */\n    { extern void cellMsgDialog_tick(void); cellMsgDialog_tick(); }\n    /* Turn psnr replies and pushes into queued NP callbacks first, so this\n     * same poll delivers them. A no-op when no psnr server is configured. */\n    { extern void np_psnr_pump(void); np_psnr_pump(); }\n    /* A pending PSN terms-of-service answer (cellSysutilNpEula.c) joins the\n     * completions, so this same poll runs the title\'s callback. */\n    { extern void ps3_np_eula_tick(void); ps3_np_eula_tick(); }\n    { void (*pump)(void) = s_osk_pump; if (pump) pump(); }\n    drain_guest_completions();\n    /* No cellMsgDialog_pump() here: #155 replaced that mechanism with\n     * drain_guest_completions() above, deferring a dialog answer to this poll\n     * instead of pumping it separately. #156 branched before #155 landed, so its\n     * context still names the old call. */\n    {\n      if (!s_pump_seen) {\n          s_pump_seen = 1;\n          printf("[cellSysutil] CheckCallback: the title pumps sysutil%c", 10);\n      }\n    }\n    /* Drain the event queue, dispatching each event into guest code via\n     * the registered ps3_guest_caller hook. Standard PS3 sysutil callback\n     * signature is:\n     *   void cb(uint64_t status, uint64_t param, void* userdata)\n     * which maps to PPC r3=status, r4=param, r5=userdata; r6 is unused.\n     *\n     * Stops when the queue empties OR when no guest caller is installed\n     * (in which case we drop pending events to avoid stalling).\n     */\n    while (s_event_head != s_event_tail) {\n        SysutilEvent e = s_event_queue[s_event_head];\n        s_event_head = (s_event_head + 1) % SYSUTIL_EVENT_QUEUE_SIZE;\n\n        if (e.slot < 0 || e.slot >= CELL_SYSUTIL_MAX_CALLBACKS) continue;\n        if (!s_callbacks[e.slot].registered) continue;\n        if (!s_callbacks[e.slot].guest_opd) continue;\n\n        if (g_ps3_guest_caller) {\n            g_ps3_guest_caller(s_callbacks[e.slot].guest_opd,\n                               (uint64_t)e.status,\n                               (uint64_t)e.param,\n                               (uint64_t)s_callbacks[e.slot].userdata,\n                               0, 0, 0, 0, 0);\n        }\n    }\n    return CELL_OK;\n}\n\n/* value_ea is a GUEST address, and it is spelt as one. It used to be declared\n * s32* and immediately cast back to a guest EA, with a comment explaining that\n * dereferencing it as a host pointer faults -- true, and no help to a caller\n * who reads the declaration instead of the body. A host that translated the\n * argument first, which is what a pointer parameter asks for, handed this the\n * address of a host stack local; the cast truncated it to 32 bits and\n * vm_write32 stored four bytes at whatever guest address that spelt. It varies\n * with stack layout, so it lands somewhere different every run and nowhere\n * near the guest\'s variable, and nothing on the way says a word.\n *\n * A u32 cannot be passed a host pointer by accident. */\n/* The console language the title is told (dub, subtitles, menus), in order:\n * PS3_LANG if set -- a CELL_SYSUTIL_LANG_* number or a code: en, en-gb, ja,\n * fr, es, de, it, nl, pt (Portugal), pt-br, ru, ko, zh-t, zh-s, fi, sv, da,\n * no, pl, tr; else the host\'s UI language (Windows: the user\'s UI LANGID;\n * elsewhere LC_ALL, LC_MESSAGES, LANG); else English (US), the old fixed\n * answer. A title only switches if its data carries that language. */\nstatic int sysutil_ieq(const char* a, const char* b)\n{\n    for (; *a && *b; a++, b++) {\n        char x = *a, y = *b;\n        if (x >= \'A\' && x <= \'Z\') x = (char)(x - \'A\' + \'a\');\n        if (y >= \'A\' && y <= \'Z\') y = (char)(y - \'A\' + \'a\');\n        if (x != y) return 0;\n    }\n    return *a == *b;\n}\n\n/* "pt_BR.UTF-8" -> "pt-br", "zh_TW" -> "zh-t", "nb_NO" -> "no", "fr_FR" -> "fr";\n * "C"/"POSIX"/empty -> "" (no preference). */\nstatic void sysutil_locale_code(const char* loc, char* out, size_t n)\n{\n    out[0] = 0;\n    if (!loc || !*loc || !strcmp(loc, "C") || !strcmp(loc, "POSIX") || n < 6) return;\n    char ll[4] = {0}, cc[4] = {0};\n    size_t i = 0;\n    for (; i < 3 && loc[i] && loc[i] != \'_\' && loc[i] != \'-\' && loc[i] != \'.\' && loc[i] != \'@\'; i++)\n        ll[i] = (char)((loc[i] >= \'A\' && loc[i] <= \'Z\') ? loc[i] - \'A\' + \'a\' : loc[i]);\n    if (loc[i] == \'_\' || loc[i] == \'-\') {\n        size_t j = 0;\n        for (i++; j < 3 && loc[i] && loc[i] != \'.\' && loc[i] != \'@\'; i++, j++)\n            cc[j] = (char)((loc[i] >= \'A\' && loc[i] <= \'Z\') ? loc[i] - \'A\' + \'a\' : loc[i]);\n    }\n    if (!strcmp(ll, "c") || !strcmp(ll, "pos")) { out[0] = 0; return; }   /* C.UTF-8, POSIX */\n    if (!strcmp(ll, "zh")) {\n        const int hant = strstr(loc, "Hant") || strstr(loc, "hant");\n        snprintf(out, n, "%s", (hant || !strcmp(cc, "tw") || !strcmp(cc, "hk") || !strcmp(cc, "mo")) ? "zh-t" : "zh-s");\n    } else if (!strcmp(ll, "nb") || !strcmp(ll, "nn")) {\n        snprintf(out, n, "no");\n    } else if (!strcmp(ll, "pt") && !strcmp(cc, "br")) {\n        snprintf(out, n, "pt-br");\n    } else if (!strcmp(ll, "en") && (!strcmp(cc, "gb") || !strcmp(cc, "au") || !strcmp(cc, "nz") ||\n                                     !strcmp(cc, "ie") || !strcmp(cc, "za") || !strcmp(cc, "in"))) {\n        /* the regions that got the UK English release */\n        snprintf(out, n, "en-gb");\n    } else {\n        snprintf(out, n, "%s", ll);\n    }\n}\n\n/* The host\'s UI language as a PS3_LANG code, or "" when it has none. */\nstatic void sysutil_host_language(char* out, size_t n)\n{\n    out[0] = 0;\n#ifdef _WIN32\n    const LANGID id = GetUserDefaultUILanguage();\n    const unsigned prim = id & 0x3FFu, sub = (unsigned)id >> 10;\n    static const struct { unsigned prim; const char* code; } w[] = {\n        {0x11, "ja"}, {0x09, "en"}, {0x0C, "fr"}, {0x0A, "es"}, {0x07, "de"},\n        {0x10, "it"}, {0x13, "nl"}, {0x16, "pt"}, {0x19, "ru"}, {0x12, "ko"},\n        {0x04, "zh"}, {0x0B, "fi"}, {0x1D, "sv"}, {0x06, "da"}, {0x14, "no"},\n        {0x15, "pl"}, {0x1F, "tr"},\n    };\n    for (unsigned i = 0; i < sizeof w / sizeof w[0]; i++)\n        if (w[i].prim == prim) { snprintf(out, n, "%s", w[i].code); break; }\n    /* UK, Australia, New Zealand, Ireland, South Africa, India: the regions\n     * that got the UK English release */\n    if (prim == 0x09 && (sub == 0x02 || sub == 0x03 || sub == 0x05 || sub == 0x06 ||\n                         sub == 0x07 || sub == 0x10)) snprintf(out, n, "en-gb");\n    if (prim == 0x16 && sub == 0x01) snprintf(out, n, "pt-br");          /* Portuguese (Brazil) */\n    /* Traditional: Taiwan, Hong Kong, Macao and the neutral zh-Hant (0x7C04) */\n    if (prim == 0x04) snprintf(out, n, (sub == 0x01 || sub == 0x03 || sub == 0x05 || sub == 0x1F) ? "zh-t" : "zh-s");\n#else\n    const char* vars[] = { "LC_ALL", "LC_MESSAGES", "LANG" };\n    for (unsigned i = 0; i < 3 && !out[0]; i++) sysutil_locale_code(getenv(vars[i]), out, n);\n#ifdef __APPLE__\n    /* An app started from the Finder has no LANG: ask for the user\'s first\n     * preferred language ("pt-BR", "en-GB", "zh-Hant-TW"...). */\n    if (!out[0]) {\n        CFArrayRef langs = CFLocaleCopyPreferredLanguages();\n        if (langs) {\n            if (CFArrayGetCount(langs) > 0) {\n                char buf[32];\n                CFStringRef l = (CFStringRef)CFArrayGetValueAtIndex(langs, 0);\n                if (CFStringGetCString(l, buf, sizeof buf, kCFStringEncodingUTF8)) {\n                    if (!strncmp(buf, "zh-Hant", 7)) snprintf(out, n, "zh-t");\n                    else if (!strncmp(buf, "zh-Hans", 7)) snprintf(out, n, "zh-s");\n                    else sysutil_locale_code(buf, out, n);\n                }\n            }\n            CFRelease(langs);\n        }\n    }\n#endif\n#endif\n}\n\nstatic s32 sysutil_language(void)\n{\n    static s32 lang = -1;\n    if (lang >= 0) return lang;\n    static const struct { const char* code; s32 id; } k[] = {\n        {"ja", CELL_SYSUTIL_LANG_JAPANESE}, {"en", CELL_SYSUTIL_LANG_ENGLISH_US},\n        {"en-us", CELL_SYSUTIL_LANG_ENGLISH_US}, {"fr", CELL_SYSUTIL_LANG_FRENCH},\n        {"es", CELL_SYSUTIL_LANG_SPANISH}, {"de", CELL_SYSUTIL_LANG_GERMAN},\n        {"it", CELL_SYSUTIL_LANG_ITALIAN}, {"nl", CELL_SYSUTIL_LANG_DUTCH},\n        {"pt", CELL_SYSUTIL_LANG_PORTUGUESE_PT}, {"pt-pt", CELL_SYSUTIL_LANG_PORTUGUESE_PT},\n        {"ru", CELL_SYSUTIL_LANG_RUSSIAN}, {"ko", CELL_SYSUTIL_LANG_KOREAN},\n        {"zh-t", CELL_SYSUTIL_LANG_CHINESE_T}, {"zh-s", CELL_SYSUTIL_LANG_CHINESE_S},\n        {"fi", CELL_SYSUTIL_LANG_FINNISH}, {"sv", CELL_SYSUTIL_LANG_SWEDISH},\n        {"da", CELL_SYSUTIL_LANG_DANISH}, {"no", CELL_SYSUTIL_LANG_NORWEGIAN},\n        {"pl", CELL_SYSUTIL_LANG_POLISH}, {"pt-br", CELL_SYSUTIL_LANG_PORTUGUESE_BR},\n        {"en-gb", CELL_SYSUTIL_LANG_ENGLISH_GB}, {"tr", CELL_SYSUTIL_LANG_TURKISH},\n    };\n    lang = CELL_SYSUTIL_LANG_ENGLISH_US;\n    const char* e = getenv("PS3_LANG");\n    const char* from = "default";\n    if (e && *e) {\n        char* end = NULL;\n        long n = strtol(e, &end, 10);\n        if (end && *end == \'\\0\' && n >= 0 && n <= CELL_SYSUTIL_LANG_TURKISH) { lang = (s32)n; from = "PS3_LANG"; }\n        else {\n            unsigned i;\n            for (i = 0; i < sizeof k / sizeof k[0]; i++)\n                if (sysutil_ieq(e, k[i].code)) { lang = k[i].id; from = "PS3_LANG"; break; }\n            if (i == sizeof k / sizeof k[0])\n                printf("[cellSysutil] PS3_LANG=%s not recognised, using English\\n", e);\n        }\n    } else {\n        char host[8];\n        sysutil_host_language(host, sizeof host);\n        for (unsigned i = 0; host[0] && i < sizeof k / sizeof k[0]; i++)\n            if (sysutil_ieq(host, k[i].code)) { lang = k[i].id; from = "host"; break; }\n    }\n    printf("[cellSysutil] system language %d (%s)\\n", (int)lang, from);\n    return lang;\n}\n\ns32 cellSysutilGetSystemParamInt(s32 id, u32 value_ea)\n{\n    if (!value_ea)\n        return CELL_SYSUTIL_ERROR_VALUE;\n\n    s32 v = 0;\n    switch (id) {\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_LANG:\n        v = sysutil_language();\n        break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_ENTER_BUTTON_ASSIGN:\n        v = CELL_SYSUTIL_ENTER_BUTTON_ASSIGN_CROSS;\n        break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_DATE_FORMAT:    v = 0; break; /* YYYYMMDD */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_TIME_FORMAT:    v = 0; break; /* 24-hour */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_TIMEZONE:       v = 0; break; /* UTC */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_SUMMERTIME:     v = 0; break; /* No DST */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_GAME_PARENTAL_LEVEL:           v = 0; break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_GAME_PARENTAL_LEVEL0_RESTRICT: v = 0; break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_LICENSE_AREA: {\n        /* The console\'s licence area (a game picks region variants of its assets by it). $PS3_LICENSE_AREA (a number,\n         * the CELL_SYSUTIL_LICENSE_AREA_* values) wins; ASSUMPTION: without it, North America. */\n        const char* e = getenv("PS3_LICENSE_AREA");\n        v = (e && *e) ? (s32)atoi(e) : CELL_SYSUTIL_LICENSE_AREA_A;\n        break;\n    }\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_CURRENT_USER_HAS_NP_ACCOUNT:   v = 1; break;\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_CAMERA_PLFREQ:  v = 0; break; /* 60Hz */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_PAD_RUMBLE:     v = 1; break; /* Rumble on */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_KEYBOARD_TYPE:  v = 0; break; /* US/101 */\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_PAD_AUTOOFF:    v = 0; break; /* Disabled */\n    default:\n        printf("[cellSysutil] GetSystemParamInt: unknown id 0x%04X\\n", id);\n        v = 0;\n        break;\n    }\n\n    vm_write32(value_ea, (uint32_t)v);\n    return CELL_OK;\n}\n\n/* buf_ea is a GUEST address, for the same reason and with the same history as\n * the Int form above: the body always treated it as one, and only the\n * declaration said otherwise. */\ns32 cellSysutilGetSystemParamString(s32 id, u32 buf_ea, u32 bufsize)\n{\n    if (!buf_ea || bufsize == 0)\n        return CELL_SYSUTIL_ERROR_VALUE;\n\n    switch (id) {\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_NICKNAME: {\n        const char* s = "ps3recomp_user";\n        u32 i;\n        for (i = 0; s[i] && i < bufsize - 1; i++) vm_write8(buf_ea + i, (uint8_t)s[i]);\n        vm_write8(buf_ea + i, 0);\n        break;\n    }\n    case CELL_SYSUTIL_SYSTEMPARAM_ID_CURRENT_USERNAME: {\n        const char* s = "User";\n        u32 i;\n        for (i = 0; s[i] && i < bufsize - 1; i++) vm_write8(buf_ea + i, (uint8_t)s[i]);\n        vm_write8(buf_ea + i, 0);\n        break;\n    }\n    default:\n        printf("[cellSysutil] GetSystemParamString: unknown id 0x%04X\\n", id);\n        vm_write8(buf_ea, 0);\n        break;\n    }\n\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * BGM playback control\n * -----------------------------------------------------------------------*/\n\ns32 cellSysutilEnableBgmPlayback(void)\n{\n    printf("[cellSysutil] EnableBgmPlayback()\\n");\n    s_bgm_enabled = 1;\n    return CELL_OK;\n}\n\ns32 cellSysutilDisableBgmPlayback(void)\n{\n    printf("[cellSysutil] DisableBgmPlayback()\\n");\n    s_bgm_enabled = 0;\n    s_bgm_status = CELL_SYSUTIL_BGMPLAYBACK_STATUS_STOP;\n    return CELL_OK;\n}\n\ns32 cellSysutilGetBgmPlaybackStatus(s32* status)\n{\n    /* `status` is a GUEST address (YDKJ\'s "FMOD BGM status query thread" passes its\n     * own stack, e.g. 0xD011FF00) -- the old `*status = ...` dereferenced it as a\n     * HOST pointer and segfaulted (same bug the GetSystemParamInt comment above\n     * describes). It is also NOT an s32 out-param: the real API fills a\n     * CellSysutilBgmPlaybackStatus (guest, big-endian):\n     *   +0x00 u8  playerState        +0x01 u8 reserved[7]\n     *   +0x08 char contentId[16]     +0x18 u8 reserved2[8]\n     *   +0x20 s32 currentFadeRatio   +0x24 u8 reserved3[4]     (0x28 bytes)\n     */\n    uint32_t out_ea = (uint32_t)(uintptr_t)status;\n    if (!out_ea)\n        return CELL_SYSUTIL_ERROR_VALUE;\n\n    for (uint32_t o = 0; o < 0x28; o += 4)\n        vm_write32(out_ea + o, 0);\n    vm_write8(out_ea + 0x00, (uint8_t)s_bgm_status);   /* playerState */\n    vm_write32(out_ea + 0x20, 0);                      /* currentFadeRatio */\n    return CELL_OK;\n}\n\ns32 cellSysutilSetBgmPlaybackExtraParam(void* param)\n{\n    (void)param;\n    printf("[cellSysutil] SetBgmPlaybackExtraParam()\\n");\n    return CELL_OK;\n}\n\ns32 cellSysutilEnableBgmPlaybackEx(s32 param)\n{\n    (void)param;\n    printf("[cellSysutil] EnableBgmPlaybackEx(%d)\\n", param);\n    s_bgm_enabled = 1;\n    return CELL_OK;\n}\n\ns32 cellSysutilDisableBgmPlaybackEx(void)\n{\n    printf("[cellSysutil] DisableBgmPlaybackEx()\\n");\n    s_bgm_enabled = 0;\n    s_bgm_status = CELL_SYSUTIL_BGMPLAYBACK_STATUS_STOP;\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * System cache\n * -----------------------------------------------------------------------*/\n\ns32 cellSysCacheMount(char* param)\n{\n    /* The argument is a GUEST EA of CellSysCacheParam:\n     *   +0x00 char cacheId[32]       (IN)\n     *   +0x20 char getCachePath[136] (OUT)\n     *   +0xA8 void* reserved\n     * The old code strncpy\'d through the raw EA as a host char* -> host AV\n     * (LBP: write fault at 0xD00109F0, a guest thread-stack address). */\n    uint32_t ea = (uint32_t)(uintptr_t)param;\n    if (!ea)\n        return CELL_EINVAL;\n\n    char cache_id[33];\n    memcpy(cache_id, vm_base + ea, 32);\n    cache_id[32] = \'\\0\';\n    printf("[cellSysutil] SysCacheMount(id=\'%s\')\\n", cache_id);\n\n    snprintf(s_cache_path, CELL_SYSCACHE_PATH_MAX, "/dev_hdd1/cache/%s", cache_id);\n    size_t n = strlen(s_cache_path);\n    if (n > 135) n = 135;\n    memcpy(vm_base + ea + 0x20, s_cache_path, n);\n    vm_base[ea + 0x20 + n] = \'\\0\';\n    s_cache_mounted = 1;\n\n    /* The guest path above is only half the mount: /dev_hdd1 must also exist as\n     * a WRITABLE host directory, or a title\'s first cache open fails against the\n     * read-only disc root and it never creates its media threads. Create the\n     * cache directory under the same host root ppu_fs.cpp maps /dev_hdd1 to\n     * (PS3_HDD1_ROOT); without that root /dev_hdd1 is not remapped, so there is\n     * nothing to prepare. */\n    { const char* root = getenv("PS3_HDD1_ROOT");\n      if (root && *root) {\n          char hpath[512];\n          snprintf(hpath, sizeof hpath, "%s/cache", root);\n          mkdir(hpath, 0777);\n          snprintf(hpath, sizeof hpath, "%s/cache/%s", root, cache_id);\n          if (mkdir(hpath, 0777) == 0 || errno == EEXIST)\n              printf("[cellSysutil] SysCacheMount: host cache dir %s ready\\n", hpath);\n          else\n              printf("[cellSysutil] SysCacheMount: host cache dir %s NOT created (errno=%d)\\n",\n                     hpath, errno); } }\n\n    return CELL_OK;   /* CELL_SYSCACHE_RET_OK_CLEARED */\n}\n\ns32 cellSysCacheClear(void)\n{\n    printf("[cellSysutil] SysCacheClear()\\n");\n    s_cache_mounted = 0;\n    s_cache_path[0] = \'\\0\';\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * Disc game check\n * -----------------------------------------------------------------------*/\n\n/* cellDiscGameGetBootDiscInfo(CellDiscGameSystemFileParam* getParam)\n *\n * ONE argument, not three. This was declared (u32* type, char* titleId, u32\n * size), so the adapter handed it whatever r4 and r5 happened to hold at the\n * call -- and it wrote a title-id string through r4. In GT5P r4 still holds an\n * unrelated global the guest loaded for the cellDiscGameRegisterDiscChangeCallback\n * call two instructions earlier, so every boot stamped a string into 0x01025510.\n *\n * The real shape is a single out-struct the caller pre-zeroes (this title zeroes\n * 0x20 bytes of it) whose first field is titleId[CELL_DISCGAME_SYSP_TITLEID_SIZE].\n * The return code is what carries disc-vs-HDD: CELL_OK means booted from disc,\n * CELL_DISCGAME_ERROR_NOT_DISCBOOT (0x8002BD02) means not -- GT5P branches on\n * exactly those two values and ignores everything else.\n */\ns32 cellDiscGameGetBootDiscInfo(void* getParam)\n{\n    uint32_t ea = (uint32_t)(uintptr_t)getParam;\n    printf("[cellSysutil] DiscGameGetBootDiscInfo(param=0x%08X)\\n", ea);\n\n    if (ea) {\n        extern const char* cellGame_get_title_id(void);\n        const char* tid = cellGame_get_title_id();\n        if (!tid || !tid[0]) tid = "GAME00000";\n        size_t n = strlen(tid);\n        if (n > CELL_DISCGAME_SYSP_TITLEID_SIZE - 1)\n            n = CELL_DISCGAME_SYSP_TITLEID_SIZE - 1;\n        memcpy(vm_base + ea, tid, n);\n        vm_base[ea + n] = \'\\0\';\n    }\n\n    /* PS3_DISCGAME_BOOT=0 reports NOT_DISCBOOT instead, for a title that is\n     * genuinely installed to HDD. Disc is the default because that is the tree\n     * cellFs actually serves. */\n    { static int s_disc = -1;\n      if (s_disc < 0) { const char* e = getenv("PS3_DISCGAME_BOOT");\n                        s_disc = e ? atoi(e) : 1; }\n      if (!s_disc) {\n          printf("[cellSysutil]   -> NOT_DISCBOOT\\n");\n          return (s32)CELL_DISCGAME_ERROR_NOT_DISCBOOT;\n      } }\n    printf("[cellSysutil]   -> disc boot, titleId=\'%s\'\\n",\n           (const char*)(vm_base + ea));\n    return CELL_OK;\n}\n\ns32 cellDiscGameRegisterDiscChangeCallback(void (*callback)(void*), void* arg)\n{\n    printf("[cellSysutil] DiscGameRegisterDiscChangeCallback()\\n");\n    s_disc_change_cb = callback;\n    s_disc_change_arg = arg;\n    return CELL_OK;\n}\n\ns32 cellDiscGameUnregisterDiscChangeCallback(void)\n{\n    printf("[cellSysutil] DiscGameUnregisterDiscChangeCallback()\\n");\n    s_disc_change_cb = NULL;\n    s_disc_change_arg = NULL;\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * cellSysconf\n *\n * The accessory settings screen (audio devices, Bluetooth headsets) the system\n * overlays on a title. There is no such screen here, so Open finishes at\n * once: callback(CELL_OK, userdata) is queued as if the user had closed it,\n * and it runs on the title\'s next cellSysutilCheckCallback like every other\n * dialog completion, never from inside Open.\n *\n * Abort closes whatever settings screen is up; with none ever left open it is\n * a successful no-op. Resistance: Fall of Man calls it whenever it tears its\n * front end down -- starting the campaign, quitting, entering online play --\n * and it reached the game as an unresolved import.\n * -----------------------------------------------------------------------*/\n\ns32 cellSysconfOpen(u32 type, u32 func, u32 userdata, u32 extparam, u32 id)\n{\n    (void)extparam; (void)id;\n    printf("[cellSysutil] SysconfOpen(type=%u, func=0x%08X) -> closed\\n", type, func);\n    if (func)\n        cellSysutilQueueGuestCallback(func, (u64)CELL_OK, (u64)userdata);\n    return CELL_OK;\n}\n\ns32 cellSysconfAbort(void)\n{\n    printf("[cellSysutil] SysconfAbort()\\n");\n    return CELL_OK;\n}\n\n/* ---------------------------------------------------------------------------\n * Misc utilities\n * -----------------------------------------------------------------------*/\n\ns32 cellSysutilGetLicenseArea(void)\n{\n    /* Return \'A\' for America */\n    return \'A\';\n}\n\ns32 cellSysutilIsMeetingApp(void)\n{\n    return 0; /* Not a meeting app */\n}\n\n/* ---------------------------------------------------------------------------\n * Host quit: the window\'s close button, Cmd+Q, a host menu\'s "Quit game".\n *\n * What the console\'s "Quit Game" does first: every registered sysutil\n * callback gets CELL_SYSUTIL_REQUEST_EXITGAME, and the title tidies up and\n * calls sys_process_exit, which ends the process here (exit()). A title that\n * has not done so within PS3_QUIT_GRACE_MS (default 3000) is ended for it,\n * as the console does: once no save is being written (cellSaveData.c\n * ps3_savedata_busy, waited on for up to 10 s), with stdio flushed and the\n * atexit handlers run, exit(0) -- a normal end for whatever launched the\n * game. Runs on its own thread, so the caller (the main thread, the frame\n * clock) returns at once; a second request is ignored.\n * -----------------------------------------------------------------------*/\n#ifdef _WIN32\nstatic DWORD WINAPI host_quit_thread(LPVOID unused)\n#else\n#include <unistd.h>\nstatic void* host_quit_thread(void* unused)\n#endif\n{\n    (void)unused;\n    extern int ps3_savedata_busy(void);   /* cellSaveData.c */\n    int grace = 3000;\n    { const char* e = getenv("PS3_QUIT_GRACE_MS"); if (e && *e) grace = atoi(e); }\n    if (grace < 0) grace = 0;\n    int asked = 0;\n    for (int slot = 0; slot < CELL_SYSUTIL_MAX_CALLBACKS; ++slot) {\n        if (!s_callbacks[slot].registered || !s_callbacks[slot].guest_opd) continue;\n        const u64 args[8] = { CELL_SYSUTIL_REQUEST_EXITGAME, 0, s_callbacks[slot].userdata, 0, 0, 0, 0, 0 };\n        cellSysutilQueueGuestCallbackArgs(s_callbacks[slot].guest_opd, args);\n        asked++;\n    }\n    printf("[quit] REQUEST_EXITGAME to %d sysutil callback(s); waiting up to %d ms for the game\\n",\n           asked, grace);\n    fflush(stdout);\n    const int step = 50;\n    for (int t = 0; t < grace; t += step) {\n#ifdef _WIN32\n        Sleep(step);\n#else\n        usleep(step * 1000);\n#endif\n    }\n    int waited = 0;\n    while (ps3_savedata_busy() && waited < 10000) {\n#ifdef _WIN32\n        Sleep(step);\n#else\n        usleep(step * 1000);\n#endif\n        waited += step;\n    }\n    printf("[quit] the game did not exit on its own; ending it (save in flight: %s, waited %d ms) -> exit 0\\n",\n           ps3_savedata_busy() ? "yes, gave up" : "no", waited);\n    fflush(NULL);\n    exit(0);\n#ifdef _WIN32\n    return 0;\n#else\n    return NULL;\n#endif\n}\n\n/* ---------------------------------------------------------------------------\n * Storage data import (cellSysutil\'s "storage data" utility)\n *\n * cellStorageDataImport imports one media file into an HDD directory and\n * reports the result through the SDK\'s CellStorageDataFinishCallback:\n *\n *   void funcFinish(s32 result, void* userdata);\n *\n * ABI (SDK / the emulators\' cellStorage.cpp):\n *   s32 cellStorageDataImport(u32 version, const char* srcMediaFile,\n *           const char* dstHddDir, const CellStorageDataSetParam* param,\n *           CellStorageDataFinishCallback* funcFinish, u32 container,\n *           void* userdata);\n *\n * CellStorageDataSetParam guest layout (big-endian, SDK):\n *   +0 fileSizeMax(u32)  +4 title(char*)  +8 reserved(void*)\n *\n * Contract per the SDK: the call returns CELL_OK and delivers the outcome\n * asynchronously to funcFinish; only argument errors come back directly\n * (CELL_STORAGEDATA_ERROR_PARAM). The import itself is performed here on the\n * host fs (guest paths mapped through cellfs_translate_path like every other\n * file-backed lib): the source file is copied into the destination directory\n * under its own base name. fileSizeMax is the caller\'s declared size limit;\n * a larger source is refused (CELL_STORAGEDATA_ERROR_FAILURE). An inaccessible\n * source maps to CELL_STORAGEDATA_ERROR_ACCESS_ERROR, I/O failures to\n * CELL_STORAGEDATA_ERROR_FAILURE. The version parameter accepts the SDK\'s\n * CellStorageDataVersion values; the naming variants beyond the base-name rule\n * are not attested in the available sources and are not implemented. The\n * memory container is unused on this path (no allocations are made).\n * -----------------------------------------------------------------------*/\n\nstatic void storage_read_str(u32 addr, char* dst, size_t cap)\n{\n    size_t i;\n    if (!cap) return;\n    for (i = 0; i + 1 < cap; i++) {\n        char c = (char)vm_read8(addr + (u32)i);\n        dst[i] = c;\n        if (!c) return;\n    }\n    dst[i] = 0;\n}\n\ns32 cellStorageDataImport(u32 version, u32 srcMediaFile_ea, u32 dstHddDir_ea,\n                          u32 param_ea, u32 funcFinish_ea, u32 container,\n                          u32 userdata)\n{\n    (void)container;\n    u64 args[8] = {0};\n    char src_guest[CELL_FS_MAX_FS_PATH_LENGTH];\n    char dst_guest[CELL_FS_MAX_FS_PATH_LENGTH];\n    char src_host[CELL_FS_MAX_FS_PATH_LENGTH];\n    char dst_host[CELL_FS_MAX_FS_PATH_LENGTH];\n\n    if (version > 1 /* CELL_STORAGEDATA_VERSION_DST_FILENAME */\n        || !srcMediaFile_ea || !dstHddDir_ea || !param_ea || !funcFinish_ea) {\n        printf("[cellStorageData] Import: invalid parameters\\n");\n        return (s32)CELL_STORAGEDATA_ERROR_PARAM;\n    }\n\n    storage_read_str(srcMediaFile_ea, src_guest, sizeof(src_guest));\n    storage_read_str(dstHddDir_ea, dst_guest, sizeof(dst_guest));\n    const u32 file_size_max = vm_read32(param_ea + 0);\n    printf("[cellStorageData] Import(src=\'%s\' dst=\'%s\' fileSizeMax=%u)\\n",\n           src_guest, dst_guest, file_size_max);\n\n    s32 result = CELL_OK;\n\n    if (cellfs_translate_path(src_guest, src_host, sizeof(src_host)) != 0\n        || cellfs_translate_path(dst_guest, dst_host, sizeof(dst_host)) != 0) {\n        result = (s32)CELL_STORAGEDATA_ERROR_ACCESS_ERROR;\n    }\n\n    FILE* in = result == CELL_OK ? fopen(src_host, "rb") : NULL;\n    if (result == CELL_OK && !in) {\n        printf("[cellStorageData] Import: cannot open source \'%s\'\\n", src_host);\n        result = (s32)CELL_STORAGEDATA_ERROR_ACCESS_ERROR;\n    }\n\n    if (result == CELL_OK) {\n        fseek(in, 0, SEEK_END);\n        long total = ftell(in);\n        fseek(in, 0, SEEK_SET);\n        if (file_size_max != 0 && total > (long)file_size_max) {\n            printf("[cellStorageData] Import: source %ld bytes exceeds "\n                   "fileSizeMax=%u\\n", total, file_size_max);\n            result = (s32)CELL_STORAGEDATA_ERROR_FAILURE;\n        } else {\n            /* Copy into the destination directory under the source\'s base\n             * name (the SDK\'s destination-naming rule for this entry). */\n            const char* base = strrchr(src_guest, \'/\');\n            base = base ? base + 1 : src_guest;\n            char out_path[CELL_FS_MAX_FS_PATH_LENGTH];\n            snprintf(out_path, sizeof(out_path), "%s/%s", dst_host, base);\n            FILE* out = fopen(out_path, "wb");\n            if (!out) {\n                printf("[cellStorageData] Import: cannot create \'%s\'\\n",\n                       out_path);\n                result = (s32)CELL_STORAGEDATA_ERROR_FAILURE;\n            } else {\n                char buf[8192];\n                size_t n;\n                while ((n = fread(buf, 1, sizeof(buf), in)) > 0) {\n                    if (fwrite(buf, 1, n, out) != n) {\n                        result = (s32)CELL_STORAGEDATA_ERROR_FAILURE;\n                        break;\n                    }\n                }\n                if (ferror(in)) result = (s32)CELL_STORAGEDATA_ERROR_FAILURE;\n                fclose(out);\n                if (result == CELL_OK)\n                    printf("[cellStorageData] Import: %ld bytes -> \'%s\'\\n",\n                           total, out_path);\n            }\n        }\n        fclose(in);\n    }\n\n    /* funcFinish(result, userdata): the async completion. */\n    args[0] = (u64)(s64)result;\n    args[1] = (u64)userdata;\n    cellSysutilQueueGuestCallbackArgs(funcFinish_ea, args);\n    return CELL_OK;'),
        ),
    ),
    FileOverlay(
        path='libs/system/cellSysutil.h',
        base_sha256='5d2b7dcfb1114f3d0b2ec7cd41bc3847473d4a11a9c3b82e7c14630062a1a617',
        patched_sha256='f0992d22b9cb96339e200624de74ab7503c5567fe17490ab04a6d6be5cb873a3',
        replacements=(
            ('t);', 't);\n/* cellStorageDataImport -- SDK error family (CellStorageError). */\n#define CELL_STORAGEDATA_ERROR_BUSY         0x8002BE01\n#define CELL_STORAGEDATA_ERROR_INTERNAL     0x8002BE02\n#define CELL_STORAGEDATA_ERROR_PARAM        0x8002BE03\n#define CELL_STORAGEDATA_ERROR_ACCESS_ERROR 0x8002BE04\n#define CELL_STORAGEDATA_ERROR_FAILURE      0x8002BE05\n\n/* s32 cellStorageDataImport(version, srcMediaFile, dstHddDir, param,\n *                           funcFinish, container, userdata) -- imports the\n * media file into the HDD directory; the outcome is delivered to\n * funcFinish(result, userdata). See cellSysutil.c for the contract. */\ns32 cellStorageDataImport(u32 version, u32 srcMediaFile_ea, u32 dstHddDir_ea,\n                          u32 param_ea, u32 funcFinish_ea, u32 container,\n                          u32 userdata);\n'),
        ),
    ),
    FileOverlay(
        path='libs/network/sceNpTrophy.c',
        base_sha256='c0a54e89a1430a075db647dd005554f208a3523b0e85702f8d81f2f7596685d1',
        patched_sha256='163fd9bebba25b9931c091dcd62f4359c584b4fcc24652bda3bd50744b13e9d7',
        replacements=(
            ('];\n    }\n', '];\n    }\n\n    return CELL_OK;\n}\n\n/* sceNpTrophyGetTrophyIcon(context, handle, trophyId, buffer, size)\n *\n * SDK semantics: copies the trophy\'s icon (TROP<id>.PNG from the title\'s\n * trophy set) into `buffer`; `size` carries the capacity in and the icon size\n * out, and buffer=NULL queries the size only. The state machine and error\n * family are this module\'s own (init -> context -> registered -> id -> data),\n * and the size contract matches the emulators\' sceNpTrophy: the icon is copied\n * when it fits, *size always receives the icon size, and the call returns\n * CELL_OK -- a too-small buffer simply gets the size it needs.\n *\n * Icon data source: the trophy set\'s PNGs, in the runtime\'s trophy directory\n * (the same storage the module persists its state to -- see\n * trophy_adopt_gamedata_root): <storage>/<commId>/TROP<id>.PNG. The packaged\n * form the title ships (the .TRP trophy resource package) is an encrypted\n * container and is deliberately not unpacked here; a set whose PNGs have not\n * been placed in the directory is reported as SCE_NP_TROPHY_ERROR_NOT_FOUND,\n * the module\'s missing-data code, never a fabricated icon. */\ns32 sceNpTrophyGetTrophyIcon(SceNpTrophyContext context,\n                             SceNpTrophyHandle handle,\n                             SceNpTrophyId trophyId,\n                             void* buffer, u32* size)\n{\n    (void)handle;\n\n    if (!s_trophy_initialized)\n        return SCE_NP_TROPHY_ERROR_NOT_INITIALIZED;\n\n    if (context <= 0 || context > SCE_NP_TROPHY_MAX_CONTEXTS ||\n        !s_contexts[context].in_use)\n        return SCE_NP_TROPHY_ERROR_INVALID_CONTEXT;\n\n    if (!s_contexts[context].registered)\n        return SCE_NP_TROPHY_ERROR_CONTEXT_NOT_REGISTERED;\n\n    if (trophyId < 0 || (u32)trophyId >= s_contexts[context].total_trophies)\n        return SCE_NP_TROPHY_ERROR_INVALID_ARGUMENT;\n\n    if (!size)\n        return SCE_NP_TROPHY_ERROR_INVALID_ARGUMENT;\n\n    char icon_path[640];\n    trophy_adopt_gamedata_root();\n    snprintf(icon_path, sizeof(icon_path), "%s/%s/TROP%03d.PNG",\n             s_storage_path, s_contexts[context].commId.data, (int)trophyId);\n\n    FILE* f = fopen(icon_path, "rb");\n    if (!f) {\n        printf("[sceNpTrophy] GetTrophyIcon(%d): no icon at \'%s\' -> "\n               "SCE_NP_TROPHY_ERROR_NOT_FOUND\\n", (int)trophyId, icon_path);\n        return SCE_NP_TROPHY_ERROR_NOT_FOUND;\n    }\n    fseek(f, 0, SEEK_END);\n    long total = ftell(f);\n    fseek(f, 0, SEEK_SET);\n    u32 icon_size = (total > 0) ? (u32)total : 0;\n\n    const u32 capacity = vm_read32((u32)(uintptr_t)size);\n    if (buffer && icon_size && capacity >= icon_size) {\n        u8* dst = GUEST_PTR(buffer, u8*);\n        if (fread(dst, 1, icon_size, f) != icon_size) {\n            fclose(f);\n            return SCE_NP_TROPHY_ERROR_UNKNOWN;\n        }\n    }\n    fclose(f);\n\n    vm_write32((u32)(uintptr_t)size, icon_size);\n    printf("[sceNpTrophy] GetTrophyIcon(%d) -> %u bytes (\'%s\')\\n",\n           (int)trophyId, icon_size, icon_path);'),
        ),
    ),
    FileOverlay(
        path='libs/network/sceNpTrophy.h',
        base_sha256='cdc179f4d520efa85e355038b2dd84288d3a6cbf9156a152838f1997be4b68ec',
        patched_sha256='5cfa72b15ca013095265c1ee4044a6390f204930b5172038fb34310aeb73fe24',
        replacements=(
            ('eData* data', "eData* data);\n\n/* s32 sceNpTrophyGetTrophyIcon(context, handle, trophyId, buffer, size)\n * Copies the trophy's icon (TROP<id>.PNG) into the guest buffer; `size` is\n * the buffer capacity on entry and the icon size on exit. Passing buffer=NULL\n * queries the size only. See sceNpTrophy.c for the icon-data source. */\ns32 sceNpTrophyGetTrophyIcon(SceNpTrophyContext context,\n                             SceNpTrophyHandle handle,\n                             SceNpTrophyId trophyId,\n                             void* buffer, u32* size"),
        ),
    ),
    FileOverlay(
        path='runtime/ppu/ppu_fs.cpp',
        base_sha256='e0cadbfc9847e54a34d0e8ddfbdafd1bb42c3aa7500bcccff3b1431aca9f5498',
        patched_sha256='bfef5e6b2ac43fc047af4be15ead1dc01a8d167e0583ddcd85cd9b5b25d19a98',
        replacements=(
            ('#define CELL_FS_ENOSYS       (-2147418109)   /* 0x80010003 */\n', '#define CELL_FS_ENOSYS       (-2147418109)   /* 0x80010003 */\n#define CELL_FS_EFAULT       (-2147418099)   /* 0x8001000D: invalid memory access */\n#define CELL_FS_EFSSPECIFIC  (-2147418056)   /* 0x80010038: file-system specific error */\n'),
            ('/* SDATA opened from an already-open fd is not implemented: fail visibly rather\n * than return CELL_OK with *sdata_fd never written. */\nstatic void cellFsSdataOpenByFd(ppu_context* ctx)\n{\n    static int n;\n    if (PS3_LOG_FIRST(n, 4)) fprintf(stderr, "[fs] cellFsSdataOpenByFd(fd=%d) not implemented -> CELL_ENOSYS\\n",\n                         (int)(uint32_t)ctx->gpr[3]);\n    ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_ENOSYS;\n}\n', '/* cellFsSdataOpenByFd(mself_fd, flags, sdata_fd*, offset, arg, size): opens the\n * SDATA member embedded at `offset` inside the already-open container file and\n * returns a second fd whose reads yield the DECRYPTED member. ABI and contract\n * per the firmware (the PS3 emulators\' cellFs.cpp cellFsSdataOpenByFd plus the\n * lv2 fs fcntl 0x80000009 that serves it):\n *\n *   - *sdata_fd is set to -1 before anything else;\n *   - a null sdata_fd pointer is CELL_EFAULT, an fd outside 3..255 (or not an\n *     open file) is CELL_EBADF, nonzero flags are CELL_EINVAL;\n *   - the member at `offset` must be an NPD (SDATA/EDAT) container -- the\n *     fcntl\'s EDATADecrypter reads its header there and a non-NPD member is\n *     CELL_EFSSPECIFIC;\n *   - the member is served decrypted from a new fd; out of fds is CELL_EMFILE.\n *\n * The member is decrypted with the runtime\'s own EDAT/SDATA machinery -- the\n * same "one decryptor, both doors" edat_resolve path cellFsOpen/cellFsSdataOpen\n * use: the NPD blob at `offset` is carved out (its own header declares the\n * extent: flags/blockSize/fileSize at 0x80/0x84/0x88, 0x20-metadata variant\n * included, same layout sdata_decrypt() decodes), written to the "<container>.\n * dec" cache sidecar next to the container, resolved through edat_resolve, and\n * opened. The license `arg`/`size` parameters are ignored exactly as\n * cellFsSdataOpen ignores its license. */\nstatic void cellFsSdataOpenByFd(ppu_context* ctx)\n{\n    const uint32_t mself_fd = (uint32_t)ctx->gpr[3];\n    const uint32_t flags    = (uint32_t)ctx->gpr[4];\n    const uint32_t out_ptr  = (uint32_t)ctx->gpr[5];\n    const uint64_t offset   = ctx->gpr[6];\n\n    if (!out_ptr) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EFAULT;\n        return;\n    }\n    vm_write32(out_ptr, 0xFFFFFFFFu);   /* *sdata_fd = -1 first, per the SDK */\n\n    if (mself_fd < 3 || mself_fd > 255) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EBADF;\n        return;\n    }\n    if (flags) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EINVAL;\n        return;\n    }\n    FILE* container = fd_file((int)mself_fd);\n    if (!container) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EBADF;\n        return;\n    }\n\n    /* Read the member\'s NPD header without disturbing the guest\'s own file\n     * position (the title may be reading the container concurrently with its\n     * own offset bookkeeping). */\n    const int64_t saved = FS_TELL64(container);\n    uint8_t hdr[0x100];\n    size_t got = 0;\n    if (FS_SEEK64(container, (int64_t)offset, SEEK_SET) == 0)\n        got = fread(hdr, 1, sizeof hdr, container);\n    if (saved >= 0) FS_SEEK64(container, saved, SEEK_SET);\n\n    if (got != sizeof hdr || hdr[0] != \'N\' || hdr[1] != \'P\' || hdr[2] != \'D\') {\n        static int n;\n        if (PS3_LOG_FIRST(n, 8))\n            fprintf(stderr, "[fs] SdataOpenByFd(fd=%u off=0x%llX): member is not an NPD container -> CELL_FS_EFSSPECIFIC\\n",\n                    mself_fd, (unsigned long long)offset);\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EFSSPECIFIC;\n        return;\n    }\n\n    /* Member extent from its own header (the layout sdata_decrypt decodes):\n     * 0x100 header, then per block either a 0x20 metadata record (EDAT_FLAG_\n     * 0x20) or one 0x10 metadata table before the data. */\n    const uint32_t npd_flags = ((uint32_t)hdr[0x80] << 24) | ((uint32_t)hdr[0x81] << 16)\n                             | ((uint32_t)hdr[0x82] << 8) | hdr[0x83];\n    const uint32_t block_size = ((uint32_t)hdr[0x84] << 24) | ((uint32_t)hdr[0x85] << 16)\n                              | ((uint32_t)hdr[0x86] << 8) | hdr[0x87];\n    uint64_t file_size = 0;\n    for (int i = 0; i < 8; i++) file_size = (file_size << 8) | hdr[0x88 + i];\n    if (!block_size || !file_size) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EFSSPECIFIC;\n        return;\n    }\n    const uint64_t total_blocks = (file_size + block_size - 1) / block_size;\n    const uint64_t blob_len = (npd_flags & 0x20)\n        ? 0x100u + total_blocks * (0x20u + (uint64_t)block_size)\n        : 0x100u + total_blocks * 0x10u + total_blocks * (uint64_t)block_size;\n\n    uint8_t* blob = (uint8_t*)malloc((size_t)blob_len);\n    if (!blob) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EIO;\n        return;\n    }\n    memcpy(blob, hdr, sizeof hdr);\n    got = 0;\n    if (FS_SEEK64(container, (int64_t)offset + (int64_t)sizeof hdr, SEEK_SET) == 0)\n        got = fread(blob + sizeof hdr, 1, (size_t)blob_len - sizeof hdr, container);\n    if (saved >= 0) FS_SEEK64(container, saved, SEEK_SET);\n    if (got != (size_t)blob_len - sizeof hdr) {\n        free(blob);\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EFSSPECIFIC;\n        return;\n    }\n\n    /* Carve the member to the container\'s ".dec" cache sidecar and let the one\n     * shared decryptor resolve it (NPDRM keys/EDAT included), exactly like the\n     * two doors above. */\n    char member_path[240];\n    const char* cpath = g_fd_path[mself_fd];\n    snprintf(member_path, sizeof member_path, "%s.m%llX",\n             cpath[0] ? cpath : "container", (unsigned long long)offset);\n    /* Keep the sidecar on the host side even though g_fd_path holds a guest\n     * path: resolve it the same way opens do. */\n    char member_host[1200], dec_host[1200];\n    host_path(member_host, sizeof member_host, member_path);\n    FILE* mf = fopen(member_host, "wb");\n    if (!mf || fwrite(blob, 1, (size_t)blob_len, mf) != (size_t)blob_len) {\n        if (mf) fclose(mf);\n        free(blob);\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EIO;\n        return;\n    }\n    fclose(mf);\n    free(blob);\n\n    const char* use = edat_resolve(member_host, dec_host, sizeof dec_host);\n    if (use == member_host) {\n        /* Not self-decryptable: an EDAT that needs a license or a corrupt\n         * member. The firmware\'s decrypter fails its header read here; never\n         * hand the title ciphertext. */\n        remove(member_host);\n        static int n2;\n        if (PS3_LOG_FIRST(n2, 8))\n            fprintf(stderr, "[fs] SdataOpenByFd(fd=%u off=0x%llX): member decrypt FAILED -> CELL_FS_EFSSPECIFIC\\n",\n                    mself_fd, (unsigned long long)offset);\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EFSSPECIFIC;\n        return;\n    }\n\n    int hfd = open(use, O_RDONLY | O_BINARY, 0666);\n    if (hfd < 0) {\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_ENOENT;\n        return;\n    }\n    FILE* f = fdopen(hfd, "rb");\n    if (!f) { close(hfd); ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EIO; return; }\n    int fd = fd_alloc_file(f);\n    if (fd < 0) {\n        fclose(f);\n        ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_EMFILE;\n        return;\n    }\n    vm_write32(out_ptr, (uint32_t)fd);\n    static int n3;\n    if (PS3_LOG_FIRST(n3, 8))\n        fprintf(stderr, "[fs] SdataOpenByFd(fd=%u off=0x%llX) -> member fd=%d (%llu bytes)\\n",\n                mself_fd, (unsigned long long)offset, fd,\n                (unsigned long long)file_size);\n    ctx->gpr[3] = CELL_OK;\n}\n'),
        ),
    ),
    FileOverlay(
        path='runtime/ppu/tests/test_fs_imports.cpp',
        base_sha256='db1a174c1f9c2fb6a69453e4afe47dd0b6b0410e71938c1184f1d0be302d16d0',
        patched_sha256='dc22d4269342b0809ab73915211ade13064e98f70966b69b9b679514b2b325e2',
        replacements=(
            ('returns CELL_ENOSYS instead of a silent CELL_OK.\n *\n * Driven by tools/test_ppu_fs_imports.py (writes the stub ppu_recomp.h).\n */\n#include "ppu_fs.cpp"\n#include <vector>\n\n/* ---- link stubs: nothing on the paths this test drives calls them ---- */\nextern "C" {\nuint8_t* vm_base = nullptr;\nuint32_t ppu_vm_size = 0;\nvoid vm_write32(uint64_t a, uint32_t v) { uint32_t be = __builtin_bswap32(v); memcpy(vm_base + a, &be, 4); }\nvoid vm_write64(uint64_t a, uint64_t v) { uint64_t be = __builtin_bswap64(v); memcpy(vm_base + a, &be, 8); }\nvoid ppu_guest_caller(char* out, size_t n) { if (n) out[0] = 0; }\nvoid ps3_vfs_ps3game_fallback(char* path, size_t cap) { (void)path; (void)cap; }\nvoid ydkj_host_bt(const char* tag) { (void)tag; }\n}\n/* ps3_dev_flash_path (runtime/platform), which host_path calls for /dev_flash: the real one, it needs nothing. */\n#include "../../platform/ps3_dev_flash.c"\nps3_guest_caller_fn g_ps3_guest_caller = nullptr;\nconst char* edat_resolve(const char* host_path, char* buf, size_t cap) { (void)buf; (void)cap; return host_path; }\n\nstruct Reg { uint32_t nid; const char* name; void (*fn)(ppu_context*); };\nstatic std::vector<Reg> g_regs;\nextern "C" void ps3_hle_register_ctx(uint32_t nid, const char* name, void (*fn)(ppu_context*))\n{\n    g_regs.push_back({nid, name, fn});\n}\n\nstatic void (*find(uint32_t nid))(ppu_context*)\n{\n    for (auto& r : g_regs) if (r.nid == nid) return r.fn;\n    return nullptr;\n}\nstatic uint32_t rd32(uint32_t a) { uint32_t v; memcpy(&v, vm_base + a, 4); return __builtin_bswap32(v); }\nstatic uint64_t rd64(uint32_t a) { uint64_t v; memcpy(&v, vm_base + a, 8); return __builtin_bswap64(v); }\n\nstatic int fails = 0;\n#define CHECK(c, ...) do { printf((c) ? "[PASS] " : "[FAIL] "); printf(__VA_ARGS__); printf("\\n"); \\\n                           if (!(c)) fails++; } while (0)\n\nint main()\n{\n    static uint8_t mem[1 << 16];\n    vm_base = mem; ppu_vm_size = sizeof mem;\n    ppu_fs_register();\n\n    /* NIDs as they appear in a title\'s cellFs import table. */\n    const uint32_t NID_GETFREESIZE = 0xAA3B4BCDu, NID_CHMOD = 0x99406D0Bu,\n                   NID_UTIME = 0xBEF554A4u, NID_SDATAOPENBYFD = 0x6D3BB15Bu;\n    struct { uint32_t nid; const char* name; } want[] = {\n        {NID_GETFREESIZE, "cellFsGetFreeSize"}, {NID_CHMOD, "cellFsChmod"},\n        {NID_UTIME, "cellFsUtime"},             {NID_SDATAOPENBYFD, "cellFsSdataOpenByFd"},\n    };\n    for (auto& w : want) {\n        CHECK(ps3_compute_nid(w.name) == w.nid, "%s: NID 0x%08X is the hash of its name", w.name, w.nid);\n        CHECK(find(w.nid) != nullptr, "%s: handler registered", w.name);\n    }\n\n    ppu_context ctx;\n    if (auto f = find(NID_GETFREESIZE)) {   /* (path, u32* block_size, u64* free_block_count) */\n        memset(&ctx, 0, sizeof ctx);\n        strcpy((char*)mem + 0x100, "/dev_hdd0");\n        memset(mem + 0x200, 0xEE, 16);\n        ctx.gpr[3] = 0x100; ctx.gpr[4] = 0x200; ctx.gpr[5] = 0x208;\n        f(&ctx);\n        uint32_t bs = rd32(0x200); uint64_t fb = rd64(0x208);\n        CHECK(ctx.gpr[3] == 0, "cellFsGetFreeSize returns CELL_OK");\n        CHECK(bs == 4096, "cellFsGetFreeSize block_size = %u", bs);\n        CHECK(fb != 0 && fb != 0xEEEEEEEEEEEEEEEEull, "cellFsGetFreeSize free_block_count = %llu",\n              (unsigned long long)fb);\n    }\n    struct { uint32_t nid; const char* name; uint32_t ret; } rets[] = {\n        {NID_CHMOD, "cellFsChmod", 0}, {NID_UTIME, "cellFsUtime", 0},\n        {NID_SDATAOPENBYFD, "cellFsSdataOpenByFd", 0x80010003u /* CELL_ENOSYS */}};\n    for (auto& r : rets) if (auto f = find(r.nid)) {\n        memset(&ctx, 0, sizeof ctx); ctx.gpr[3] = 0x100;\n        f(&ctx);\n        CHECK((uint32_t)ctx.gpr[3] == r.ret, "%s returns 0x%08X (want 0x%08X)", r.name, (uint32_t)ctx.gpr[3], r.ret);', 'validates per the SDK (null out pointer is\n *     CELL_EFAULT, a non-open fd is CELL_EBADF with *sdata_fd set to -1, and a\n *     container whose member at `offset` is not an NPD container is\n *     CELL_EFSSPECIFIC) instead of a silent CELL_OK.\n *\n * Driven by tools/test_ppu_fs_imports.py (writes the stub ppu_recomp.h).\n */\n#include "ppu_fs.cpp"\n#include <vector>\n\n/* ---- link stubs: nothing on the paths this test drives calls them ---- */\nextern "C" {\nuint8_t* vm_base = nullptr;\nuint32_t ppu_vm_size = 0;\nvoid vm_write32(uint64_t a, uint32_t v) { uint32_t be = __builtin_bswap32(v); memcpy(vm_base + a, &be, 4); }\nvoid vm_write64(uint64_t a, uint64_t v) { uint64_t be = __builtin_bswap64(v); memcpy(vm_base + a, &be, 8); }\nvoid ppu_guest_caller(char* out, size_t n) { if (n) out[0] = 0; }\nvoid ps3_vfs_ps3game_fallback(char* path, size_t cap) { (void)path; (void)cap; }\nvoid ydkj_host_bt(const char* tag) { (void)tag; }\n}\n/* ps3_dev_flash_path (runtime/platform), which host_path calls for /dev_flash: the real one, it needs nothing. */\n#include "../../platform/ps3_dev_flash.c"\nps3_guest_caller_fn g_ps3_guest_caller = nullptr;\nconst char* edat_resolve(const char* host_path, char* buf, size_t cap) { (void)buf; (void)cap; return host_path; }\n\nstruct Reg { uint32_t nid; const char* name; void (*fn)(ppu_context*); };\nstatic std::vector<Reg> g_regs;\nextern "C" void ps3_hle_register_ctx(uint32_t nid, const char* name, void (*fn)(ppu_context*))\n{\n    g_regs.push_back({nid, name, fn});\n}\n\nstatic void (*find(uint32_t nid))(ppu_context*)\n{\n    for (auto& r : g_regs) if (r.nid == nid) return r.fn;\n    return nullptr;\n}\nstatic uint32_t rd32(uint32_t a) { uint32_t v; memcpy(&v, vm_base + a, 4); return __builtin_bswap32(v); }\nstatic uint64_t rd64(uint32_t a) { uint64_t v; memcpy(&v, vm_base + a, 8); return __builtin_bswap64(v); }\n\nstatic int fails = 0;\n#define CHECK(c, ...) do { printf((c) ? "[PASS] " : "[FAIL] "); printf(__VA_ARGS__); printf("\\n"); \\\n                           if (!(c)) fails++; } while (0)\n\nint main()\n{\n    static uint8_t mem[1 << 16];\n    vm_base = mem; ppu_vm_size = sizeof mem;\n    ppu_fs_register();\n\n    /* NIDs as they appear in a title\'s cellFs import table. */\n    const uint32_t NID_GETFREESIZE = 0xAA3B4BCDu, NID_CHMOD = 0x99406D0Bu,\n                   NID_UTIME = 0xBEF554A4u, NID_SDATAOPENBYFD = 0x6D3BB15Bu;\n    struct { uint32_t nid; const char* name; } want[] = {\n        {NID_GETFREESIZE, "cellFsGetFreeSize"}, {NID_CHMOD, "cellFsChmod"},\n        {NID_UTIME, "cellFsUtime"},             {NID_SDATAOPENBYFD, "cellFsSdataOpenByFd"},\n    };\n    for (auto& w : want) {\n        CHECK(ps3_compute_nid(w.name) == w.nid, "%s: NID 0x%08X is the hash of its name", w.name, w.nid);\n        CHECK(find(w.nid) != nullptr, "%s: handler registered", w.name);\n    }\n\n    ppu_context ctx;\n    if (auto f = find(NID_GETFREESIZE)) {   /* (path, u32* block_size, u64* free_block_count) */\n        memset(&ctx, 0, sizeof ctx);\n        strcpy((char*)mem + 0x100, "/dev_hdd0");\n        memset(mem + 0x200, 0xEE, 16);\n        ctx.gpr[3] = 0x100; ctx.gpr[4] = 0x200; ctx.gpr[5] = 0x208;\n        f(&ctx);\n        uint32_t bs = rd32(0x200); uint64_t fb = rd64(0x208);\n        CHECK(ctx.gpr[3] == 0, "cellFsGetFreeSize returns CELL_OK");\n        CHECK(bs == 4096, "cellFsGetFreeSize block_size = %u", bs);\n        CHECK(fb != 0 && fb != 0xEEEEEEEEEEEEEEEEull, "cellFsGetFreeSize free_block_count = %llu",\n              (unsigned long long)fb);\n    }\n    struct { uint32_t nid; const char* name; uint32_t ret; } rets[] = {\n        {NID_CHMOD, "cellFsChmod", 0}, {NID_UTIME, "cellFsUtime", 0}};\n    for (auto& r : rets) if (auto f = find(r.nid)) {\n        memset(&ctx, 0, sizeof ctx); ctx.gpr[3] = 0x100;\n        f(&ctx);\n        CHECK((uint32_t)ctx.gpr[3] == r.ret, "%s returns 0x%08X (want 0x%08X)", r.name, (uint32_t)ctx.gpr[3], r.ret);\n    }\n    if (auto f = find(NID_SDATAOPENBYFD)) {\n        /* cellFsSdataOpenByFd(mself_fd, flags, sdata_fd*, offset, arg, size) */\n        const uint32_t K_EFAULT = 0x8001000Du, K_EBADF = 0x8001002Au,\n                       K_EINVAL = 0x80010002u, K_EFSSPECIFIC = 0x80010038u;\n        memset(&ctx, 0, sizeof ctx); ctx.gpr[3] = 0x100; ctx.gpr[5] = 0;\n        f(&ctx);\n        CHECK((uint32_t)ctx.gpr[3] == K_EFAULT,\n              "cellFsSdataOpenByFd null sdata_fd returns 0x%08X (want 0x%08X)",\n              (uint32_t)ctx.gpr[3], K_EFAULT);\n\n        memset(mem + 0x300, 0xEE, 4);\n        memset(&ctx, 0, sizeof ctx); ctx.gpr[3] = 0x100; ctx.gpr[5] = 0x300;\n        f(&ctx);\n        CHECK((uint32_t)ctx.gpr[3] == K_EBADF,\n              "cellFsSdataOpenByFd non-open fd returns 0x%08X (want 0x%08X)",\n              (uint32_t)ctx.gpr[3], K_EBADF);\n        CHECK(rd32(0x300) == 0xFFFFFFFFu, "cellFsSdataOpenByFd sets *sdata_fd = -1 first");\n\n        memset(mem + 0x300, 0xEE, 4);\n        memset(&ctx, 0, sizeof ctx); ctx.gpr[3] = 3; ctx.gpr[4] = 1; ctx.gpr[5] = 0x300;\n        f(&ctx);\n        CHECK((uint32_t)ctx.gpr[3] == K_EINVAL,\n              "cellFsSdataOpenByFd nonzero flags returns 0x%08X (want 0x%08X)",\n              (uint32_t)ctx.gpr[3], K_EINVAL);\n\n        /* An open container fd whose member at `offset` is not an NPD\n         * container must fail visibly (CELL_EFSSPECIFIC), not hand back a\n         * silent success. */\n        FILE* cf = tmpfile();\n        CHECK(cf != nullptr, "SdataOpenByFd fixture: container file");\n        if (cf) {\n            fwrite("NOTNPD!!", 1, 8, cf); rewind(cf);\n            int cfd = fd_alloc_file(cf);\n            CHECK(cfd >= 3, "SdataOpenByFd fixture: container fd=%d", cfd);\n            memset(mem + 0x300, 0xEE, 4);\n            memset(&ctx, 0, sizeof ctx); ctx.gpr[3] = (uint64_t)cfd; ctx.gpr[5] = 0x300;\n            f(&ctx);\n            CHECK((uint32_t)ctx.gpr[3] == K_EFSSPECIFIC,\n                  "cellFsSdataOpenByFd non-NPD member returns 0x%08X (want 0x%08X)",\n                  (uint32_t)ctx.gpr[3], K_EFSSPECIFIC);\n            CHECK(rd32(0x300) == 0xFFFFFFFFu, "cellFsSdataOpenByFd keeps *sdata_fd = -1 on failure");\n        }'),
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
         # patched пересчитан после слияния sysPrx-батча в replacements
         # (ран 49240029486: stale 6684290d... ломал NDK-сборку build_so.sh;
         # состав проверен локально: base 1fc6b949 + 3 замены -> fe109a87...)
         "fe109a87645a6dd030552485ccc8b719f4461eaab7f7bdf7fc626e8bf7c06cab"),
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
    patched_sha256="18ddada406dd5e9b4df4909b36bc3668de60747d47512c4b68316323e7f69111",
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
        ),        (
         r"""    if (s_shared_mem) s_gpu_limit = ~0ull;              /* the same memory either way */
""",
         r"""    /* D72: an explicit RSX_GPU_HEAP_MB must survive the shared-memory case.
     * The comment below is true of a desktop -- host and device memory are the same
     * pool, so capping the "GPU" heap caps nothing -- but it also made the knob inert
     * on exactly the hardware that needs it: on a 2788 MB Mali SoC (the target device)
     * this line removed the engine's only backpressure on device allocations, and
     * s_gpu_limit is what decides whether a BC-decoded RGBA8 texture (4-8x the memory,
     * rsx_vulkan_engine.c:571) still fits. With the override honoured, a shipped APK
     * can set a ceiling per device without a rebuild; with no override the behaviour
     * is byte-for-byte what it was. */
    if (s_shared_mem && !(e && *e)) s_gpu_limit = ~0ull;   /* same pool unless asked */
"""),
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


# ---------------------------------------------------------------------------
# The fork runtime side of the HLE handler surface (the Stage 3 link).
#
# The pin-side NET/FS/PPU_IMPORTS groups carry the handlers the certified
# Stage 2 table wires (the 9 NID: cellKbRead, cellOskDialogSetKeyLayoutOption,
# cellOskDialogSetDeviceMask, cellPngDecExtCreate,
# cellSpursLFQueueDetachLv2EventQueue, _cellSpursLFQueuePushBody,
# cellStorageDataImport; plus sys_net_get_sockinfo and the ps3_fs_fd_path fd
# helper the PRX loader consults). The NDK build compiles the FORK's runtime,
# so the same handler surface must exist there too (run 49244376263: ld.lld
# "undefined symbol" for exactly those names at the libmain.so link). The pin
# pairs anchor on the fork's own content for every file except cellSysutil.c
# (the fork diverges inside the pin pair's span -- its three insertions are
# re-based below) and sceNpTrophy.c, which the fork already implements (its
# trophy-pack sceNpTrophyGetTrophyIcon needs nothing added).
# ---------------------------------------------------------------------------

HLE_RUNTIME_SDK_SHA256 = {
    "libs/spurs/cellSpurs.c":
        ("7bf0c39f4dd54106902a3e633d7d8b235ac540fba89bbff43834307f0b5d94e3",
         "5d0d9bf1772d45a06ef8c3d723ef29d0ff89e0a1a47082a217a037bb9aea566b"),
    "libs/spurs/cellSpurs.h":
        ("4827cbb2be53945d19e90b27c87617f9739932a32fdcd0de42ccfd7f9ef63b8c",
         "fa0e724eaff226d1a8540db5f244c55fce5ef61348353963952a091512875364"),
    "libs/input/cellKb.c":
        ("ea28edf70c3e121d6dde0c4b49fd55f9ef241bb6c058ae32a31482151c78699a",
         "6c50518df9993fa462fe0cba8bbc31027038b5d274f05d50cb09cc98b8586a39"),
    "libs/input/cellKb.h":
        ("0fec9ac4f0e9b5b99caf9bcbce44c7864c8a921494454dd04967e237f9b25252",
         "cbeb6621d3b061571c0b7b666e21a8342920911a6b1a4dbdcd822f266d4ee6a0"),
    "libs/codec/cellPngDec.c":
        ("7df1bfed294a2d47a65219d54f0e9a99cc55e1354a82201640508b6b1d69def6",
         "384ee59cde64777078206a1520ae2a728bef2f655342f926c523983520903b9d"),
    "libs/codec/cellPngDec.h":
        ("40ecb52e2ff276f06bdee08c4bc241e83a7133df443b8ab18014b1557ace1ea5",
         "c61f20512c01592cf94490dc3bb34a06fb89d40ac0309798f82cdc56b8af6fcd"),
    "libs/misc/cellOskDialog.c":
        ("612629a305963b38947b66c1bc32b54ce8527c18abb0484472abc17555461fc5",
         "43579f1e0b32e7f126732ac5cb95303f13f9f9d56b949a23d18ae84d3acedd30"),
    "libs/misc/cellOskDialog.h":
        ("3b69dce76561815a5859c0277c5f5390d6f53ee285bf13629921a9704ec94b5d",
         "86ec54c56053995286f6db3e037ea1801c50c177a99621bbab9d2b88258a3644"),
    "libs/system/cellSysutil.h":
        ("06420d5f16c938fc6d64ba53428987409f4c63fa6501d6e29af313a5e186766d",
         "57e88d120d0dc2a7a341b4dab08bf99b7c7664958ea6b8f06dc8be335117abe0"),
    "libs/network/sysNet.c":
        ("a688873af79988400a0b089ac120bc46a2ac4037a55555b88de6124ff8b526cd",
         "3cba620b7f83c20778b894c35d3f9bf89d6da88055c9081ecedc8bbe3eb9f850"),
    "runtime/ppu/ppu_fs.cpp":
        ("46a20b9f8642702ab4d46f7b7a5a6d3043fe8030b9a9b368c0a71785b32b5f33",
         "bf3a4e661efa70c6f11104cc10e457a7bfa51e5edc94564c83d4bbeb3a979949"),
    "libs/system/cellSysutil.c":
        ("d79a7bb78bd25eaa83f9a2a0505f9dbce5d3e0363efc93e91e24afe260426d31",
         "cc6505939433331c5e7538ea4c10023c31d8e4538045c4c18b829a980a5bab23"),
    "runtime/ppu/ppu_sysprx.cpp":
        ("fe109a87645a6dd030552485ccc8b719f4461eaab7f7bdf7fc626e8bf7c06cab",
         "88212c0f4632cde730af71229fdcfcba2786529330375b6b4c88b678b6e34f4c"),
}


def _pin_pairs(group: tuple, path: str):
    """The replacement tuples a pin-side group carries for `path`."""
    for overlay in group:
        if overlay.path == path:
            return overlay.replacements
    raise KeyError(path)


def _hle_runtime_cellsysutil_pairs():
    """Re-base the pin's cellSysutil.c pair onto the fork's file.

    The pin pair is one giant replace with exactly three insertions (the
    cellFs.h include, the vm_read8/vm_read32 externs, and the
    cellStorageDataImport handler). The fork's cellSysutil.c diverges inside
    that span (win32_dirent, ps3_sysutil_language, syscache), so the pin
    anchor cannot hit; the same three insertions are applied at their fork
    sites instead (each anchor unique on the fork; the composed handler text
    is the pin's, byte for byte)."""
    _, new = _pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/system/cellSysutil.c")[0]
    start = new.index("/* ---------------------------------------------------------------------------\n"
                      " * Storage data import")
    end = new.index("return CELL_OK;", start) + len("return CELL_OK;")
    storage = new[start:end]
    return (
        ('#include "cellSysutil.h"\n#include "ps3emu/guest_call.h"',
         '#include "cellSysutil.h"\n#include "cellFs.h"\n#include "ps3emu/guest_call.h"'),
        ('extern void vm_write32(uint64_t addr, uint32_t v);',
         'extern void vm_write32(uint64_t addr, uint32_t v);\n'
         'extern uint8_t vm_read8(uint64_t addr);\n'
         'extern uint32_t vm_read32(uint64_t addr);'),
        ('    exit(0);\n#ifdef _WIN32\n    return 0;\n#else\n    return NULL;\n#endif\n}',
         '    exit(0);\n#ifdef _WIN32\n    return 0;\n#else\n    return NULL;\n#endif\n}\n\n'
         + storage + '\n}'),
    )


def _hle_runtime_sysprx_registry_pair():
    """The module-registry definition, appended after the RUNTIME overlays.

    include/ps3emu/module.h declares g_ps3_module_registry as "the single
    global registry instance (defined in exactly one TU)"; the fork tree
    ships the type and the inline accessors but no definition, and
    prx_load_by_name resolves modules through it (run 49244376263: ld.lld
    undefined g_ps3_module_registry). This is that one definition."""
    anchor = ('ps3_hle_register_ctx(ps3_compute_nid("_sys_spu_printf_finalize"),'
              '   "_sys_spu_printf_finalize",   sys_spu_printf_finalize);\n}\n')
    return (anchor,
            anchor + '\n/* The single global module registry instance '
            '(include/ps3emu/module.h: "defined in exactly one TU"). */\n'
            'ps3_module_registry g_ps3_module_registry;\n')


HLE_RUNTIME_FILE_OVERLAYS = (
    FileOverlay(path="libs/spurs/cellSpurs.c",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/spurs/cellSpurs.c"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/spurs/cellSpurs.c"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/spurs/cellSpurs.c")),
    FileOverlay(path="libs/spurs/cellSpurs.h",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/spurs/cellSpurs.h"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/spurs/cellSpurs.h"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/spurs/cellSpurs.h")),
    FileOverlay(path="libs/input/cellKb.c",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/input/cellKb.c"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/input/cellKb.c"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/input/cellKb.c")),
    FileOverlay(path="libs/input/cellKb.h",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/input/cellKb.h"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/input/cellKb.h"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/input/cellKb.h")),
    FileOverlay(path="libs/codec/cellPngDec.c",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/codec/cellPngDec.c"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/codec/cellPngDec.c"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/codec/cellPngDec.c")),
    FileOverlay(path="libs/codec/cellPngDec.h",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/codec/cellPngDec.h"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/codec/cellPngDec.h"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/codec/cellPngDec.h")),
    FileOverlay(path="libs/misc/cellOskDialog.c",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/misc/cellOskDialog.c"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/misc/cellOskDialog.c"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/misc/cellOskDialog.c")),
    FileOverlay(path="libs/misc/cellOskDialog.h",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/misc/cellOskDialog.h"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/misc/cellOskDialog.h"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/misc/cellOskDialog.h")),
    FileOverlay(path="libs/system/cellSysutil.h",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/system/cellSysutil.h"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/system/cellSysutil.h"][1],
                replacements=_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "libs/system/cellSysutil.h")),
    FileOverlay(path="libs/system/cellSysutil.c",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/system/cellSysutil.c"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/system/cellSysutil.c"][1],
                replacements=_hle_runtime_cellsysutil_pairs()),
    # sysNet.c: the pin pairs plus one fork-only plumbing insert -- bionic
    # (unlike the glibc surfaces the lift fixtures built on) does not pull
    # <sys/ioctl.h> in transitively, and sys_net_get_sockinfo measures the
    # host socket's receive queue through ioctl/FIONREAD.
    FileOverlay(path="libs/network/sysNet.c",
                base_sha256=HLE_RUNTIME_SDK_SHA256["libs/network/sysNet.c"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["libs/network/sysNet.c"][1],
                replacements=(*_pin_pairs(NET_FILE_OVERLAYS, "libs/network/sysNet.c"),
                              ('    #include <sys/time.h>',
                               '    #include <sys/time.h>\n'
                               '    #include <sys/ioctl.h>   /* ioctl/FIONREAD -- the recv queue */'))),
    # ppu_fs.cpp: chained after RUNTIME_COMPAT (fdref) -- FS first, then the
    # PPU_IMPORTS ByFd handler that sits on the SDATA stub FS creates.
    FileOverlay(path="runtime/ppu/ppu_fs.cpp",
                base_sha256=HLE_RUNTIME_SDK_SHA256["runtime/ppu/ppu_fs.cpp"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["runtime/ppu/ppu_fs.cpp"][1],
                replacements=(*_pin_pairs(FS_FILE_OVERLAYS, "runtime/ppu/ppu_fs.cpp"),
                              *_pin_pairs(PPU_IMPORTS_FILE_OVERLAYS, "runtime/ppu/ppu_fs.cpp"))),
    # ppu_sysprx.cpp: chained after the RUNTIME group (the registry
    # definition lands on that group's final text).
    FileOverlay(path="runtime/ppu/ppu_sysprx.cpp",
                base_sha256=HLE_RUNTIME_SDK_SHA256["runtime/ppu/ppu_sysprx.cpp"][0],
                patched_sha256=HLE_RUNTIME_SDK_SHA256["runtime/ppu/ppu_sysprx.cpp"][1],
                replacements=(_hle_runtime_sysprx_registry_pair(),)),
)

# D22 (Contrast / NPUB31364, UE3): the guest report window. UE3 polls
# occlusion reports at the TOP of the 2048-report area (indices 2044..2047),
# which the old 0x1000-byte mirror dropped -- the game took every queried
# object for occluded and the world culled itself into a black screen. The
# window now spans the full report area and GetReportDataAddress answers a
# GUEST address (the Twisted Metal class of bug: a host pointer is read as a
# guest offset). CellGcmSys.c mirrors RPCS3's RsxReports layout where the
# upstream pin cannot; see the overlay comments for each anchor.
REPORTS_GUEST_WINDOW_FILE_OVERLAY = FileOverlay(
    path="libs/video/cellGcmSys.c",
    base_sha256="eaae89f074160fbbd8d0e78b76499ef877454364ff7008f5e36e15df1ad560a4",
    patched_sha256="e2d18cdbbae7684ee7e5ab40791b039230644581d8723bee641a4f31e3d78790",
    replacements=(
        (
"""                /* The local report area follows the 256 labels in the
                 * same window (notify, labels, reports: the layout the
                 * real system exposes through cellGcmGetLabelAddress,
                 * and the one a title's inline report readers derive
                 * from it). The HLE window has 0x1000 bytes between the
                 * labels and the control block, room for 256 reports;
                 * a title that uses more is reported once. */
                if (off + 16u <= 0x1000u) {
                    const u32 rea = GCM_LABEL_GUEST_BASE + 0x1000u + off;
                    vm_write32(rea + 0, (u32)(ts >> 32));
                    vm_write32(rea + 4, (u32)ts);
                    vm_write32(rea + 8, val);
                    vm_write32(rea + 12, 0u);
                } else { static int _n = 0; if (PS3_LOG_FIRST(_n, 4))
                    printf("[GET_REPORT] index %u beyond the 256 the label window holds\\n", idx); }
""",
"""                /* The local report area follows the labels in the same
                 * window. D22 (Contrast, UE3): the 256-slot bound dropped
                 * every report of a title using the high indices -- Contrast
                 * queries occlusion at 2044..2047 (offset 0x7FC0..0x7FF0)
                 * and polled zeros, so UE3 took every queried object for
                 * occluded. The window now carries the whole 2048-report
                 * span (0x8000 bytes) the real report area has (RPCS3's
                 * RsxReports::report is 2048 x 16). */
                if (off + 16u <= 0x8000u) {
                    const u32 rea = GCM_LABEL_GUEST_BASE + 0x1000u + off;
                    vm_write32(rea + 0, (u32)(ts >> 32));
                    vm_write32(rea + 4, (u32)ts);
                    vm_write32(rea + 8, val);
                    vm_write32(rea + 12, 0u);
                    /* RPCS3's RsxReports places report[] 0x400 further on
                     * (after notify[64]); a title whose SDK reader derives
                     * THAT layout polls the second copy. The windows share
                     * slots only for indices 64 apart, so the second copy is
                     * written for the high half (offset >= 0x7C00) where it
                     * cannot disturb the first. */
                    if (off >= 0x7C00u) {
                        const u32 rea2 = GCM_LABEL_GUEST_BASE + 0x1400u + off;
                        vm_write32(rea2 + 0, (u32)(ts >> 32));
                        vm_write32(rea2 + 4, (u32)ts);
                        vm_write32(rea2 + 8, val);
                        vm_write32(rea2 + 12, 0u);
                    }
                } else { static int _n = 0; if (PS3_LOG_FIRST(_n, 4))
                    printf("[GET_REPORT] index %u beyond the 2048 the report window holds\\n", idx); }
""",
        ),
        (
"""                static int local_mirror = -1;
                if (local_mirror < 0) { const char* e = getenv("GCM_REPORT_LOCAL_MIRROR"); local_mirror = e ? atoi(e) : 0; }
                if (local_mirror && s_config.localAddress && off + 16u <= s_config.localSize) {
                    const u32 rea = s_config.localAddress + 0x0E000000u + off;
""",
"""                /* The frame-buffer report DMA (0xFEED0000) puts the report
                 * at localAddress + off on hardware (RPCS3:
                 * get_address(FRAME_BUFFER, offset) = local + offset): the
                 * driver's reserved block at the head of local memory, which
                 * a title's own pools never touch. The old mirror added
                 * 0x0E000000 and landed in live VRAM (Drakengard 3's mesh
                 * stream). On by default for this DMA; GCM_REPORT_LOCAL_MIRROR=0
                 * turns it off. */
                static int local_mirror = -1;
                if (local_mirror < 0) { const char* e = getenv("GCM_REPORT_LOCAL_MIRROR"); local_mirror = e ? atoi(e) : 1; }
                if (local_mirror && s_config.localAddress && off + 16u <= s_config.localSize) {
                    const u32 rea = s_config.localAddress + off;
""",
        ),
        (
"""#define GCM_LABEL_GUEST_BASE  (VM_HLE_INJECT_BASE + 0x0000u)
""",
"""/* D22: the GCM window moves 64 KB up. 2048 reports need 0x8000 bytes
 * after the label page, and the old neighbourhood is full: the control
 * block at +0x2000, the FIFO callback sentinel at +0x2F00, the IO<->EA
 * offset tables at +0x3000/+0x5000, the exit-spawn gvars at +0x4800 and
 * the msgdialog buffer at +0x4900 are all live. The 16 MB inject window
 * is free from +0x10000 to the RSX device pages at +0x30000, so the label
 * page, the report window (label+0x1000..+0x9000) and its mirror sit
 * there together; every accessor derives from this base, so the title
 * never sees the difference. The control block stays at +0x2000 -- the
 * FIFO pumps (host_posix.c, rsx_replay.c), the put-kick hook and the
 * hot-poll diagnostics hard-code that address. */
#define GCM_LABEL_GUEST_BASE  (VM_HLE_INJECT_BASE + 0x10000u)
""",
        ),
        (
"""/* NID: 0x8572ADE4 */
CellGcmReportData* cellGcmGetReportDataAddress(u32 index)
{
    if (index >= CELL_GCM_MAX_REPORT_COUNT) {
        printf("[cellGcmSys] WARNING: GetReportDataAddress index %u out of range\\n", index);
        return NULL;
    }
    return &s_report_data[index];
}
""",
"""/* NID: 0x8572ADE4 */
/* D22: a GUEST address, not a host pointer. The recompiled title treats the
 * return as an effective address (see GetLabelAddress and
 * GetNotifyDataAddress above): a host pointer is read as a guest offset and
 * lands out of bounds -- the Twisted Metal class of bug. The window slot the
 * GET_REPORT walker fills (0x1000 + index * 16) is what the title polls. */
CellGcmReportData* cellGcmGetReportDataAddress(u32 index)
{
    if (index >= 2048) {
        printf("[cellGcmSys] WARNING: GetReportDataAddress index %u out of range\\n", index);
        return NULL;
    }
    return (CellGcmReportData*)(uintptr_t)(GCM_LABEL_GUEST_BASE + 0x1000u + index * 0x10u);
}
""",
        ),
        (
"""u64 cellGcmGetTimeStampLocation(u32 index, u32 location)
{
    (void)location;

    if (index >= CELL_GCM_MAX_REPORT_COUNT)
        return 0;

    s_report_data[index].timestamp = get_timestamp_ns();
    return s_report_data[index].timestamp;
}
""",
"""u64 cellGcmGetTimeStampLocation(u32 index, u32 location)
{
    (void)location;

    if (index >= CELL_GCM_MAX_REPORT_COUNT)
        return 0;
    return s_report_data[index].timestamp;
}
""",
        ),
        (
"""CellGcmReportData* cellGcmGetReportDataAddressLocation(u32 index, u32 location)
{
    (void)location;  /* We only have one report area */

    if (index >= CELL_GCM_MAX_REPORT_COUNT) {
        printf("[cellGcmSys] WARNING: GetReportDataAddressLocation index %u out of range\\n", index);
        return NULL;
    }
    return &s_report_data[index];
}
""",
"""/* D22: guest addresses both ways (RPCS3): LOCAL is the report window the
 * GET_REPORT walker fills; MAIN is the IO-mapped report page the walker
 * fills at gcm_io2ea(offset) when the report DMA is 0xFEED0001/0xBAD68000. */
CellGcmReportData* cellGcmGetReportDataAddressLocation(u32 index, u32 location)
{
    if (index >= 2048) {
        printf("[cellGcmSys] WARNING: GetReportDataAddressLocation index %u out of range\\n", index);
        return NULL;
    }
    if (location == 1 /* CELL_GCM_LOCATION_MAIN */)
        return (CellGcmReportData*)(uintptr_t)gcm_io2ea((u32)index * 0x10u);
    return (CellGcmReportData*)(uintptr_t)(GCM_LABEL_GUEST_BASE + 0x1000u + index * 0x10u);
}
""",
        ),
    ),
)

HLE_RUNTIME_FILE_OVERLAYS = (*HLE_RUNTIME_FILE_OVERLAYS,
                             REPORTS_GUEST_WINDOW_FILE_OVERLAY)


# D23: EDAT fail-closed (see DECISIONS.md). The resolve used to hand
# back the raw file when decryption failed, and a title read ciphertext as
# its data -- Contrast's black screen. Refuse instead; the open surfaces a
# clean ENOENT. Three doors, one decryptor: cellFsOpen, cellFsSdataOpen and
# sys_fs_open all honour the refusal.
EDAT_FAILCLOSED_FILE_OVERLAY = FileOverlay(
    path="libs/filesystem/edat.c",
    base_sha256="c3bdbcd05ddbaffc8ee0e1fd390b8292d53e6ade3b86585e7037e6a5b2af2887",
    patched_sha256="6e623ca5392f388ee7b77159a6fa568931cf655548b959af1376479251910982",
    replacements=(
        (
"""    if ((size_t)snprintf(buf, cap, "%s.dec", host_path) >= cap) return host_path;
""",
"""    if ((size_t)snprintf(buf, cap, "%s.dec", host_path) >= cap) return NULL;
""",
        ),
        (
"""    unsigned char h[0x90];
    FILE* f = fopen(host_path, "rb");
    size_t n = f ? fread(h, 1, sizeof h, f) : 0;
    if (f) fclose(f);
    if (n == sizeof h && be64(h + 0x88) == 0) {
        FILE* o = fopen(buf, "wb");
        if (o) {
            fclose(o);
            fprintf(stderr, "[edat] %s: empty (size 0 in its header) -- served as an empty file\\n", host_path);
            return buf;
        }
    }
    return host_path;
}
""",
"""    unsigned char h[0x90];
    FILE* f = fopen(host_path, "rb");
    size_t n = f ? fread(h, 1, sizeof h, f) : 0;
    if (f) fclose(f);
    if (n == sizeof h && be64(h + 0x88) == 0) {
        FILE* o = fopen(buf, "wb");
        if (o) {
            fclose(o);
            fprintf(stderr, "[edat] %s: empty (size 0 in its header) -- served as an empty file\\n", host_path);
            return buf;
        }
    }
    /* D23 (fail-closed): returning host_path here served the CIPHERTEXT as
     * the file. Contrast read its encrypted COALESCED_INT.BIN that way,
     * parsed noise as its config, allocated a garbage 589 MiB and exited on
     * its own OOM guard -- a black loading screen and a silent death. The
     * resolve now refuses (NULL) and the open path turns that into a clean
     * ENOENT the title handles with its own error path. PS3_EDAT=0 stays
     * the deliberate raw-read escape. */
    fprintf(stderr, "[edat] %s: cannot be decrypted -- refusing to serve ciphertext\\n", host_path);
    return NULL;
}
""",
        ),
    ),
)
PPU_FS_FAILCLOSED_FILE_OVERLAY = FileOverlay(
    path="runtime/ppu/ppu_fs.cpp",
    base_sha256="bf3a4e661efa70c6f11104cc10e457a7bfa51e5edc94564c83d4bbeb3a979949",
    patched_sha256="9ac929776f057328c41e51dfa265a04e3652e7d70f0f2a1c8a854dac69b66341",
    replacements=(
        (
"""    /* NPDRM: see the note in sys_fs.c -- an EDAT is decrypted once into a cache
     * file and that is opened in its place. */
    { char dec_path[1200];
      const char* use = edat_resolve(hpath, dec_path, sizeof dec_path);
      if (use != hpath) snprintf(hpath, sizeof hpath, "%s", use); }
""",
"""    /* NPDRM: see the note in sys_fs.c -- an EDAT is decrypted once into a cache
     * file and that is opened in its place. */
    { char dec_path[1200];
      const char* use = edat_resolve(hpath, dec_path, sizeof dec_path);
      if (!use) {
          /* D23: fail CLOSED on an EDAT with no key -- never serve ciphertext. */
          fprintf(stderr, "[fs] open REFUSED '%s' (EDAT cannot be decrypted; "
                  "enter the password (RAP) in the launcher)\\n", gpath);
          ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_ENOENT; return;
      }
      if (use != hpath) snprintf(hpath, sizeof hpath, "%s", use); }
""",
        ),
        (
"""     * cellFsOpen. One decryptor, reached from both doors. */
    { char dec_path[1200];
      const char* use = edat_resolve(hpath, dec_path, sizeof dec_path);
      if (use != hpath) snprintf(hpath, sizeof hpath, "%s", use); }
""",
"""     * cellFsOpen. One decryptor, reached from both doors. */
    { char dec_path[1200];
      const char* use = edat_resolve(hpath, dec_path, sizeof dec_path);
      if (!use) {
          fprintf(stderr, "[fs] SdataOpen REFUSED '%s' (EDAT cannot be decrypted)\\n", gpath);
          ctx->gpr[3] = (uint64_t)(int64_t)CELL_FS_ENOENT; return;
      }
      if (use != hpath) snprintf(hpath, sizeof hpath, "%s", use); }
""",
        ),
    ),
)
SYS_FS_FAILCLOSED_FILE_OVERLAY = FileOverlay(
    path="runtime/syscalls/sys_fs.c",
    base_sha256="494ccdded8a819be8cdadbc94c886bdfcd80e85136ac99db3521b4053dda9253",
    patched_sha256="fabd7fadb226bd2ecb400f8eb4e72ce46958e6321748864d12bface65545d70d",
    replacements=(
        (
"""    { char dec_path[1200];
      const char* use = edat_resolve(host_path, dec_path, sizeof dec_path);
      if (use != host_path) snprintf(host_path, sizeof host_path, "%s", use); }
""",
"""    { char dec_path[1200];
      const char* use = edat_resolve(host_path, dec_path, sizeof dec_path);
      if (!use) {
          /* D23: fail CLOSED on an EDAT with no key -- never serve ciphertext. */
          fprintf(stderr, "[sys_fs] open REFUSED '%s' (EDAT cannot be decrypted)\\n", host_path);
          return (int64_t)(int32_t)CELL_ENOENT;
      }
      if (use != host_path) snprintf(host_path, sizeof host_path, "%s", use); }
""",
        ),
    ),
)

# A separate group, applied after HLE_RUNTIME: _apply_file_overlays validates
# a whole group against the on-disk state before writing, so two overlays for
# one path (ppu_fs.cpp) cannot share a group even in sequence.
FAILCLOSED_FILE_OVERLAYS = (
    FileOverlay(
        "libs/video/cellGcmSys.c",
        base_sha256='e2d18cdbbae7684ee7e5ab40791b039230644581d8723bee641a4f31e3d78790',
        patched_sha256='4e55bbc3923db8e95d948cadb79070b11960724c66e8191440e4bcc541565741',
        replacements=(
            ('void ppu_gcm_pump(void)\n{', '/* D26: guest-handler deliveries (vblank/flip), read by the flip heartbeat\n * in cellGcmTickFlip -- "did the flip handler ever run" is the one fact the\n * Contrast stall could not answer from its logs. */\nstatic unsigned long long s_hb_vblank_deliv, s_hb_flip_deliv;\n\nvoid ppu_gcm_pump(void)\n{'),
            ('    if ((p & 1) && s_vblank_handler_opd && g_ps3_guest_caller) {\n        ydkj_restore_handler_opd(s_vblank_handler_opd, s_vblank_handler_code);\n        g_ps3_guest_caller(s_vblank_handler_opd, (uint64_t)s_vblank_count,\n                           0, 0, 0, 0, 0, 0, 0);\n    }\n    if (p & 2) {\n        /* Delivery waits for a guest thread to reach an HLE call or a timer\n         * sleep, so a newer flip may have been requested (status WAITING\n         * again) since this completion was marked. Marking DONE then would\n         * erase that request: the ticker only completes WAITING flips, so its\n         * handler would never run. inFAMOUS 2 writes its next FIFO put from\n         * the flip handler, and hung with get == put on exactly that. Leave\n         * the newer flip WAITING for the next tick. */\n        FLIP_LOCK();\n        if (s_flip_tick_seq == s_flip_req_seq)\n            s_flip_status = CELL_GCM_FLIP_STATUS_DONE;\n        FLIP_UNLOCK();\n        if (s_flip_handler_opd && g_ps3_guest_caller) {\n            ydkj_restore_handler_opd(s_flip_handler_opd, s_flip_handler_code);\n            g_ps3_guest_caller(s_flip_handler_opd, 1, 0, 0, 0, 0, 0, 0, 0);\n        }\n    }', '    if ((p & 1) && s_vblank_handler_opd && g_ps3_guest_caller) {\n        ydkj_restore_handler_opd(s_vblank_handler_opd, s_vblank_handler_code);\n        g_ps3_guest_caller(s_vblank_handler_opd, (uint64_t)s_vblank_count,\n                           0, 0, 0, 0, 0, 0, 0);\n        s_hb_vblank_deliv++;\n    }\n    if (p & 2) {\n        /* Delivery waits for a guest thread to reach an HLE call or a timer\n         * sleep, so a newer flip may have been requested (status WAITING\n         * again) since this completion was marked. Marking DONE then would\n         * erase that request: the ticker only completes WAITING flips, so its\n         * handler would never run. inFAMOUS 2 writes its next FIFO put from\n         * the flip handler, and hung with get == put on exactly that. Leave\n         * the newer flip WAITING for the next tick. */\n        FLIP_LOCK();\n        if (s_flip_tick_seq == s_flip_req_seq)\n            s_flip_status = CELL_GCM_FLIP_STATUS_DONE;\n        FLIP_UNLOCK();\n        if (s_flip_handler_opd && g_ps3_guest_caller) {\n            ydkj_restore_handler_opd(s_flip_handler_opd, s_flip_handler_code);\n            g_ps3_guest_caller(s_flip_handler_opd, 1, 0, 0, 0, 0, 0, 0, 0);\n        }\n        s_hb_flip_deliv++;\n    }'),
            ('    if (waiting) GCM_PENDING_SET(2);\n}', '    if (waiting) GCM_PENDING_SET(2);\n    /* D26 heartbeat: the flip chain\'s whole state every 2 s. A stall then\n     * names its own broken link -- the status and the request/completion\n     * seqs say whether a completion was ever claimed, the delivered counts\n     * say whether the guest handlers ran, and get/put/delivered say whether\n     * the FIFO walker is keeping up with what the title wrote. */\n    { static unsigned long long nxt;\n      const unsigned long long now = (unsigned long long)ps3_system_time_us();\n      if (now >= nxt) { nxt = now + 2000000ull;\n          fprintf(stderr, "[flip] hb status=%d tick=%u req=%u direct=%d prepared=%d "\n                          "delivered vb/flip=%llu/%llu fifo q/r/c=%u/%u/%u get=%08X put=%08X drained=%08X\\n",\n                  (int)s_flip_status, s_flip_tick_seq, s_flip_req_seq, (int)s_flip_direct_pending,\n                  s_prepared_id, s_hb_vblank_deliv, s_hb_flip_deliv,\n                  s_fifo_flips_queued, s_fifo_flips_reached, s_fifo_flips_completed,\n                  (unsigned)s_fifo_getoff, (unsigned)vm_read32(GCM_CONTROL_GUEST_ADDR + 0),\n                  (unsigned)g_gcm_fifo_drained_ea); } }\n}'),
            ('static unsigned long long s_hb_vblank_deliv, s_hb_flip_deliv;\n\nvoid ppu_gcm_pump(void)', "static unsigned long long s_hb_vblank_deliv, s_hb_flip_deliv;\n/* D27: the context the title flips through (cellGcmSetPrepareFlip's argument),\n * printed by the flip heartbeat so a stall names its own wait operands. */\nstatic u32 s_prepare_ctx_ea;\n\nvoid ppu_gcm_pump(void)"),
            ('        g_ps3_guest_caller(s_vblank_handler_opd, (uint64_t)s_vblank_count,\n                           0, 0, 0, 0, 0, 0, 0);\n        s_hb_vblank_deliv++;', "        /* D27: the vblank handler's argument. RPCS3 delivers 1 (RSXDisplayEngine\n         * post_vblank_event: set_args(1), lle_call) -- the same 1 its flip handler\n         * gets at completion, which this runtime already matched. The SDK typedef\n         * names the parameter head; this call passed the vblank *count*, so a\n         * handler dispatching on its argument saw 1 once and 2..n never again.\n         * Contrast's vblank handler runs the UE3 flip flow (SetFlipImmediate every\n         * second vblank) exactly once and then nothing, and the FlipPump spun on\n         * the control register for the rest. */\n        g_ps3_guest_caller(s_vblank_handler_opd, (uint64_t)1,\n                           0, 0, 0, 0, 0, 0, 0);\n        s_hb_vblank_deliv++;"),
            ('        if (s_user_handler_opd && g_ps3_guest_caller)\n            g_ps3_guest_caller(s_user_handler_opd, (uint64_t)cmd, 0, 0, 0, 0, 0, 0, 0);', '        /* D27: count/log user-handler deliveries so a stall can tell "the\n         * command never arrived" from "the handler ran and the title still\n         * waited". */\n        { static unsigned long ud;\n          if (s_user_handler_opd && (ud < 8 || (ud % 256) == 0))\n              fprintf(stderr, "[gcm-user] cmd=0x%08X delivered to handler (#%lu)\\n",\n                      cmd, ud);\n          ud++; }\n        if (s_user_handler_opd && g_ps3_guest_caller)\n            g_ps3_guest_caller(s_user_handler_opd, (uint64_t)cmd, 0, 0, 0, 0, 0, 0, 0);'),
            ('    g_gcm_handler_mask = m;\n    if (g_gcm_driver_info_ea)\n        vm_write32(g_gcm_driver_info_ea + 0x12C0, m);', '    g_gcm_handler_mask = m;\n    /* D27: g_gcm_driver_info_ea was never assigned (the comment above claims the\n     * runner sets it during bring-up; nothing does), so this write was skipped\n     * every time and the mask stayed 0 in guest memory -- every rsx_send_event\n     * then fell through `flags &= mask` and dropped its event. Latch the\n     * driver_info address sys_rsx.c publishes (VM_HLE_INJECT_BASE + 0x31000) and\n     * write unconditionally. */\n    if (!g_gcm_driver_info_ea)\n        g_gcm_driver_info_ea = ppu_hle_inject_base + 0x31000u;\n    vm_write32(g_gcm_driver_info_ea + 0x12C0, m);'),
            ('    { static int n = 0; if (n < 8 && ++n)\n        printf("[cellGcmSys] SetPrepareFlip(bufferId=%u) -> queued in the FIFO\\n", bufferId); }', '    /* D27: remember the context the title flipped through -- the flip heartbeat\n     * prints its begin/end/current next to the control register the flip flow\n     * polls. */\n    s_prepare_ctx_ea = (u32)(uintptr_t)ctx;\n    { static int n = 0; if (n < 8 && ++n)\n        printf("[cellGcmSys] SetPrepareFlip(bufferId=%u) -> queued in the FIFO\\n", bufferId); }'),
            ('                  (unsigned)g_gcm_fifo_drained_ea); } }', '                  (unsigned)g_gcm_fifo_drained_ea);\n          /* D27: the flip flow\'s wait operands -- the control register the title\n           * polls, the context it flipped through, the offset its\n           * AddressToOffset loop writes (the FlipPump dump held r3/r29 = the ctx\n           * base and converted it every ~320 us), and the four io-window words\n           * its dump held pointers into (0x400001AC..0x400001C4). */\n          fprintf(stderr, "[wait] ctrl put/get/ref=%08X/%08X/%08X ctx=%08X "\n                          "beg/end/cur=%08X/%08X/%08X a2o@E70000=%08X "\n                          "win1AC=%08X/%08X/%08X/%08X\\n",\n                  (unsigned)vm_read32(GCM_CONTROL_GUEST_ADDR + 0),\n                  (unsigned)vm_read32(GCM_CONTROL_GUEST_ADDR + 4),\n                  (unsigned)vm_read32(GCM_CONTROL_GUEST_ADDR + 8),\n                  (unsigned)s_prepare_ctx_ea,\n                  (unsigned)vm_read32(s_prepare_ctx_ea + 0),\n                  (unsigned)vm_read32(s_prepare_ctx_ea + 4),\n                  (unsigned)vm_read32(s_prepare_ctx_ea + 8),\n                  (unsigned)vm_read32(0x00E70000u),\n                  (unsigned)vm_read32(0x400001ACu), (unsigned)vm_read32(0x400001B4u),\n                  (unsigned)vm_read32(0x400001BCu), (unsigned)vm_read32(0x400001C4u)); } }'),
        ),
    ),
    FileOverlay(
        "runtime/ppu/ppu_hle.cpp",
        base_sha256='711014bc4728905e6ac6fcf195db42724783c99a564184e96fd41b5a326e0169',
        patched_sha256='cf95c8e08a66f1a5c294cfbce0a5b205d0bd5dfe4fcb9c06a1ae0191d248efbd',
        replacements=(
            ('    static int calls = -1;\n    if (calls < 0) { const char* e = getenv("PPU_WAITPROF"); calls = e && atoi(e) >= 2; }', '    /* D25: a thread parked inside a call that has not returned books no time\n     * above -- the profiler only counts on return -- so a stall makes its\n     * thread look absent from this table while it is in fact the whole story\n     * (the Contrast stall read exactly like "main left the game" until this).\n     * Name what every live thread is parked in right now. */\n    for (int idx = 0; idx < 64; idx++) {\n        unsigned wptid = 0, wpcia = 0; const char* wptn = nullptr;\n        if (!ppu_prof_snapshot(idx, &wptid, &wpcia, &wptn)) continue;\n        const char* wpin = wptid < PS3_HLE_INFLIGHT_MAX ? g_hle_inflight[wptid] : nullptr;\n        char wpscn[32]; const char* wpsp = nullptr;\n        if (!wpin && wptid < 64 && g_sc_inflight[wptid]) {\n            const char* n = wp_syscall_name(g_sc_inflight[wptid]);\n            if (n) wpsp = n;\n            else { snprintf(wpscn, sizeof wpscn, "syscall %u", g_sc_inflight[wptid]); wpsp = wpscn; }\n        }\n        if (!wpin && !wpsp) continue;\n        fprintf(stderr, "[waitprof] parked: tid %2u %-24.24s in %-28.28s guest PC %08X\\n",\n                wptid, wptn ? wptn : "?", wpin ? wpin : wpsp, wpcia);\n    }\n    static int calls = -1;\n    if (calls < 0) { const char* e = getenv("PPU_WAITPROF"); calls = e && atoi(e) >= 2; }'),
        ),
    ),
                            EDAT_FAILCLOSED_FILE_OVERLAY,
                            PPU_FS_FAILCLOSED_FILE_OVERLAY,
                            SYS_FS_FAILCLOSED_FILE_OVERLAY,
    FileOverlay(
        path='runtime/spu/spu_workload.c',
        base_sha256='995ae2c282f6dc71444470ba6fdd33ce07ddb6ddf5c946d704adef5b184226c9',
        patched_sha256='c14d1784b3cdefd0a6c81720f0b9bf8fab3e713586a4edc04b98387a1787b500',
        replacements=(
            ('    spu_taskset_mark(j->taskset_ea, j->taskid, 1);\n    j->ts_slot = -1; j->ticket = -1; j->pooled = 0; j->finished = 0; j->next = NULL;', '    spu_taskset_mark(j->taskset_ea, j->taskid, 1);\n    /* D24: deliver the dispatch signal. The kernel starts a task by setting\n     * its bit in the taskset signalled line; the HLE ran the entry directly and\n     * never set it, so a task whose first WAIT_SIGNAL is the start gate parked\n     * forever (Contrast boot: two tasks parked, the engine waited for an ack).\n     * A latch is safe: wait loops re-check their own predicate.\n     * SPURS_START_BIT=0 opts out. */\n    { const char* e = ps3_env_once("SPURS_START_BIT");\n      if (!e || e[0] != \'0\') spu_taskset_signal_task(j->taskset_ea, j->taskid); }'),
            ('        spu_taskset_signal_task(taskset_ea, (uint32_t)(k & 0xFFFFFFFFu) - 1u);\n        n++;\n    }\n    return n;\n}', '        spu_taskset_signal_task(taskset_ea, (uint32_t)(k & 0xFFFFFFFFu) - 1u);\n        n++;\n    }\n    return n;\n}\n\n/* Wake the task parked on wait_obj whatever its taskset (0 = any).\n * The LFQueue producer knows the queue EA but not the taskset EA; the\n * empty->non-empty notification addresses the consumer by its wait object. */\nint spu_taskset_signal_parked_obj_any(uint32_t wait_obj)\n{\n    int n = 0;\n    for (int i = 0; i < SPU_PARKED_MAX; i++) {\n        uint64_t k = s_parked[i];\n        if (!k) continue;\n        if (wait_obj && s_parked_obj[i] && s_parked_obj[i] != wait_obj) continue;\n        spu_taskset_signal_task((uint32_t)(k >> 32), (uint32_t)(k & 0xFFFFFFFFu) - 1u);\n        n++;\n    }\n    return n;\n}'),
        ),
    ),
    FileOverlay(
        path='runtime/syscalls/sys_ppu_thread.c',
        base_sha256='351f2607bd580a3962352f1aa3398dd41043d24b82f38fb95805efcb17d27ee4',
        patched_sha256='d893009c25b46c9523adf14d9171ec173b52754e539fa661720f4100b44ea311',
        replacements=(
            ('    { static int n=0; if(PS3_LOG_FIRST(n, 30)) fprintf(stderr,"[WAIT] ppu_thread_join(tid=%llu)\\n", (unsigned long long)tid); }', '    { static int n=0; if(PS3_LOG_FIRST(n, 30)) fprintf(stderr,"[WAIT] ppu_thread_join(tid=%llu) from tid=%llu\\n", (unsigned long long)tid, (unsigned long long)ctx->thread_id); }'),
        ),
    ),
    FileOverlay(
        path='libs/video/sys_rsx.c',
        base_sha256='5dc411a5420494b05e3108e3ebccb58b03ebeeebe5b4e8bb5af0c4f1835e8979',
        patched_sha256='701e515f0317daa7eca95969cd1194e82626ee92f51c22b91ba6ae34a653c18f',
        replacements=(
            ('    for (u32 o = 0; o < 0x1000u; o += 4)\n        vm_write32(RSX_DEVICE_EA + o, 0);\n\n    rsx_isr_queue_bringup();\n}', "    for (u32 o = 0; o < 0x1000u; o += 4)\n        vm_write32(RSX_DEVICE_EA + o, 0);\n\n    rsx_isr_queue_bringup();\n    /* D27: the zeroing above cleared the handler mask at driver_info+0x12C0 and\n     * cellGcmSys's gcm_update_handler_mask writes it only at handler-registration\n     * time -- and even that write was skipped until D27 (its driver_info EA was\n     * never assigned). Re-publish what gcm already knows so the title's handler\n     * registrations survive this bring-up: rsx_send_event filters every event\n     * through this mask, and 0 here silently drops the user command that posts\n     * the semaphore a UE3 flip path blocks on. */\n    { extern uint32_t g_gcm_handler_mask;\n      extern uint32_t g_gcm_driver_info_ea;\n      g_gcm_driver_info_ea = RSX_DRIVER_INFO_EA;\n      if (g_gcm_handler_mask)\n          vm_write32(RSX_DRIVER_INFO_EA + RSX_DI_HANDLERS, g_gcm_handler_mask); }\n}"),
        ),
    ),
)

# D28: a separate group again -- one overlay per path per group. The FIFO
# walker's counted payload skips bypass its FEAD check, so a flip marker
# counted as data disappears (Contrast run 5: the first frame's
# SetPrepareFlip marker sat in method payload; the flip never ran, the
# title polled in its FlipPump forever and main joined it). The pre-scan
# truncates a counted payload at an exact flip/prepare marker; the
# heartbeat dumps the raw stream tail, the fence queue and the walker's
# last decoded words; fence pushes/publishes log their first 32.
FAILCLOSED2_FILE_OVERLAYS = (
    FileOverlay(
        "libs/video/cellGcmSys.c",
        base_sha256='4e55bbc3923db8e95d948cadb79070b11960724c66e8191440e4bcc541565741',
        patched_sha256='946b31246e71f211c4fdde9a123da47d229d962d1db0456facb648cfa47fdd0b',
        replacements=(
            ('        if (type == 0 || type == 2) {          /* method (incrementing / NI) */\n            u32 count  = (w >> 18) & 0x7FF;\n            u32 method = w & 0x1FFCu;', '        if (type == 0 || type == 2) {          /* method (incrementing / NI) */\n            u32 count  = (w >> 18) & 0x7FF;\n            /* D28: never let a counted payload swallow a flip marker. The\n             * payload skips below bypass the FEAD check at the top of the\n             * loop, so a marker word counted as data disappears: Contrast\'s\n             * first frame\'s SetPrepareFlip marker sat in method payload and\n             * the flip it asked for never ran -- the title then polled in its\n             * FlipPump (A2O+ctrl+usleep) forever and main joined it. The scan\n             * is bounded by the 11-bit count field (<= 2047 words); only an\n             * exact flip/prepare marker with a valid buffer id counts as one.\n             * A lost flip is unrecoverable; a spurious one is the same\n             * compatibility wart as the request-time handler call. */\n            for (u32 i = 1; i <= count; i++) {\n                const u32 pw = vm_read32(ea + i * 4u);\n                if (((pw & 0xFFFFFF00u) == 0xFEAD0100u ||\n                     (pw & 0xFFFFFF00u) == 0xFEAD0200u) && (pw & 0xFFu) <= 7u) {\n                    { static unsigned long cap = 0;\n                      if (cap < 16) { cap++;\n                          fprintf(stderr, "[fifo] FEAD 0x%08X at io %08X sits in method 0x%04X count %u payload -- truncating the skip to it\\n",\n                                  pw, s_fifo_getoff + i * 4u, w & 0x1FFCu, (w >> 18) & 0x7FF); } }\n                    count = i - 1;\n                    break;\n                }\n            }\n            u32 method = w & 0x1FFCu;'),
            ('                  (unsigned)vm_read32(0x400001ACu), (unsigned)vm_read32(0x400001B4u),\n                  (unsigned)vm_read32(0x400001BCu), (unsigned)vm_read32(0x400001C4u)); } }', "                  (unsigned)vm_read32(0x400001ACu), (unsigned)vm_read32(0x400001B4u),\n                  (unsigned)vm_read32(0x400001BCu), (unsigned)vm_read32(0x400001C4u));\n          /* D28: the raw stream around the flip window and at the tail of what\n           * the title wrote, the fence queue, and the walker's last decoded\n           * words -- between them these say whether a marker was swallowed,\n           * whether a fence was pushed and published, and what the parser\n           * actually made of the tail. */\n          { void gcm_wait_dump_extras(void); gcm_wait_dump_extras(); } } }"),
            ('void cellGcm_ref_on_poll(void)\n{', '/* D28: called by the flip heartbeat. Everything it prints lives with the\n * fence machinery and the walker trace further down, so it is defined here\n * rather than beside cellGcmTickFlip. */\nvoid gcm_wait_dump_extras(void)\n{\n    const u32 put = vm_read32(GCM_CONTROL_GUEST_ADDR + 0);\n    const u32 win = 0x400001A0u;\n    fprintf(stderr, "[wait] win:");\n    for (u32 k = 0; k < 12; k++) fprintf(stderr, " %08X", (unsigned)vm_read32(win + k * 4u));\n    fprintf(stderr, "\\n[wait] tail:");\n    for (u32 k = 12; k >= 1; k--) {\n        const u32 off = (put >= k * 4u) ? put - k * 4u : 0;\n        fprintf(stderr, " %08X", (unsigned)vm_read32(0x40000000u + off)); }\n    fprintf(stderr, "\\n[wait] refq h/t=%u/%u pub=%lld ref=%08X\\n",\n            (unsigned)s_ref_qhead, (unsigned)s_ref_qtail,\n            (long long)g_gcm_ref_pub_count,\n            (unsigned)vm_read32(GCM_CONTROL_GUEST_ADDR + 8));\n    fprintf(stderr, "[wait] decoded:");\n    for (u32 t = 6; t >= 1; t--) {\n        u32 k = (s_tr_i + GCM_TRACE_N - t) % GCM_TRACE_N;\n        if (s_tr_w[k]) fprintf(stderr, " %08X@%08X", (unsigned)s_tr_w[k], (unsigned)s_tr_off[k]); }\n    fprintf(stderr, "\\n");\n}\n\nvoid cellGcm_ref_on_poll(void)\n{'),
            ('    { static int _d = -1; if (_d < 0) _d = getenv("GCM_REFLOG") ? 1 : 0;\n      if (_d) fprintf(stderr, "[refq] drained fence 0x%X at getoff=%08X\\n", v, getoff); }', '    { static int _d = -1; static unsigned long _n = 0;\n      if (_d < 0) _d = getenv("GCM_REFLOG") ? 1 : 0;\n      if (_d || _n < 32) { if (++_n <= 32 || _d)\n          fprintf(stderr, "[refq] drained fence 0x%X at getoff=%08X\\n", v, getoff); } }'),
            ('    { static int _rd = -1; if (_rd < 0) _rd = getenv("GCM_REFPUB") ? 1 : 0;\n      if (_rd) { static unsigned long _n = 0; if (++_n <= 24)\n        fprintf(stderr, "[refpub] t=%lluus #%lu wrote 0x%08X -> readback 0x%08X\\n", ps3_qpc_us(), _n,\n                s_ref_q[h % GCM_REF_QLEN], vm_read32(GCM_CONTROL_GUEST_ADDR + 8)); } }', '    { static int _rd = -1; static unsigned long _n = 0;\n      if (_rd < 0) _rd = getenv("GCM_REFPUB") ? 1 : 0;\n      if (_rd || _n < 32) { if (++_n <= 32 || _rd)\n        fprintf(stderr, "[refpub] #%lu wrote 0x%08X -> readback 0x%08X\\n", _n,\n                s_ref_q[h % GCM_REF_QLEN], vm_read32(GCM_CONTROL_GUEST_ADDR + 8)); } }'),
        ),
    ),
)

# D29: a separate group again -- one overlay per path per group. Orphan
# flip-marker recovery: a marker the FIFO walker consumed without
# decoding (a dropped region -- the D28 run's 0x1C4 packet) is found by
# the end-of-pass scan and the walker is rewound to it, so the flip it
# requests runs after all. The fence push dedups re-walked regions.
FAILCLOSED3_FILE_OVERLAYS = (
    FileOverlay(
        "libs/video/cellGcmSys.c",
        base_sha256='946b31246e71f211c4fdde9a123da47d229d962d1db0456facb648cfa47fdd0b',
        patched_sha256='41a98fc2c076a2fe539a77e0397026cac8937565056c129c22f29454546370b2',
        replacements=(
            ('            { static unsigned long long flips = 0; static int dbg = -1;\n              if (dbg < 0) dbg = getenv("GCM_FLIPCOUNT") ? 1 : 0;\n              ++flips;', '            { static unsigned long long flips = 0; static int dbg = -1;\n              if (dbg < 0) dbg = getenv("GCM_FLIPCOUNT") ? 1 : 0;\n              ++flips;\n              s_fea_seen[s_fea_seen_i++ & 31] = s_fifo_getoff;'),
            ('/* D28: called by the flip heartbeat.', '/* D29: flip markers the walker decoded, by io offset (ring). A marker behind\n * get that is not in here was passed over without being seen -- dropped, not\n * walked -- and the flip it requests will never come. */\nstatic u32 s_fea_seen[32], s_fea_seen_i;\n\n/* Orphan flip-marker recovery, run at the end of every drain pass. The D28\n * run\'s stream proved a marker can sit in well-formed command data the walker\n * consumed without decoding (Contrast: its first frame\'s SetPrepareFlip word\n * at io 0x1C4, in a packet the walker dropped -- flipword stayed 1, req\n * stayed 1, and the title polled for that flip for the rest of the run while\n * main sat in join(FlipPump)). Scan what has been consumed for exactly such\n * a marker and rewind the walker to it: re-walking from there decodes it as\n * the command it is, and re-runs what follows (method writes are idempotent;\n * the fence push is deduplicated). Markers at or ahead of get are left alone\n * -- the walker has not reached those and will decode them itself. */\nstatic void gcm_fea_orphan_check(void)\n{\n    const u32 put = vm_read32(GCM_CONTROL_GUEST_ADDR + 0);\n    if (!put) return;\n    const u32 lo = (put > 0x4000u) ? put - 0x4000u : 0;\n    for (u32 off = lo; off < put; off += 4) {\n        const u32 ea = gcm_io2ea(off);\n        if (!ea) continue;\n        const u32 w = vm_read32(ea);\n        if (((w & 0xFFFFFF00u) != 0xFEAD0100u &&\n             (w & 0xFFFFFF00u) != 0xFEAD0200u) || (w & 0xFFu) > 7u)\n            continue;\n        if (off >= s_fifo_getoff) break;    /* not consumed yet */\n        { int seen = 0;\n          for (u32 k = 0; k < 32; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }\n          if (seen) continue; }\n        fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X behind get=%08X -- rewinding the walker to it\\n",\n                w, off, (unsigned)s_fifo_getoff);\n        s_fifo_getoff = off;\n        return;\n    }\n}\n\n/* D28: called by the flip heartbeat.'),
            ('    AcquireSRWLockExclusive(&s_ref_pub_lock);                           /* ref */\n    gcm_ref_publish_one();\n    ReleaseSRWLockExclusive(&s_ref_pub_lock);\n}', '    /* D29: recover a flip marker the walker passed over (rewinds get). */\n    gcm_fea_orphan_check();\n    AcquireSRWLockExclusive(&s_ref_pub_lock);                           /* ref */\n    gcm_ref_publish_one();\n    ReleaseSRWLockExclusive(&s_ref_pub_lock);\n}'),
            ('    s_ref_q[t % GCM_REF_QLEN] = v;\n    s_ref_qtail = t + 1;', '    if (t != s_ref_qhead && s_ref_q[(t - 1) % GCM_REF_QLEN] == v) return;  /* D29 dedup */\n    s_ref_q[t % GCM_REF_QLEN] = v;\n    s_ref_qtail = t + 1;'),
            ('    for (u32 t = 6; t >= 1; t--) {', '    for (u32 t = 32; t >= 1; t--) {'),
        ),
    ),
)
# D30: the frame fence lands where the title polls it. D22 moved the GCM
# label window up 0x10000 (cellGcmSys.c derives every accessor from
# GCM_LABEL_GUEST_BASE), but rsx_commands.c's NV4097 back-end releases still
# wrote VM_HLE_INJECT_BASE + off. Contrast polls label 0xFF at
# GetLabelAddress's answer (0x20010FF0) for its frame fence; the release
# counter landed at 0x20000FF0 and the title waited on the label forever --
# black screen with fences, flips and the user command all healthy. Also the
# D29 orphan-recovery off-by-4 (it recorded getoff, already past the marker,
# so every decoded marker looked orphaned and the drain pinned at it: 5400
# re-decodes in one run), and a user command dropped for a queue that did not
# exist yet.
FAILCLOSED4_FILE_OVERLAYS = (
    FileOverlay(
        "libs/video/cellGcmSys.c",
        base_sha256='41a98fc2c076a2fe539a77e0397026cac8937565056c129c22f29454546370b2',
        patched_sha256='fd48d500877ecc08ffb0d2f1f186e0516cc3316a6d83ff0d1916c75fd0c83b54',
        replacements=(
            ('              s_fea_seen[s_fea_seen_i++ & 31] = s_fifo_getoff;', "              s_fea_seen[s_fea_seen_i++ & 31] = s_fifo_getoff - 4u;  /* the marker's offset: getoff is already past it */"),
            ('#define GCM_LABEL_GUEST_BASE  (VM_HLE_INJECT_BASE + 0x10000u)\n#define GCM_LABEL_STRIDE      0x10u', "#define GCM_LABEL_GUEST_BASE  (VM_HLE_INJECT_BASE + 0x10000u)\n#define GCM_LABEL_STRIDE      0x10u\n/* D30: THE label-window EA for a semaphore offset -- every label write must\n * land through this. D22 moved the window up 0x10000 and cellGcmSys's\n * accessors followed, but rsx_commands.c's back-end releases still wrote\n * VM_HLE_INJECT_BASE + off. Contrast asks GetLabelAddress(0xFF) = 0x20010FF0\n * and polls it for its frame fence; the release counter (1,2,3..) landed at\n * 0x20000FF0 instead and the title waited on the label for the rest of the\n * run -- black screen with the whole flip flow healthy. */\nu32 gcm_label_guest_ea(u32 sem_off) { return GCM_LABEL_GUEST_BASE + (sem_off & 0x00FFFFFFu); }"),
            ('        { int seen = 0;\n          for (u32 k = 0; k < 32; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }\n          if (seen) continue; }\n        fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X behind get=%08X -- rewinding the walker to it\\n",', '        { int seen = 0;\n          for (u32 k = 0; k < 32; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }\n          if (seen) continue; }\n        /* D30: cap rewinds per offset. A rewind starts the walker at the\n         * marker, which the decode loop always recognizes -- so the same\n         * offset orphaning twice means something unforeseen is re-skipping\n         * it, and an endless rewind would pin the drain at the marker (the\n         * D29 off-by-4 did exactly that: 5400 re-decodes and no progress).\n         * Try three times, then give up loudly. */\n        { static u32 last_off = 0xFFFFFFFFu; static u32 tries = 0;\n          if (off != last_off) { last_off = off; tries = 0; }\n          if (++tries > 3) {\n              if (tries == 4)\n                  fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X keeps being skipped -- giving up on it\\n", w, off);\n              continue;\n          } }\n        fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X behind get=%08X -- rewinding the walker to it\\n",'),
        ),
    ),
    FileOverlay(
        "libs/video/rsx_commands.c",
        base_sha256='7e69e033c5392b0f5e42c890fb3a08f2dd35da03be0e47aa8e68a33f6be3e1bc',
        patched_sha256='9962b46737b21a8fa14edb57affacc7731e690265ba221861fa54c2ca15a8501',
        replacements=(
            ('    { static u32 s_sem_off = 0, s_sem_ctx = 0;\n      if (method == 0x01A4) {', '    /* D30: the label window moved up 0x10000 in D22 (cellGcmSys.c derives\n     * every accessor from GCM_LABEL_GUEST_BASE); these writes still used the\n     * raw inject base and landed 64 KB below the address cellGcmGetLabelAddress\n     * hands the title to poll. */\n    extern u32 gcm_label_guest_ea(u32 sem_off);\n    { static u32 s_sem_off = 0, s_sem_ctx = 0;\n      if (method == 0x01A4) {'),
            ('        vm_write32(VM_HLE_INJECT_BASE + (s_sem_off & 0x00FFFFFFu), val);', '        vm_write32(gcm_label_guest_ea(s_sem_off), val);'),
            ('VM_HLE_INJECT_BASE+(s_sem_off&0xFFFFFF), val, data); }', 'gcm_label_guest_ea(s_sem_off), val, data); }'),
            ('      if (method == 0x1D74) {\n        extern void vm_write32(uint32_t a, uint32_t v);\n        vm_write32(VM_HLE_INJECT_BASE + (s_sem_off & 0x00FFFFFFu), data);\n        return 0;\n      } }', '      if (method == 0x1D74) {\n        extern void vm_write32(uint32_t a, uint32_t v);\n        vm_write32(gcm_label_guest_ea(s_sem_off), data);\n        return 0;\n      } }'),
        ),
    ),
    FileOverlay(
        "libs/video/sys_rsx.c",
        base_sha256='701e515f0317daa7eca95969cd1194e82626ee92f51c22b91ba6ae34a653c18f',
        patched_sha256='86bdbfc18e05d612d48b834eca35dc0adda526c31340a14335013838a1a72947',
        replacements=(
            ('void rsx_raise_user_cmd(uint32_t arg)\n{\n    { static unsigned long n = 0;', 'static void rsx_isr_queue_bringup(void);   /* below */\nvoid rsx_raise_user_cmd(uint32_t arg)\n{\n    /* D30: bring the queue up on demand. A user command that fired before\n     * the queue existed was dropped ("[usercmd] ... qid=0" in the D28 run),\n     * taking with it the event that posts the semaphore a flip path blocks\n     * on. */\n    rsx_isr_queue_bringup();\n    { static unsigned long n = 0;'),
        ),
    ),
)

FAILCLOSED5_FILE_OVERLAYS = (
    FileOverlay(
        'libs/spurs/cellSpurs.c',
        base_sha256='5d0d9bf1772d45a06ef8c3d723ef29d0ff89e0a1a47082a217a037bb9aea566b',
        patched_sha256='249b31c349d74bcc5f03f11cf5c974ec12596b3f13dcd6743a7f5e247a644fc7',
        replacements=(
        ('    const u32 slot = (u32)(push % w3);\n    memcpy(vm_base + buf + (size_t)slot * sz,\n           vm_base + (u32)data_ea, (size_t)sz);\n\n    const u32 v = (u32)((push + 1) % (2 * w3));\n    vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);\n    vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;',
         "    const u32 slot = (u32)(push % w3);\n    /* D32: these stores must honour the lock-line contract (spu_coherency.h).\n     * The consumer's GETLLAR/PUTLLC pop loop holds a reservation on the queue\n     * line, and a raw PPU store to a reserved line can land inside PUTLLC's\n     * compare/commit window, where the consumer's own commit silently REVERTS\n     * it -- the job then sits invisible in a ring whose push index never\n     * advanced. Taking the lock-line lock and notifying closes that window and\n     * raises SPU_EVENT_LR on the reserving consumer, exactly as the PPU store\n     * paths (ppu_memory.h/ppu_loader.cpp) do. */\n    extern void spu_lockline_lock(void);\n    extern void spu_lockline_unlock(void);\n    extern void spu_coh_notify_write(uint32_t);\n    spu_lockline_lock();\n    memcpy(vm_base + buf + (size_t)slot * sz,\n           vm_base + (u32)data_ea, (size_t)sz);\n\n    const u32 v = (u32)((push + 1) % (2 * w3));\n    vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);\n    vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;\n    spu_coh_notify_write(q);\n    spu_coh_notify_write(buf + slot * sz);\n    spu_lockline_unlock();"),
        ('    if (used == 0) {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        if (w) { static int _w = 0; if (PS3_LOG_FIRST(_w, 8))\n            fprintf(stderr, "[cellSpurs] LFQueuePush woke %d parked consumer(s) "\n                    "of q=0x%08X (empty->non-empty)\\n", w, q); }\n    }\n    return CELL_OK;',
         '    if (used == 0) {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        /* D32: always log this. The empty->non-empty wake fires once per drain\n         * cycle and is the only link between the PPU producer and the SPU\n         * consumer; if this line is missing from a log the consumer never\n         * learned about the job. */\n        fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X empty->non-empty: %s\\n",\n                q, w ? "woke the parked consumer(s)"\n                     : "no parked consumer -- latched for the next WAIT_SIGNAL");\n    }\n    return CELL_OK;'),
        ('            if (++waits % 500 == 0) {\n                static int _n = 0;\n                if (_n < 24) { _n++;',
         '            if (++waits % 500 == 0) {\n                static int _n = 0;\n                /* D32: keep reporting past the first 24 lines (~24 s) -- a load\n                 * screen outlives that easily and the stall went dark exactly\n                 * when it got interesting. Every ~5 s from then on. */\n                if (_n < 24 || (waits % 2500u) == 0) { if (_n < 24) _n++;'),
        ),
    ),
    FileOverlay(
        'runtime/spu/spu_workload.c',
        base_sha256='c14d1784b3cdefd0a6c81720f0b9bf8fab3e713586a4edc04b98387a1787b500',
        patched_sha256='5f4ac66bbc433132693eaf80d8f766f4d2f2717b37ad4c418ef98298c6f5a651',
        replacements=(
        ('void spu_taskset_parked_add(uint32_t taskset_ea, uint32_t taskId, uint32_t wait_obj)\n{\n    uint64_t key = ((uint64_t)taskset_ea << 32) | (uint64_t)(taskId + 1);\n    spu_round_note(key);',
         "/* D32: a queue notification (LFQueuePush's empty->non-empty wake) addresses\n * its consumer by WAIT OBJECT -- the producer knows the queue EA but no\n * taskset EA -- so the taskset-keyed latch below cannot hold it. Same\n * lost-wakeup window the Set path closes with spu_taskset_latch_wake: the\n * consumer can be between the handler's latch check and its parked\n * registration when the push lands, finds no parked table entry to signal,\n * and sleeps through the notification with the job sitting in the ring.\n * Latch by object; the park path consumes it after registering, so no\n * ordering of push and park loses the wake. */\n#define SPU_WAKE_OBJ_LATCH_MAX 16\nstatic volatile uint32_t s_wake_obj_latch[SPU_WAKE_OBJ_LATCH_MAX];   /* wait obj, 0 = free */\n\nstatic void spu_taskset_latch_wake_obj(uint32_t wait_obj)\n{\n    if (!wait_obj) return;\n    for (int i = 0; i < SPU_WAKE_OBJ_LATCH_MAX; i++)\n        if (s_wake_obj_latch[i] == wait_obj) return;          /* already latched */\n    for (int i = 0; i < SPU_WAKE_OBJ_LATCH_MAX; i++)\n        if (s_wake_obj_latch[i] == 0) { s_wake_obj_latch[i] = wait_obj; return; }\n}\n\nstatic int spu_taskset_consume_wake_obj(uint32_t wait_obj)\n{\n    if (!wait_obj) return 0;\n    for (int i = 0; i < SPU_WAKE_OBJ_LATCH_MAX; i++)\n        if (s_wake_obj_latch[i] == wait_obj) { s_wake_obj_latch[i] = 0; return 1; }\n    return 0;\n}\n\nvoid spu_taskset_parked_add(uint32_t taskset_ea, uint32_t taskId, uint32_t wait_obj)\n{\n    uint64_t key = ((uint64_t)taskset_ea << 32) | (uint64_t)(taskId + 1);\n    spu_round_note(key);"),
        ('            s_parked_obj[i] = wait_obj;\n            __atomic_fetch_add(&s_parked_count, 1, __ATOMIC_RELAXED);\n            return;',
         "            s_parked_obj[i] = wait_obj;\n            __atomic_fetch_add(&s_parked_count, 1, __ATOMIC_RELAXED);\n            /* D32: consume the object-keyed wake latch AFTER the registration\n             * is visible -- a push that landed before it found nobody to\n             * signal and latched instead; anything landing after sees the\n             * parked entry and signals directly. Either way the task's signal\n             * bit is set before the handler calls wait_signal, which consumes\n             * it and returns without sleeping. */\n            if (wait_obj && spu_taskset_consume_wake_obj(wait_obj))\n                spu_taskset_signal_task(taskset_ea, taskId);\n            return;"),
        ('        spu_taskset_signal_task((uint32_t)(k >> 32), (uint32_t)(k & 0xFFFFFFFFu) - 1u);\n        n++;\n    }\n    return n;\n}',
         "        spu_taskset_signal_task((uint32_t)(k >> 32), (uint32_t)(k & 0xFFFFFFFFu) - 1u);\n        n++;\n    }\n    /* D32: nobody is parked on this object yet -- latch the notification so\n     * the consumer's park consumes it instead of sleeping through it. */\n    if (!n && wait_obj) spu_taskset_latch_wake_obj(wait_obj);\n    return n;\n}"),
        ('        if (!SleepConditionVariableSRW(&s_sig_cv, &s_sig_lock, 1000, 0)) {\n            static int _n = 0;\n            if (++secs && _n < 16) { _n++;',
         '        if (!SleepConditionVariableSRW(&s_sig_cv, &s_sig_lock, 1000, 0)) {\n            static int _n = 0;\n            /* D32: keep reporting past the first 16 lines -- 16 s is nothing\n             * during a load screen and the stall went dark after it. */\n            if (++secs && (_n < 16 || (secs % 15u) == 0)) { if (_n < 16) _n++;'),
        ('        if (pthread_cond_timedwait(&s_sig_cv, &s_sig_lock, &ts) != 0) {\n            static int _n = 0;\n            if (++secs && _n < 16) { _n++;',
         '        if (pthread_cond_timedwait(&s_sig_cv, &s_sig_lock, &ts) != 0) {\n            static int _n = 0;\n            /* D32: keep reporting past the first 16 lines -- 16 s is nothing\n             * during a load screen and the stall went dark after it. */\n            if (++secs && (_n < 16 || (secs % 15u) == 0)) { if (_n < 16) _n++;'),
        ),
    ),
)

FAILCLOSED6_FILE_OVERLAYS = (
    FileOverlay(
        'runtime/spu/spu_workload.c',
        base_sha256='5f4ac66bbc433132693eaf80d8f766f4d2f2717b37ad4c418ef98298c6f5a651',
        patched_sha256='39e1803275405d4a7a5fe9395184c7fe3b6803e41380c17e2990370b19fcd159',
        replacements=(
        ('static int spu_taskset_consume_wake_obj(uint32_t wait_obj)\n{\n    if (!wait_obj) return 0;\n    for (int i = 0; i < SPU_WAKE_OBJ_LATCH_MAX; i++)\n        if (s_wake_obj_latch[i] == wait_obj) { s_wake_obj_latch[i] = 0; return 1; }\n    return 0;\n}',
         "static int spu_taskset_consume_wake_obj(uint32_t wait_obj)\n{\n    if (!wait_obj) return 0;\n    for (int i = 0; i < SPU_WAKE_OBJ_LATCH_MAX; i++)\n        if (s_wake_obj_latch[i] == wait_obj) { s_wake_obj_latch[i] = 0; return 1; }\n    return 0;\n}\n\n/* D33: queue -> reader binding. The empty->non-empty wake must reach the task\n * that reads the ring, and the parked-table lookup can only see a task that is\n * parked RIGHT NOW -- run #8's single LFQueuePush logged no wake although the\n * reader was demonstrably inside WAIT_SIGNAL (whether the entry was unlisted\n * or the capture lost the line is undecidable from that log). So the delivery\n * gets a second, unconditional address: cellSpursLFQueueAttachLv2EventQueue\n * names the queue, CreateTask names the reader whose arg[0] is that queue, and\n * the push can set the task's signal bit in the guest taskset -- which is the\n * wait's own predicate (spurs_bitset_test), broadcast to the sleeper by the\n * signalled-line coherence hook. No park/run ordering can lose it: a task\n * that has not parked yet sees the bit at its first park, a parked task is\n * broadcast at once, and a task mid-round re-enters WAIT_SIGNAL and returns\n * immediately. Signals coalesce in the bit and the reader drains the whole\n * ring per wake, so duplicates are free. */\n#define SPU_QBIND_MAX 16\nstatic volatile uint32_t s_qbind_attached[SPU_QBIND_MAX];   /* queues the PPU attached */\nstatic volatile uint32_t s_qbind_q[SPU_QBIND_MAX];          /* bound queue EA, 0 = free */\nstatic volatile uint32_t s_qbind_ts[SPU_QBIND_MAX];\nstatic volatile uint32_t s_qbind_tid[SPU_QBIND_MAX];\n\nvoid spu_workload_note_attached_queue(uint32_t queue_ea)\n{\n    if (!queue_ea) return;\n    for (int i = 0; i < SPU_QBIND_MAX; i++)\n        if (s_qbind_attached[i] == queue_ea) return;\n    for (int i = 0; i < SPU_QBIND_MAX; i++)\n        if (s_qbind_attached[i] == 0) { s_qbind_attached[i] = queue_ea; return; }\n}\n\n/* Bind the reader of a queue, at task creation, from the task's arg[0].\n * Only binds when arg[0] is a queue the PPU attached -- any other task family\n * keeps no binding and the parked-table wake stays the primary path. */\nvoid spu_workload_bind_queue_consumer(uint32_t arg0, uint32_t taskset_ea, uint32_t taskId)\n{\n    if (!arg0 || !taskset_ea) return;\n    int known = 0;\n    for (int i = 0; i < SPU_QBIND_MAX; i++)\n        if (s_qbind_attached[i] == arg0) { known = 1; break; }\n    if (!known) return;\n    for (int i = 0; i < SPU_QBIND_MAX; i++) {\n        if (s_qbind_q[i] == arg0 && s_qbind_ts[i] == taskset_ea && s_qbind_tid[i] == taskId) return;\n        if (s_qbind_q[i] == 0) {\n            s_qbind_ts[i] = taskset_ea; s_qbind_tid[i] = taskId; s_qbind_q[i] = arg0;\n            return;\n        }\n    }\n}\n\n/* Signal the bound reader(s) of `queue_ea` through the guest signal bit.\n * Returns how many tasks were signalled (0 = no binding). */\nint spu_workload_signal_queue_consumers(uint32_t queue_ea)\n{\n    int n = 0;\n    if (!queue_ea) return 0;\n    for (int i = 0; i < SPU_QBIND_MAX; i++)\n        if (s_qbind_q[i] == queue_ea) {\n            spu_taskset_signal_task(s_qbind_ts[i], s_qbind_tid[i]);\n            n++;\n        }\n    return n;\n}"),
        ),
    ),
    FileOverlay(
        'libs/spurs/cellSpurs.c',
        base_sha256='249b31c349d74bcc5f03f11cf5c974ec12596b3f13dcd6743a7f5e247a644fc7',
        patched_sha256='eee91108b7ad2b8dd16e208abf15f64e0687541233b9e19931e5b28f30f8541e',
        replacements=(
        ('s32 cellSpursLFQueueAttachLv2EventQueue(u64 queue_ea)\n{\n    static int _n = 0;\n    if (PS3_LOG_FIRST(_n, 8)) printf("[cellSpurs] LFQueueAttachLv2EventQueue(q=0x%08X)\\n", (u32)queue_ea);\n    return CELL_OK;\n}',
         's32 cellSpursLFQueueAttachLv2EventQueue(u64 queue_ea)\n{\n    static int _n = 0;\n    if (PS3_LOG_FIRST(_n, 8)) printf("[cellSpurs] LFQueueAttachLv2EventQueue(q=0x%08X)\\n", (u32)queue_ea);\n    /* D33: remember the attached queue -- a later CreateTask whose arg[0] is\n     * this EA binds the ring\'s reader (spu_workload.c qbind), giving the\n     * empty->non-empty push wake an unconditional address. */\n    extern void spu_workload_note_attached_queue(uint32_t);\n    spu_workload_note_attached_queue((u32)queue_ea);\n    return CELL_OK;\n}'),
        ('                    spu_workload_dispatch_task(host_elf, (uint32_t)sz,\n                                               (uint32_t)(uintptr_t)context, taskset_ea, i);',
         '                    /* D33: bind this task as the reader of arg[0] when that is\n                     * an attached LFQueue -- the empty->non-empty push wake\n                     * addresses the reader through this binding. */\n                    { extern void spu_workload_bind_queue_consumer(uint32_t, uint32_t, uint32_t);\n                      spu_workload_bind_queue_consumer(vm_read32((uint32_t)(uintptr_t)argument_ea),\n                                                       taskset_ea, i); }\n                    spu_workload_dispatch_task(host_elf, (uint32_t)sz,\n                                               (uint32_t)(uintptr_t)context, taskset_ea, i);'),
        ('    if (used == 0) {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        /* D32: always log this. The empty->non-empty wake fires once per drain\n         * cycle and is the only link between the PPU producer and the SPU\n         * consumer; if this line is missing from a log the consumer never\n         * learned about the job. */\n        fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X empty->non-empty: %s\\n",\n                q, w ? "woke the parked consumer(s)"\n                     : "no parked consumer -- latched for the next WAIT_SIGNAL");\n    }\n    return CELL_OK;',
         '    if (used == 0) {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        extern int spu_workload_signal_queue_consumers(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        int b = spu_workload_signal_queue_consumers(q);\n        /* D32: always log this. The empty->non-empty wake fires once per drain\n         * cycle and is the only link between the PPU producer and the SPU\n         * consumer; if this line is missing from a log the consumer never\n         * learned about the job. D33: also signal the bound reader through the\n         * guest signal bit -- run #8\'s push logged no parked wake although the\n         * reader sat in WAIT_SIGNAL, and the bit is the wait\'s own predicate,\n         * so this delivery cannot be lost to park/run timing. */\n        fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X empty->non-empty wake: "\n                "parked=%d bound=%d%s\\n", q, w, b,\n                (w || b) ? "" : " (latched for the next WAIT_SIGNAL)");\n    }\n    return CELL_OK;'),
        ),
    ),
)


FAILCLOSED7_FILE_OVERLAYS = (
    FileOverlay(
        'libs/spurs/cellSpurs.c',
        base_sha256='eee91108b7ad2b8dd16e208abf15f64e0687541233b9e19931e5b28f30f8541e',
        patched_sha256='fe868494068908311ea8e1404d89a52f2746e1155564ae263288cb448fb6e678',
        replacements=(
        (r'''    spu_lockline_lock();
    memcpy(vm_base + buf + (size_t)slot * sz,
           vm_base + (u32)data_ea, (size_t)sz);

    const u32 v = (u32)((push + 1) % (2 * w3));
    vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);
    vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;
    spu_coh_notify_write(q);
    spu_coh_notify_write(buf + slot * sz);
    spu_lockline_unlock();''',
         r'''    spu_lockline_lock();
    memcpy(vm_base + buf + (size_t)slot * sz,
           vm_base + (u32)data_ea, (size_t)sz);

    const u32 v = (u32)((push + 1) % (2 * w3));
    vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);
    vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;
    /* D34: work-presence bytes in the consumer's +0x20..+0x2F shift register.
     * The title's own reader advances that register one byte per dequeue
     * (shlqbyi <group>,1 at 0x12A0C) and admits a pop only when its front
     * byte is nonzero (m_bs[0] != 0) -- the ring math alone is not the gate.
     * Run #9: one element pushed, the reader woken twice (parked/bound), and
     * W0 never moved: the element's presence byte was never planted. The
     * element sits `used` slots behind the front, so plant there too; the
     * consumer's per-dequeue shift walks it forward to the front. */
    const u8 grp0 = vm_base[q + 0x20];
    vm_base[q + 0x20] = 1;
    vm_base[q + 0x20 + (used & 15u)] = 1;
    /* D34: deliver the received-event words the task reads at object+0x30
     * ("its received event bits", whose slot 0 is +0x30): bits=0x0001, the
     * one event the attach registers (1<<0), into every slot of +0x30..+0x4F
     * -- the ponytail convention that fills all slots rather than guessing
     * which one the guest picked. */
    for (int ei = 0; ei < 16; ei++) {
        vm_base[q + 0x30 + 2 * ei]     = 0;
        vm_base[q + 0x30 + 2 * ei + 1] = 1;
    }
    spu_coh_notify_write(q);
    spu_coh_notify_write(buf + slot * sz);
    spu_lockline_unlock();'''),
        (r'''               q, slot, push, (push + 1) % (2 * w3), pop, used, w3, sz,
               isBlocking);''',
         r'''               q, slot, push, (push + 1) % (2 * w3), pop, used, w3, sz,
               isBlocking);
    /* D34: report the presence byte placement and the front byte as we found
     * it -- the reader's own shift-register state lives there, and this line
     * is what the next log is read against. */
    {
        static int n2 = 0;
        if (PS3_LOG_FIRST(n2, 16))
            fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X presence "
                    "+%02X=1 front_before=%02X ev=0x0001 x16\n",
                    q, used & 15u, (unsigned)grp0);
    }'''),
        ),
    ),
)

FAILCLOSED8_FILE_OVERLAYS = (
    FileOverlay(
        'libs/spurs/cellSpurs.c',
        base_sha256='fe868494068908311ea8e1404d89a52f2746e1155564ae263288cb448fb6e678',
        patched_sha256='e8245ca74f3e4cba4e2601bd890a0dde6b541f432cf6f772ba74909274f33e78',
        replacements=(
        ('    /* W3 at +0x0C is the ring modulus the consumer reduces indices by: the\n     * empty test is (W1-W0) mod 2*W3 and the buffer slot is index mod W3\n     * (derived at 0x12914..0x129B8). Leaving it zero degenerated both and made\n     * the queue look permanently empty no matter what a producer wrote. */\n    vm_write32(q + 0x0C, depth);\n    vm_write32(q + 0x10, size);',
         "    /* D36: the line layout between +0x0C and +0x2F depends on the queue\n     * family, and direction is the discriminator the SDK reader itself uses:\n     * the Contrast task's consumer (image 8f29450d, fn 0x9B38 -- disassembled\n     * end to end for D35) branches on the m_direction word at +0x24\n     * (ceqi == 3 -> the ANY2ANY hint path) and reads the counters in the\n     * pop1/push1 line and m_depth at +0x14. For ANY2ANY the SDK state is the\n     * CellSyncLFQueue one (cellSpurs.h: using CellSpursLFQueue =\n     * CellSyncLFQueue), initialised exactly like syncLFQueueInitialize's\n     * ANY2ANY arm (RPCS3 cellSync.cpp:752): m_bs[0..3] = -1 over the zeroed\n     * line, m_direction = 3, init = 1. For the other directions keep the old\n     * W3 ring modulus at +0x0C and the zeroed +0x20..+0x2F the W0/W1/W3\n     * reader family (LS 0x12914..0x129B8) owns as its shift register. */\n    if (direction == 3) {\n        vm_write32(q + 0x20, 0xFFFFFFFFu);   /* m_bs[4] = -1 */\n        vm_write32(q + 0x24, 3u);            /* m_direction = ANY2ANY */\n        vm_write32(q + 0x2C, 1u);            /* init: constructed */\n    } else {\n        vm_write32(q + 0x0C, depth);         /* W3 ring modulus */\n    }\n    vm_write32(q + 0x10, size);"),
        ('    /* Raw big-endian reads: the index words and modulus are the SPU task\'s\n     * protocol fields, read here exactly as the consumer decodes them. */\n    #define LFQ_R32(a) ((u32)vm_base[(a)] << 24 | (u32)vm_base[(a)+1] << 16 \\\n                       | (u32)vm_base[(a)+2] << 8 | (u32)vm_base[(a)+3])\n    s32 w0 = (s32)LFQ_R32(q + 0x00);\n    s32 w1 = (s32)LFQ_R32(q + 0x04);\n    s32 w3 = (s32)LFQ_R32(q + 0x0C);\n    u32 sz  = LFQ_R32(q + 0x10);\n    u32 buf = LFQ_R32(q + 0x1C);   /* low word of the BE u64 at +0x18 */\n    #undef LFQ_R32\n\n    if (w3 <= 0 || !sz || !buf) {\n        static int bad_n = 0;\n        if (PS3_LOG_FIRST(bad_n, 16))\n            printf("[cellSpurs] LFQueuePush INVALID q=0x%08X data=0x%08X "\n                   "w3=%d size=%u buffer=0x%08X\\n",\n                   q, (u32)data_ea, w3, sz, buf);\n        return CELL_SPURS_TASK_ERROR_INVAL;\n    }\n\n    /* One\'s-complement tolerance (see the comment above). */\n    const s32 pop  = (w0 < 0) ? ~w0 : w0;\n    const s32 push = (w1 < 0) ? ~w1 : w1;\n    const s32 used = (((push - pop) % (2 * w3)) + 2 * w3) % (2 * w3);\n\n    if (used >= w3) {\n        static int full_n = 0;\n        if (PS3_LOG_FIRST(full_n, 16))\n            printf("[cellSpurs] LFQueuePush FULL q=0x%08X push=%d pop=%d "\n                   "used=%d depth=%d blocking=%u\\n",\n                   q, push, pop, used, w3, isBlocking);\n        return CELL_SPURS_TASK_ERROR_AGAIN;\n    }\n\n    const u32 slot = (u32)(push % w3);',
         '    /* D36: the consumer\'s real protocol, read from its own code. The D35\n     * dump disassembled the Contrast task\'s queue reader end to end (image\n     * 8f29450d, fn 0x9B38..0x9F78): GETLLAR the 128-byte line, branch on the\n     * m_direction word at +0x24 (3 = ANY2ANY), then\n     *   empty  = (push1.m_h8 (+0x0E) - pop1.m_h3 (+0x04)) mod 2*m_depth == 0\n     *   slot   = pos >= m_depth ? pos - m_depth : pos\n     *   commit = PUTLLC the line with the pop counter advanced (its +1 lands\n     *            at pop1.m_h4 (+0x06), the claim side), retry on conflict,\n     * and on empty it registers itself in the +0x30 push2/m_hs1 pack and\n     * calls the task-API WAIT with wobj = queue|5. The W0/W1/W3 words this\n     * body used to maintain (+0x00/+0x04/+0x0C) belong to the OTHER queue\n     * family (_cellSpursQueueInitialize\'s CellSpursQueue ring): writing the\n     * push index at +0x04 landed on pop1.m_h3/m_h4 while the reader\'s own\n     * push counter (+0x0E) never moved -- run #10 pushed an element, woke the\n     * task twice, and the reader still saw an empty queue. */\n    #define LFQ_R32(a) ((u32)vm_base[(a)] << 24 | (u32)vm_base[(a)+1] << 16 \\\n                       | (u32)vm_base[(a)+2] << 8 | (u32)vm_base[(a)+3])\n    #define LFQ_R16(a) ((u16)(((u32)vm_base[(a)] << 8) | (u32)vm_base[(a)+1]))\n    u32 sz    = LFQ_R32(q + 0x10);   /* m_size */\n    u32 depth = LFQ_R32(q + 0x14);   /* m_depth */\n    u32 buf   = LFQ_R32(q + 0x1C);   /* low word of the BE u64 at +0x18 */\n    u32 dir   = LFQ_R32(q + 0x24);   /* m_direction */\n\n    s32 push, pop;\n    if (dir == 3) {\n        /* CellSyncLFQueue ANY2ANY counters (the reader\'s fields). */\n        push = (s32)LFQ_R16(q + 0x0E);           /* push1.m_h8: push claim */\n        s32 p3 = (s32)(s16)LFQ_R16(q + 0x04);    /* pop1.m_h3: reader pop */\n        s32 p4 = (s32)(s16)LFQ_R16(q + 0x06);    /* pop1.m_h4: its commit */\n        s32 p1 = (s32)(s16)LFQ_R16(q + 0x00);    /* pop1.m_h1 */\n        pop = p3;\n        if (p4 < pop) pop = p4;\n        if (p1 < pop) pop = p1;\n    } else {\n        /* W0/W1/W3 ring (the CellSpursQueue family reader). One\'s-complement\n         * tolerance: the SPU side may transiently store ~index while its\n         * lock-line update is in flight. */\n        s32 w0 = (s32)LFQ_R32(q + 0x00);\n        s32 w1 = (s32)LFQ_R32(q + 0x04);\n        s32 w3 = (s32)LFQ_R32(q + 0x0C);\n        depth = (u32)(w3 > 0 ? w3 : (s32)depth);\n        pop  = (w0 < 0) ? ~w0 : w0;\n        push = (w1 < 0) ? ~w1 : w1;\n    }\n    #undef LFQ_R32\n    #undef LFQ_R16\n    if (!depth || !sz || !buf) {\n        static int bad_n = 0;\n        if (PS3_LOG_FIRST(bad_n, 16))\n            printf("[cellSpurs] LFQueuePush INVALID q=0x%08X data=0x%08X "\n                   "dir=%u depth=%u size=%u buffer=0x%08X\\n",\n                   q, (u32)data_ea, dir, depth, sz, buf);\n        return CELL_SPURS_TASK_ERROR_INVAL;\n    }\n\n    const s32 used = (((push - pop) % (2 * depth)) + 2 * depth) % (2 * depth);\n\n    if (used >= (s32)depth) {\n        static int full_n = 0;\n        if (PS3_LOG_FIRST(full_n, 16))\n            printf("[cellSpurs] LFQueuePush FULL q=0x%08X push=%d pop=%d "\n                   "used=%d depth=%u blocking=%u\\n",\n                   q, push, pop, used, depth, isBlocking);\n        return CELL_SPURS_TASK_ERROR_AGAIN;\n    }\n\n    /* cellSyncLFQueuePushBody\'s slot formula (RPCS3 cellSync.cpp:1164). */\n    const u32 slot = (u32)(push >= (s32)depth ? push - (s32)depth : push);'),
        ("    const u32 v = (u32)((push + 1) % (2 * w3));\n    vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);\n    vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;\n    /* D34: work-presence bytes in the consumer's +0x20..+0x2F shift register.",
         "    const u32 v = (u32)((push + 1) % (2 * depth));\n    if (dir == 3) {\n        /* Publish the push: push1.m_h8 is the claim the reader's empty test\n         * subtracts from, push1.m_h5 the completed count (a single producer\n         * completes in order, so they advance together -- the two-step claim/\n         * publish of CompletePushPointer collapses). */\n        vm_base[q + 0x0E] = (u8)(v >> 8); vm_base[q + 0x0F] = (u8)v;\n        vm_base[q + 0x08] = (u8)(v >> 8); vm_base[q + 0x09] = (u8)v;\n    } else {\n        vm_base[q + 4] = (u8)(v >> 24); vm_base[q + 5] = (u8)(v >> 16);\n        vm_base[q + 6] = (u8)(v >> 8);  vm_base[q + 7] = (u8)v;\n    }\n    /* D34: work-presence bytes in the consumer's +0x20..+0x2F shift register."),
        ('    const u8 grp0 = vm_base[q + 0x20];\n    vm_base[q + 0x20] = 1;\n    vm_base[q + 0x20 + (used & 15u)] = 1;',
         "    const u8 grp0 = vm_base[q + 0x20];\n    if (dir != 3) {\n        /* D36: on the CellSyncLFQueue line +0x20 is m_bs[4] and +0x24 is the\n         * direction the reader branches on; +0x30..+0x4F is its push2/m_hs1\n         * wait-hint pack. The presence/events writes below belong to the\n         * W0/W1/W3 reader's shift-register convention only -- they clobbered\n         * the ANY2ANY state every push. */\n        vm_base[q + 0x20] = 1;\n        vm_base[q + 0x20 + (used & 15u)] = 1;\n    }"),
        ('    for (int ei = 0; ei < 16; ei++) {\n        vm_base[q + 0x30 + 2 * ei]     = 0;\n        vm_base[q + 0x30 + 2 * ei + 1] = 1;\n    }',
         '    if (dir != 3) {\n        for (int ei = 0; ei < 16; ei++) {\n            vm_base[q + 0x30 + 2 * ei]     = 0;\n            vm_base[q + 0x30 + 2 * ei + 1] = 1;\n        }\n    }'),
        ('        printf("[cellSpurs] LFQueuePush q=0x%08X slot=%u push %d->%d pop=%d "\n               "used=%d depth=%d size=%u blocking=%u\\n",\n               q, slot, push, (push + 1) % (2 * w3), pop, used, w3, sz,\n               isBlocking);',
         '        printf("[cellSpurs] LFQueuePush q=0x%08X slot=%u push %d->%d pop=%d "\n               "used=%d depth=%u dir=%u size=%u blocking=%u\\n",\n               q, slot, push, (push + 1) % (2 * depth), pop, used, depth, dir, sz,\n               isBlocking);'),
        ),
    ),
)

FAILCLOSED10_FILE_OVERLAYS = (
    FileOverlay(
        'libs/spurs/cellSpurs.c',
        base_sha256='e5a3d2f43a83097fcfa45d73ada7e4573bb48fcc9a898f5d3b59a69535340d93',
        patched_sha256='07cb70cfd9195697dcc93451716b772a9339718d2cb21b932c7a5af12a582e58',
        replacements=(
        ('        push = (s32)LFQ_R16(q + 0x0E);           /* push1.m_h8: push claim */\n        pop  = (s32)(s16)LFQ_R16(q + 0x04);      /* pop1.m_h3: reader claim */',
         '        push = (s32)LFQ_R16(q + 0x0E);           /* push1.m_h8: push reserve */\n'
         '        /* D39: the watermark is pop1.m_h1 (+0x00) -- the pop-COMPLETE, the\n'
         '         * same field RPCS3\'s TryPush reads (cellSync.cpp:913:\n'
         '         * "used = m_h8 - m_h1, 2*m_depth") and the same field the MotorStorm\n'
         '         * PC port documents as "h1 pop-complete" and reads in its push\n'
         '         * full test.  m_h3 (+0x04) is the pop-waiter 5-bit pack (the reader\'s\n'
         '         * hint block bumps its field A, mod 30), m_h4 (+0x06) the reader\'s\n'
         '         * claim/reserve -- neither is a consumption watermark: the D37 view\n'
         '         * (used = h8 - h3) let the producer push 29 while the reader had\n'
         '         * claimed 16 of 16 window slots and stalled (the S2 probe). */\n'
         '        pop  = (s32)(s16)LFQ_R16(q + 0x00);      /* pop1.m_h1: pop-complete */'),
        ),
    ),
)

FAILCLOSED9_FILE_OVERLAYS = (
    FileOverlay(
        'libs/spurs/cellSpurs.c',
        base_sha256='e8245ca74f3e4cba4e2601bd890a0dde6b541f432cf6f772ba74909274f33e78',
        patched_sha256='e5a3d2f43a83097fcfa45d73ada7e4573bb48fcc9a898f5d3b59a69535340d93',
        replacements=(
        ('    if (direction == 3) {\n        vm_write32(q + 0x20, 0xFFFFFFFFu);   /* m_bs[4] = -1 */\n        vm_write32(q + 0x24, 3u);            /* m_direction = ANY2ANY */\n        vm_write32(q + 0x2C, 1u);            /* init: constructed */\n    } else {',
         "    if (direction == 3) {\n        vm_write32(q + 0x20, 0xFFFFFFFFu);   /* m_bs[4] = -1 */\n        vm_write32(q + 0x24, 3u);            /* m_direction = ANY2ANY */\n        vm_write32(q + 0x28, 0xFFFFFFFFu);   /* m_v1 = -1 */\n        vm_write32(q + 0x2C, 1u);            /* init: constructed */\n        /* syncLFQueueInitialize's ANY2ANY arm also seeds both 5-bit hint\n         * packs to 0xFFFF (RPCS3 cellSync.cpp:747) and tags the buffer EA\n         * with bit 0 (line 741) -- the element math masks it off\n         * (cellSync.cpp:1162: m_buffer.addr() & ~1ull). */\n        vm_write32(q + 0x30, 0xFFFF0000u);   /* push2.pack = 0xffff */\n        vm_write32(q + 0x50, 0xFFFF0000u);   /* pop2.pack  = 0xffff */\n    } else {"),
        ('    vm_write64(q + 0x18, (u64)(uint32_t)buffer_ea);   /* bcptr<void,u64> */',
         '    vm_write64(q + 0x18, (direction == 3)\n                        ? ((u64)(uint32_t)buffer_ea | 1ull)   /* ANY2ANY tag */\n                        : (u64)(uint32_t)buffer_ea);          /* bcptr<void,u64> */'),
        ("    s32 push, pop;\n    if (dir == 3) {\n        /* CellSyncLFQueue ANY2ANY counters (the reader's fields). */\n        push = (s32)LFQ_R16(q + 0x0E);           /* push1.m_h8: push claim */\n        s32 p3 = (s32)(s16)LFQ_R16(q + 0x04);    /* pop1.m_h3: reader pop */\n        s32 p4 = (s32)(s16)LFQ_R16(q + 0x06);    /* pop1.m_h4: its commit */\n        s32 p1 = (s32)(s16)LFQ_R16(q + 0x00);    /* pop1.m_h1 */\n        pop = p3;\n        if (p4 < pop) pop = p4;\n        if (p1 < pop) pop = p1;\n    } else {",
         '    s32 push, pop;\n    if (dir == 3) {\n        /* CellSyncLFQueue ANY2ANY counters (the reader\'s fn 0x9B38).\n         * D37: the watermark is pop1.m_h3 -- the SAME counter the reader\'s\n         * own empty test subtracts from (its (m_h3 - m_h8) mod 2*depth, the\n         * claim pointer it returns in *out and advances per dequeue).  The\n         * D36 min(m_h1, m_h3, m_h4) watermark deadlocked: run-3\'s log shows\n         * the reader had claimed all 30 descriptors (claim = 30, empty view\n         * satisfied) while the stale side fields read 1, so used hit 29 of\n         * 16 and the producer asserted in edgezlib_inflate_queue.cpp:425.\n         * Any watermark other than the reader\'s own claim counter lets the\n         * two sides disagree about what "consumed" means. */\n        push = (s32)LFQ_R16(q + 0x0E);           /* push1.m_h8: push claim */\n        pop  = (s32)(s16)LFQ_R16(q + 0x04);      /* pop1.m_h3: reader claim */\n    } else {'),
        ('    if (used >= (s32)depth) {\n        static int full_n = 0;\n        if (PS3_LOG_FIRST(full_n, 16))\n            printf("[cellSpurs] LFQueuePush FULL q=0x%08X push=%d pop=%d "\n                   "used=%d depth=%u blocking=%u\\n",\n                   q, push, pop, used, depth, isBlocking);\n        return CELL_SPURS_TASK_ERROR_AGAIN;\n    }',
         '    if (used >= (s32)depth) {\n        static int full_n = 0;\n        if (PS3_LOG_FIRST(full_n, 16))\n            printf("[cellSpurs] LFQueuePush FULL q=0x%08X push=%d pop=%d "\n                   "used=%d depth=%u blocking=%u\\n",\n                   q, push, pop, used, depth, isBlocking);\n        if (!isBlocking) return CELL_SPURS_TASK_ERROR_AGAIN;\n        /* D37: a blocking push waits for the reader to drain -- it must not\n         * hand the title CELL_SYNC_ERROR_AGAIN (the game\'s\n         * edgezlib_inflate_queue asserts (0 == ret) on any non-OK).  The\n         * wait mirrors cellSyncLFQueuePushBody\'s own retry loop\n         * (RPCS3 cellSync.cpp:1131) but sleeps instead of spinning. */\n        {\n            static int wait_n = 0;\n            if (PS3_LOG_FIRST(wait_n, 8))\n                fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X full, "\n                        "blocking wait (push=%d pop=%d used=%d depth=%u)\\n",\n                        q, push, pop, used, depth);\n        }\n        usleep(200);\n        goto lfq_retry;\n    }'),
        ('    u32 sz    = LFQ_R32(q + 0x10);   /* m_size */',
         'lfq_retry: ;\n    u32 sz    = LFQ_R32(q + 0x10);   /* m_size */'),
        ('    u32 buf   = LFQ_R32(q + 0x1C);   /* low word of the BE u64 at +0x18 */',
         '    u32 buf   = LFQ_R32(q + 0x1C) & ~1u;   /* m_buffer; bit 0 = ANY2ANY tag */'),
        ('#include <stdint.h>',
         '#include <stdint.h>\n#include <unistd.h>   /* usleep -- the D37 blocking-push wait */'),
        ('    static int n = 0;\n    if (PS3_LOG_FIRST(n, 16))\n        printf("[cellSpurs] LFQueuePush q=0x%08X slot=%u push %d->%d pop=%d "',
         '    /* D37: dump the raw line halfwords so the next run settles every field\n     * role (claim/complete/bitmask/pack) at a glance. */\n    {\n        static int dn = 0;\n        if (PS3_LOG_FIRST(dn, 40))\n            fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X line "\n                    "%02X%02X %02X%02X %02X%02X %02X%02X | %02X%02X %02X%02X "\n                    "%02X%02X %02X%02X | p30=%02X%02X p50=%02X%02X\\n",\n                    q,\n                    vm_base[q + 0x00], vm_base[q + 0x01], vm_base[q + 0x02],\n                    vm_base[q + 0x03], vm_base[q + 0x04], vm_base[q + 0x05],\n                    vm_base[q + 0x06], vm_base[q + 0x07], vm_base[q + 0x08],\n                    vm_base[q + 0x09], vm_base[q + 0x0A], vm_base[q + 0x0B],\n                    vm_base[q + 0x0C], vm_base[q + 0x0D], vm_base[q + 0x0E],\n                    vm_base[q + 0x0F], vm_base[q + 0x30], vm_base[q + 0x31],\n                    vm_base[q + 0x50], vm_base[q + 0x51]);\n    }\n    static int n = 0;\n    if (PS3_LOG_FIRST(n, 16))\n        printf("[cellSpurs] LFQueuePush q=0x%08X slot=%u push %d->%d pop=%d "'),
        ),
    ),
)


FAILCLOSED11_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/cellGcmSys.c",
        base_sha256="fd48d500877ecc08ffb0d2f1f186e0516cc3316a6d83ff0d1916c75fd0c83b54",
        patched_sha256="0bfd7eeaf0ba794b2bd4fd60fe815d575b52e3dd66be028d278798eadbdea79b",
        replacements=(
            ('static void gcm_fea_orphan_check(void)',
             "/* D40: forward declaration -- the orphan path below performs a lost\n * marker's flip and reaches the flip state defined further down. */\nstatic volatile u32 s_pos_flip_io;\nstatic void gcm_fea_orphan_check(void)"),
            ('        { int seen = 0;\n          for (u32 k = 0; k < 32; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }\n          if (seen) continue; }\n        /* D30: cap rewinds per offset. A rewind starts the walker at the\n         * marker, which the decode loop always recognizes -- so the same\n         * offset orphaning twice means something unforeseen is re-skipping\n         * it, and an endless rewind would pin the drain at the marker (the\n         * D29 off-by-4 did exactly that: 5400 re-decodes and no progress).\n         * Try three times, then give up loudly. */\n        { static u32 last_off = 0xFFFFFFFFu; static u32 tries = 0;\n          if (off != last_off) { last_off = off; tries = 0; }\n          if (++tries > 3) {\n              if (tries == 4)\n                  fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X keeps being skipped -- giving up on it\\n", w, off);\n              continue;\n          } }\n        fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X behind get=%08X -- rewinding the walker to it\\n",\n                w, off, (unsigned)s_fifo_getoff);\n        s_fifo_getoff = off;\n        return;\n    }\n}',
             '        { int seen = 0;\n          for (u32 k = 0; k < 32; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }\n          if (seen) continue; }\n        /* D40: per-offset rewind budget with a permanent give-up list and an\n         * out-of-band flip.  The D30 cap reset whenever a DIFFERENT offset\n         * orphaned, so two alternating markers (Contrast boot: 0x1C4 the\n         * first frame\'s prepare-flip and 0x32C) ping-ponged the walker for\n         * the whole 480 s boot budget and the drain never moved on.  Each\n         * offset now gets two rewinds total, however interleaved; after that\n         * it is abandoned for good -- and because D29 proved the flip such a\n         * marker requests is otherwise lost forever (the title polled it\n         * while main sat in join(FlipPump)), the marker\'s flip action is\n         * performed here, exactly as the FEAD decode case performs it. */\n        { static u32 dead[32]; static u32 tri_off[32]; static u8 tri_cnt[32];\n          int state = 0;   /* 0 = may rewind, 1 = already dead, 2 = dying now */\n          u32 free_slot = 32;\n          for (u32 k = 0; k < 32; k++) {\n              if (dead[k] == off + 1u) { state = 1; break; }\n              if (tri_off[k] == off + 1u) {\n                  if (++tri_cnt[k] >= 2) { dead[k] = off + 1u; state = 2; }\n                  break;\n              }\n              if (tri_off[k] == 0 && free_slot == 32) free_slot = k;\n          }\n          if (state == 1) continue;\n          if (state == 0 && free_slot < 32) {\n              tri_off[free_slot] = off + 1u; tri_cnt[free_slot] = 1;\n          }\n          if (state == 2) {\n              fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X keeps being skipped -- performing its flip out-of-band\\n", w, off);\n              s_fea_seen[s_fea_seen_i++ & 31] = off;\n              s_pos_flip_io = 0xFFFFFFFFu;   /* GCM_NO_POS_FLIP: #define sits below */\n              s_current_display_buffer_id = w & 7u;\n              s_flip_pending = 1;\n              s_flip_request_count++;\n              if ((w & 0xFFFFFF00u) == GCM_FLIP_MARKER) {\n                  if (s_fifo_flips_reached != s_fifo_flips_queued) s_fifo_flips_reached++;\n              } else {\n                  FLIP_LOCK();\n                  s_flip_status = CELL_GCM_FLIP_STATUS_WAITING;\n                  s_flip_req_seq++;\n                  s_flip_direct_pending = 1;\n                  FLIP_UNLOCK();\n                  s_prepared_id = (int)(w & 7u);\n              }\n              continue;\n          }\n        }\n        fprintf(stderr, "[fifo] orphan FEAD 0x%08X at io %08X behind get=%08X -- rewinding the walker to it\\n",\n                w, off, (unsigned)s_fifo_getoff);\n        s_fifo_getoff = off;\n        return;\n    }\n}\n'),
        ),
    ),
)


FAILCLOSED12_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/cellGcmSys.c",
        base_sha256="0bfd7eeaf0ba794b2bd4fd60fe815d575b52e3dd66be028d278798eadbdea79b",
        patched_sha256="8b90ee9b3fe80bf318424cf1982a511e6631aba7948f56e659b617a642a4aa14",
        replacements=(
            ('    if (address < 0x100000u) {\n        printf("[cellGcmSys] AddressToOffset REFUSED: ea 0x%08X is not a mappable "\n               "address (page 0)\\n", address);\n        vm_write32(off_ea, 0);\n        return CELL_GCM_ERROR_INVALID_VALUE;\n    }',
             '    if (address < 0x100000u) {\n        /* D41: capped log.  Contrast spins a GCM retry loop on a NULL-based\n         * buffer EA (0x660 / 0x798 / 0x00000000 -- a base its setup never\n         * filled) and printed this 1.89M times per boot; the stderr I/O alone\n         * starved the rest of the emulator (run-to-run: 0 frames vs 34.9 fps\n         * behind the same spam).  The refusal itself is correct and unchanged\n         * -- only the repetition is capped. */\n        { static int _n = 0; if (PS3_LOG_FIRST(_n, 8))\n            printf("[cellGcmSys] AddressToOffset REFUSED: ea 0x%08X is not a mappable "\n                   "address (page 0)\\n", address); }\n        vm_write32(off_ea, 0);\n        return CELL_GCM_ERROR_INVALID_VALUE;\n    }'),
        ),
    ),
)


FAILCLOSED13_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/spurs/cellSpurs.c",
        base_sha256="07cb70cfd9195697dcc93451716b772a9339718d2cb21b932c7a5af12a582e58",
        patched_sha256="a0d99ea727b083450182c3f58c5af5c88eaa28d031c4af0b1c6d58801ff18b4e",
        replacements=(
            (
'    if (used == 0) {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        extern int spu_workload_signal_queue_consumers(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        int b = spu_workload_signal_queue_consumers(q);\n        /* D32: always log this. The empty->non-empty wake fires once per drain\n         * cycle and is the only link between the PPU producer and the SPU\n         * consumer; if this line is missing from a log the consumer never\n         * learned about the job. D33: also signal the bound reader through the\n         * guest signal bit -- run #8\'s push logged no parked wake although the\n         * reader sat in WAIT_SIGNAL, and the bit is the wait\'s own predicate,\n         * so this delivery cannot be lost to park/run timing. */\n        fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X empty->non-empty wake: "\n                "parked=%d bound=%d%s\\n", q, w, b,\n                (w || b) ? "" : " (latched for the next WAIT_SIGNAL)");\n    }\n',
'    /* D24/D45: notify the SPU consumer parked on this queue -- on EVERY push,\n     * not only on the empty->non-empty transition. On real firmware the attach\n     * registers this notification and a push delivers it; without it the\n     * descriptor sits in the ring while the consumer sleeps in WAIT_SIGNAL\n     * (the Contrast boot stall).\n     *\n     * D45 (run 51396024983 -- the released build, so this is a live bug and not\n     * the older install): the boot still crawled. Its census reads\n     * `ebusy=492|stallflag=111` with `[flip] hb ... delivered vb/flip=29283/313`\n     * at the tail: 29283 vblanks is ~480 s at the emulated 61 Hz, and 313\n     * flips over that span is ~0.65 frames/s -- the game rendered one early\n     * window (the gate\'s `fps=35.2`) and then starved. The `used == 0` gate is\n     * the reason. The title\'s task loop calls POLL (SPURS taskset syscall 3)\n     * before it waits, and this runtime answers every non-WAIT_SIGNAL syscall\n     * with "success, nothing pending" (spu_channels.c: "YIELD(1)/POLL(3)/\n     * RECV_WKL_FLAG(4): report success and resume"), so the reader parks after\n     * a single pass. A push that lands while the ring still holds an element\n     * then saw used != 0, notified nobody, and left its descriptor queued: the\n     * producer\'s next push had no consumer awake to take it. (`ebusy=492` in\n     * that census is NOT this queue -- the string is sys_event.c\'s\n     * `[evt] port_send ... FULL -> EBUSY`, an LV2 event queue -- so this fix\n     * rests on the field analysis below, not on that count.\n     *\n     * Why the gate cannot be trusted for this title: both Contrast queues are\n     * created dir=3, ANY2ANY -- the device logs show\n     * `_LFQueueInitialize(owner=0x01081501 q=0x403AED00 ... depth=16 dir=3)` and\n     * the same for q=0x4052AA00 depth=12. For dir==3 the push publishes its\n     * counters at +0x08/+0x0E (the D36 branch) and never writes +0x00/+0x04,\n     * while `used` is computed from W0=+0x00 and W1=+0x04. For exactly these\n     * queues `used` therefore is not the ring\'s occupancy: the gate can drop a\n     * notification for a push that did leave work behind, and removing the gate\n     * drops that dependency instead of guessing a substitute field. Both halves of the notification are idempotent\n     * -- signal_parked_obj_any() wakes whoever is parked on the queue EA and\n     * otherwise latches exactly one bit for the next park (SPURS signals are\n     * latched, not queued), and signal_queue_consumers() sets the bound\n     * reader\'s own `signalled` bit -- so pushing per notify cannot deliver the\n     * same job twice; the consumer still drains the ring with its own\n     * GETLLAR/PUTLLC loop. The log is capped: FAILCLOSED12 learned that\n     * uncapped per-event stderr starves the boot. */\n    {\n        extern int spu_taskset_signal_parked_obj_any(uint32_t);\n        extern int spu_workload_signal_queue_consumers(uint32_t);\n        int w = spu_taskset_signal_parked_obj_any(q);\n        int b = spu_workload_signal_queue_consumers(q);\n        /* D32 kept: this line is the only evidence the producer->consumer link\n         * fired; if it is missing from a log the consumer never learned. */\n        static int wake_n = 0;\n        if (PS3_LOG_FIRST(wake_n, 40))\n            fprintf(stderr, "[cellSpurs] LFQueuePush q=0x%08X push wake: "\n                    "used=%d parked=%d bound=%d%s\\n", q, used, w, b,\n                    (w || b) ? "" : " (latched for the next WAIT_SIGNAL)");\n    }\n',
            ),
        ),
    ),
)


# ---------------------------------------------------------------------------
# FAILCLOSED14 / D48: Contrast (UE3) dies at boot on its own OOM print.
# The device log of build 728b04f shows sys_memory_allocate asked for 0x50000000
# (1280 MB, UE3 FMallocBinned SIZE_VIRTUALMEMORY) and refused -> ShutdownTaskset +
# sys_process_exit. The guest cannot fit that reservation in the low 2 GB, so an
# oversized request now gets its own address-space window (0x80000000..0xD0000000,
# below the thread stacks) backed by the flat VM's demand-commit pages. Ordinary
# allocations keep the existing pools untouched. Evidence + reasoning: DECISIONS.md
# D48; every literal below is the verified pair (gcc -fsyntax-only clean).
# ---------------------------------------------------------------------------

FAILCLOSED14_FILE_OVERLAYS = (
    FileOverlay(
        path="runtime/syscalls/sys_memory.c",
        base_sha256="787dfccff4340b42480fa78cedf9b72d5c3956b993ce27c3ec183dcbe826a082",
        patched_sha256="62a0b4d6339108db9d3e70fb6abbef2a740cc080202914d7b5d7e7b7c8396eac",
        replacements=(
            ('static uint32_t sys_mem_overflow_end(void)\n{\n    static uint32_t s_ovf_end = 0;\n    if (!s_ovf_end) { const char* e = getenv("SYS_MEM_OVERFLOW_END");\n                      s_ovf_end = e ? (uint32_t)strtoul(e, 0, 16) : SYS_MEM_OVERFLOW_END; }\n    return s_ovf_end;\n}\n',
'static uint32_t sys_mem_overflow_end(void)\n{\n    static uint32_t s_ovf_end = 0;\n    if (!s_ovf_end) { const char* e = getenv("SYS_MEM_OVERFLOW_END");\n                      s_ovf_end = e ? (uint32_t)strtoul(e, 0, 16) : SYS_MEM_OVERFLOW_END; }\n    return s_ovf_end;\n}\n\n/* D48: a request that fits NEITHER pool above is not a normal allocation -- it\n * is a title reserving address space for its own allocator, and refusing it is\n * fatal. Contrast (UE3\'s FMallocBinned, SIZE_VIRTUALMEMORY) asks for exactly\n * 1280 MB, and the device log of build 728b04f (last_run_err-10.txt:314-316 with\n * last_run_out-10.txt:109) ends the game over it:\n *\n *   [sys_memory] primary window exhausted at 0x4E640000 -- continuing in\n *                0x70000000..0x80000000\n *   [sys_memory] allocate(size=0x50000000) -> ENOMEM: window exhausted\n *   [sys_memory] allocate(size=0x50010000) -> ENOMEM: window exhausted\n *   OOM 1342177200 1310719.875000 1279.999878      <- printed by the GAME\n *   [cellSpurs] ShutdownTaskset() / JoinTaskset() / ... sys_process_exit(code=0)\n *\n * 0x50000000 cannot be served below 0x80000000: with the loaded image, RSX at\n * 0x20000000, the raw-SPU window at 0x30000000, the pools at 0x40000000 and\n * 0x70000000 and sys_vm in between, no 1.25 GB hole exists there. So oversized\n * requests get their own window, 0x80000000..0xD0000000, ending below the guest\n * thread stacks (the same log has sp=0xD001AF10). The signed-compare caveat that\n * keeps ORDINARY allocations under 0x80000000 still applies to everything the\n * normal pools can serve -- only an allocation that would otherwise die lands up\n * here, and UE3 uses this range as a base plus offsets, not as a signed pointer.\n *\n * It is address space, not memory: POSIX vm_commit() is an mprotect over the\n * flat 4 GB VM (runtime/memory/vm.h) and pages arrive on first touch through\n * ppu_loader.cpp\'s demand-commit handler, so the host does not pay 1.25 GB up\n * front. SYS_MEM_RESERVE_END moves the ceiling for an A/B run. */\n#define SYS_MEM_RESERVE_BASE 0x80000000u\n#define SYS_MEM_RESERVE_END  0xD0000000u\n\nstatic uint32_t sys_mem_reserve_end(void)\n{\n    static uint32_t s_rsv_end = 0;\n    if (!s_rsv_end) { const char* e = getenv("SYS_MEM_RESERVE_END");\n                      s_rsv_end = e ? (uint32_t)strtoul(e, 0, 16) : SYS_MEM_RESERVE_END; }\n    if (s_rsv_end <= SYS_MEM_RESERVE_BASE) s_rsv_end = SYS_MEM_RESERVE_END;   /* never inverted */\n    return s_rsv_end;\n}\n\n/* Bump pointer for the reservation window; kept separate so an oversized\n * reservation can never eat the ordinary pool a title still needs. */\nstatic uint32_t g_sys_mem_reserve_ptr = 0;\n',
            ),
            ('    return (addr >= SYS_MEM_ALLOC_BASE && addr < SYS_MEM_ALLOC_END) ||\n           (addr >= SYS_MEM_OVERFLOW_BASE && addr < sys_mem_overflow_end());',
'    return (addr >= SYS_MEM_ALLOC_BASE && addr < SYS_MEM_ALLOC_END) ||\n           (addr >= SYS_MEM_OVERFLOW_BASE && addr < sys_mem_overflow_end()) ||\n           (addr >= SYS_MEM_RESERVE_BASE && addr < sys_mem_reserve_end());',
            ),
            ('    if (g_sys_mem_bump_ptr + size > (g_sys_mem_bump_ptr >= SYS_MEM_OVERFLOW_BASE\n                                     ? sys_mem_overflow_end() : SYS_MEM_ALLOC_END)) {\n        bump_unlock();\n        fprintf(stderr, "[sys_memory] allocate(size=0x%X) -> ENOMEM: window exhausted (bump 0x%08X)\\n",\n                size, g_sys_mem_bump_ptr);\n        return (int64_t)(int32_t)CELL_ENOMEM;\n    }\n',
'    if (g_sys_mem_bump_ptr + size > (g_sys_mem_bump_ptr >= SYS_MEM_OVERFLOW_BASE\n                                     ? sys_mem_overflow_end() : SYS_MEM_ALLOC_END)) {\n        /* The pools are full for THIS request. Before dying, try the reservation\n         * window; it exists precisely for a title\'s one large address-space grab\n         * (D48), and a title that got ENOMEM here has already quit. */\n        if (g_sys_mem_reserve_ptr == 0)\n            g_sys_mem_reserve_ptr = SYS_MEM_RESERVE_BASE;\n        g_sys_mem_reserve_ptr = VM_ALIGN_UP(g_sys_mem_reserve_ptr, alignment);\n        if (size <= sys_mem_reserve_end() - g_sys_mem_reserve_ptr &&\n            g_sys_mem_reserve_ptr + size > g_sys_mem_reserve_ptr) {\n            alloc_addr = g_sys_mem_reserve_ptr;\n            g_sys_mem_reserve_ptr += size;\n            fprintf(stderr, "[sys_memory] allocate(size=0x%X) -> 0x%08X in the RESERVATION window "\n                            "0x%08X..0x%08X (both pools exhausted; live=%u MB)\\n",\n                    size, alloc_addr, SYS_MEM_RESERVE_BASE, sys_mem_reserve_end(),\n                    s_total_allocated >> 20);\n            goto reserved;\n        }\n        bump_unlock();\n        fprintf(stderr, "[sys_memory] allocate(size=0x%X) -> ENOMEM: window exhausted (bump 0x%08X)\\n",\n                size, g_sys_mem_bump_ptr);\n        return (int64_t)(int32_t)CELL_ENOMEM;\n    }\n\n    alloc_addr = g_sys_mem_bump_ptr;\n    g_sys_mem_bump_ptr += size;\nreserved:\n',
            ),
            ('    uint32_t alloc_addr = g_sys_mem_bump_ptr;\n    g_sys_mem_bump_ptr += size;\n    if (ct) ct->used_size += size;',
'    if (ct) ct->used_size += size;',
            ),
            ('    bump_lock();\n    sys_mem_container_info* ct = cid ? &g_sys_mem_containers[cid - 1] : NULL;\n',
'    bump_lock();\n    sys_mem_container_info* ct = cid ? &g_sys_mem_containers[cid - 1] : NULL;\n    uint32_t alloc_addr = 0;   /* set by the bump path or by reserved: below */\n',
            ),
        ),
    ),
)


# D52 (verify-files crash): freed guest memory goes back to the operating system.
# Chains on FAILCLOSED14's sys_memory.c (base = its patched hash 62a0b4d6...);
# behavioural test tools/test_d52_free_returns_memory.py, evidence in DECISIONS.md.
D52_MEMORY_FILE_OVERLAYS = (
    FileOverlay(
        path="runtime/syscalls/sys_memory.c",
        base_sha256="62a0b4d6339108db9d3e70fb6abbef2a740cc080202914d7b5d7e7b7c8396eac",
        patched_sha256="71894665c62616c3a9a7b593eaacb74bf5b0b7918d16cac31c804ded7eb0e87c",
        replacements=(
            ('#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>',
             '#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#ifndef _WIN32\n#include <sys/mman.h>   /* D52: madvise(MADV_DONTNEED) on freed guest memory */\n#endif',
            ),
            ('static uint32_t s_total_allocated = 0;',
             "static uint32_t s_total_allocated = 0;\n/* D52: megabytes of guest memory handed back to the operating system by\n * sys_mem_dontneed(). The free() line reports it, so a device log shows how much\n * of the title's arena was idle but still committed. 0 on Windows. */\nstatic uint32_t s_reaped_mb = 0;",
            ),
            ('static void bump_unlock(void) { pthread_mutex_unlock(&s_bump_mtx); }\n#endif',
             'static void bump_unlock(void) { pthread_mutex_unlock(&s_bump_mtx); }\n#endif\n\n/* D52: give the pages of a freed range back to the operating system.\n *\n * The reuse list is what lets a title that churns its allocations survive -- but a\n * range sitting on it stays COMMITTED, and on a phone committed pages the title is\n * not using are pages the low-memory killer counts against the process. Contrast\n * (UE3) is the case. With the reservation from the fix above in place, the game\n * boots and the log\'s own memory thread then walks\n *\n *   [mem] VmHWM 743 -> 933 -> 975 -> 1001 -> 1001 -> 1452 MB (VmRSS 1170)\n *\n * (docs/run-logs/last_run_err-11.txt) on a 3 GB device (config/contrast.json\n * target_device.ram_gb), next to\n *\n *   [sys_memory] free(0x4E200000) size=0x440000 (live=226 MB, free 4 MB in 1 blocks)\n *   [sys_memory] allocate -> 0x4E200000 (reused; live=1508 MB, free 2 MB in 1 blocks)\n *\n * -- a 4 MB free reported beside 1508 MB live. The run ends at 65 s with\n * [frametime]/[flipword]/[vk-stats] lines still healthy: no OOM print, no\n * sys_process_exit, no teardown. That is an external SIGKILL, not the game\'s own\n * out-of-memory path, and it is the crash the user now sees. The build before D48\n * died at the allocation itself, so this climb was never reached.\n *\n * Dropping the pages costs the emulation nothing: the reuse path already clears the\n * range before handing it out ("the pages are already committed, so only the\n * contents need clearing"), and anonymous memory faults back in as zeroes. This is\n * the same pair the fork uses to return committed memory in\n * runtime/platform/win32_compat.c\'s VirtualAlloc(MEM_DECOMMIT) -- mprotect is\n * deliberately NOT applied, since the reuse path writes the range immediately.\n *\n * Only ranges of SYS_MEM_FREE_DONTNEED_KB or larger are reaped: smaller ones are\n * cheaper to keep than to fault back in. SYS_MEM_FREE_DONTNEED=0 turns it off,\n * which is the A/B that settles whether this was what killed the run. */\n#define SYS_MEM_FREE_DONTNEED_KB_DEFAULT 4096   /* 4 MB */\n\nstatic int sys_mem_dontneed_on(void)\n{\n    static int on = -1;\n    if (on < 0) { const char* e = getenv("SYS_MEM_FREE_DONTNEED");\n                  on = !(e && *e == \'0\'); }\n    return on;\n}\n\nstatic uint32_t sys_mem_dontneed_min(void)\n{\n    static uint32_t min = 0;\n    if (!min) { const char* e = getenv("SYS_MEM_FREE_DONTNEED_KB");\n                uint32_t kb = e ? (uint32_t)strtoul(e, 0, 10) : SYS_MEM_FREE_DONTNEED_KB_DEFAULT;\n                min = (uint32_t)((uint64_t)(kb ? kb : 1) * 1024ull); }\n    return min;\n}\n\nstatic void sys_mem_dontneed(uint32_t addr, uint32_t size)\n{\n#ifdef _WIN32\n    (void)addr; (void)size;      /* Windows/console builds: the pages stay */\n#else\n    if (!sys_mem_dontneed_on() || size < sys_mem_dontneed_min()) return;\n    /* Advisory only: a failed madvise must never fail the free. */\n    if (madvise(vm_to_host(addr), VM_ALIGN_UP(size, VM_PAGE_SIZE), MADV_DONTNEED) != 0) return;\n    s_reaped_mb += size >> 20;\n#endif\n}\n\n/* What the host has given back in total, in MB: the panel\'s diagnostics row\n * shows it, so the player can see the reaper working without a log. */\nuint32_t sys_memory_reaped_mb(void)\n{\n    return s_reaped_mb;\n}\n\n/* Reap every range idle on the free list right now. The host\'s memory-pressure\n * watch (android/android_main.cpp) calls this when RSS crosses its limit, so a\n * committed-but-unused arena returns without waiting for the title to allocate\n * over it. Returns the bytes dropped. */\nuint64_t sys_memory_reap_freed(void)\n{\n    uint64_t done = 0;\n    if (!sys_mem_dontneed_on()) return 0;\n    bump_lock();\n    for (int i = 0; i < s_free_n; i++) {\n        if (s_free[i].size < sys_mem_dontneed_min()) continue;\n        if (madvise(vm_to_host(s_free[i].addr),\n                    VM_ALIGN_UP(s_free[i].size, VM_PAGE_SIZE), MADV_DONTNEED) == 0)\n            done += s_free[i].size;\n    }\n    bump_unlock();\n    s_reaped_mb += (uint32_t)(done >> 20);\n    return done;\n}',
            ),
            ('            g_sys_mem_allocs[i].active = 0;\n            sys_mem_release(addr, size);\n            bump_unlock();',
             '            g_sys_mem_allocs[i].active = 0;\n            sys_mem_release(addr, size);\n            bump_unlock();\n            sys_mem_dontneed(addr, size);   /* D52: the range is idle, hand it back */',
            ),
            ('                fprintf(stderr, "[sys_memory] free(0x%08X) size=0x%X (live=%u MB, free %u MB in %d blocks)\\n",\n                        addr, size, s_total_allocated >> 20, s_free_bytes >> 20, s_free_n); }',
             '                fprintf(stderr, "[sys_memory] free(0x%08X) size=0x%X (live=%u MB, free %u MB in %d blocks, reaped %u MB)\\n",\n                        addr, size, s_total_allocated >> 20, s_free_bytes >> 20, s_free_n, s_reaped_mb); }',
            ),
        ),
    ),
)
# Exported for tools/test_tools.py.  Resolved lazily by NAME because some of
# these groups are defined further down this file, and the D48 base hash is only
# meaningful if no other group writes the same path (the chain is one-way).
PRE_FC14_GROUP_NAMES = (
    "SDK_ANDROID_FILE_OVERLAYS", "RUNTIME_FILE_OVERLAYS",
    "RUNTIME_COMPAT_FILE_OVERLAYS", "SPU_LIFTER_FILE_OVERLAYS",
    "HLE_RUNTIME_FILE_OVERLAYS", "FAILCLOSED_FILE_OVERLAYS",
    "FAILCLOSED2_FILE_OVERLAYS", "FAILCLOSED3_FILE_OVERLAYS",
    "FAILCLOSED4_FILE_OVERLAYS", "FAILCLOSED5_FILE_OVERLAYS",
    "FAILCLOSED6_FILE_OVERLAYS", "FAILCLOSED7_FILE_OVERLAYS",
    "FAILCLOSED8_FILE_OVERLAYS", "FAILCLOSED9_FILE_OVERLAYS",
    "FAILCLOSED10_FILE_OVERLAYS", "FAILCLOSED11_FILE_OVERLAYS",
    "FAILCLOSED12_FILE_OVERLAYS", "FAILCLOSED13_FILE_OVERLAYS",
)


def pre_fc14_groups():
    return [globals()[name] for name in PRE_FC14_GROUP_NAMES]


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



# D55 (black screen): the FIFO orphan-marker recovery pinned the drain once its
# 32-entry table filled. Evidence and analysis in docs/black-screen.md.
D55_FEA_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/cellGcmSys.c",
        base_sha256="8b90ee9b3fe80bf318424cf1982a511e6631aba7948f56e659b617a642a4aa14",
        patched_sha256="c8a8d97ed264d71824059a228a281418c5f1e0d3585798ca251aa4928e68863f",
        compile=False,   # cellGcmSys.c includes SDL2; the compile gate is the Android build
        replacements=(
            ('static u32 s_fea_seen[32], s_fea_seen_i;',
             '/* D55: 256 entries, not 32. The ring is a record of "this marker\'s flip already\n * happened"; with 32 slots a long run evicted its own history, and an evicted\n * offset reads as never-seen, which re-arms the orphan recovery for a marker that\n * was already walked. Contrast\'s boot alone orphaned 32 distinct io offsets. */\n#define FEA_SEEN_N 256\nstatic u32 s_fea_seen[FEA_SEEN_N], s_fea_seen_i;',
            ),
            ('          for (u32 k = 0; k < 32; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }',
             '          for (u32 k = 0; k < FEA_SEEN_N; k++)\n              if (s_fea_seen[k] == off) { seen = 1; break; }',
            ),
            ('        { static u32 dead[32]; static u32 tri_off[32]; static u8 tri_cnt[32];\n          int state = 0;   /* 0 = may rewind, 1 = already dead, 2 = dying now */\n          u32 free_slot = 32;\n          for (u32 k = 0; k < 32; k++) {\n              if (dead[k] == off + 1u) { state = 1; break; }\n              if (tri_off[k] == off + 1u) {\n                  if (++tri_cnt[k] >= 2) { dead[k] = off + 1u; state = 2; }\n                  break;\n              }\n              if (tri_off[k] == 0 && free_slot == 32) free_slot = k;\n          }\n          if (state == 1) continue;\n          if (state == 0 && free_slot < 32) {\n              tri_off[free_slot] = off + 1u; tri_cnt[free_slot] = 1;\n          }\n          if (state == 2) {',
             '        { static u32 dead[32]; static u32 tri_off[32]; static u8 tri_cnt[32];\n          int state = 0;   /* 0 = may rewind, 1 = already dead, 2 = dying now */\n          int slot = -1;\n          for (u32 k = 0; k < 32; k++) {\n              if (dead[k] == off + 1u) { state = 1; break; }\n              if (tri_off[k] == off + 1u) { slot = (int)k; break; }\n          }\n          if (state == 1) continue;\n          if (slot < 0) {\n              for (u32 k = 0; k < 32; k++)\n                  if (tri_off[k] == 0) { tri_off[k] = off + 1u; tri_cnt[k] = 1; slot = (int)k; break; }\n          } else if (++tri_cnt[slot] >= 2) {\n              dead[slot] = off + 1u; state = 2;\n          }\n          /* D55: an UNTRACKED marker must never be rewound to. The old code kept a\n           * single free_slot scan and, once the 32-entry table was full, fell through\n           * to the rewind with nothing recorded -- so the budget did not apply at all\n           * and the walker rewound to the same offset forever. Measured in\n           * docs/run-logs/last_run_err-11.txt: exactly 32 markers were accounted\n           * (io 0x1C4, 0x32C, 0x4A4 ... 0x2D6C, step 0x168 -- each with 2 rewinds and\n           * 1 give-up line), and the 33rd, io 0x00002ED4, then rewound 232 times while\n           * get stayed frozen at 0x5DD8 ([flip] hb tail: get=00002ED4 put=00005F44\n           * drained=40005DD8). The ring therefore never drained, the title blocked in\n           * its producer, and every one of that run\'s 146 vk-stats frames reported\n           * "0.0 draws" -- a black screen at 172 fps. The give-up path below performs\n           * the marker\'s flip here instead of rewinding, which is what the D40\n           * out-of-band case already does, and the drain keeps moving. */\n          if (slot < 0) state = 2;\n          if (state == 2) {',
            ),
            ('s_fea_seen[s_fea_seen_i++ & 31] = off;',
             's_fea_seen[s_fea_seen_i++ & (FEA_SEEN_N - 1)] = off;',
            ),
            ("s_fea_seen[s_fea_seen_i++ & 31] = s_fifo_getoff - 4u;  /* the marker's offset: getoff is already past it */",
             "s_fea_seen[s_fea_seen_i++ & (FEA_SEEN_N - 1)] = s_fifo_getoff - 4u;  /* the marker's offset: getoff is already past it */",
            ),
        ),
    ),
)

# D57 (black screen, the half D55 cannot answer): every device log we have says
# "0.0 draws", and none of them says whether the title submitted no primitive or
# the engine dropped one. Reading rule in docs/black-screen.md.
D57_CENSUS_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/rsx_dispatch.c",
        base_sha256="18e6ac53006e1ba593f2f7452f02f280255682f7617830eec3d708a8dee3f479",
        patched_sha256="260ac4f137809ab114635a6a83a7cfc619b792727ed6691d1468c0b4af27cf55",
        compile=False,   # rsx_dispatch.c needs the ps3emu headers; the Android build is the gate
        replacements=(
            # D70: the census now reports what each 4096-block was made of. The
            # patch text is a raw literal so the fprintf format strings keep their
            # backslash-n; test_rsx_census_block_compiles() syntax-checks it with
            # gcc and device_fps.CENSUS_RE is asserted against the printed line.
            (r'''void rsx_dispatch_method(rsx_dispatch* rsx, u32 method, u32 arg)
{
    method &= 0xFFFFC;
    const u32 idx = method >> 2;
''',
             r'''void rsx_dispatch_method(rsx_dispatch* rsx, u32 method, u32 arg)
{
    method &= 0xFFFFC;
    /* D57: the geometry census. Every device log we have -- last_run_err-7.txt
     * (90 frames), -10.txt (3) and -11.txt (146) -- reads "0.0 draws" in
     * [vk-stats], i.e. the screen is black at 144-217 fps (docs/black-screen.md),
     * and nothing in those logs can say WHICH side never happened: the title
     * submitting no primitive at all (it is stalled before its renderer -- the
     * [waitprof]/efset=0 family) or the engine receiving one and dropping it.
     * Every FIFO word arrives here, and NV4097_SET_BEGIN_END (0x1808, arg =
     * primitive, 0 = end) is the only method that can ever produce a draw, so
     * counting it settles the question in the next log without symbols:
     *   begin=0 with words>65536 -> the title never drew: fix the guest stall;
     *   begin>0 while vk-stats draws=0 -> we drop it: fix the engine.
     * Count-based cadence on purpose: no clock call per method, and the line
     * still lands in a short headless boot.
     *
     * D70, how to read these numbers (an earlier note of mine got this wrong and
     * the correction matters): words counts CALLS and advances one 4096-block per
     * printed line, so a log ending at "words=4096 begin=0" means the dispatcher
     * was called between 4096 and 8191 times and never once with 0x1808. It is
     * not a sampling bound and begin=0 is not an artefact of the cadence.
     *
     * What it still cannot say is WHY, and the two answers have opposite fixes:
     * either the FIFO walker stopped handing us anything (guest-side stall -- the
     * D66/D67 finding, tid 1 busy-polling sys_timer_usleep at 008D8280 with the
     * flip queue drained), or the walker is still sending and the stream has no
     * primitive in it (our decode/state problem). So each block now also reports
     * what it was made of:
     *   blk_prims  SET_BEGIN_END calls in the block (0 with blk_methods high
     *              means a state-only stream -- the title is not idle, it is
     *              looping on something else)
     *   blk_methods distinct methods in the block (1-3 = a tight loop, hundreds
     *              = real frame setup)
     *   top=0xMxN  the block's most frequent method and its count, so a log can
     *              name the method without any symbol table
     * Field names deliberately avoid "begin="/"end=": tools/device_fps.py and the
     * CI notices grep `begin=[0-9]*`, and the block numbers would be read as
     * totals. Counters are plain statics, unsynchronised like D57's -- this is
     * an observation post in the method stream, not state the renderer trusts. */
    {
        static u32 s_words, s_begin, s_end, s_block;
        static u32 b_gen = 1u;               /* block generation, 1-based */
        static u16 b_seen[2048], b_cnt[2048]; /* slot -> gen seen, -> count */
        static u32 b_prims, b_distinct, b_top_m, b_top_n;
        if (++s_words % 4096u == 0u) {
            s_block += 4096u;
            fprintf(stderr, "[rsx-census] words=%u begin=%u end=%u"
                            " blk_prims=%u blk_methods=%u top=0x%Xx%u\n",
                    (unsigned)s_block, (unsigned)s_begin, (unsigned)s_end,
                    (unsigned)b_prims, (unsigned)b_distinct,
                    (unsigned)b_top_m, (unsigned)b_top_n);
            b_prims = b_distinct = b_top_m = b_top_n = 0u;
            if (++b_gen == 0u) {             /* u32 counter, u16 stamp: recycle */
                b_gen = 1u;
                memset(b_seen, 0, sizeof b_seen);
                memset(b_cnt, 0, sizeof b_cnt);
            }
        }
        if (method == 0x1808u) {
            if (arg) { if (!s_begin) fprintf(stderr, "[rsx-census] first SET_BEGIN_END(0x%X) at word %u\n",
                                             (unsigned)arg, (unsigned)s_words);
                       s_begin++; b_prims++; }
            else { s_end++; b_prims++; }
        }
        {
            /* Driver methods (0xE000+) keep their subchannel bits, so fold the
             * address by 4 into the 2048 slots that cover the method space. */
            const u32 slot = ((method & 0x7FFCu) >> 2) | ((method >= 0xE000u) ? 1024u : 0u);
            const u32 g = b_gen & 0xFFFFu;
            if (b_seen[slot] != (u16)g) { b_seen[slot] = (u16)g; b_cnt[slot] = 1u; b_distinct++; }
            else if (b_cnt[slot] < 0xFFFFu) { b_cnt[slot]++; }
            if (b_cnt[slot] > b_top_n) { b_top_n = b_cnt[slot]; b_top_m = method; }
        }
    }
    const u32 idx = method >> 2;
'''),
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
    _apply_file_overlays(root, PPU_IMPORTS_FILE_OVERLAYS)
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
    # behavior test runs.  The Stage-2 gate batch (PPU_IMPORTS_FILE_OVERLAYS)
    # extends a few spec files further after the specs apply, so their final
    # verified state is the later overlay's patched hash.
    later_final = {o.path: o.patched_sha256 for o in PPU_IMPORTS_FILE_OVERLAYS}
    # The FAILCLOSED gate batches chain further edits on the same files (the
    # D32 lock-line contract, the D34 presence bytes, the D36 CellSyncLFQueue
    # protocol); the final verified state of a file is the LAST group's patched
    # hash, so walk the chain in apply order.
    for _grp in (FAILCLOSED_FILE_OVERLAYS, FAILCLOSED2_FILE_OVERLAYS,
                 FAILCLOSED3_FILE_OVERLAYS, FAILCLOSED4_FILE_OVERLAYS,
                 FAILCLOSED5_FILE_OVERLAYS, FAILCLOSED6_FILE_OVERLAYS,
                 FAILCLOSED7_FILE_OVERLAYS, FAILCLOSED8_FILE_OVERLAYS,
                 FAILCLOSED9_FILE_OVERLAYS, FAILCLOSED10_FILE_OVERLAYS):
        later_final.update({o.path: o.patched_sha256 for o in _grp})
    for spec in OVERLAY_SPECS:
        for overlay in spec.overlays:
            try:
                patched = (root / overlay.path).read_bytes()
            except OSError as exc:
                raise HleOverlayError(
                    f"{spec.name} overlay files are unavailable: {exc}") from exc
            if _sha256(patched) not in (overlay.patched_sha256,
                                        later_final.get(overlay.path)):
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


# ---------------------------------------------------------------------------
# D67 (docs/black-screen.md, DECISIONS.md): the device census froze at words=4096 while
# the [flip] heartbeat showed the FIFO consumed to get=000496E0 -- ~73k words read out of
# the push buffer and never dispatched. rsx_live_draw_method() is the single funnel from
# the walker into rsx_dispatch_method(), and it has early returns that drop every method
# they meet. Count ingress and drops there, and print the first dropped word: one device
# log then says whether this layer suppressed the stream or the walker stopped feeding it.
# Every literal below is the verified pair (sha256 of the pinned fork file, gcc
# -Wall -Wextra -fsyntax-only clean on the added statements).
# ---------------------------------------------------------------------------

D67_INGRESS_FILE_OVERLAYS = (
    FileOverlay(
        path="libs/video/rsx_live_draw.c",
        base_sha256="8744480c05f3fd67727c4f2c2482b22c6cf50a751ba6fd8eab637d3482baae0f",
        patched_sha256="24afaf4972b1016dda27b28e1cb1b3d241eff84697911d46116b91e557abd7f8",
        replacements=(
            ("""void rsx_live_draw_method(u32 method, u32 arg)
{
""",
             """void rsx_live_draw_method(u32 method, u32 arg)
{
    /* D67: the live-draw layer's own ingress counter. The device census (D57) counts the
     * words that REACH rsx_dispatch_method, while the [flip] heartbeat shows the guest's
     * FIFO put and get advancing in lockstep -- err head-4 consumed 0x496E0 bytes (~73k
     * words) with the census frozen at words=4096 and begin=0. So the stream is being
     * eaten between the walker and the dispatcher, and every path here that returns
     * without dispatching is a suspect. Count the ingress at the single funnel and name
     * the first word that was dropped: that separates "this layer suppressed it" (in
     * grows, drops grow, census frozen) from "the walker never called us" (in stops too)
     * in one boot, with no symbols and no second build. */
    static u32 s_in, s_drop, s_drop_shown, s_first_m, s_first_a;
    s_in++;
    if (s_in == 1u || (s_in & 0x3FFFu) == 0u) {
        fprintf(stderr, "[ld-ingress] in=%u drops=%u ready=%d last=0x%04X/0x%08X\\n",
                (unsigned)s_in, (unsigned)s_drop, (int)g.ready,
                (unsigned)method, (unsigned)arg);
        fflush(stderr);
    }
"""),
            ("""    if (!g.ready) return;
    if (g_ld_movie_mode) {
""",
             """    if (!g.ready) {
        /* D67: this is the gate that can eat the whole stream in silence. */
        s_drop++;
        if (!s_first_m) { s_first_m = method; s_first_a = arg;
            fprintf(stderr, "[ld-ingress] FIRST DROP method=0x%04X arg=0x%08X in=%u\\n",
                    (unsigned)method, (unsigned)arg, (unsigned)s_in);
            fflush(stderr); }
        if (s_drop - s_drop_shown >= 4096u) {
            s_drop_shown = s_drop;
            fprintf(stderr, "[ld-ingress] DROPPED %u words with g.ready=0 (in=%u, first "
                            "0x%04X/0x%08X) -- the title pushed, we consumed, we drew "
                            "nothing\\n",
                    (unsigned)s_drop, (unsigned)s_in,
                    (unsigned)s_first_m, (unsigned)s_first_a);
            fflush(stderr);
        }
        return;
    }
    if (g_ld_movie_mode) {
"""),
        ),
    ),
)

D71_ENGINE_INGRESS_FILE_OVERLAYS = (
    FileOverlay(
        # D71: the walker -> dispatcher funnel, counted on the path Android runs.
        # D67 put its ingress counter in rsx_live_draw_method, which can never fire
        # here (rsx_live_draw.c is D3D12-only -- D69), and a probe that cannot report
        # is worse than none, because its silence reads as evidence. This is the
        # function the FIFO walker actually calls on device.
        path="libs/video/rsx_draw_engine.c",
        base_sha256="1c03ccdf4781c7ff998a40095b7f077aa109793e833f4e2022488ac446b534e8",
        patched_sha256="f04453f5311a155149906b42b4ac6435d70af7c9d7ef2a61914ede80294568bd",
        compile=False,   # needs engine headers; verified out of tree with
                         # gcc -fsyntax-only -Wall (clean) and executed below
        replacements=(
            (r"""void rsx_draw_engine_method(u32 method, u32 arg)
{
    if (!g.ready) return;
""",
             r"""void rsx_draw_engine_method(u32 method, u32 arg)
{
    /* D71: the funnel between the FIFO walker and the dispatcher.
     *
     * The device census counts calls INSIDE rsx_dispatch_method and it froze at
     * "words=4096 begin=0" while the [flip] heartbeat showed the guest's FIFO
     * fully consumed (get==put=0x000496E0) -- so between "the title put commands
     * in" and "the dispatcher saw them" something ate the stream (docs/black-screen.md).
     * This function is that something: it is the walker's only route to the
     * dispatcher, and it has exits before rsx_dispatch_method is ever reached.
     * Counting the entry, each exit, and the handoff names the one being taken:
     *
     *   in grows while the census words stay frozen -> the engine is eating them:
     *     notready = g.ready never came up (init failed -- the same latch shape
     *       that permanently silences rsx_live_draw, D69; here it would mean the
     *       Vulkan backend never registered and NOTHING can draw);
     *     store    = every method was a plain register write, i.e. the command
     *       stream really carries no primitive, which is a guest-side finding
     *       reached from the engine side;
     *     rest ~ census words -> methods did reach the dispatch call.
     *   in frozen as well -> the walker stopped calling: the D66/D67 stall, and
     *     no engine fix will help.
     *
     * Observational only: no control flow changes, same 4096-call cadence as the
     * census so the lines interleave, plain statics (unsynchronised, like every
     * other counter here). Field names avoid "begin="/"end=" for the greps. */
    static u32 e_in, e_notready, e_store, e_block;
    if (!g.ready) { ++e_notready; return; }
    if (++e_in % 4096u == 0u) {
        e_block += 4096u;
        fprintf(stderr, "[eng-ingress] in=%u notready=%u store=%u rest=%u\n",
                (unsigned)e_block, (unsigned)e_notready, (unsigned)e_store,
                (unsigned)(e_block - e_notready - e_store));
    }
"""),
            (r"""    if (m < 0x2000u && s_run_class[m >> 2] == ENG_RUN_STORE && !cap) { g.rsx.regs[m >> 2] = arg; return; }
""",
             r"""    if (m < 0x2000u && s_run_class[m >> 2] == ENG_RUN_STORE && !cap) { g.rsx.regs[m >> 2] = arg; ++e_store; return; }
"""),
        ),
    ),
)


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
    # The NDK build RE-lifts the title's SPU programs at configure time with
    # PS3RECOMP_DIR's own tools (android/native/CMakeLists.txt:
    # ps3recomp_generate_spu -> tools/build_spu_workloads.py -> spu_lifter.py),
    # so the fork's spu_lifter must carry the same data-word classifier as the
    # lift side: without it every unreachable pool inside an SPU function is
    # lifted as code and the generated inventory stays incomplete (run
    # 49241655302: "SPU generation incomplete"). The fork and the pin share
    # this file's exact content (base 4094e411...), so the same verified pairs
    # apply to both trees.
    _apply_file_overlays(root, SPU_LIFTER_FILE_OVERLAYS)
    # The certified Stage 2 handler surface (the 9 NID, sys_net_get_sockinfo,
    # the ps3_fs_fd_path helper and the module-registry definition) lives in
    # the pin-side NET/FS/PPU_IMPORTS groups; the fork build links those
    # handlers into libmain.so as well (run 49244376263: ld.lld undefined
    # symbols). ppu_fs.cpp chains on RUNTIME_COMPAT, ppu_sysprx.cpp on
    # RUNTIME -- see HLE_RUNTIME_SDK_SHA256.
    _apply_file_overlays(root, HLE_RUNTIME_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED2_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED3_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED4_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED5_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED6_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED7_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED8_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED9_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED10_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED11_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED12_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED13_FILE_OVERLAYS)
    _apply_file_overlays(root, FAILCLOSED14_FILE_OVERLAYS)
    _apply_file_overlays(root, D52_MEMORY_FILE_OVERLAYS)
    _apply_file_overlays(root, D55_FEA_FILE_OVERLAYS)
    _apply_file_overlays(root, D57_CENSUS_FILE_OVERLAYS)
    _apply_file_overlays(root, D67_INGRESS_FILE_OVERLAYS)
    _apply_file_overlays(root, D71_ENGINE_INGRESS_FILE_OVERLAYS)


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
            root = Path(args.ps3recomp).resolve()
            # Post-patch states: a file several groups touch carries the last
            # group's state (ppu_fs.cpp: RUNTIME_COMPAT -> FS -> PPU_IMPORTS;
            # ppu_sysprx.cpp: RUNTIME -> the registry definition).
            final_states = {}
            for overlay in (*SDK_ANDROID_FILE_OVERLAYS,
                            *RUNTIME_FILE_OVERLAYS, *RUNTIME_COMPAT_FILE_OVERLAYS,
                            *SPU_LIFTER_FILE_OVERLAYS,
                            *HLE_RUNTIME_FILE_OVERLAYS, *FAILCLOSED_FILE_OVERLAYS,
                            *FAILCLOSED2_FILE_OVERLAYS, *FAILCLOSED3_FILE_OVERLAYS,
                            *FAILCLOSED4_FILE_OVERLAYS,
                            *FAILCLOSED5_FILE_OVERLAYS,
                            *FAILCLOSED6_FILE_OVERLAYS,
                            *FAILCLOSED7_FILE_OVERLAYS,
                            *FAILCLOSED8_FILE_OVERLAYS,
                            *FAILCLOSED9_FILE_OVERLAYS,
                            *FAILCLOSED10_FILE_OVERLAYS,
                            *FAILCLOSED11_FILE_OVERLAYS,
                            *FAILCLOSED12_FILE_OVERLAYS,
                            *FAILCLOSED13_FILE_OVERLAYS,
                            *FAILCLOSED14_FILE_OVERLAYS,
                            *D52_MEMORY_FILE_OVERLAYS,
                            *D55_FEA_FILE_OVERLAYS,
                            *D57_CENSUS_FILE_OVERLAYS,
                            *D67_INGRESS_FILE_OVERLAYS,
                            *D71_ENGINE_INGRESS_FILE_OVERLAYS):
                final_states[overlay.path] = overlay.patched_sha256
            # Idempotent fast path: the chain is a ONE-WAY sequence of guarded
            # edits (each group's base is the previous group's output), so a
            # tree ALREADY at every post-patch state must not be re-applied --
            # the early groups would reject the final content as an
            # "unrecognized ps3recomp source".  This is exactly what broke the
            # first NDK build of the rendering boot: the boot step patches the
            # shared checkout and build_so.sh re-ran the chain, where
            # FAILCLOSED11's cellGcmSys.c state (0bfd7eea...) met an earlier
            # group's base hash.
            already = True
            for path, patched in final_states.items():
                try:
                    if _sha256((root / path).read_bytes()) != patched:
                        already = False
                        break
                except OSError:
                    already = False
                    break
            if already:
                print("Runtime SDK overlays already at post-patch state -- nothing to apply")
            else:
                apply_runtime_sdk_overlays(args.ps3recomp)
            for path, patched in sorted(final_states.items()):
                if _sha256((root / path).read_bytes()) != patched:
                    raise HleOverlayError(
                        "the runtime SDK overlay is not at its verified "
                        f"post-patch state ({path})")
            print("Verified runtime SDK overlays: "
                  + ", ".join(sorted(final_states)))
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

