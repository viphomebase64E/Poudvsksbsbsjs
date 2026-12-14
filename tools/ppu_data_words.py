"""Data-word classification for the pinned ppu_lifter (RPCS3 = Cell authority).

The strict Stage 2 gate counts every ``/* TODO:`` the lifter emits. Analysis of
the real Recomp run 48350480632 shows that nearly all of the 15,556 TODO words
are data (jump tables, float constants, pointers) that the OPD-derived function
ranges happen to cover: identical words repeated hundreds of times, ISA-illegal
primary opcodes (0, 1, 5, 6, 9, 22, 56-62 minus DS-form), and Capstone-unknown
encodings. A working retail game can never execute such a word - the PPU would
fault - so a data word is data by definition.

This module instruments the pinned lifter at its single TODO emission point:
when the raw word is not a Cell-PPU instruction the lifter emits a
``/* ppu-data primary=0xNN */`` comment instead of a TODO.

Policy (run 48368130835 evidence, DECISIONS.md D10): the RPCS3 PPU decoder
table (tools/ppu_isa_table.py, replicated 1:1 from PPUOpcodes.h) is the
authoritative model of what the Cell PPU executes - it runs every commercial
PS3 game. A word the table does not decode is therefore data, even when
Capstone's lenient POWER7/8/9 tables still recognize it: Capstone matched the
15 residual TODO words of run 48368130835 as isel/vaddecuq/lxv/stxv/vcmpneh/
vmul10ecuq/vpermr/vcipherlast/tabortwc. - none of which the Cell PPU
implements (Cell is PPC v2.02). The earlier conservative default (keep
Capstone-recognized words real) produced exactly those 15 unresolvable TODOs
and is superseded. The only exception is the op11 ``sc`` space: the table is
lenient there (all 256 lev forms decode as SC), so every op11 word except the
canonical 0x44000001/0x44000002 stays data.

The classification is a pure table lookup: no third-party dependency can
disable it, and it changes comment text only.  Reports keep publishing opcode
families and counts, never raw words or addresses.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from ppu_isa_table import (
    RPCS3_TABLE_COMMIT,
    STRICT_SC_WORDS,
    _TABLE_SPEC,
)

TODO_LINE_INSTRUMENTED = (
    'return f"/* TODO: {mn} {insn.operands} '
    '[addr=0x{insn.addr:08X} raw=0x{(insn.raw or 0):08X}] */;"'
)
DATA_MARKER = "_PPU_DATA_WORD_CLASSIFICATION_INSTALLED"
CLASS_ANCHOR = "\nclass PPULifter:"
# The pinned TODO point sits at 8-space indent inside PPULifter._translate_op;
# the anchor must carry that indent or the replacement lands double-indented.
TODO_ANCHOR_LINE = "        " + TODO_LINE_INSTRUMENTED

# sha256 of tools/ppu_lifter.py from the pinned ps3recomp checkout
# e85647a33ce5f9391788f0e3f52ab395a7fe6a89 in the state this pipeline presents
# it: pinned revision + verified lifter overlays (LIFTER_FILE_OVERLAYS,
# 471c73de.. -> 771085b9.., applied first by apply_verified_hle_overlays: mcrfs
# CR1 + main-function fallthrough registration/repair/emit-guard) + the
# comment-only TODO diagnostic patch from
# recompile_game.instrument_lifter_todo_encodings(). Refuses any other
# revision, mirroring tools/hle_overlays.py.  Refreshed when the verified
# LIFTER overlay grew the mfspr TBL/TBU (268/269) timebase pair (patched
# 4b384758.. -> 771085b9..); the classifier itself is unchanged and its
# behavior tests bind the semantics, not the hash.
EXPECTED_INSTRUMENTED_SHA256 = "83373ed0d715b3c882d9cec4a4212bff38d102eb7eb7a56b02bf9276dbfea6d7"

_HELPER_TEMPLATE = '''# --- ppu-data-word classification (tools/ppu_data_words.py; RPCS3 {commit}) ---
{marker} = True
_PPU_TABLE_SPEC = {spec}
_PPU_STRICT_SC_WORDS = {strict_sc}


def _ppu_decode_key(inst):
    return ((inst >> 26) | (inst << 6)) & 0x1FFFF


def _ppu_build_decode_table():
    table = {{}}
    for main_op, count, sh, entries in _PPU_TABLE_SPEC:
        if 0 <= sh < 11:
            for value, name, magn in entries:
                for i in range(1 << (magn + 11 - sh - count)):
                    for j in range(1 << sh):
                        k = (((i << (count - magn)) | value) << sh) | j
                        table[(k << 6) | main_op] = name
        else:
            for value, name, magn in entries:
                for i in range(1 << 11):
                    table[(i << 6) | value] = name
    return table


_PPU_TABLE = _ppu_build_decode_table()


def _ppu_is_data_word(raw):
    """True when the RPCS3 Cell-PPU decoder table does not decode the word.

    The RPCS3 table runs every commercial PS3 game, so it is the authority on
    what the Cell PPU executes; a word outside it is data.  Capstone's lenient
    POWER7/8/9 recognition on such words is an artifact, not an instruction
    (run 48368130835: all 15 residual TODOs were exactly those artifacts).
    The op11 ``sc`` space is lenient in RPCS3 itself (all 256 lev forms), so
    every op11 word except the canonical encodings stays data."""
    if (raw >> 26) == 0x11:
        return raw not in _PPU_STRICT_SC_WORDS
    return _PPU_TABLE.get(_ppu_decode_key(raw)) is None
# --- end ppu-data-word classification ---
'''

TODO_LINE_DATA_AWARE = (
    "        if insn.raw is not None and _ppu_is_data_word(insn.raw):\n"
    '            return f"/* ppu-data primary=0x{(insn.raw >> 26) & 0x3F:02X} */;"\n'
    "        " + TODO_LINE_INSTRUMENTED
)


def _build_helper_source() -> str:
    return _HELPER_TEMPLATE.format(
        commit=RPCS3_TABLE_COMMIT,
        marker=DATA_MARKER,
        spec=repr(tuple(
            (main, count, sh, tuple((v, n, m) for v, n, m in entries))
            for main, count, sh, entries in _TABLE_SPEC
        )),
        strict_sc=repr(sorted(STRICT_SC_WORDS)),
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def instrument_lifter_data_words(lifter_path: Path) -> None:
    """Classify data words at the lifter's TODO point (comment text only)."""
    try:
        source = lifter_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PpuDataWordsError(f"не удалось прочитать ppu_lifter.py для классификации данных: {exc}") from exc

    if DATA_MARKER in source:
        return
    if source.count(TODO_ANCHOR_LINE) != 1 or source.count(CLASS_ANCHOR) != 1:
        raise PpuDataWordsError(
            "закреплённый ppu_lifter.py не содержит единственную ожидаемую "
            "TODO-точку/место вставки для классификации data-слов")
    actual = _sha256(source)
    if actual != EXPECTED_INSTRUMENTED_SHA256:
        raise PpuDataWordsError(
            "закреплённый ppu_lifter.py изменился после инструментации диагностики: "
            f"sha256={actual}; классификация data-слов отказывается применяться "
            "к непроверенной ревизии")

    helper = _build_helper_source()
    updated = source.replace(CLASS_ANCHOR, "\n\n" + helper + CLASS_ANCHOR, 1)
    updated = updated.replace(TODO_ANCHOR_LINE, TODO_LINE_DATA_AWARE, 1)
    if updated.count("ppu-data primary") != 1:
        raise PpuDataWordsError(
            "классификация data-слов не смогла применить единственную замену TODO-точки")
    try:
        compile(updated, str(lifter_path), "exec")
        lifter_path.write_text(updated, encoding="utf-8")
    except (OSError, SyntaxError) as exc:
        raise PpuDataWordsError(f"не удалось установить классификацию data-слов: {exc}") from exc


class PpuDataWordsError(RuntimeError):
    """Data-word classification refused to apply (fail-closed)."""
