#!/usr/bin/env python3
"""Конвейер статического PPU/SPU-лифтинга Ice Age 3 для Stage 2.

Ожидает JSON-отчёт и модули, извлечённые `iso_analyzer.py`. Обрабатывает EBOOT,
каждый найденный PRX (с проверкой/применением PRX-релокаций ps3recomp), затем
собирает встроенные/самостоятельные SPU ELF. Игровые бинарники и сгенерированный
C/C++ должны находиться только во временном каталоге, не в Git/APK/артефактах.

Эта команда не собирает Android Runtime и не доказывает запуск/проходимость игры.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import struct
import subprocess
import sys
import traceback
from collections import Counter
from pathlib import Path, PurePosixPath

from hle_nid_symbols import load_hle_symbol_candidates
from hle_overlays import (
    HleOverlayError,
    apply_verified_hle_overlays,
    verify_hle_overlay_runtime,
)
from hle_runtime_inventory import scan_sysprx_runtime_hle
from ppu_data_words import PpuDataWordsError, instrument_lifter_data_words

FUNCTION_DEF = re.compile(
    r"^\s*void\s+(?:__attribute__\(\(weak\)\)\s+)?"
    r"(?:[A-Za-z_][A-Za-z0-9_]*_)?func_([0-9A-Fa-f]{8})\s*\([^;]*\)\s*\{\s*$")
EXTERNAL_TARGET = re.compile(r"/\*\s*external\s*\*/")
TODO_INSTRUCTION = re.compile(r"/\*\s*TODO\s*:")
TODO_MNEMONIC = re.compile(r"/\*\s*TODO\s*:\s*([A-Za-z0-9_.?]+)")
TODO_ENCODING = re.compile(
    r"\[(?:addr=0x[0-9A-Fa-f]{8}\s+)?raw=0x([0-9A-Fa-f]{8})\]")
TODO_ADDRESS = re.compile(r"\[addr=0x([0-9A-Fa-f]{8})\]")
# Comment emitted by the data-word classification in tools/ppu_data_words.py:
# words the RPCS3/Capstone cross-check deems data are demoted out of the TODO
# stream, so the remaining TODO population is genuine unsupported semantics.
PPU_DATA_MARKER = re.compile(r"/\*\s*ppu-data\s+primary=0x([0-9A-Fa-f]{2})\s*\*/")
UNSUPPORTED_SPR = re.compile(r"unsupported SPR\s*--\s*no-op", re.IGNORECASE)
UNSUPPORTED_SPR_OPERANDS = re.compile(r"/\*\s*([^:*]+?):\s*unsupported SPR", re.IGNORECASE)
CONTINUATION_ADDRESS = re.compile(r"missing continuation\s+(0x[0-9A-Fa-f]+)", re.IGNORECASE)
# Exact fixed-word ATTN pattern in QEMU's generic PPC decode table at
# 7223ad1c9ba358d5ead37c5b536061dfe2b3257c. Diagnostic only; not PS3 semantics.
QEMU_ATTN_EXACT_WORD = 0x00000200


class PipelineError(RuntimeError):
    pass


def instrument_lifter_todo_encodings(lifter_path: Path) -> None:
    """Tag temporary TODO comments with source address and raw word.

    The pinned upstream lifter otherwise drops both fields when it emits a
    TODO, making the encoding unavailable to an independent reference decoder.
    This source-only instrumentation changes comments, not generated instruction
    behavior; reports retain only opcode-family/reference-mnemonic counts, never
    raw words, addresses, or generated source.
    """
    try:
        source = lifter_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PipelineError(f"не удалось прочитать ppu_lifter.py для диагностики: {exc}") from exc

    original = 'return f"/* TODO: {mn} {insn.operands} */;"'
    previous = ('return f"/* TODO: {mn} {insn.operands} '
                '[raw=0x{(insn.raw or 0):08X}] */;"')
    instrumented = ('return f"/* TODO: {mn} {insn.operands} '
                    '[addr=0x{insn.addr:08X} raw=0x{(insn.raw or 0):08X}] */;"')
    if source.count(instrumented) == 1:
        return
    if source.count(previous) == 1:
        updated = source.replace(previous, instrumented, 1)
    elif source.count(original) == 1:
        updated = source.replace(original, instrumented, 1)
    else:
        raise PipelineError(
            "закреплённый ppu_lifter.py не содержит единственную ожидаемую TODO-точку "
            "для безопасной диагностики адресов/кодировок")

    try:
        compile(updated, str(lifter_path), "exec")
        lifter_path.write_text(updated, encoding="utf-8")
    except (OSError, SyntaxError) as exc:
        raise PipelineError(f"не удалось установить диагностику TODO-адресов/кодировок: {exc}") from exc


def _create_ppc_reference_disassembler():
    """Create optional Capstone reference decoder; never affects lift success."""
    try:
        import capstone
        from capstone import CS_ARCH_PPC, CS_MODE_64, CS_MODE_BIG_ENDIAN, Cs
        return Cs(CS_ARCH_PPC, CS_MODE_64 | CS_MODE_BIG_ENDIAN), str(capstone.__version__)
    except Exception:
        # Recomp requirements install Capstone, but local/unit-only use must not
        # require third-party packages. Absence only disables this diagnostic.
        return None, None


def instruction_opcode_group(raw: int) -> str:
    """Return a compact opcode family, never the instruction word itself."""
    primary = (raw >> 26) & 0x3F
    if primary == 4:
        return f"op{primary:02X}_vx{raw & 0x7FF:03X}"
    if primary in (19, 31, 59, 63):
        return f"op{primary:02X}_xo{(raw >> 1) & 0x3FF:03X}"
    if primary == 30:
        return f"op{primary:02X}_sub{(raw >> 1) & 0xF:X}"
    if primary in (58, 62):
        return f"op{primary:02X}_ds{raw & 0x3:X}"
    return f"op{primary:02X}"


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def safe_iso_path(root: Path, relative: str) -> Path:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise PipelineError(f"небезопасный путь ISO в отчёте: {relative!r}")
    root = root.resolve()
    path = (root / Path(*pure.parts)).resolve()
    if path != root and root not in path.parents:
        raise PipelineError(f"путь вышел за каталог извлечения: {relative!r}")
    return path


def slug_for(value: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z_]+", "_", value).strip("_") or "module"
    if normalized[0].isdigit():
        normalized = "m_" + normalized
    suffix = hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]
    return f"{normalized[:48]}_{suffix}"


def tail(path: Path, count: int = 40) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-count:])
    except OSError:
        return ""


def safe_diagnostic_excerpt(value: str, limit: int = 420) -> str:
    """Keep a few sanitized failure lines; never copy keys or full tool logs to reports."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in value.splitlines() if line.strip()]
    if not lines:
        return ""

    error_line = re.compile(
        r"(?i)(?:^error:|traceback|exception|failed|failure|fatal|killed|"
        r"segmentation fault|memoryerror|out of memory|wrong key|does not look right|"
        r"no such file|permission denied|terminated|signal)")
    cause_index = next((index for index in range(len(lines) - 1, -1, -1)
                        if error_line.search(lines[index])), None)
    if cause_index is None:
        selected = lines[-3:]
    else:
        selected = lines[max(0, cause_index - 2):cause_index + 1]

    sanitized = []
    for line in selected:
        line = re.sub(r"(?i)\b(key|erk|riv|klic|secret)\s*[:=]\s*[A-Za-z0-9+/=_-]{8,}",
                      r"\1=<redacted>", line)
        line = re.sub(r"\b[0-9A-Fa-f]{32,}\b", "<redacted-key>", line)
        line = re.sub(r"\b[A-Za-z0-9+/_=-]{40,}\b", "<redacted-token>", line)
        line = re.sub(r"https?://\S+", "<redacted-url>", line, flags=re.IGNORECASE)
        line = re.sub(r"[\x00-\x1f\x7f]", " ", line)
        sanitized.append(line)
    excerpt = " | ".join(sanitized)
    return excerpt[:limit]


def run_logged(command: list[str], logfile: Path, label: str) -> tuple[int, str]:
    logfile.parent.mkdir(parents=True, exist_ok=True)
    with logfile.open("w", encoding="utf-8", errors="replace") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                text=True, check=False)
    detail = tail(logfile)
    print(f"[recomp] {label}: {'OK' if result.returncode == 0 else f'код {result.returncode}'}")
    if result.returncode and detail:
        print(detail, file=sys.stderr)
    return result.returncode, detail


def parse_address(value: object) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"некорректный адрес функции: {value!r}")


def normalize_nid(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        try:
            number = int(text, 0) if text.lower().startswith("0x") else int(text, 16)
        except ValueError:
            return None
    else:
        return None
    if not 0 <= number <= 0xFFFFFFFF:
        return None
    return f"{number:08X}"


def normalize_import_records(value: object) -> tuple[list[dict], bool]:
    if not isinstance(value, list):
        return [], False
    records = []
    complete = True
    for item in value:
        if not isinstance(item, dict):
            records.append({"library": None, "nid": None, "stub": None})
            complete = False
            continue
        library = item.get("library")
        nid = normalize_nid(item.get("nid"))
        try:
            stub = parse_address(item.get("stub"))
            if not 0 <= stub <= 0xFFFFFFFF:
                stub = None
        except (TypeError, ValueError):
            stub = None
        if (not isinstance(library, str) or not library.strip() or
                library.strip() == "?" or nid is None or stub is None):
            complete = False
        records.append({
            "library": library.strip() if isinstance(library, str) else None,
            "nid": nid,
            "stub": f"0x{stub:08X}" if stub is not None else None,
        })
    return records, complete


def flatten_prx_imports(value: object) -> tuple[list[dict], bool]:
    if not isinstance(value, dict):
        return [], False
    records = []
    complete = True
    for library, imports in value.items():
        if not isinstance(library, str) or not library.strip() or library.strip() == "?" or not isinstance(imports, dict):
            complete = False
            continue
        for raw_nid, raw_stub in imports.items():
            nid = normalize_nid(raw_nid)
            try:
                stub = parse_address(raw_stub)
            except (TypeError, ValueError):
                stub = None
            if nid is None or stub is None or not 0 <= stub <= 0xFFFFFFFF:
                complete = False
            records.append({
                "library": library.strip(),
                "nid": nid,
                "stub": f"0x{stub:08X}" if stub is not None and 0 <= stub <= 0xFFFFFFFF else None,
            })
    return records, complete


def flatten_prx_exports(value: object, symbol_prefix: str) -> tuple[list[dict], bool]:
    if not isinstance(value, dict):
        return [], False
    libraries = value.get("exports")
    opd_to_code = value.get("opd_to_code")
    if not isinstance(libraries, dict) or not isinstance(opd_to_code, dict):
        return [], False
    code_by_opd = {}
    complete = True
    for raw_opd, raw_code in opd_to_code.items():
        try:
            opd = parse_address(raw_opd)
            code = parse_address(raw_code)
            if not 0 <= opd <= 0xFFFFFFFF or not 0 <= code <= 0xFFFFFFFF:
                complete = False
                continue
            code_by_opd[opd] = code
        except (TypeError, ValueError):
            complete = False
    records = []
    for library, exports in libraries.items():
        if (not isinstance(library, str) or not library.strip() or
                library.strip() == "?" or not isinstance(exports, dict)):
            complete = False
            continue
        for raw_nid, raw_opd in exports.items():
            nid = normalize_nid(raw_nid)
            try:
                opd = parse_address(raw_opd)
            except (TypeError, ValueError):
                opd = None
            code = code_by_opd.get(opd) if opd is not None else None
            if nid is None or opd is None or code is None:
                complete = False
            records.append({
                "library": library.strip(),
                "nid": nid,
                "opd": f"0x{opd:08X}" if opd is not None and 0 <= opd <= 0xFFFFFFFF else None,
                "code": f"0x{code:08X}" if code is not None else None,
                "symbol": f"{symbol_prefix}func_{code:08X}" if code is not None else None,
            })
    return records, complete


def _load_ps3_elf_parser(parser_path: Path):
    if not parser_path.is_file():
        raise PipelineError(f"ELF parser не найден: {parser_path}")
    spec = importlib.util.spec_from_file_location("_ps3recomp_elf_parser", parser_path)
    if spec is None or spec.loader is None:
        raise PipelineError(f"не удалось загрузить ELF parser: {parser_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _map_elf_vaddr_range(elf, parser, start: int, end: int) -> tuple[int, int] | None:
    if start < 0 or end <= start:
        return None
    file_base = int(getattr(elf, "elf_offset", 0))
    file_size = len(elf.raw_data)
    for segment in elf.program_headers:
        if getattr(segment, "p_type", None) != parser.PT_LOAD:
            continue
        vaddr = int(segment.p_vaddr)
        filesz = int(segment.p_filesz)
        if vaddr <= start < vaddr + filesz and end <= vaddr + filesz:
            offset_start = file_base + int(segment.p_offset) + start - vaddr
            offset_end = file_base + int(segment.p_offset) + end - vaddr
            if 0 <= offset_start < offset_end <= file_size:
                return offset_start, offset_end
    return None


def _validate_elf_table(elf, parser, entries: object, start: int, end: int,
                        min_entry_size: int, label: str) -> list[str]:
    errors = []
    if not isinstance(entries, list):
        return [f"ELF {label} table parser did not return a list"]
    if start == end:
        if entries:
            errors.append(f"ELF {label} table has entries but an empty declared range")
        if not 0 <= start <= 0xFFFFFFFF:
            errors.append(f"ELF {label} table has invalid empty-range pointer 0x{start:X}")
        return errors
    if not 0 < start < end <= 0xFFFFFFFF:
        return [f"ELF {label} table has invalid range 0x{start:X}..0x{end:X}"]
    mapped = _map_elf_vaddr_range(elf, parser, start, end)
    if mapped is None:
        return [f"ELF {label} table range is not fully backed by a PT_LOAD file segment"]
    expected_size = mapped[1] - mapped[0]
    sizes = []
    for index, entry in enumerate(entries):
        size = getattr(entry, "size", None)
        if isinstance(size, bool) or not isinstance(size, int) or size < min_entry_size:
            errors.append(f"ELF {label} table entry {index} has invalid size {size!r}")
            continue
        sizes.append(size)
        name = getattr(entry, "name_str", None)
        if not isinstance(name, str) or not name.strip() or name.strip().startswith("(ptr "):
            errors.append(f"ELF {label} table entry {index} has no resolved library name")
        counts = [getattr(entry, field, None) for field in
                  ("num_funcs", "num_vars", "num_tlsvars")]
        if any(isinstance(count, bool) or not isinstance(count, int) or count < 0
               for count in counts):
            errors.append(f"ELF {label} table entry {index} has invalid symbol counts")
            continue
        total = sum(counts)
        nids = getattr(entry, "nids", None)
        addrs = getattr(entry, "addrs", None)
        if not isinstance(nids, list) or not isinstance(addrs, list) or len(nids) != total or len(addrs) != total:
            errors.append(f"ELF {label} table entry {index} has incomplete NID/address arrays")
    if sum(sizes) != expected_size:
        errors.append(f"ELF {label} table entries cover {sum(sizes)} bytes, declared range is {expected_size} bytes")
    return errors


def _read_elf_u32_table(elf, parser, address: int, count: int) -> list[int] | None:
    if address <= 0 or count <= 0 or count > 4096:
        return None
    mapped = _map_elf_vaddr_range(elf, parser, address, address + count * 4)
    if mapped is None:
        return None
    return [int.from_bytes(elf.raw_data[offset:offset + 4], "big")
            for offset in range(mapped[0], mapped[1], 4)]


def _table_span_count(start: int, sorted_starts: list[int], fallback: int | None) -> int | None:
    next_starts = [value for value in sorted_starts if value > start]
    end = min(next_starts) if next_starts else fallback
    if end is None or end <= start or (end - start) % 4:
        return None
    count = (end - start) // 4
    return count if 0 < count <= 4096 else None


def _infer_eboot_import_function_counts(entries: list, fallback: int) -> dict[int, int]:
    """Mirror the pinned ppu_loader's PSL1GHT zero-count table inference."""
    nid_starts = sorted({int(entry.nid_table_ptr) for entry in entries
                         if getattr(entry, "nid_table_ptr", 0)})
    stub_starts = sorted({int(entry.stub_table_ptr) for entry in entries
                          if getattr(entry, "stub_table_ptr", 0)})
    inferred = {}
    for index, entry in enumerate(entries):
        if (getattr(entry, "num_funcs", 0) != 0 or
                not getattr(entry, "nid_table_ptr", 0) or
                not getattr(entry, "stub_table_ptr", 0)):
            continue
        candidates = [count for count in (
            _table_span_count(int(entry.nid_table_ptr), nid_starts, fallback),
            _table_span_count(int(entry.stub_table_ptr), stub_starts, None),
        ) if count is not None]
        if candidates:
            inferred[index] = min(candidates)
    return inferred


def _validate_eboot_import_inventory(elf, parser, entries: list,
                                     loader_imports: list[dict], table_start: int
                                     ) -> tuple[bool, bool, list[str]]:
    errors = []
    actual = Counter()
    for item in loader_imports:
        library = item.get("library")
        nid = normalize_nid(item.get("nid"))
        try:
            stub = parse_address(item.get("stub"))
        except (TypeError, ValueError):
            stub = None
        if (not isinstance(library, str) or not library.strip() or nid is None or
                stub is None or not 0 <= stub <= 0xFFFFFFFF):
            errors.append("ppu_loader returned an invalid EBOOT import record")
            continue
        actual[(library.strip().casefold(), nid, stub)] += 1

    inferred_counts = _infer_eboot_import_function_counts(entries, table_start)
    inference_used = False
    expected = Counter()
    for index, entry in enumerate(entries):
        library = getattr(entry, "name_str", None)
        if not isinstance(library, str) or not library.strip():
            errors.append(f"EBOOT import table entry {index} has no resolved library name")
            continue
        library_key = library.strip().casefold()
        num_funcs = getattr(entry, "num_funcs", 0)
        num_vars = getattr(entry, "num_vars", 0)
        num_tlsvars = getattr(entry, "num_tlsvars", 0)
        if num_vars or num_tlsvars:
            errors.append(f"EBOOT import table entry {index} contains unsupported data imports")
            continue
        count = num_funcs
        has_nid_table = bool(getattr(entry, "nid_table_ptr", 0))
        has_stub_table = bool(getattr(entry, "stub_table_ptr", 0))
        if count == 0 and (has_nid_table or has_stub_table):
            if not (has_nid_table and has_stub_table):
                errors.append(f"EBOOT import table entry {index} has only one symbol-table pointer")
                continue
            count = inferred_counts.get(index, 0)
            inference_used = True
            if not count:
                errors.append(f"EBOOT import table entry {index} has an uninferable function count")
                continue
        if count == 0:
            continue

        nids = entry.nids[:count] if len(entry.nids) >= count else _read_elf_u32_table(
            elf, parser, int(entry.nid_table_ptr), count)
        stubs = entry.addrs[:count] if len(entry.addrs) >= count else _read_elf_u32_table(
            elf, parser, int(entry.stub_table_ptr), count)
        if nids is None or stubs is None or len(nids) != count or len(stubs) != count:
            errors.append(f"EBOOT import table entry {index} has unreadable NID/stub arrays")
            continue
        for raw_nid, raw_stub in zip(nids, stubs):
            nid = normalize_nid(raw_nid)
            try:
                stub = int(raw_stub)
            except (TypeError, ValueError):
                stub = -1
            if nid is None or not 0 <= stub <= 0xFFFFFFFF:
                errors.append(f"EBOOT import table entry {index} has an invalid function import")
                continue
            expected[(library_key, nid, stub)] += 1

    if actual != expected:
        missing = list((expected - actual).items())[:10]
        unexpected = list((actual - expected).items())[:10]
        if missing:
            errors.append(f"ppu_loader omitted or changed EBOOT imports: {missing}")
        if unexpected:
            errors.append(f"ppu_loader returned imports absent from EBOOT table: {unexpected}")
    return not errors, inference_used, errors


def inspect_eboot_prx_tables(elf, parser, functions: list[dict],
                             loader_imports: list[dict]) -> tuple[list[dict], dict]:
    metadata = {
        "param_segment_count": 0,
        "export_table_entries": 0,
        "function_exports": 0,
        "non_function_exports": 0,
        "imports_complete": False,
        "import_count_inference_used": False,
        "exports_complete": False,
        "errors": [],
    }
    exports = []
    header = getattr(elf, "elf_header", None)
    if header is None or getattr(header, "e_type", None) != parser.ET_EXEC:
        metadata["errors"].append("decrypted EBOOT is not ELF ET_EXEC")
        return exports, metadata
    if not getattr(header, "is64", False) or not getattr(header, "big_endian", False):
        metadata["errors"].append("EBOOT export parser requires ELF64 big-endian")
        return exports, metadata

    proc_headers = [segment for segment in elf.program_headers
                    if getattr(segment, "p_type", None) == parser.PT_PROC_PRX_PARAM]
    valid_headers = []
    for segment in proc_headers:
        offset = int(getattr(segment, "p_offset", -1))
        size = int(getattr(segment, "p_filesz", 0))
        if offset < 0 or size < 0x20 or offset + 0x20 > len(elf.raw_data):
            continue
        magic = struct.unpack_from(">I", elf.raw_data, offset + 4)[0]
        if magic == parser.PROC_PRX_PARAM_MAGIC:
            valid_headers.append(segment)
    metadata["param_segment_count"] = len(valid_headers)
    if len(valid_headers) != 1 or getattr(elf, "module_info", None) is None:
        metadata["errors"].append(
            f"expected one valid PT_PROC_PRX_PARAM, found {len(valid_headers)}")
        return exports, metadata

    param_offset = int(valid_headers[0].p_offset)
    pointers = struct.unpack_from(">IIII", elf.raw_data, param_offset + 16)
    module_info = elf.module_info
    parsed_pointers = (module_info.exports_start, module_info.exports_end,
                       module_info.imports_start, module_info.imports_end)
    if tuple(pointers) != tuple(parsed_pointers):
        metadata["errors"].append("ELF parser's EBOOT table pointers disagree with PT_PROC_PRX_PARAM")
        return exports, metadata

    export_errors = _validate_elf_table(
        elf, parser, getattr(elf, "exports", None), module_info.exports_start,
        module_info.exports_end, parser.PRXExportEntry.SIZE_MIN, "export")
    import_table_errors = _validate_elf_table(
        elf, parser, getattr(elf, "imports", None), module_info.imports_start,
        module_info.imports_end, parser.PRXImportEntry.SIZE_MIN, "import")
    metadata["export_table_entries"] = len(getattr(elf, "exports", []))
    metadata["errors"].extend(export_errors)
    metadata["errors"].extend(import_table_errors)

    imports_valid, inference_used, import_errors = _validate_eboot_import_inventory(
        elf, parser, getattr(elf, "imports", []), loader_imports,
        module_info.imports_start)
    metadata["import_count_inference_used"] = inference_used
    metadata["errors"].extend(import_errors)
    metadata["imports_complete"] = not import_table_errors and imports_valid

    function_records = {}
    functions_by_code: dict[int, list[dict]] = {}
    for function in functions:
        if not isinstance(function, dict):
            metadata["errors"].append("ppu_loader function inventory contains a non-object")
            continue
        try:
            start = parse_address(function["start"])
            opd = parse_address(function["opd"]) if function.get("opd") is not None else None
            toc = parse_address(function["toc"]) if function.get("toc") is not None else None
        except (KeyError, TypeError, ValueError):
            metadata["errors"].append("ppu_loader function inventory contains an invalid OPD record")
            continue
        if not 0 <= start <= 0xFFFFFFFF or (opd is not None and not 0 <= opd <= 0xFFFFFFFF):
            metadata["errors"].append("ppu_loader function inventory address is out of range")
            continue
        record = {"start": start, "opd": opd, "toc": toc}
        functions_by_code.setdefault(start, []).append(record)
        if opd is not None:
            previous = function_records.get(opd)
            if previous is not None and previous["start"] != start:
                metadata["errors"].append(f"ppu_loader has conflicting functions for OPD 0x{opd:08X}")
            function_records[opd] = record

    for entry in getattr(elf, "exports", []):
        library = getattr(entry, "name_str", "")
        num_funcs = getattr(entry, "num_funcs", 0)
        num_vars = getattr(entry, "num_vars", 0)
        num_tlsvars = getattr(entry, "num_tlsvars", 0)
        metadata["non_function_exports"] += num_vars + num_tlsvars
        if num_vars or num_tlsvars:
            metadata["errors"].append(f"EBOOT export table entry contains unsupported data exports: {library}")
        if num_funcs == 0 and (entry.nid_table_ptr or entry.stub_table_ptr):
            metadata["errors"].append(f"EBOOT export table entry has symbol pointers but zero function count: {library}")
        for index in range(num_funcs):
            nid = normalize_nid(entry.nids[index])
            opd = int(entry.addrs[index])
            function = function_records.get(opd)
            if function is None:
                mapped = _map_elf_vaddr_range(elf, parser, opd, opd + 8)
                if mapped is not None:
                    code, toc = struct.unpack_from(">II", elf.raw_data, mapped[0])
                    candidates = functions_by_code.get(code, [])
                    toc_matches = [item for item in candidates
                                   if item["toc"] is None or item["toc"] == toc]
                    if len(toc_matches) == 1:
                        function = toc_matches[0]
            code = function["start"] if function is not None else None
            if nid is None or code is None:
                metadata["errors"].append(
                    f"EBOOT export {library}:{entry.nids[index]!r} does not map to a lifted function")
            exports.append({
                "library": library.strip() if isinstance(library, str) else library,
                "nid": nid,
                "opd": f"0x{opd:08X}",
                "code": f"0x{code:08X}" if code is not None else None,
                "symbol": f"func_{code:08X}" if code is not None else None,
            })
    metadata["function_exports"] = len(exports)
    metadata["exports_complete"] = (
        not export_errors and metadata["non_function_exports"] == 0 and not any(
            error.startswith("EBOOT export") or error.startswith("ELF export table") or
            error.startswith("ppu_loader function inventory") for error in metadata["errors"]))
    return exports, metadata


def scan_eboot_prx_tables(elf_path: Path, parser_path: Path, functions: list[dict],
                          loader_imports: list[dict]) -> tuple[list[dict], dict]:
    try:
        parser = _load_ps3_elf_parser(parser_path)
        elf = parser.ELFFile(str(elf_path))
        elf.load()
        return inspect_eboot_prx_tables(elf, parser, functions, loader_imports)
    except Exception as exc:  # untrusted game binaries must fail closed, not abort manifest creation
        return [], {
            "param_segment_count": 0,
            "export_table_entries": 0,
            "function_exports": 0,
            "non_function_exports": 0,
            "imports_complete": False,
            "import_count_inference_used": False,
            "exports_complete": False,
            "errors": [f"{type(exc).__name__}: {exc}"],
        }


def _collect_prx_function_pairs(entries: list, label: str) -> tuple[Counter, int, list[str]]:
    pairs = Counter()
    non_function_count = 0
    errors = []
    for index, entry in enumerate(entries):
        library = getattr(entry, "name_str", None)
        if (not isinstance(library, str) or not library.strip() or
                library.strip() == "?" or library.strip().startswith("(ptr ")):
            errors.append(f"PRX {label} table entry {index} has no resolved library name")
            continue
        num_funcs = getattr(entry, "num_funcs", 0)
        num_vars = getattr(entry, "num_vars", 0)
        num_tlsvars = getattr(entry, "num_tlsvars", 0)
        non_function_count += num_vars + num_tlsvars
        if num_vars or num_tlsvars:
            errors.append(f"PRX {label} table entry {index} contains unsupported data symbols")
        if num_funcs == 0 and (getattr(entry, "nid_table_ptr", 0) or
                               getattr(entry, "stub_table_ptr", 0)):
            errors.append(f"PRX {label} table entry {index} has symbol pointers but zero function count")
        if len(getattr(entry, "nids", [])) < num_funcs or len(getattr(entry, "addrs", [])) < num_funcs:
            errors.append(f"PRX {label} table entry {index} has incomplete function arrays")
            continue
        for offset in range(num_funcs):
            nid = normalize_nid(entry.nids[offset])
            try:
                address = int(entry.addrs[offset])
            except (TypeError, ValueError, IndexError):
                address = -1
            if nid is None or not 0 <= address <= 0xFFFFFFFF:
                errors.append(f"PRX {label} table entry {index} has an invalid function symbol")
                continue
            pairs[(library.strip().casefold(), nid)] += 1
    return pairs, non_function_count, errors


def inspect_prx_module_tables(elf_path: Path, parser_path: Path,
                              lifted_exports: list[dict], lifted_imports: list[dict],
                              function_addresses: set[int]) -> dict:
    metadata = {
        "export_table_entries": 0,
        "import_table_entries": 0,
        "function_exports": 0,
        "function_imports": 0,
        "non_function_exports": 0,
        "non_function_imports": 0,
        "exports_complete": False,
        "imports_complete": False,
        "errors": [],
    }
    try:
        parser = _load_ps3_elf_parser(parser_path)
        elf = parser.ELFFile(str(elf_path))
        elf.load()
    except Exception as exc:
        metadata["errors"].append(f"{type(exc).__name__}: {exc}")
        return metadata

    header = getattr(elf, "elf_header", None)
    if (header is None or getattr(header, "e_type", None) != parser.ET_SCE_PPURELEXEC or
            not getattr(header, "is64", False) or not getattr(header, "big_endian", False)):
        metadata["errors"].append("decrypted PRX is not a supported ELF64 big-endian SCE_PPURELEXEC")
        return metadata
    module_info = getattr(elf, "module_info", None)
    if module_info is None:
        metadata["errors"].append("PRX module-info/export/import table pointers were not found")
        return metadata

    export_table_errors = _validate_elf_table(
        elf, parser, getattr(elf, "exports", None), module_info.exports_start,
        module_info.exports_end, parser.PRXExportEntry.SIZE_MIN, "PRX export")
    import_table_errors = _validate_elf_table(
        elf, parser, getattr(elf, "imports", None), module_info.imports_start,
        module_info.imports_end, parser.PRXImportEntry.SIZE_MIN, "PRX import")
    export_pairs, non_function_exports, export_errors = _collect_prx_function_pairs(
        getattr(elf, "exports", []), "export")
    import_pairs, non_function_imports, import_errors = _collect_prx_function_pairs(
        getattr(elf, "imports", []), "import")
    metadata["export_table_entries"] = len(getattr(elf, "exports", []))
    metadata["import_table_entries"] = len(getattr(elf, "imports", []))
    metadata["function_exports"] = sum(export_pairs.values())
    metadata["function_imports"] = sum(import_pairs.values())
    metadata["non_function_exports"] = non_function_exports
    metadata["non_function_imports"] = non_function_imports
    metadata["errors"].extend(export_table_errors)
    metadata["errors"].extend(import_table_errors)
    metadata["errors"].extend(export_errors)
    metadata["errors"].extend(import_errors)

    lifted_export_pairs = Counter()
    lifted_export_valid = True
    for item in lifted_exports:
        if not isinstance(item, dict) or not isinstance(item.get("library"), str):
            lifted_export_valid = False
            metadata["errors"].append("lift_prx export inventory contains an invalid record")
            continue
        nid = normalize_nid(item.get("nid"))
        code = normalize_nid(item.get("code"))
        if nid is None or code is None:
            lifted_export_valid = False
            metadata["errors"].append("lift_prx export inventory contains an invalid NID/code address")
            continue
        if int(code, 16) not in function_addresses:
            lifted_export_valid = False
            metadata["errors"].append(f"PRX export {item['library']}:{nid} is absent from the function inventory")
        lifted_export_pairs[(item["library"].strip().casefold(), nid)] += 1

    lifted_import_pairs = Counter()
    lifted_import_valid = True
    for item in lifted_imports:
        if not isinstance(item, dict) or not isinstance(item.get("library"), str):
            lifted_import_valid = False
            metadata["errors"].append("lift_prx import inventory contains an invalid record")
            continue
        nid = normalize_nid(item.get("nid"))
        if nid is None:
            lifted_import_valid = False
            metadata["errors"].append("lift_prx import inventory contains an invalid NID")
            continue
        lifted_import_pairs[(item["library"].strip().casefold(), nid)] += 1

    if export_pairs != lifted_export_pairs:
        metadata["errors"].append("lift_prx export NID/library inventory differs from the decrypted PRX table")
    if import_pairs != lifted_import_pairs:
        metadata["errors"].append("lift_prx import NID/library inventory differs from the decrypted PRX table")

    metadata["exports_complete"] = (
        not export_table_errors and not export_errors and lifted_export_valid and
        export_pairs == lifted_export_pairs)
    metadata["imports_complete"] = (
        not import_table_errors and not import_errors and lifted_import_valid and
        import_pairs == lifted_import_pairs)
    return metadata


def scan_prx_module_tables(elf_path: Path, parser_path: Path,
                           lifted_exports: list[dict], lifted_imports: list[dict],
                           function_addresses: set[int]) -> dict:
    return inspect_prx_module_tables(elf_path, parser_path, lifted_exports,
                                     lifted_imports, function_addresses)


def resolve_module_dependencies(
        modules: list[dict], hle_nids: set[str],
        hle_symbol_candidates: dict[tuple[str, str], dict[str, str]] | None = None) -> dict:
    exports_by_key: dict[tuple[str, str], list[dict]] = {}
    hle_symbol_candidates = hle_symbol_candidates or {}
    inventory_complete = True
    eboot_modules = [module for module in modules if module.get("kind") == "EBOOT"]
    eboot_exports_scanned = bool(eboot_modules) and all(
        module.get("export_inventory_complete") is True for module in eboot_modules)
    if not eboot_exports_scanned:
        inventory_complete = False
    export_count = 0
    for module in modules:
        if module.get("import_inventory_complete") is not True:
            inventory_complete = False
        if module.get("kind") == "PRX" and module.get("export_inventory_complete") is not True:
            inventory_complete = False
        exports = module.get("exports")
        if not isinstance(exports, list):
            inventory_complete = False
            continue
        for export in exports:
            if not isinstance(export, dict) or not isinstance(export.get("library"), str):
                inventory_complete = False
                continue
            normalized_nid = normalize_nid(export.get("nid"))
            if normalized_nid is None:
                inventory_complete = False
                continue
            key = (export["library"].casefold(), normalized_nid)
            exports_by_key.setdefault(key, []).append({**export, "nid": normalized_nid,
                                                       "module": module.get("path")})
            export_count += 1

    edges = []
    hle_import_nids: set[str] = set()
    matched_module_exports = 0
    unresolved_imports = 0
    ambiguous_imports = 0
    for module in modules:
        imports = module.get("imports")
        if not isinstance(imports, list):
            inventory_complete = False
            continue
        for imported in imports:
            if not isinstance(imported, dict):
                inventory_complete = False
                unresolved_imports += 1
                continue
            library = imported.get("library")
            nid = normalize_nid(imported.get("nid"))
            if not isinstance(library, str) or nid is None:
                inventory_complete = False
                unresolved_imports += 1
                edges.append({"from": module.get("path"), "library": library,
                              "nid": imported.get("nid"), "status": "invalid-import-record"})
                continue
            key = (library.casefold(), nid)
            candidates = exports_by_key.get(key, [])
            edge = {"from": module.get("path"), "library": library, "nid": nid,
                    "stub": imported.get("stub")}
            # Candidate-name metadata only improves diagnostics; handler status
            # still depends exclusively on the export inventory and registered HLE set.
            symbol_candidate = hle_symbol_candidates.get(key)
            if isinstance(symbol_candidate, dict):
                edge["symbol_candidate"] = symbol_candidate.get("symbol")
                edge["symbol_candidate_source"] = symbol_candidate.get("source")
            if len(candidates) == 1:
                target = candidates[0]
                edge.update({"status": "matched-export-not-linked",
                             "to": target.get("module"), "symbol": target.get("symbol")})
                matched_module_exports += 1
            elif len(candidates) > 1:
                edge.update({"status": "ambiguous-export",
                             "targets": sorted(str(item.get("module")) for item in candidates)})
                ambiguous_imports += 1
            elif nid in hle_nids:
                edge["status"] = "hle-handler"
                hle_import_nids.add(nid)
            else:
                edge["status"] = "unresolved"
                hle_import_nids.add(nid)
                unresolved_imports += 1
            edges.append(edge)

    return {
        "inventory_complete": inventory_complete,
        "eboot_exports_scanned": eboot_exports_scanned,
        "import_records": len(edges),
        "prx_exports": export_count,
        "matched_module_exports": matched_module_exports,
        "internal_imports_unlinked": matched_module_exports,
        "unresolved_imports": unresolved_imports,
        "ambiguous_imports": ambiguous_imports,
        "hle_import_nids": sorted(hle_import_nids),
        "edges": edges,
    }


def safe_extract_record(report: dict, extracted_root: Path, expected_hash: str | None) -> Path:
    relative = report.get("path")
    if not isinstance(relative, str) or not relative:
        raise PipelineError("в iso-report отсутствует корректный путь модуля")
    source = safe_iso_path(extracted_root, relative)
    if not source.is_file():
        raise PipelineError(f"модуль не извлечён: {relative}")
    if expected_hash and sha256_file(source).lower() != expected_hash.lower():
        raise PipelineError(f"SHA-256 извлечённого модуля не совпал с iso-report: {relative}")
    return source


def decode_module(source: Path, destination: Path, *, unfself_tool: Path,
                  decrypt_tool: Path | None, keys: Path | None, log_dir: Path,
                  label: str, rap: Path | None = None) -> tuple[Path, str]:
    """Пропустить ELF, распаковать debug fSELF или расшифровать retail SELF."""
    log_dir.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as stream:
        magic = stream.read(4)
    if magic == b"\x7fELF":
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        return destination, "plain-ELF"
    if magic != b"SCE\x00":
        raise PipelineError(f"{label}: неизвестная сигнатура {magic.hex()}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    info_log = log_dir / f"{label}.self-info.log"
    result = subprocess.run([sys.executable, str(unfself_tool), str(source), "--info"],
                            capture_output=True, text=True, check=False)
    info_text = (result.stdout or "") + (result.stderr or "")
    info_log.write_text(info_text, encoding="utf-8", errors="replace")
    if result.returncode == 0 and "debug/fSELF - no keys needed" in info_text:
        code, detail = run_logged([sys.executable, str(unfself_tool), str(source),
                                  "--output", str(destination)],
                                 log_dir / f"{label}.unfself.log", f"{label}: распаковка debug fSELF")
        method = "ps3recomp-unfself"
    else:
        if decrypt_tool is None or keys is None or not keys.is_file():
            raise PipelineError(f"{label}: retail SELF зашифрован, но нет decrypt_self.py/файла ключей")
        decrypt_cmd = [sys.executable, str(decrypt_tool), str(source),
                       "--output", str(destination), "--keys", str(keys)]
        if rap is not None:
            decrypt_cmd += ["--rap", str(rap)]
        code, detail = run_logged(decrypt_cmd,
                                  log_dir / f"{label}.decrypt.log", f"{label}: расшифровка SELF")
        method = "MIT decrypt_self.py (retail SELF)"
    output_exists = destination.is_file()
    if code != 0 or not output_exists:
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        excerpt = safe_diagnostic_excerpt(detail)
        suffix = f"; диагностика: {excerpt}" if excerpt else "; подробность отсутствует в логе"
        raise PipelineError(
            f"{label}: преобразование SELF завершилось ошибкой "
            f"(код инструмента={code}, ELF создан={str(output_exists).lower()}){suffix}")
    with destination.open("rb") as stream:
        if stream.read(4) != b"\x7fELF":
            raise PipelineError(f"{label}: результат SELF не является ELF")
    return destination, method


def scan_lift_output(output_dir: Path, expected_addresses: set[int]) -> dict:
    source_files = sorted(list(output_dir.glob("*.c")) + list(output_dir.glob("*.cpp")))
    if not source_files:
        raise PipelineError("ppu_lifter не создал C/C++-файлы")
    emitted: set[int] = set()
    todo_count = encoded_todo_count = unsupported_spr_count = missing_cont_count = external_count = 0
    unsupported_spr_operands = Counter()
    todo_mnemonics: Counter[str] = Counter()
    ppu_data_count = 0
    ppu_data_primaries: Counter[str] = Counter()
    todo_rpcs3_invalid_count = 0
    try:
        from ppu_isa_table import (
            build_decode_table as _ppu_build_decode_table,
            rpcs3_instruction_name as _rpcs3_name,
        )
        _rpcs3_decode_table = _ppu_build_decode_table()
    except Exception:
        _rpcs3_name = None
        _rpcs3_decode_table = None
    opcode_groups: Counter[str] = Counter()
    opcode_group_encodings: dict[str, Counter[int]] = {}
    reference_mnemonics: Counter[str] = Counter()
    reference_group_mnemonics: Counter[str] = Counter()
    reference_by_group: dict[str, Counter[str]] = {}
    encoded_words: Counter[int] = Counter()
    generic_qemu_attn_matches = 0
    group_generic_qemu_attn_matches: Counter[str] = Counter()
    reference_decoder, reference_version = _create_ppc_reference_disassembler()
    reference_decoded_count = 0
    for source in source_files:
        with source.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = FUNCTION_DEF.match(line)
                if match:
                    emitted.add(int(match.group(1), 16))
                for todo in TODO_INSTRUCTION.finditer(line):
                    todo_count += 1
                    comment_end = line.find("*/", todo.end())
                    comment = line[todo.start():comment_end if comment_end >= 0 else len(line)]
                    mnemonic = TODO_MNEMONIC.search(comment)
                    todo_mnemonic = mnemonic.group(1) if mnemonic else "unknown"
                    if mnemonic:
                        todo_mnemonics[todo_mnemonic] += 1
                    encoding = TODO_ENCODING.search(comment)
                    if encoding:
                        encoded_todo_count += 1
                        raw = int(encoding.group(1), 16)
                        encoded_words[raw] += 1
                        group = instruction_opcode_group(raw)
                        opcode_groups[group] += 1
                        opcode_group_encodings.setdefault(group, Counter())[raw] += 1
                        if raw == QEMU_ATTN_EXACT_WORD:
                            generic_qemu_attn_matches += 1
                            group_generic_qemu_attn_matches[group] += 1
                        if reference_decoder is not None:
                            address = TODO_ADDRESS.search(comment)
                            pc = int(address.group(1), 16) if address else 0
                            try:
                                decoded = next(reference_decoder.disasm(
                                    raw.to_bytes(4, "big"), pc, count=1), None)
                            except Exception:
                                decoded = None
                            reference_mnemonic = (
                                decoded.mnemonic.lower() if decoded is not None else "unrecognized")
                            if decoded is not None:
                                reference_decoded_count += 1
                            reference_mnemonics[reference_mnemonic] += 1
                            reference_by_group.setdefault(group, Counter())[reference_mnemonic] += 1
                            reference_group_mnemonics[
                                f"{group}:{reference_mnemonic}"] += 1
                        if _rpcs3_name is not None and _rpcs3_name(
                                raw, _rpcs3_decode_table) is None:
                            todo_rpcs3_invalid_count += 1
                for data in PPU_DATA_MARKER.finditer(line):
                    ppu_data_count += 1
                    ppu_data_primaries[f"op{data.group(1).upper()}"] += 1
                spr_hit = UNSUPPORTED_SPR.search(line)
                if spr_hit:
                    unsupported_spr_count += 1
                    operands = UNSUPPORTED_SPR_OPERANDS.search(line)
                    if operands:
                        unsupported_spr_operands[operands.group(1).strip()] += 1
                continuation = CONTINUATION_ADDRESS.search(line)
                if continuation:
                    missing_cont_count += 1
    header = output_dir / "ppu_recomp.h"
    if header.is_file():
        with header.open("r", encoding="utf-8", errors="replace") as stream:
            external_count = sum(1 for line in stream if EXTERNAL_TARGET.search(line))
    missing_function_count = len(expected_addresses - emitted)
    opcode_group_details = {}
    for group, total in sorted(
            opcode_groups.items(), key=lambda item: (-item[1], item[0])):
        group_encodings = opcode_group_encodings[group]
        group_reference = reference_by_group.get(group, Counter())
        recognized_by_reference = sum(
            count for mnemonic, count in group_reference.items()
            if mnemonic != "unrecognized")
        decoded_mnemonics = {
            mnemonic: count for mnemonic, count in sorted(
                ((mnemonic, count) for mnemonic, count in group_reference.items()
                 if mnemonic != "unrecognized"),
                key=lambda item: (-item[1], item[0]))[:6]
        }
        # Только имена ISA (без сырых слов кодировки — инвариант диагностики).
        top_names = []
        for raw_word, repeat in group_encodings.most_common(6):
            name = None
            if _rpcs3_name is not None and _rpcs3_decode_table is not None:
                try:
                    name = _rpcs3_name(raw_word, _rpcs3_decode_table)
                except Exception:
                    name = None
            top_names.append({"isa_name": name or "unnamed", "count": repeat})
        opcode_group_details[group] = {
            "count": total,
            "distinct_encoding_count": len(group_encodings),
            "top_encodings": top_names,
            "zero_encoding_count": group_encodings.get(0, 0),
            "max_encoding_repeat_count": max(group_encodings.values(), default=0),
            "generic_qemu_attn_exact_pattern_match_count": (
                group_generic_qemu_attn_matches.get(group, 0)),
            "reference_decoded_count": recognized_by_reference,
            "reference_unrecognized_count": (
                group_reference.get("unrecognized", 0)
                if reference_decoder is not None else None),
            "reference_decoded_mnemonics": decoded_mnemonics,
        }
    return {
        "functions_found": len(expected_addresses),
        "functions_emitted": len(emitted),
        "functions_matched": len(expected_addresses & emitted),
        "missing_function_count": missing_function_count,
        "unsupported_instruction_count": todo_count,
        "unsupported_instruction_mnemonics": dict(sorted(
            todo_mnemonics.items(), key=lambda item: (-item[1], item[0]))[:20]),
        "unsupported_instruction_encoded_count": encoded_todo_count,
        "unsupported_instruction_unencoded_count": todo_count - encoded_todo_count,
        "unsupported_instruction_distinct_encoding_count": len(encoded_words),
        "unsupported_instruction_zero_encoding_count": encoded_words.get(0, 0),
        "unsupported_instruction_max_encoding_repeat_count": max(
            encoded_words.values(), default=0),
        "unsupported_instruction_generic_qemu_attn_exact_pattern_match_count": (
            generic_qemu_attn_matches),
        "unsupported_instruction_opcode_groups": dict(sorted(
            opcode_groups.items(), key=lambda item: (-item[1], item[0]))),
        "unsupported_instruction_opcode_group_details": opcode_group_details,
        "unsupported_instruction_reference_decoder": (
            f"Capstone {reference_version}" if reference_version else None),
        "unsupported_instruction_reference_decoded_count": reference_decoded_count,
        "unsupported_instruction_reference_unrecognized_count": (
            encoded_todo_count - reference_decoded_count
            if reference_decoder is not None else None),
        "unsupported_instruction_reference_mnemonics": dict(sorted(
            reference_mnemonics.items(), key=lambda item: (-item[1], item[0]))[:24]),
        "unsupported_instruction_reference_group_mnemonics": dict(sorted(
            reference_group_mnemonics.items(), key=lambda item: (-item[1], item[0]))[:64]),
        "ppu_data_word_count": ppu_data_count,
        "ppu_data_word_primaries": dict(sorted(
            ppu_data_primaries.items(), key=lambda item: (-item[1], item[0]))[:16]),
        "ppu_data_word_classifier": "rpcs3-validity@6868dfc2 + strict-SC (Cell authority)",
        "unsupported_instruction_rpcs3_invalid_count": (
            todo_rpcs3_invalid_count if _rpcs3_name is not None else None),
        "unsupported_spr_count": unsupported_spr_count,
        "unsupported_spr_operands": dict(
            unsupported_spr_operands.most_common(16)),
        "missing_continuation_count": missing_cont_count,
        "unresolved_external_target_count": external_count,
        "source_files": len(source_files),
    }


def _read_elf_load_spans(path: Path) -> list[tuple[int, int]]:
    """Read PT_LOAD vaddr/memsz from a decrypted PPC64 big-endian PRX ELF."""
    with path.open("rb") as stream:
        data = stream.read(0x40)
        if len(data) < 0x40 or data[:4] != b"\x7fELF" or data[4:6] != b"\x02\x02":
            raise PipelineError(f"PRX не является ELF64 big-endian: {path.name}")
        if int.from_bytes(data[18:20], "big") != 0x15:
            raise PipelineError(f"PRX не использует e_machine=EM_PPC64: {path.name}")
        phoff = int.from_bytes(data[0x20:0x28], "big")
        phentsize = int.from_bytes(data[0x36:0x38], "big")
        phnum = int.from_bytes(data[0x38:0x3A], "big")
        if phentsize < 0x38 or phnum == 0 or phnum > 4096:
            raise PipelineError(f"некорректная program-header таблица PRX: {path.name}")
        spans = []
        for index in range(phnum):
            stream.seek(phoff + index * phentsize)
            header = stream.read(phentsize)
            if len(header) != phentsize:
                raise PipelineError(f"обрезана program-header таблица PRX: {path.name}")
            if int.from_bytes(header[0:4], "big") == 1:
                vaddr = int.from_bytes(header[0x10:0x18], "big")
                memsz = int.from_bytes(header[0x28:0x30], "big")
                if memsz:
                    spans.append((vaddr, vaddr + memsz))
    if not spans:
        raise PipelineError(f"в PRX нет PT_LOAD сегментов: {path.name}")
    if max(end for _, end in spans) > 0x10000000:
        raise PipelineError(f"слишком большой адресный диапазон PRX для безопасного лифтинга: {path.name}")
    return spans


def _elf_exec_sections_end(path: Path) -> int | None:
    """End of the last SHF_EXECINSTR section (sh_addr+sh_size).

    This is the value ppu_lifter.py's --code-end expects: the end of the last
    executable *section*, not of the R-X segment. Games pack .rodata into the
    same PT_LOAD as .text; with the segment end as the bound, jump-table
    targets inside .rodata get promoted to bogus functions and the whole data
    region lifts as TODO instructions (Contrast EBOOT: 2.6M TODO, 37912
    emitted functions vs 19174 OPD functions)."""
    with path.open("rb") as stream:
        data = stream.read(0x40)
        if len(data) < 0x40 or data[:4] != b"\x7fELF" or data[4] != 2:
            return None
        big = data[5] == 2
        def u16(off): return int.from_bytes(data[off:off + 2], "big" if big else "little")
        def u64(off): return int.from_bytes(data[off:off + 8], "big" if big else "little")
        shoff = u64(0x28)
        shentsize = u16(0x3A)
        shnum = u16(0x3C)
        if not shoff or shentsize < 0x40 or not shnum:
            return None
        stream.seek(0, 2)
        file_size = stream.tell()
        best = None
        for index in range(min(shnum, 65536)):
            if shoff + (index + 1) * shentsize > file_size:
                break
            stream.seek(shoff + index * shentsize)
            header = stream.read(shentsize)
            flags = int.from_bytes(header[0x08:0x10], "big" if big else "little")
            addr = int.from_bytes(header[0x10:0x18], "big" if big else "little")
            size = int.from_bytes(header[0x20:0x28], "big" if big else "little")
            if flags & 0x4 and size:   # SHF_EXECINSTR
                end = addr + size
                if best is None or end > best:
                    best = end
        return best


def _choose_prx_base(spans: list[tuple[int, int]], occupied: list[tuple[int, int]]) -> int:
    width = max(end for _, end in spans)
    base = 0x02000000
    alignment = 0x10000
    while base + width < 0x80000000:
        candidate = (base, base + width)
        if not any(candidate[0] < end and start < candidate[1] for start, end in occupied):
            occupied.append(candidate)
            return base
        base += alignment
    raise PipelineError("не удалось выбрать непересекающийся адрес загрузки для PRX")


def _write_prx_import_stubs(imports: object, destination: Path) -> tuple[list[dict], bool]:
    flattened, complete = flatten_prx_imports(imports)
    destination.write_text(json.dumps(flattened, indent=2) + "\n", encoding="utf-8")
    return flattened, complete


def _process_ppu_module(record: dict, module_kind: str, extracted_root: Path,
                        output_root: Path, ps3recomp: Path, unfself_tool: Path,
                        decrypt_tool: Path | None, keys: Path | None, jobs: int,
                        occupied: list[tuple[int, int]],
                        rap: Path | None = None) -> tuple[dict, Path | None]:
    relative = str(record.get("path", ""))
    result = {
        "path": relative,
        "kind": module_kind,
        "status": "failed",
        "functions_found": 0,
        "functions_emitted": 0,
        "missing_function_count": 0,
        "unsupported_instruction_count": 0,
        "ppu_data_word_count": 0,
        "ppu_data_word_classifier": None,
        "unsupported_instruction_rpcs3_invalid_count": None,
        "unsupported_spr_count": 0,
        "missing_continuation_count": 0,
        "unresolved_external_target_count": 0,
        "relocations_applied": False,
        "imports_total": 0,
    }
    module_slug = slug_for(relative)
    module_root = output_root / "modules" / module_slug
    log_dir = module_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        source = safe_extract_record(record, extracted_root, record.get("sha256"))
        result["source_sha256"] = record.get("sha256")
        decoded_path = module_root / "source" / ("EBOOT.elf" if module_kind == "EBOOT"
                                                     else f"{Path(relative).stem}.elf")
        elf_path, decode_method = decode_module(
            source, decoded_path, unfself_tool=unfself_tool,
            decrypt_tool=decrypt_tool, keys=keys, log_dir=log_dir,
            label=module_slug, rap=rap)
        result["decryption"] = decode_method
        result["decrypted_elf_sha256"] = sha256_file(elf_path)

        ppu_out = module_root / "ppu"
        loader_out = module_root / "loader"
        ppu_lifter = ps3recomp / "tools" / "ppu_lifter.py"
        loader_tool = ps3recomp / "tools" / "ppu_loader.py"
        if module_kind == "EBOOT":
            code, _ = run_logged([sys.executable, str(loader_tool), str(elf_path),
                                  "--output", str(loader_out)],
                                 log_dir / "ppu-loader.log", "ppu_loader EBOOT")
            if code:
                raise PipelineError("ppu_loader завершился ошибкой")
            stem = elf_path.stem
            functions_path = loader_out / f"{stem}.functions.json"
            imports_path = loader_out / f"{stem}.imports.json"
            loader_path = loader_out / f"{stem}.loader.json"
            image_path = loader_out / f"{stem}.image.json"
            loader = load_json(loader_path)
            if not isinstance(loader, dict):
                raise PipelineError("ppu_loader не создал loader.json")
            result["elf_type"] = loader.get("e_type")
            if loader.get("e_type") != 2:
                raise PipelineError(f"EBOOT имеет e_type={loader.get('e_type')}, ожидался ET_EXEC=2")
            result["relocations_applied"] = True  # ET_EXEC disc image is fixed-address.
            image = load_json(image_path)
            if isinstance(image, list):
                for segment in image:
                    try:
                        start = parse_address(segment["vaddr"])
                        size = parse_address(segment["memsz"])
                        if size:
                            occupied.append((start, start + size))
                    except (KeyError, ValueError, TypeError):
                        continue
            funcs = load_json(functions_path)
            imports = load_json(imports_path)
            result["imports"], imports_normalized = normalize_import_records(imports)
            parser_path = ps3recomp / "tools" / "elf_parser.py"
            result["exports"], table_scan = scan_eboot_prx_tables(
                elf_path, parser_path, funcs if isinstance(funcs, list) else [], result["imports"])
            result["export_inventory_complete"] = table_scan["exports_complete"] is True
            result["import_inventory_complete"] = (
                imports_normalized and table_scan["imports_complete"] is True)
            result["eboot_table_scan"] = table_scan
            result["dependency_errors"] = list(table_scan["errors"])
            if not result["import_inventory_complete"]:
                result["dependency_errors"].append("EBOOT imports inventory was not independently verified")
            if not result["export_inventory_complete"]:
                result["dependency_errors"].append("EBOOT exports inventory was not fully resolved")
            if not isinstance(funcs, list) or not funcs:
                raise PipelineError("ppu_loader не нашёл OPD-функции EBOOT")
            expected_addresses = {parse_address(item["start"]) for item in funcs
                                  if isinstance(item, dict) and "start" in item}
            executable_ends = []
            if isinstance(image, list):
                for segment in image:
                    try:
                        if int(segment.get("flags", 0)) & 0x1:
                            executable_ends.append(parse_address(segment["vaddr"]) +
                                                   parse_address(segment["filesz"]))
                    except (KeyError, ValueError, TypeError):
                        continue
            lift_command = [sys.executable, str(ppu_lifter), str(elf_path),
                            "--functions", str(functions_path),
                            "--hle-stubs", str(imports_path),
                            "--output", str(ppu_out), "--jobs", str(jobs),
                            "--chunk-lines", "150000"]
            # --code-end должен указывать конец последней исполняемой СЕКЦИИ
            # (справка ppu_lifter.py): конец R-X сегмента включает .rodata и
            # превращает данные в ложные функции (см. _elf_exec_sections_end).
            code_end = _elf_exec_sections_end(elf_path)
            if code_end is None and executable_ends:
                code_end = max(executable_ends)
            if code_end is not None:
                lift_command.extend(["--code-end", hex(code_end)])
        else:
            lift_prx = ps3recomp / "tools" / "lift_prx.py"
            spans = _read_elf_load_spans(elf_path)
            base = _choose_prx_base(spans, occupied)
            result["load_base"] = f"0x{base:08X}"
            relocated_dir = module_root / "relocated"
            code, _ = run_logged([sys.executable, str(lift_prx), str(elf_path),
                                  "--base", hex(base), "--output", str(relocated_dir)],
                                 log_dir / "lift-prx.log", f"lift_prx {Path(relative).name}")
            if code:
                raise PipelineError("lift_prx завершился ошибкой; релокации PRX не подтверждены")
            stem = elf_path.stem
            image_path = relocated_dir / f"{stem}_image.bin"
            functions_path = relocated_dir / f"{stem}_functions.json"
            exports_path = relocated_dir / f"{stem}_exports.json"
            imports_source = relocated_dir / f"{stem}_imports.json"
            exports = load_json(exports_path)
            imports_obj = load_json(imports_source)
            funcs = load_json(functions_path)
            if (not image_path.is_file() or not isinstance(exports, dict) or
                    not isinstance(imports_obj, dict) or not isinstance(funcs, list) or not funcs):
                raise PipelineError("lift_prx не создал ожидаемые image/functions/imports/exports")
            imports, imports_flat_complete = _write_prx_import_stubs(
                imports_obj, relocated_dir / "hle-imports.json")
            imports_path = relocated_dir / "hle-imports.json"
            result["relocations_applied"] = True  # lift_prx fails on unknown relocation types.
            result["prx_imports_total"] = len(imports)
            symbol_prefix = module_slug + "_"
            result["symbol_prefix"] = symbol_prefix
            result["imports"], imports_normalized = normalize_import_records(imports)
            result["exports"], exports_flat_complete = flatten_prx_exports(exports, symbol_prefix)
            expected_addresses = {parse_address(item["start"]) for item in funcs
                                  if isinstance(item, dict) and "start" in item}
            parser_path = ps3recomp / "tools" / "elf_parser.py"
            table_scan = scan_prx_module_tables(
                elf_path, parser_path, result["exports"], result["imports"], expected_addresses)
            result["prx_table_scan"] = table_scan
            result["import_inventory_complete"] = (
                imports_flat_complete and imports_normalized and table_scan["imports_complete"] is True)
            result["export_inventory_complete"] = (
                exports_flat_complete and table_scan["exports_complete"] is True)
            result["dependency_errors"] = list(table_scan["errors"])
            if not result["import_inventory_complete"]:
                result["dependency_errors"].append("PRX imports inventory was not independently verified")
            if not result["export_inventory_complete"]:
                result["dependency_errors"].append("PRX exports inventory was not fully resolved")
            toc = exports.get("toc")
            if not isinstance(toc, str):
                raise PipelineError("lift_prx exports.json не содержит TOC")
            code_ends = [parse_address(item["end"]) for item in funcs
                         if isinstance(item, dict) and "end" in item]
            lift_command = [sys.executable, str(ppu_lifter), str(image_path),
                            "--raw", "--base", hex(base), "--toc", toc,
                            "--functions", str(functions_path),
                            "--hle-stubs", str(imports_path),
                            "--symbol-prefix", symbol_prefix,
                            "--output", str(ppu_out), "--jobs", str(jobs),
                            "--chunk-lines", "150000"]
            if code_ends:
                lift_command.extend(["--code-end", hex(max(code_ends))])

        if not expected_addresses:
            raise PipelineError("в списке функций нет ни одной валидной стартовой точки")
        result["functions_found"] = len(expected_addresses)
        result["imports_total"] = len(imports) if isinstance(imports, list) else 0
        code, _ = run_logged(lift_command, log_dir / "ppu-lifter.log",
                             f"ppu_lifter {module_kind} {Path(relative).name}")
        if code:
            raise PipelineError("ppu_lifter завершился ошибкой")
        metrics = scan_lift_output(ppu_out, expected_addresses)
        result.update(metrics)
        problems = []
        if metrics["missing_function_count"]:
            problems.append(f"не выведено {metrics['missing_function_count']} OPD/PRX-функций")
        if metrics["unsupported_instruction_count"]:
            groups = metrics["unsupported_instruction_opcode_groups"]
            group_details = ", ".join(
                f"{name}:{count}" for name, count in list(groups.items())[:8])
            histogram = metrics["unsupported_instruction_mnemonics"]
            mnemonic_details = ", ".join(
                f"{name}:{count}" for name, count in list(histogram.items())[:6])
            details = []
            if group_details:
                details.append(f"opcode groups: {group_details}")
            if metrics["unsupported_instruction_unencoded_count"]:
                details.append("raw encoding missing for "
                               f"{metrics['unsupported_instruction_unencoded_count']} TODOs")
            if metrics["unsupported_instruction_encoded_count"]:
                details.append(
                    "encoding shape: "
                    f"distinct={metrics['unsupported_instruction_distinct_encoding_count']}; "
                    f"zero={metrics['unsupported_instruction_zero_encoding_count']}; "
                    f"max-repeat={metrics['unsupported_instruction_max_encoding_repeat_count']}")
            if mnemonic_details:
                details.append(f"mnemonics: {mnemonic_details}")
            if metrics["unsupported_instruction_reference_decoder"]:
                reference_groups = metrics["unsupported_instruction_reference_group_mnemonics"]
                reference_details = ", ".join(
                    f"{name}:{count}" for name, count in list(reference_groups.items())[:6])
                reference_summary = (
                    f"{metrics['unsupported_instruction_reference_decoder']} recognized "
                    f"{metrics['unsupported_instruction_reference_decoded_count']}/"
                    f"{metrics['unsupported_instruction_encoded_count']} encodings; "
                    f"unrecognized={metrics['unsupported_instruction_reference_unrecognized_count']}"
                )
                if reference_details:
                    reference_summary += f"; groups: {reference_details}"
                details.append(f"reference decode (not semantic proof): {reference_summary}")
            if metrics["ppu_data_word_count"]:
                data_primaries = metrics["ppu_data_word_primaries"]
                primaries = ", ".join(
                    f"{name}:{count}" for name, count in list(data_primaries.items())[:6])
                rpcs3_invalid = metrics.get("unsupported_instruction_rpcs3_invalid_count")
                data_summary = (
                    f"{metrics['ppu_data_word_count']} data-words demoted "
                    f"[{metrics['ppu_data_word_classifier']}]"
                    + (f"; primaries: {primaries}" if primaries else ""))
                if rpcs3_invalid:
                    data_summary += f"; TODO rpcs3-invalid residual={rpcs3_invalid}"
                details.append(f"ppu-data classification: {data_summary}")
            suffix = f" ({'; '.join(details)})" if details else ""
            problems.append(f"TODO-инструкций: {metrics['unsupported_instruction_count']}{suffix}")
        if metrics["unsupported_spr_count"]:
            detail = metrics.get("unsupported_spr_operands", {})
            rendered = ", ".join(f"{k} x{v}" for k, v in detail.items()) if detail else ""
            problems.append(
                f"неподдержанных SPR: {metrics['unsupported_spr_count']}"
                + (f" ({rendered})" if rendered else ""))
        if metrics["missing_continuation_count"]:
            problems.append(
                f"потерянных продолжений: {metrics['missing_continuation_count']}")
        if metrics["unresolved_external_target_count"]:
            problems.append(f"внешних целей без функции: {metrics['unresolved_external_target_count']}")
        if problems:
            raise PipelineError("; ".join(problems))
        result["status"] = "lifted"
        return result, elf_path
    except Exception as exc:  # record tool/binary failures so the manifest still fails closed
        result["error"] = f"{type(exc).__name__}: {exc}"
        print(f"[recomp] ОШИБКА {module_kind} {relative}: {exc}", file=sys.stderr)
        return result, None


def main() -> int:
    parser = argparse.ArgumentParser(description="Лифтинг PPU/SPU для Ice Age 3")
    parser.add_argument("--iso-report", required=True)
    parser.add_argument("--extract-dir", required=True)
    parser.add_argument("--ps3recomp", required=True)
    parser.add_argument("--unfself-tool", required=True)
    parser.add_argument("--decrypt-tool", help="decrypt_self.py для retail SELF")
    parser.add_argument("--keys", help="файл PS3 SELF-ключей (только временный каталог runner)")
    parser.add_argument("--rap", help="личный .rap пользователя (16 байт) для NPDRM-SELF; только временный каталог runner")
    parser.add_argument("--out", required=True, help="временный каталог для результатов лифтинга")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.jobs < 1 or args.jobs > 16:
        parser.error("--jobs должен быть в диапазоне 1..16")

    report_value = load_json(Path(args.iso_report))
    if not isinstance(report_value, list) or len(report_value) != 1 or not isinstance(report_value[0], dict):
        print("[recomp] iso-report должен содержать ровно один корректный отчёт", file=sys.stderr)
        return 2
    iso_report = report_value[0]
    if iso_report.get("analysis_complete") is not True:
        blockers = iso_report.get("analysis_blockers", [])
        if not isinstance(blockers, list) or not blockers:
            blockers = ["analysis_complete отсутствует или не равен true"]
        print("[recomp] Stage 1 не подтверждён; PPU/SPU-лифтинг остановлен: " +
              "; ".join(str(item) for item in blockers), file=sys.stderr)
        return 2
    extracted_root = Path(args.extract_dir)
    ps3recomp = Path(args.ps3recomp).resolve()
    unfself_tool = Path(args.unfself_tool).resolve()
    decrypt_tool = Path(args.decrypt_tool).resolve() if args.decrypt_tool else None
    keys = Path(args.keys).resolve() if args.keys else None
    rap = Path(args.rap).resolve() if args.rap else None
    if rap is not None and (not rap.is_file() or rap.stat().st_size != 16):
        raise SystemExit("--rap: ожидается файл .rap ровно 16 байт (личный файл лицензии пользователя)")
    output_root = Path(args.out).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "modules").mkdir(parents=True, exist_ok=True)
    try:
        verified_overlay_nids = apply_verified_hle_overlays(ps3recomp)
        if verified_overlay_nids:
            verify_hle_overlay_runtime(ps3recomp)
            print("[recomp] Проверены wired HLE overlay NID: " +
                  ", ".join(sorted(verified_overlay_nids)))
        instrument_lifter_todo_encodings(ps3recomp / "tools" / "ppu_lifter.py")
        try:
            instrument_lifter_data_words(ps3recomp / "tools" / "ppu_lifter.py")
        except PpuDataWordsError as exc:
            # Fail-closed: классификация - чистый табличный lookup без
            # зависимостей; ошибка означает структурное расхождение pinned
            # lifter'а, при котором всё остаётся TODO (диагностика сохраняется).
            print(f"[recomp] Классификация data-слов не применена: {exc}",
                  file=sys.stderr)
    except HleOverlayError as exc:
        print(f"[recomp] Проверка verified HLE overlay завершилась ошибкой: {exc}",
              file=sys.stderr)
        return 2
    except PipelineError as exc:
        print(f"[recomp] Не удалось подготовить диагностику PPU-кодировок: {exc}",
              file=sys.stderr)
        return 2

    eboot = iso_report.get("eboot")
    prx_records = iso_report.get("prx") if isinstance(iso_report.get("prx"), list) else []
    errors: list[str] = []
    if not isinstance(eboot, dict):
        errors.append("в ISO не найден EBOOT.BIN")
        ppu_records = []
    else:
        ppu_records = [(eboot, "EBOOT")] + [(item, "PRX") for item in prx_records
                                             if isinstance(item, dict)]
    modules = []
    eboot_elf = None
    occupied: list[tuple[int, int]] = []
    for record, kind in ppu_records:
        module, elf_path = _process_ppu_module(
            record, kind, extracted_root, output_root, ps3recomp,
            unfself_tool, decrypt_tool, keys, args.jobs, occupied, rap=rap)
        modules.append(module)
        if kind == "EBOOT" and elf_path:
            eboot_elf = elf_path
        if module.get("status") != "lifted":
            errors.append(f"{kind} {module.get('path')}: {module.get('error', 'лифтинг не завершён')}")
        for detail in module.get("dependency_errors", []):
            errors.append(f"{kind} {module.get('path')} dependency: {detail}")

    spu_inputs: list[Path] = []
    for module in modules:
        if not module.get("decryption"):
            continue
        decoded = (output_root / "modules" / slug_for(module["path"]) / "source" /
                   ("EBOOT.elf" if module["kind"] == "EBOOT"
                    else f"{Path(module['path']).stem}.elf"))
        if decoded.is_file():
            spu_inputs.append(decoded)
    standalone_candidates = iso_report.get("spu_candidates") if isinstance(iso_report.get("spu_candidates"), list) else []
    for record in standalone_candidates:
        if not isinstance(record, dict):
            continue
        kind = str(record.get("kind", ""))
        if "e_machine=0x0017" not in kind:
            errors.append(f"SPU-кандидат не распознан как корректный ELF: {record.get('path')}")
            continue
        try:
            candidate = safe_extract_record(record, extracted_root, record.get("sha256"))
            spu_inputs.append(candidate)
        except PipelineError as exc:
            errors.append(str(exc))

    spu_result: dict = {
        "candidate_count": 0,
        "inventory_complete": False,
        "no_candidates_confirmed": False,
        "programs": [],
        "errors": [],
    }
    builder = ps3recomp / "tools" / "build_spu_workloads.py"
    spu_dir = output_root / "spu"
    if spu_inputs:
        command = [sys.executable, str(builder), "--lifted", str(spu_dir),
                   "--out", str(spu_dir / "spu_workloads.c"), "--constructor",
                   "--register-fn", "ice_age3_spu_register_all", "--title", "Ice Age 3"]
        for source in spu_inputs:
            command.extend(["--input", str(source)])
        code, detail = run_logged(command, output_root / "spu-build.log", "SPU discovery/lifting")
        inventory = load_json(spu_dir / "inventory.json")
        if isinstance(inventory, dict):
            spu_result["inventory_complete"] = inventory.get("complete") is True
            programs = inventory.get("programs") if isinstance(inventory.get("programs"), list) else []
            spu_result["programs"] = programs
            spu_result["candidate_count"] = len(programs)
            spu_result["errors"] = inventory.get("errors", [])
        if code != 0 or not spu_result["inventory_complete"]:
            message = "SPU-конвейер завершился ошибкой или создал неполный inventory"
            if detail:
                message += ": " + detail.splitlines()[-1]
            errors.append(message)
            # Fail-visible per-program facts (the run summary prints manifest
            # errors as annotations, which is the only reliable channel).
            for program in spu_result["programs"]:
                if not isinstance(program, dict) or program.get("status") == "registered":
                    continue
                diagnostics = program.get("diagnostics") if isinstance(program.get("diagnostics"), dict) else {}
                uns = diagnostics.get("unsupported") if isinstance(diagnostics.get("unsupported"), dict) else {}
                starts = {s for s, _ in diagnostics.get("functions", []) if isinstance(s, int)}
                want = {x for x in (diagnostics.get("call_targets", []) + diagnostics.get("branch_targets", []))
                        if isinstance(x, int)}
                missing = sorted(want - starts)
                errors.append("SPU program {sha} entry={entry} size={size} status={status}{reason}{uns}{missing}".format(
                    sha=str(program.get("sha256", ""))[:8],
                    entry=hex(program["entry"]) if isinstance(program.get("entry"), int) else "?",
                    size=program.get("size", "?"),
                    status=program.get("status", "?"),
                    reason="; " + str(program.get("reason", "")) if program.get("reason") else "",
                    uns="; uns=" + ",".join(f"{k}:{v}" for k, v in sorted(uns.items())) if uns else "",
                    missing="; missing=" + ",".join(f"0x{x:X}" for x in missing[:8]) if missing else ""))
    else:
        spu_result["errors"].append("нет извлечённых ELF для сканирования встроенных SPU-образов")
        errors.append("нет входных ELF для SPU-сканера; отсутствие SPU-кода не подтверждено")

    if spu_result["candidate_count"] == 0:
        spu_result["no_candidates_confirmed"] = False
        errors.append("SPU ELF-кандидаты не обнаружены; требуется отдельное подтверждение отсутствия SPU")
    elif not spu_result["inventory_complete"]:
        errors.append("SPU inventory не подтверждает полный лифтинг всех обнаруженных программ")

    hle_table = output_root / "ppu_hle_nids.cpp"
    hle_generator = ps3recomp / "tools" / "gen_hle_nids.py"
    code, _ = run_logged([sys.executable, str(hle_generator), "--all", "--out", str(hle_table)],
                         output_root / "gen-hle-nids.log", "генерация таблицы HLE NID")
    generated_hle_nids: set[str] = set()
    hle_generator_complete = code == 0 and hle_table.is_file()
    if hle_generator_complete:
        with hle_table.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = re.search(r"ps3_hle_register(?:_ctx)?\(0x([0-9A-Fa-f]{8})u", line)
                if match:
                    normalized = normalize_nid(match.group(1))
                    if normalized:
                        generated_hle_nids.add(normalized)
    else:
        errors.append("gen_hle_nids.py не создал проверяемую таблицу обработчиков")

    missing_overlay_nids = verified_overlay_nids - generated_hle_nids
    if missing_overlay_nids:
        hle_generator_complete = False
        errors.append(
            "verified HLE overlay NID отсутствует в generated runtime table: " +
            ", ".join(sorted(missing_overlay_nids))
        )

    # Context-aware registrations live outside gen_hle_nids.py's generated C
    # table. Count only the six audited sysprx handlers that are wired into the
    # pinned runtime template; generic success placeholders remain unresolved.
    runtime_hle_inventory = scan_sysprx_runtime_hle(ps3recomp)
    if not runtime_hle_inventory.complete:
        errors.extend(runtime_hle_inventory.errors)
    runtime_context_hle_nids = set(runtime_hle_inventory.nids)
    hle_nids = generated_hle_nids | runtime_context_hle_nids
    hle_inventory_complete = hle_generator_complete and runtime_hle_inventory.complete

    try:
        hle_symbol_candidates = load_hle_symbol_candidates()
    except ValueError as exc:
        hle_symbol_candidates = {}
        print(f"[recomp] HLE symbol hints unavailable: {exc}", file=sys.stderr)
    dependencies = resolve_module_dependencies(modules, hle_nids, hle_symbol_candidates)
    hle_inventory_complete = hle_inventory_complete and dependencies["inventory_complete"]
    if not dependencies["inventory_complete"]:
        errors.append("PPU imports/exports dependency inventory неполный")
    if not dependencies["eboot_exports_scanned"]:
        errors.append("ET_EXEC EBOOT export table не разобрана; PPU dependency inventory не может считаться полным")
    if dependencies["internal_imports_unlinked"]:
        errors.append(
            f"найдено {dependencies['internal_imports_unlinked']} imports на PRX exports без статической межмодульной линковки")
    if dependencies["ambiguous_imports"]:
        errors.append(f"неоднозначных PPU dependencies: {dependencies['ambiguous_imports']}")
    if dependencies["unresolved_imports"]:
        errors.append(f"нераспознанных PPU dependencies: {dependencies['unresolved_imports']}")

    hle_import_nids = set(dependencies["hle_import_nids"])
    unresolved_hle_imports = sorted(hle_import_nids - hle_nids)
    if unresolved_hle_imports:
        errors.append(
            f"NID-обработчики отсутствуют для {len(unresolved_hle_imports)} уникальных PPU imports")
    import_records_count = dependencies["import_records"]

    expected_modules = len(ppu_records)
    if len(modules) != expected_modules:
        errors.append(f"обработано PPU-модулей {len(modules)}, ожидалось {expected_modules}")
    ppu_complete = (expected_modules > 0 and len(modules) == expected_modules and
                    all(module.get("status") == "lifted" for module in modules))
    spu_complete = (spu_result.get("inventory_complete") is True and
                    spu_result.get("candidate_count", 0) > 0 and
                    all(isinstance(program, dict) and program.get("status") == "registered"
                        for program in spu_result.get("programs", [])))
    if not ppu_complete:
        errors.append("не все ожидаемые PPU-модули прошли полную проверку лифтинга")
    status = "complete" if ppu_complete and spu_complete and not errors else "incomplete"
    manifest = {
        "schema_version": 1,
        "status": status,
        "game": "Ice Age 3: Dawn of the Dinosaurs (PS3)",
        "input_iso": {"name": iso_report.get("iso"), "size": iso_report.get("iso_size"),
                      "sha256": iso_report.get("iso_sha256"),
                      "title_id": iso_report.get("title_id"),
                      "region": iso_report.get("region"),
                      "disc_version": iso_report.get("disc_version")},
        "ppu": {"expected_module_count": expected_modules, "modules": modules,
                "complete": ppu_complete},
        "dependencies": dependencies,
        "spu": {**spu_result, "complete": spu_complete},
        "hle": {"inventory_complete": hle_inventory_complete,
                "known_registered_handler_count": len(hle_nids),
                "generated_handler_count": len(generated_hle_nids),
                "audited_runtime_context_handler_count": len(runtime_context_hle_nids),
                "runtime_context_registration_count": runtime_hle_inventory.source_registration_count,
                "runtime_context_inventory_complete": runtime_hle_inventory.complete,
                "import_records": import_records_count,
                "unique_import_nids": len(hle_import_nids),
                "imports_with_handler": len(hle_import_nids & hle_nids),
                "imports_without_handler": len(unresolved_hle_imports),
                "unresolved_nids_sample": unresolved_hle_imports[:100]},
        "errors": list(dict.fromkeys(errors)),
        "scope": "Статическая генерация C/C++; это не доказывает сборку Runtime, запуск, проходимость, корректность графики/звука или FPS.",
    }
    manifest_path = output_root / "recompile-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    print(f"[recomp] Результат: {status}; PPU {len(modules)}/{expected_modules}; "
          f"SPU {spu_result.get('candidate_count', 0)} кандидат(ов), "
          f"inventory_complete={spu_result.get('inventory_complete')}")
    print(f"[recomp] Отчёт: {manifest_path}")
    return 0 if status == "complete" else 1


if __name__ == "__main__":
    try:
        _code = main()
    except SystemExit:
        raise
    except BaseException as _exc:
        # Fail-visible: even an unhandled crash leaves a manifest the strict
        # gate and recomp_stats can read (the runner's console is otherwise
        # only visible in CI logs). The exception is re-raised unchanged so
        # the step still fails with its original exit code.
        _out = None
        _argv = sys.argv
        for _i, _a in enumerate(_argv):
            if _a == "--out" and _i + 1 < len(_argv):
                _out = _argv[_i + 1]
            elif _a.startswith("--out="):
                _out = _a.split("=", 1)[1]
        if _out:
            try:
                _root = Path(_out).resolve()
                _root.mkdir(parents=True, exist_ok=True)
                (_root / "recompile-manifest.json").write_text(
                    json.dumps({
                        "schema_version": 1,
                        "status": "crashed",
                        "errors": [f"{type(_exc).__name__}: {_exc}"],
                        "traceback": traceback.format_exc(limit=24),
                    }, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
            except OSError:
                pass
        raise
    raise SystemExit(_code)
