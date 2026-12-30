"""Автономные unit-тесты инструментов (без скачивания игры и без сети)."""
from __future__ import annotations

import pytest

import hashlib
import json
import subprocess

import yaml
import re
import struct
import sys
import types
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))

import iso_analyzer
import mega_download
import ppu_data_words
import recomp_stats
import recomp_diagnostics
import recompile_game
from hle_runtime_inventory import scan_sysprx_runtime_hle
from hle_nid_symbols import compute_ps3_nid
from hle_overlays import (
    FileOverlay,
    HLE_OVERLAY_NIDS,
    HleOverlayError,
    _apply_file_overlays,
)


def test_public_game_config_does_not_store_mega_url_or_key():
    config = json.loads((Path(__file__).parents[1] / "config/game.json").read_text(encoding="utf-8"))
    profile = json.loads((Path(__file__).parents[1] / "compat/ice_age3_profiles.json").read_text(encoding="utf-8"))
    assert not config.get("mega_url")
    assert all(not item.get("mega_url") for item in profile["profiles"])


def test_parse_mega_file_url():
    parsed = mega_download.parse_mega_url("https://mega.nz/file/ABC123#key456")
    assert parsed == {"kind": "file", "id": "ABC123", "key": "key456"}


def test_parse_mega_folder_url():
    parsed = mega_download.parse_mega_url("https://www.mega.nz/folder/ABC123#key456")
    assert parsed["kind"] == "folder" and parsed["id"] == "ABC123"


def test_parse_legacy_mega_file_url():
    parsed = mega_download.parse_mega_url("https://mega.nz/#!ABC123!secret456")
    assert parsed == {"kind": "file", "id": "ABC123", "key": "secret456"}


def test_parse_mega_bad_url():
    try:
        mega_download.parse_mega_url("https://example.com/file/x#key")
    except ValueError:
        return
    raise AssertionError("ожидался ValueError")


def test_parse_mega_rejects_url_credentials_query_and_http():
    for url in ("https://user:pass@mega.nz/file/ABC#key",
                "https://mega.nz/file/ABC#key?download=1",
                "http://mega.nz/file/ABC#key"):
        try:
            mega_download.parse_mega_url(url)
        except ValueError:
            continue
        raise AssertionError(f"ссылка должна быть отклонена: {url}")


def test_mega_dry_run_redacts_share_id_and_key(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "mega_download.py", "--url", "https://mega.nz/file/ABC123#key456", "--dry-run"
    ])
    assert mega_download.main() == 0
    output = capsys.readouterr().out
    assert "ABC123" not in output
    assert "key456" not in output
    assert "ключ=присутствует" in output


def test_mega_py_failure_diagnostic_redacts_url_and_key(monkeypatch, tmp_path):
    class ApiError(Exception):
        response = SimpleNamespace(status_code=403)
        code = -9

    class FakeMega:
        def download_url(self, url, dest_path=None, dest_filename=None):
            raise ApiError("failed URL https://mega.nz/file/ABC123#key456")

    monkeypatch.setitem(sys.modules, "mega", SimpleNamespace(Mega=FakeMega))
    try:
        mega_download._run_mega_py(
            "https://mega.nz/file/ABC123#key456", tmp_path, "game.iso")
    except RuntimeError as exc:
        diagnostic = str(exc)
    else:
        raise AssertionError("ожидался безопасный RuntimeError")
    assert "ApiError" in diagnostic and "http_status=403" in diagnostic and "code=-9" in diagnostic
    assert "ABC123" not in diagnostic and "key456" not in diagnostic
    assert "failed URL" not in diagnostic


def test_mega_py_import_failure_is_sanitized(monkeypatch, tmp_path):
    class BrokenModule(types.ModuleType):
        def __getattr__(self, name):
            raise AttributeError("private URL https://mega.nz/file/ABC123#key456")

    monkeypatch.setitem(sys.modules, "mega", BrokenModule("mega"))
    try:
        mega_download._run_mega_py(
            "https://mega.nz/file/ABC123#key456", tmp_path, "game.iso")
    except RuntimeError as exc:
        diagnostic = str(exc)
    else:
        raise AssertionError("ожидался безопасный RuntimeError")
    assert "mega.py" in diagnostic
    assert "ImportError" in diagnostic or "AttributeError" in diagnostic
    assert "ABC123" not in diagnostic and "key456" not in diagnostic
    assert "private URL" not in diagnostic


def test_mega_py_adapter_uses_decrypting_client(tmp_path, monkeypatch):
    calls = {}

    class FakeMega:
        def download_url(self, url, dest_path=None, dest_filename=None):
            calls.update(url=url, dest_path=dest_path, dest_filename=dest_filename)
            destination = Path(dest_path) / dest_filename
            destination.write_bytes(b"verified payload")
            return destination

    monkeypatch.setitem(sys.modules, "mega", SimpleNamespace(Mega=FakeMega))
    destination = mega_download._run_mega_py(
        "https://mega.nz/file/ABC123#key456", tmp_path, "game.iso")
    assert destination.read_bytes() == b"verified payload"
    assert calls["dest_filename"] == "game.iso"
    assert calls["dest_path"] == str(tmp_path)


def test_verified_download_is_skipped(tmp_path):
    payload = b"already downloaded and checked"
    file = tmp_path / "game.iso"
    file.write_bytes(payload)
    manifest = {"files": {"game.iso": {
        "size": len(payload), "sha256": mega_download.sha256_file(file)}}}
    assert mega_download._already_verified(tmp_path, "game.iso", manifest, len(payload))
    assert not mega_download._already_verified(tmp_path, "game.iso", manifest, len(payload) + 1)


def test_recompile_stops_when_stage1_report_is_incomplete(tmp_path, monkeypatch):
    report_path = tmp_path / "iso-report.json"
    report_path.write_text(json.dumps([{
        "analysis_complete": False,
        "analysis_blockers": ["missing Title ID"],
    }]), encoding="utf-8")
    out = tmp_path / "recompiled"
    monkeypatch.setattr(sys, "argv", [
        "recompile_game.py", "--iso-report", str(report_path),
        "--extract-dir", str(tmp_path / "extracted"),
        "--ps3recomp", str(tmp_path / "ps3recomp"),
        "--unfself-tool", str(tmp_path / "unfself.py"),
        "--out", str(out),
    ])
    assert recompile_game.main() == 2
    assert not out.exists()


def test_safe_diagnostic_excerpt_redacts_key_material():
    key = "A" * 64
    diagnostic = recompile_game.safe_diagnostic_excerpt(
        f"debug output\nerror: no SELF key for APP; key={key}")
    assert "no SELF key for APP" in diagnostic
    assert key not in diagnostic
    assert "<redacted>" in diagnostic


def test_safe_diagnostic_excerpt_prefers_failure_and_redacts_url():
    value = "phdr[3] -> 0x1000, 0x200 bytes\n"
    value += "error: bad metadata from https://example.invalid/private-link\n"
    value += "phdr[4] -> 0x81041C, 0x0 bytes"
    diagnostic = recompile_game.safe_diagnostic_excerpt(value)
    assert "error: bad metadata" in diagnostic
    assert "phdr[3]" in diagnostic
    assert "phdr[4]" not in diagnostic
    assert "private-link" not in diagnostic
    assert "<redacted-url>" in diagnostic


def test_decode_module_reports_tool_exit_and_removes_partial_elf(tmp_path):
    source = tmp_path / "EBOOT.BIN"
    source.write_bytes(b"SCE\0" + bytes(32))
    unfself = tmp_path / "unfself.py"
    unfself.write_text("print('retail SELF')\n", encoding="utf-8")
    decrypt = tmp_path / "decrypt.py"
    decrypt.write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "out = Path(sys.argv[sys.argv.index('--output') + 1])\n"
        "out.write_bytes(b'partial')\n"
        "print('phdr[4] -> 0x81041C, 0x0 bytes')\n"
        "sys.exit(23)\n",
        encoding="utf-8")
    keys = tmp_path / "keys.txt"
    keys.write_text("dummy key file", encoding="utf-8")
    destination = tmp_path / "decoded" / "EBOOT.elf"

    try:
        recompile_game.decode_module(
            source, destination, unfself_tool=unfself, decrypt_tool=decrypt,
            keys=keys, log_dir=tmp_path / "logs", label="EBOOT")
    except recompile_game.PipelineError as exc:
        message = str(exc)
    else:
        raise AssertionError("ошибка дочернего SELF-инструмента должна блокировать этап")

    assert "код инструмента=23" in message
    assert "ELF создан=true" in message
    assert "phdr[4]" in message
    assert not destination.exists()


def test_normalize_nid_handles_hex_width_and_rejects_invalid_values():
    assert recompile_game.normalize_nid("0x123") == "00000123"
    assert recompile_game.normalize_nid("00000123") == "00000123"
    assert recompile_game.normalize_nid(0x123) == "00000123"
    assert recompile_game.normalize_nid("not-a-nid") is None
    assert recompile_game.normalize_nid(0x100000000) is None


def test_mega_download_repairs_malformed_manifest(tmp_path, monkeypatch):
    (tmp_path / "manifest.json").write_text('{"files": "corrupt"}', encoding="utf-8")
    payload = b"fixture payload"

    def fake_megacmd(url, out):
        (out / "game.iso").write_bytes(payload)
        return True

    monkeypatch.setattr(mega_download, "_run_megacmd", fake_megacmd)
    monkeypatch.setattr(sys, "argv", ["mega_download.py", "--url",
                                      "https://mega.nz/file/ABC123#key456",
                                      "--out", str(tmp_path), "--filename", "game.iso"])
    assert mega_download.main() == 0
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"]["game.iso"]["sha256"] == mega_download.sha256_file(tmp_path / "game.iso")


def _make_sfo(title_id: str = "BLES00678") -> bytes:
    entries_data = [
        ("TITLE_ID", title_id, 0x0204),
        ("TITLE", "Ice Age 3", 0x0204),
        ("APP_VER", "01.00", 0x0204),
        ("ATTRIBUTE", 1, 0x0404),
    ]
    key_blob = bytearray()
    value_blob = bytearray()
    entries = []
    for key, value, data_type in entries_data:
        key_offset = len(key_blob)
        key_blob.extend(key.encode("ascii") + b"\x00")
        value_offset = len(value_blob)
        raw = (value.encode("utf-8") + b"\x00") if isinstance(value, str) else struct.pack("<I", value)
        value_blob.extend(raw)
        entries.append((key_offset, data_type, len(raw), len(raw), value_offset))
    key_start = 0x14 + 0x10 * len(entries)
    data_start = key_start + len(key_blob)
    header = struct.pack("<IIIII", 0x46535000, 0x00000101, key_start, data_start, len(entries))
    table = b"".join(struct.pack("<HHIII", *entry) for entry in entries)
    return header + table + bytes(key_blob) + bytes(value_blob)


def test_parse_param_sfo_real_entry_layout():
    parsed = iso_analyzer.parse_param_sfo(_make_sfo())
    assert parsed["TITLE_ID"] == "BLES00678"
    assert parsed["TITLE"] == "Ice Age 3"
    assert parsed["APP_VER"] == "01.00"
    assert parsed["ATTRIBUTE"] == 1


def test_parse_param_sfo_rejects_bad_offsets():
    malformed = bytearray(_make_sfo())
    struct.pack_into("<I", malformed, 8, 0xFFFFFFF0)  # key table outside the file
    assert iso_analyzer.parse_param_sfo(bytes(malformed)) == {}


def _directory_record(name: bytes, lba: int, size: int, is_dir: bool) -> bytes:
    length = 33 + len(name) + (1 if len(name) % 2 == 0 else 0)
    record = bytearray(length)
    record[0] = length
    struct.pack_into("<I", record, 2, lba)
    struct.pack_into(">I", record, 6, lba)
    struct.pack_into("<I", record, 10, size)
    struct.pack_into(">I", record, 14, size)
    record[25] = 0x02 if is_dir else 0
    struct.pack_into("<H", record, 28, 1)
    struct.pack_into(">H", record, 30, 1)
    record[32] = len(name)
    record[33:33 + len(name)] = name
    return bytes(record)


def _directory(lba: int, size: int, children: list[tuple[bytes, int, int, bool]]) -> bytes:
    records = [
        _directory_record(b"\x00", lba, size, True),
        _directory_record(b"\x01", lba, size, True),
    ]
    records.extend(_directory_record(name, child_lba, child_size, is_dir)
                   for name, child_lba, child_size, is_dir in children)
    data = b"".join(records)
    return data + b"\x00" * (size - len(data))


def _make_minimal_iso(path: Path, title_id: str | None = "BLES00678") -> None:
    sectors = 32
    image = bytearray(sectors * iso_analyzer.SECTOR)
    pvd = memoryview(image)[16 * iso_analyzer.SECTOR:17 * iso_analyzer.SECTOR]
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[156:190] = _directory_record(b"\x00", 20, 2048, True)
    terminator = memoryview(image)[17 * iso_analyzer.SECTOR:18 * iso_analyzer.SECTOR]
    terminator[0] = 255
    terminator[1:6] = b"CD001"
    terminator[6] = 1

    sfo = _make_sfo(title_id) if title_id is not None else b"not-a-valid-sfo"
    elf_prx = bytearray(64)
    elf_prx[:6] = b"\x7fELF\x02\x02"
    elf_prx[18:20] = (0x15).to_bytes(2, "big")
    spu_elf = bytearray(64)
    spu_elf[:6] = b"\x7fELF\x01\x02"
    spu_elf[18:20] = (0x17).to_bytes(2, "big")
    files = {
        22: sfo,
        24: b"SCE\x00" + b"\x00" * 60,
        25: bytes(elf_prx),
        26: bytes(spu_elf),
    }
    image[20 * 2048:21 * 2048] = _directory(20, 2048, [
        (b"PS3_GAME", 21, 2048, True),
    ])
    image[21 * 2048:22 * 2048] = _directory(21, 2048, [
        (b"PARAM.SFO;1", 22, len(sfo), False),
        (b"USRDIR", 23, 2048, True),
    ])
    image[23 * 2048:24 * 2048] = _directory(23, 2048, [
        (b"EBOOT.BIN;1", 24, 64, False),
        (b"sample.SPRX;1", 25, 64, False),
        (b"worker.ELF;1", 26, 64, False),
    ])
    for lba, payload in files.items():
        image[lba * 2048:lba * 2048 + len(payload)] = payload
    path.write_bytes(image)


def test_iso_analyzer_hashes_modules_and_extracts_selected_files(tmp_path):
    iso = tmp_path / "sample.iso"
    extracted = tmp_path / "extract"
    _make_minimal_iso(iso)
    report = iso_analyzer.analyze_iso(iso, extracted)
    assert report["title_id"] == "BLES00678"
    assert report["region"]["value"] == "Europe"
    assert report["disc_version"] == "01.00"
    assert report["analysis_complete"] is True
    assert report["eboot"]["kind"].startswith("PS3 SELF")
    assert len(report["prx"]) == 1
    assert len(report["spu_candidates"]) == 1
    assert report["spu_candidates"][0]["spu_elf"] is True
    assert report["extraction"]["files"] == 4
    assert (extracted / "PS3_GAME" / "PARAM.SFO").read_bytes() == _make_sfo()
    assert (extracted / "PS3_GAME" / "USRDIR" / "EBOOT.BIN").read_bytes().startswith(b"SCE\x00")
    assert len(report["iso_sha256"]) == 64
    assert len(report["eboot"]["sha256"]) == 64


def test_iso_analyzer_marks_unknown_title_id_incomplete(tmp_path):
    iso = tmp_path / "unknown-region.iso"
    _make_minimal_iso(iso, title_id="ABCD12345")
    report = iso_analyzer.analyze_iso(iso)
    assert report["analysis_complete"] is False
    assert any("регион" in blocker for blocker in report["analysis_blockers"])


def test_iso_analyzer_reports_missing_sfo_without_crashing(tmp_path):
    iso = tmp_path / "missing-sfo.iso"
    _make_minimal_iso(iso, title_id=None)
    report = iso_analyzer.analyze_iso(iso)
    assert report["analysis_complete"] is False
    assert any("PARAM.SFO" in blocker for blocker in report["analysis_blockers"])


def _complete_manifest() -> dict:
    return {
        "schema_version": 1,
        "status": "complete",
        "errors": [],
        "ppu": {
            "expected_module_count": 1,
            "modules": [{
                "status": "lifted",
                "functions_found": 10,
                "functions_emitted": 10,
                "missing_function_count": 0,
                "unsupported_instruction_count": 0,
                "unsupported_spr_count": 0,
                "missing_continuation_count": 0,
                "unresolved_external_target_count": 0,
                "relocations_applied": True,
            }],
        },
        "spu": {
            "inventory_complete": True,
            "candidate_count": 1,
            "programs": [{"status": "registered"}],
            "no_candidates_confirmed": False,
        },
        "hle": {
            "inventory_complete": True,
            "unique_import_nids": 2,
            "imports_with_handler": 2,
            "imports_without_handler": 0,
        },
        "dependencies": {
            "inventory_complete": True,
            "eboot_exports_scanned": True,
            "internal_imports_unlinked": 0,
            "unresolved_imports": 0,
            "ambiguous_imports": 0,
        },
    }


def test_recomp_gate_requires_full_evidenced_manifest(tmp_path):
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(_complete_manifest()))
    stats = recomp_stats.collect(tmp_path)
    assert recomp_stats.gate(stats)[0] is True


def test_recomp_gate_fails_on_unsupported_or_missing_code(tmp_path):
    manifest = _complete_manifest()
    manifest["ppu"]["modules"][0]["unsupported_instruction_count"] = 1
    manifest["ppu"]["modules"][0]["missing_function_count"] = 2
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    stats = recomp_stats.collect(tmp_path)
    passed, reason = recomp_stats.gate(stats)
    assert passed is False
    assert "неполон" in reason or "неподдержанных" in reason


def test_scan_lift_output_recognizes_unprefixed_and_prefixed_functions(tmp_path):
    output = tmp_path / "ppu"
    output.mkdir()
    (output / "ppu_recomp_000.cpp").write_text(
        "void func_00001000(ppu_context* ctx) {\n"
        "    /* TODO: unknown_opcode r3 */;\n"
        "}\n"
        "void module_func_00002000(ppu_context* ctx) {\n"
        "    /* missing continuation 0x00003000: halt */ return;\n"
        "}\n",
        encoding="utf-8")
    metrics = recompile_game.scan_lift_output(output, {0x1000, 0x2000, 0x4000})
    assert metrics["functions_emitted"] == 2
    assert metrics["missing_function_count"] == 1
    assert "missing_functions_sample" not in metrics
    assert metrics["unsupported_instruction_count"] == 1
    assert metrics["unsupported_instruction_mnemonics"] == {"unknown_opcode": 1}
    assert metrics["unsupported_instruction_encoded_count"] == 0
    assert metrics["unsupported_instruction_unencoded_count"] == 1
    assert metrics["missing_continuation_count"] == 1
    assert "missing_continuation_addresses" not in metrics
    assert not re.search(r"0x[0-9A-Fa-f]{6,}", json.dumps(metrics))


def test_scan_lift_output_groups_unsupported_opcode_fields_without_raw_words(tmp_path):
    output = tmp_path / "ppu"
    output.mkdir()
    (output / "ppu_recomp.cpp").write_text(
        "void func_00001000(ppu_context* ctx) {\n"
        "    /* TODO: .word 0x00000000 [addr=0x00001000 raw=0x00000000] */;\n"
        "    /* TODO: vmx_x531 v1, v2, v3 [raw=0x10221A13] */;\n"
        "    /* TODO: ld? r1, 0x0(r2) [addr=0x00001008 raw=0xE8000003] */;\n"
        "}\n",
        encoding="utf-8")
    metrics = recompile_game.scan_lift_output(output, {0x1000})
    assert metrics["unsupported_instruction_count"] == 3
    assert metrics["unsupported_instruction_encoded_count"] == 3
    assert metrics["unsupported_instruction_unencoded_count"] == 0
    assert metrics["unsupported_instruction_opcode_groups"] == {
        "op00": 1, "op04_vx213": 1, "op3A_ds3": 1,
    }
    assert metrics["unsupported_instruction_distinct_encoding_count"] == 3
    assert metrics["unsupported_instruction_zero_encoding_count"] == 1
    assert metrics["unsupported_instruction_max_encoding_repeat_count"] == 1
    assert "0x10221A13" not in str(metrics)


def test_scan_lift_output_retains_all_opcode_families_without_raw_addresses(tmp_path, monkeypatch):
    monkeypatch.setattr(recompile_game, "_create_ppc_reference_disassembler",
                        lambda: (None, None))
    output = tmp_path / "ppu"
    output.mkdir()
    lines = ["void func_00001000(ppu_context* ctx) {"]
    expected_groups = {}
    for primary in range(40):
        raw = primary << 26
        address = 0x1000 + primary * 4
        group = recompile_game.instruction_opcode_group(raw)
        expected_groups[group] = 1
        lines.append(f"    /* TODO: unknown [addr=0x{address:08X} raw=0x{raw:08X}] */;")
    lines.append("}")
    (output / "ppu_recomp.cpp").write_text("\n".join(lines) + "\n", encoding="utf-8")

    metrics = recompile_game.scan_lift_output(output, {0x1000})
    assert metrics["unsupported_instruction_count"] == 40
    assert metrics["unsupported_instruction_opcode_groups"] == expected_groups
    assert len(metrics["unsupported_instruction_opcode_group_details"]) == 40
    assert not re.search(r"0x[0-9A-Fa-f]{6,}", json.dumps(metrics))
    assert "missing_functions_sample" not in metrics
    assert "missing_continuation_addresses" not in metrics


def test_scan_lift_output_counts_exact_generic_qemu_attn_pattern_as_aggregate(
        tmp_path, monkeypatch):
    monkeypatch.setattr(recompile_game, "_create_ppc_reference_disassembler",
                        lambda: (None, None))
    output = tmp_path / "ppu"
    output.mkdir()
    (output / "ppu_recomp.cpp").write_text(
        "void func_00001000(ppu_context* ctx) {\n"
        "    /* TODO: attn [addr=0x00001000 raw=0x00000200] */;\n"
        "    /* TODO: attn [addr=0x00001004 raw=0x00000201] */;\n"
        "    /* TODO: unknown [addr=0x00001008 raw=0x00000202] */;\n"
        "}\n",
        encoding="utf-8")

    metrics = recompile_game.scan_lift_output(output, {0x1000})
    assert metrics["unsupported_instruction_generic_qemu_attn_exact_pattern_match_count"] == 1
    assert metrics["unsupported_instruction_opcode_group_details"]["op00"][
        "generic_qemu_attn_exact_pattern_match_count"] == 1
    assert "00000200" not in json.dumps(metrics)


def test_scan_lift_output_counts_ppu_data_markers_and_rpcs3_invalid_residual(tmp_path):
    output = tmp_path / "ppu"
    output.mkdir()
    (output / "ppu_recomp.cpp").write_text(
        "void func_00001000(ppu_context* ctx) {\n"
        "    /* ppu-data primary=0x00 */;\n"
        "    /* ppu-data primary=0x3F */;\n"
        "    /* ppu-data primary=0x00 */;\n"
        # 0x7C00001E: RPCS3-invalid but Capstone-recognized (isel) -- an
        # ambiguous encoding deliberately retained as real code, so the
        # residual counter must stay diagnostic-only.
        "    /* TODO: isel r1, r2, r3, cr0lt [addr=0x00001008 raw=0x7C00001E] */;\n"
        "}\n",
        encoding="utf-8")

    metrics = recompile_game.scan_lift_output(output, {0x1000})
    assert metrics["ppu_data_word_count"] == 3
    assert metrics["ppu_data_word_primaries"] == {"op00": 2, "op3F": 1}
    assert metrics["unsupported_instruction_count"] == 1
    assert metrics["unsupported_instruction_rpcs3_invalid_count"] == 1
    assert metrics["ppu_data_word_classifier"]
    assert "0x7C00001E" not in json.dumps(metrics)


def test_scan_lift_output_reports_rpcs3_invalid_residual_only_with_table(tmp_path, monkeypatch):
    output = tmp_path / "ppu"
    output.mkdir()
    (output / "ppu_recomp.cpp").write_text(
        "void func_00001000(ppu_context* ctx) {\n"
        "    /* TODO: isel r1, r2, r3, cr0lt [addr=0x00001008 raw=0x7C00001E] */;\n"
        "}\n",
        encoding="utf-8")

    real_scan = recompile_game.scan_lift_output
    source = Path(real_scan.__code__.co_filename).read_text(encoding="utf-8")
    assert "_rpcs3_name is not None" in source
    metrics = recompile_game.scan_lift_output(output, {0x1000})
    # The validity table ships with the repo, so the residual metric is
    # available even when Capstone is absent (python3-only environments).
    assert metrics["unsupported_instruction_rpcs3_invalid_count"] == 1


def test_instrument_lifter_data_words_is_fail_closed_and_idempotent(tmp_path):
    lifter = tmp_path / "ppu_lifter.py"
    original = "class PPULifter:\n    pass\n"
    lifter.write_text(original, encoding="utf-8")
    with pytest.raises(ppu_data_words.PpuDataWordsError):
        ppu_data_words.instrument_lifter_data_words(lifter)
    assert lifter.read_text(encoding="utf-8") == original


def test_ppu_data_word_helper_classifies_by_rpcs3_table():
    """The generated helper is a pure table lookup: RPCS3 = Cell authority."""
    namespace: dict = {}
    exec(compile(ppu_data_words._build_helper_source(), "ppu_data_helper", "exec"),
         namespace)
    is_data = namespace["_ppu_is_data_word"]
    cases = {
        # Data: zero word, attn-family, strict-SC exceptions, POWER7+ lenient
        # Capstone artifacts, VLE/PMU primaries.
        0x00000000: True, 0x00000226: True, 0x00000200: True,
        0x44000000: True, 0x44000003: True, 0xE8410007: True,
        0xE4100020: True, 0x10600213: True, 0x7C00001E: True, 0x7C0003F8: True,
        # Real Cell-PPU instructions (RPCS3 decodes them).
        0x44000001: False, 0x44000002: False, 0x7C000038: False,
        0x7C00026C: False, 0x7C0003AC: False, 0xFC000018: False,
        0xFC000080: False, 0x7C6321D6: False, 0x78000FA8: False,
    }
    mismatches = [(hex(w), e, is_data(w)) for w, e in cases.items() if is_data(w) != e]
    assert mismatches == []
    assert set(namespace["_PPU_STRICT_SC_WORDS"]) == {0x44000001, 0x44000002}


def test_opcode_family_annotation_covers_top_32_and_compactly_lists_remaining_groups():
    groups = {f"op{index:02X}": 100 - index for index in range(80)}
    details = {
        group: {
            "distinct_encoding_count": 2,
            "zero_encoding_count": 0,
            "max_encoding_repeat_count": 1,
            "reference_decoded_count": 1,
            "reference_unrecognized_count": count - 1,
            "generic_qemu_attn_exact_pattern_match_count": int(group == "op00"),
            "reference_decoded_mnemonics": {"attn": 1},
        }
        for group, count in groups.items()
    }
    module = {
        "unsupported_instruction_opcode_groups": groups,
        "unsupported_instruction_opcode_group_details": details,
        "unsupported_instruction_count": sum(groups.values()) + 5,
        "unsupported_instruction_reference_decoder": "Capstone test",
    }

    summaries = recomp_diagnostics.format_opcode_family_detail_summaries(module, "EBOOT")
    combined = "\n".join(summaries)
    ranked = sorted(groups.items(), key=lambda item: (-item[1], item[0]))
    assert len([item for item in summaries if "family-details " in item]) == 2
    assert len([item for item in summaries if "other-family-TODO " in item]) == 1
    assert all(len(summary) < 4096 for summary in summaries)
    assert all(f"{group}(TODO={count};" in combined for group, count in ranked[:32])
    assert all(f"{group}:{count}" in combined for group, count in ranked[32:])
    assert "family-coverage groups=80" in combined
    assert f"grouped-TODO={sum(groups.values())}" in combined
    assert f"module-TODO={sum(groups.values()) + 5}" in combined
    assert "ungrouped-TODO=5" in combined and "grouped-excess=0" in combined
    assert combined.count("generic-QEMU-ATTN-exact-pattern=") == 32
    assert "raw=" not in combined and "0x00000200" not in combined


def test_opcode_family_annotations_bound_a_large_tail_and_list_every_group():
    groups = {f"op{index:02X}": 100 for index in range(32)}
    groups.update({f"op{index:02X}": 1 for index in range(32, 64)})
    groups.update({f"op04_vx{index:03X}": 1 for index in range(1024)})
    groups.update({f"op3F_xo{index:03X}": 1 for index in range(228)})
    module = {
        "unsupported_instruction_opcode_groups": groups,
        "unsupported_instruction_opcode_group_details": {},
        "unsupported_instruction_count": sum(groups.values()),
    }

    summaries = recomp_diagnostics.format_opcode_family_detail_summaries(module, "EBOOT")
    combined = "\n".join(summaries)
    tail_summaries = [item for item in summaries if "other-family-TODO " in item]
    listed_tail = {
        entry.rsplit(":", 1)[0]
        for summary in tail_summaries
        for entry in summary.split(": ", 1)[1].split(",")
    }
    expected_tail = set(groups) - {f"op{index:02X}" for index in range(32)}
    assert len(expected_tail) == 1284
    assert listed_tail == expected_tail
    assert len(summaries) <= 10
    assert all(len(summary) < 4096 for summary in summaries)
    assert "other-groups=1284" in combined and "other-TODO=1284" in combined
    assert "grouped-TODO=4484" in combined and "ungrouped-TODO=0" in combined
    assert "raw=" not in combined and "0x00000200" not in combined


def test_instrument_lifter_todo_encodings_is_comment_only_and_idempotent(tmp_path):
    lifter = tmp_path / "ppu_lifter.py"
    lifter.write_text(
        'def lift(mn, insn):\n'
        '    return f"/* TODO: {mn} {insn.operands} */;"\n',
        encoding="utf-8")
    recompile_game.instrument_lifter_todo_encodings(lifter)
    once = lifter.read_text(encoding="utf-8")
    assert "[addr=0x{insn.addr:08X} raw=0x{(insn.raw or 0):08X}]" in once
    assert "return f\"/* TODO:" in once
    recompile_game.instrument_lifter_todo_encodings(lifter)
    assert lifter.read_text(encoding="utf-8") == once


def test_instrument_lifter_upgrades_older_raw_only_marker(tmp_path):
    lifter = tmp_path / "ppu_lifter.py"
    lifter.write_text(
        'def lift(mn, insn):\n'
        '    return f"/* TODO: {mn} {insn.operands} [raw=0x{(insn.raw or 0):08X}] */;"\n',
        encoding="utf-8")
    recompile_game.instrument_lifter_todo_encodings(lifter)
    source = lifter.read_text(encoding="utf-8")
    assert "[addr=0x{insn.addr:08X} raw=0x{(insn.raw or 0):08X}]" in source


def test_scan_lift_output_preserves_unknown_mnemonic_suffixes_and_reference_decode(
        tmp_path, monkeypatch):
    class FakeDecoder:
        def disasm(self, code, address, count=1):
            word = int.from_bytes(code, "big")
            mnemonic = {0x10221A13: "vperm", 0x7800001C: "rldicl"}.get(word)
            return iter([SimpleNamespace(mnemonic=mnemonic)] if mnemonic else [])

    monkeypatch.setattr(recompile_game, "_create_ppc_reference_disassembler",
                        lambda: (FakeDecoder(), "test"))
    output = tmp_path / "ppu"
    output.mkdir()
    (output / "ppu_recomp.cpp").write_text(
        "void func_00001000(ppu_context* ctx) {\n"
        "    /* TODO: ld? r3, 0x0(r4) [addr=0x00001000 raw=0xE8000003] */;\n"
        "    /* TODO: std? r3, 0x0(r4) [addr=0x00001004 raw=0xF8000002] */;\n"
        "    /* TODO: rld?? r3, r4, 0, 0 [addr=0x00001008 raw=0x7800001C] */;\n"
        "    /* TODO: vmx_x531 v1, v2, v3 [addr=0x0000100C raw=0x10221A13] */;\n"
        "    /* TODO: vmx_x531 v1, v2, v3 [addr=0x00001010 raw=0x10221A13] */;\n"
        "}\n",
        encoding="utf-8")

    metrics = recompile_game.scan_lift_output(output, {0x1000})
    assert metrics["unsupported_instruction_mnemonics"] == {
        "ld?": 1, "rld??": 1, "std?": 1, "vmx_x531": 2,
    }
    assert metrics["unsupported_instruction_reference_decoder"] == "Capstone test"
    assert metrics["unsupported_instruction_reference_decoded_count"] == 3
    assert metrics["unsupported_instruction_reference_unrecognized_count"] == 2
    assert metrics["unsupported_instruction_distinct_encoding_count"] == 4
    assert metrics["unsupported_instruction_zero_encoding_count"] == 0
    assert metrics["unsupported_instruction_max_encoding_repeat_count"] == 2
    assert metrics["unsupported_instruction_reference_group_mnemonics"] == {
        "op04_vx213:vperm": 2,
        "op1E_subE:rldicl": 1,
        "op3A_ds3:unrecognized": 1,
        "op3E_ds2:unrecognized": 1,
    }
    detail = metrics["unsupported_instruction_opcode_group_details"]["op04_vx213"]
    # В тестах ppu_isa_table недоступен -> имена ISA = "unnamed"; сырых слов нет.
    assert detail["top_encodings"] == [{"isa_name": "unnamed", "count": 2}]
    assert {k: v for k, v in detail.items() if k != "top_encodings"} == {
        "count": 2,
        "distinct_encoding_count": 1,
        "zero_encoding_count": 0,
        "max_encoding_repeat_count": 2,
        "generic_qemu_attn_exact_pattern_match_count": 0,
        "reference_decoded_count": 2,
        "reference_unrecognized_count": 0,
        "reference_decoded_mnemonics": {"vperm": 2},
    }
    assert "0x10221A13" not in str(metrics)


def _fake_eboot_parser_state(exports=None, imports=None):
    exports = exports or []
    imports = imports or []
    export_start = 0x1100 if exports else 0
    export_end = export_start + sum(entry.size for entry in exports) if exports else 0
    import_start = 0x1140 if imports else 0
    import_end = import_start + sum(entry.size for entry in imports) if imports else 0
    raw = bytearray(0x500)
    param_offset = 0x40
    struct.pack_into(">I", raw, param_offset + 4, 0x1B434CEC)
    struct.pack_into(">IIII", raw, param_offset + 16,
                     export_start, export_end, import_start, import_end)
    struct.pack_into(">II", raw, 0x120, 0x2000, 0x3000)
    parser = SimpleNamespace(
        PT_LOAD=1, PT_PROC_PRX_PARAM=0x60000002, ET_EXEC=2,
        PROC_PRX_PARAM_MAGIC=0x1B434CEC,
        PRXExportEntry=SimpleNamespace(SIZE_MIN=0x1C),
        PRXImportEntry=SimpleNamespace(SIZE_MIN=0x2C),
    )
    elf = SimpleNamespace(
        raw_data=raw,
        elf_offset=0,
        elf_header=SimpleNamespace(e_type=2, is64=True, big_endian=True),
        program_headers=[
            SimpleNamespace(p_type=1, p_vaddr=0x1000, p_offset=0x100, p_filesz=0x300),
            SimpleNamespace(p_type=0x60000002, p_vaddr=0, p_offset=param_offset, p_filesz=0x20),
        ],
        module_info=SimpleNamespace(
            exports_start=export_start, exports_end=export_end,
            imports_start=import_start, imports_end=import_end),
        exports=exports,
        imports=imports,
    )
    return parser, elf


def test_eboot_export_scan_accepts_nonzero_empty_table_range():
    parser, elf = _fake_eboot_parser_state()
    elf.module_info.exports_start = elf.module_info.exports_end = 0x660F34
    struct.pack_into(">IIII", elf.raw_data, 0x50,
                     elf.module_info.exports_start, elf.module_info.exports_end,
                     elf.module_info.imports_start, elf.module_info.imports_end)
    exports, metadata = recompile_game.inspect_eboot_prx_tables(elf, parser, [], [])
    assert exports == []
    assert metadata["exports_complete"] is True
    assert metadata["imports_complete"] is True


def test_eboot_export_scan_maps_nid_to_lifted_function_symbol():
    export = SimpleNamespace(size=0x1C, name_str="game_library", num_funcs=1,
                             num_vars=0, num_tlsvars=0, nids=[0x1234], addrs=[0x1020])
    parser, elf = _fake_eboot_parser_state(exports=[export])
    exports, metadata = recompile_game.inspect_eboot_prx_tables(
        elf, parser, [{"start": "0x2000", "toc": "0x3000"}], [])
    assert metadata["exports_complete"] is True
    assert metadata["imports_complete"] is True
    assert exports == [{"library": "game_library", "nid": "00001234",
                        "opd": "0x00001020", "code": "0x00002000",
                        "symbol": "func_00002000"}]


def test_eboot_export_scan_rejects_incomplete_export_table():
    export = SimpleNamespace(size=0x1C, name_str="game_library", num_funcs=1,
                             num_vars=0, num_tlsvars=0, nids=[0x1234], addrs=[0x1020])
    parser, elf = _fake_eboot_parser_state(exports=[export])
    elf.module_info.exports_end += 4
    struct.pack_into(">I", elf.raw_data, 0x54, elf.module_info.exports_end)
    exports, metadata = recompile_game.inspect_eboot_prx_tables(
        elf, parser, [{"start": "0x2000", "opd": "0x1020", "toc": "0x3000"}], [])
    assert exports[0]["symbol"] == "func_00002000"
    assert metadata["exports_complete"] is False


def test_eboot_import_inventory_is_cross_checked_against_elf_table():
    imported = SimpleNamespace(size=0x2C, name_str="cellFs", num_funcs=1,
                               num_vars=0, num_tlsvars=0, nids=[0xABCD],
                               addrs=[0x5000], nid_table_ptr=0x1200,
                               stub_table_ptr=0x1210)
    parser, elf = _fake_eboot_parser_state(imports=[imported])
    _exports, metadata = recompile_game.inspect_eboot_prx_tables(
        elf, parser, [], [{"library": "cellFs", "nid": "0xABCD", "stub": "0x5000"}])
    assert metadata["imports_complete"] is True
    _exports, mismatch = recompile_game.inspect_eboot_prx_tables(
        elf, parser, [], [{"library": "cellFs", "nid": "0xABCD", "stub": "0x5004"}])
    assert mismatch["imports_complete"] is False


def test_eboot_dependency_scan_rejects_data_exports_and_imports():
    export = SimpleNamespace(size=0x1C, name_str="game-library", num_funcs=1,
                             num_vars=1, num_tlsvars=0, nids=[0x1234, 0x5678],
                             addrs=[0x1020, 0x1030])
    imported = SimpleNamespace(size=0x2C, name_str="cellFs", num_funcs=1,
                               num_vars=1, num_tlsvars=0, nids=[0xABCD, 0xBCDE],
                               addrs=[0x5000, 0x5004], nid_table_ptr=0x1200,
                               stub_table_ptr=0x1210)
    parser, elf = _fake_eboot_parser_state(exports=[export], imports=[imported])
    exports, metadata = recompile_game.inspect_eboot_prx_tables(
        elf, parser, [{"start": "0x2000", "opd": "0x1020", "toc": "0x3000"}],
        [{"library": "cellFs", "nid": "0xABCD", "stub": "0x5000"}])
    assert exports[0]["symbol"] == "func_00002000"
    assert metadata["exports_complete"] is False
    assert metadata["imports_complete"] is False
    assert metadata["non_function_exports"] == 1


def test_normalize_import_records_and_flatten_prx_imports():
    records, complete = recompile_game.normalize_import_records([
        {"library": " cellFs ", "nid": "0xABCD", "stub": "0x1000"},
    ])
    assert complete is True
    assert records == [{"library": "cellFs", "nid": "0000ABCD", "stub": "0x00001000"}]

    records, complete = recompile_game.flatten_prx_imports({
        "cellFs": {"0xABCD": "0x2000"},
    })
    assert complete is True
    assert records == [{"library": "cellFs", "nid": "0000ABCD", "stub": "0x00002000"}]
    _records, complete = recompile_game.flatten_prx_imports({"cellFs": "not-a-map"})
    assert complete is False


def test_flatten_prx_exports_maps_nested_nids_to_prefixed_lifted_symbols():
    records, complete = recompile_game.flatten_prx_exports({
        "toc": "0x02003000",
        "exports": {"game-library": {"0x1234": "0x02000100"}},
        "opd_to_code": {"0x02000100": "0x02000200"},
    }, "game_module_")
    assert complete is True
    assert records == [{
        "library": "game-library", "nid": "00001234", "opd": "0x02000100",
        "code": "0x02000200", "symbol": "game_module_func_02000200",
    }]
    _records, complete = recompile_game.flatten_prx_exports({
        "exports": {"game-library": {"0x1234": "0x02000100"}},
        "opd_to_code": {},
    }, "game_module_")
    assert complete is False


def test_eboot_import_inventory_verifies_psl1ght_zero_count_inference():
    imported = SimpleNamespace(size=0x2C, name_str="cellFs", num_funcs=0,
                               num_vars=0, num_tlsvars=0, nids=[], addrs=[],
                               nid_table_ptr=0x11FC, stub_table_ptr=0x11F8)
    parser, elf = _fake_eboot_parser_state(imports=[imported])
    elf.module_info.imports_start = 0x1200
    elf.module_info.imports_end = 0x122C
    struct.pack_into(">IIII", elf.raw_data, 0x50,
                     elf.module_info.exports_start, elf.module_info.exports_end,
                     elf.module_info.imports_start, elf.module_info.imports_end)
    struct.pack_into(">I", elf.raw_data, 0x2F8, 0x5000)
    struct.pack_into(">I", elf.raw_data, 0x2FC, 0xABCD)
    _exports, metadata = recompile_game.inspect_eboot_prx_tables(
        elf, parser, [], [{"library": "cellFs", "nid": "0xABCD", "stub": "0x5000"}])
    assert metadata["imports_complete"] is True
    assert metadata["import_count_inference_used"] is True


def test_prx_table_inventory_matches_lifted_imports_and_exports(monkeypatch):
    export = SimpleNamespace(size=0x1C, name_str="game-library", num_funcs=1,
                             num_vars=0, num_tlsvars=0, nids=[0x1234], addrs=[0x1020],
                             nid_table_ptr=0x1100, stub_table_ptr=0x1110)
    imported = SimpleNamespace(size=0x2C, name_str="cellFs", num_funcs=1,
                               num_vars=0, num_tlsvars=0, nids=[0xABCD], addrs=[0x1030],
                               nid_table_ptr=0x1120, stub_table_ptr=0x1130)
    parser = SimpleNamespace(
        PT_LOAD=1, ET_SCE_PPURELEXEC=0xFFA4,
        PRXExportEntry=SimpleNamespace(SIZE_MIN=0x1C),
        PRXImportEntry=SimpleNamespace(SIZE_MIN=0x2C),
    )
    elf = SimpleNamespace(
        raw_data=bytearray(0x500),
        elf_header=SimpleNamespace(e_type=0xFFA4, is64=True, big_endian=True),
        module_info=SimpleNamespace(exports_start=0x1100, exports_end=0x111C,
                                    imports_start=0x1120, imports_end=0x114C),
        program_headers=[SimpleNamespace(p_type=1, p_vaddr=0x1000, p_offset=0x100,
                                         p_filesz=0x300)],
        exports=[export], imports=[imported],
    )

    class FakeELF:
        def __init__(self, _path):
            self.__dict__.update(elf.__dict__)

        def load(self):
            return None

    parser.ELFFile = FakeELF
    monkeypatch.setattr(recompile_game, "_load_ps3_elf_parser", lambda _path: parser)
    metadata = recompile_game.scan_prx_module_tables(
        Path("fake.sprx"), Path("elf_parser.py"),
        [{"library": "game-library", "nid": "00001234", "code": "0x02000100"}],
        [{"library": "cellFs", "nid": "0000ABCD", "stub": "0x02000200"}],
        {0x02000100},
    )
    assert metadata["exports_complete"] is True
    assert metadata["imports_complete"] is True
    assert metadata["function_exports"] == 1
    assert metadata["function_imports"] == 1


def test_dependency_inventory_matches_prx_exports_but_marks_them_unlinked():
    modules = [
        {
            "path": "EBOOT.BIN", "kind": "EBOOT", "import_inventory_complete": True,
            "export_inventory_complete": True,
            "imports": [{"library": "game-library", "nid": "00001234", "stub": "0x00010000"}],
            "exports": [],
        },
        {
            "path": "game-library.sprx", "kind": "PRX", "import_inventory_complete": True,
            "export_inventory_complete": True, "imports": [],
            "exports": [{"library": "game-library", "nid": "00001234",
                         "code": "0x02000100", "symbol": "game_func_02000100"}],
        },
    ]
    inventory = recompile_game.resolve_module_dependencies(modules, set())
    assert inventory["inventory_complete"] is True
    assert inventory["matched_module_exports"] == 1
    assert inventory["internal_imports_unlinked"] == 1
    assert inventory["edges"][0]["status"] == "matched-export-not-linked"


def test_dependency_inventory_classifies_hle_nids():
    modules = [{
        "path": "EBOOT.BIN", "kind": "EBOOT", "import_inventory_complete": True,
        "export_inventory_complete": True,
        "imports": [{"library": "cellFs", "nid": "0x0000ABCD", "stub": "0x00010000"}],
        "exports": [],
    }]
    inventory = recompile_game.resolve_module_dependencies(modules, {"0000ABCD"})
    assert inventory["hle_import_nids"] == ["0000ABCD"]
    assert inventory["edges"][0]["status"] == "hle-handler"
    assert inventory["unresolved_imports"] == 0


def _write_sysprx_runtime_fixture(root: Path, *, include_boot_call: bool = True,
                                 fake_thread_create: bool = False,
                                 add_unparsed_registration: bool = False) -> None:
    sysprx = root / "runtime/ppu/ppu_sysprx.cpp"
    sysprx.parent.mkdir(parents=True, exist_ok=True)
    thread_create_handler = "crt_ok" if fake_thread_create else "hle_ppu_thread_create"
    registrations = [
        '    ps3_hle_register_ctx(0x15BAE46Bu, "_cellGcmInitBody", hle_cellGcmInitBody);',
        '    ps3_hle_register_ctx(ps3_compute_nid("sys_ppu_thread_create"), '
        f'"sys_ppu_thread_create", {thread_create_handler});',
        '    ps3_hle_register_ctx(ps3_compute_nid("sys_ppu_thread_get_id"), '
        '"sys_ppu_thread_get_id", sys_ppu_thread_get_id);',
        '    ps3_hle_register_ctx(ps3_compute_nid("sys_initialize_tls"), '
        '"sys_initialize_tls", sys_initialize_tls);',
        '    ps3_hle_register_ctx(ps3_compute_nid("sys_time_get_system_time"), '
        '"sys_time_get_system_time", sys_time_get_system_time);',
        '    ps3_hle_register_ctx(ps3_compute_nid("sys_ppu_thread_exit"), '
        '"sys_ppu_thread_exit", hle_ppu_thread_exit);',
        '    ps3_hle_register_ctx(ps3_compute_nid("_sys_process_atexitspawn"), '
        '"_sys_process_atexitspawn", crt_ok);',
        *[
            f'    ps3_hle_register_ctx(ps3_compute_nid("{name}"), "{name}", {handler});'
            for name, handler in [
                ("sys_prx_load_module", "sys_prx_load_module"),
                ("sys_prx_load_module_by_fd", "sys_prx_load_module_by_fd"),
                ("sys_prx_load_module_on_memcontainer", "sys_prx_load_module_on_memcontainer"),
                ("sys_prx_load_module_on_memcontainer_by_fd", "sys_prx_load_module_on_memcontainer_by_fd"),
                ("sys_mmapper_free_memory", "sys_mmapper_free_memory"),
                ("_sys_spu_printf_initialize", "sys_spu_printf_initialize"),
                ("sys_mmapper_unmap_memory", "sys_mmapper_unmap_memory"),
                ("sys_mmapper_map_memory", "sys_mmapper_map_memory"),
                ("_sys_spu_printf_finalize", "sys_spu_printf_finalize"),
                ("sys_spu_image_close", "sys_spu_image_close"),
                ("sys_process_is_stack", "sys_process_is_stack"),
                ("sys_mmapper_allocate_memory", "sys_mmapper_allocate_memory"),
            ]
        ],
    ]
    if add_unparsed_registration:
        registrations.append('    ps3_hle_register_ctx(dynamic_nid(), "unparsed", crt_ok);')
    source_lines = [
        "extern void ps3_net_host_register(unsigned int (*guest_alloc)(unsigned int, unsigned int));",
        "static void hle_cellGcmInitBody(void* ctx) { (void)ctx; }",
        "static void hle_ppu_thread_create(void* ctx) { (void)ctx; }",
        "static void sys_ppu_thread_get_id(void* ctx) { (void)ctx; }",
        "static void sys_initialize_tls(void* ctx) { (void)ctx; }",
        "static void sys_time_get_system_time(void* ctx) { (void)ctx; }",
        "static void hle_ppu_thread_exit(void* ctx) { (void)ctx; }",
        "static void crt_ok(void* ctx) { (void)ctx; }",
        "static void sys_prx_load_module(void* ctx) { (void)ctx; }",
        "static void sys_prx_load_module_by_fd(void* ctx) { (void)ctx; }",
        "static void sys_prx_load_module_on_memcontainer(void* ctx) { (void)ctx; }",
        "static void sys_prx_load_module_on_memcontainer_by_fd(void* ctx) { (void)ctx; }",
        "static void sys_mmapper_free_memory(void* ctx) { (void)ctx; }",
        "static void sys_spu_printf_initialize(void* ctx) { (void)ctx; }",
        "static void sys_mmapper_unmap_memory(void* ctx) { (void)ctx; }",
        "static void sys_mmapper_map_memory(void* ctx) { (void)ctx; }",
        "static void sys_spu_printf_finalize(void* ctx) { (void)ctx; }",
        "static void sys_spu_image_close(void* ctx) { (void)ctx; }",
        "static void sys_process_is_stack(void* ctx) { (void)ctx; }",
        "static void sys_mmapper_allocate_memory(void* ctx) { (void)ctx; }",
        'extern "C" void ppu_sysprx_register(void) {',
        "    ps3_net_host_register(0);",
        *registrations,
        "}",
        '// ps3_hle_register_ctx(dynamic_nid(), "comment-only", crt_ok);',
    ]
    sysprx.write_text("\n".join(source_lines) + "\n", encoding="utf-8")
    main = root / "templates/project/main.cpp"
    main.parent.mkdir(parents=True, exist_ok=True)
    main_lines = ["void ppu_sysprx_register(void);", "void ppu_fs_register(void);",
                  "int main() {"]
    if include_boot_call:
        main_lines.append("    ppu_sysprx_register();")
        main_lines.append("    ppu_fs_register();")
    main_lines.extend(["    return 0;", "}"])
    main.write_text("\n".join(main_lines) + "\n", encoding="utf-8")
    net = root / "libs/network/sysNet.c"
    net.parent.mkdir(parents=True, exist_ok=True)
    net_pairs = [
        ("socket", "h_socket"), ("socketclose", "h_close"), ("bind", "h_bind"),
        ("listen", "h_listen"), ("accept", "h_accept"), ("connect", "h_connect"),
        ("send", "h_send"), ("sendto", "h_sendto"), ("recv", "h_recv"),
        ("recvfrom", "h_recvfrom"), ("setsockopt", "h_setsockopt"),
        ("getsockopt", "h_getsockopt"), ("getsockname", "h_getsockname"),
        ("socketselect", "h_select"), ("inet_addr", "h_inet_addr"),
        ("gethostbyname", "h_gethostbyname"), ("_sys_net_errno_loc", "h_errno_loc"),
        ("sys_net_get_sockinfo", "h_get_sockinfo"),
        ("shutdown", "h_shutdown"),          # real but not audited
        ("sys_net_free_thread_context", "h_ok"),   # placeholder: never audited
    ]
    net_lines = [f"static void {h}(void* ctx) {{ (void)ctx; }}"
                 for _, h in net_pairs]
    net_lines.append("void ps3_net_host_register(unsigned int (*guest_alloc)(unsigned int, unsigned int)) {")
    net_lines.append("    (void)guest_alloc;")
    net_lines.append("    static const struct { const char* name; void (*fn)(void*); } tab[] = {")
    net_lines.extend(f'        {{ "{n}", {h} }},' for n, h in net_pairs)
    net_lines.append("    };")
    net_lines.append("}")
    net.write_text("\n".join(net_lines) + "\n", encoding="utf-8")
    fs = root / "runtime/ppu/ppu_fs.cpp"
    fs_registrations = [
        '    ps3_hle_register_ctx(ps3_compute_nid("cellFsRmdir"), "cellFsRmdir", cellFsRmdir);',
        '    ps3_hle_register_ctx(ps3_compute_nid("cellFsSdataOpenByFd"), '
        '"cellFsSdataOpenByFd", cellFsSdataOpenByFd);',
        '    ps3_hle_register_ctx(ps3_compute_nid("cellFsFsync"), "cellFsFsync", cellFsFsync);',
        '    ps3_hle_register_ctx(ps3_compute_nid("cellFsUtime"), "cellFsUtime", cellFsUtime);',
        '    ps3_hle_register_ctx(0xB1840B53u, "cellFsSdataOpen", cellFsSdataOpen);',
    ]
    fs_source_lines = [
        "static void cellFsRmdir(void* ctx) { (void)ctx; }",
        "static void cellFsSdataOpenByFd(void* ctx) { (void)ctx; }",
        "static void cellFsFsync(void* ctx) { (void)ctx; }",
        "static void cellFsUtime(void* ctx) { (void)ctx; }",
        "static void cellFsSdataOpen(void* ctx) { (void)ctx; }",
        'extern "C" void ppu_fs_register(void) {',
        *fs_registrations,
        "}",
    ]
    fs.write_text("\n".join(fs_source_lines) + "\n", encoding="utf-8")
    cmake = root / "templates/project/CMakeLists.txt"
    cmake.write_text(
        'set(SOURCES "${PS3RECOMP_DIR}/runtime/ppu/ppu_sysprx.cpp"\n'
        '            "${PS3RECOMP_DIR}/runtime/ppu/ppu_fs.cpp")\n'
        'file(GLOB HLE_NID_SOURCES "${PS3RECOMP_DIR}/libs/*.c")\n',
        encoding="utf-8",
    )


def test_runtime_hle_inventory_counts_only_wired_audited_implementations(tmp_path):
    root = tmp_path / "ps3recomp"
    _write_sysprx_runtime_fixture(root)
    inventory = scan_sysprx_runtime_hle(root)

    expected = {
        "15BAE46B", "24A1EA07", "350D454E", "744680A2", "8461E528", "AFF080A4",
        # audited cellFs registry (round 8): real host-backed handlers.
        # cellFsSdataOpenByFd (6D3BB15B) is audited since the Stage-2 gate
        # batch turned its stub into the real MSELF member open.
        "2796FDF3", "967A162B", "BEF554A4", "B1840B53", "6D3BB15B",
        # audited libnet host-socket table (round 8 net batch)
        "9C056962", "6DB6E8CD", "B0A59804", "28E208BB", "C94F6939", "64F66D35",
        "DC751B40", "9647570B", "FBA04F37", "1F953B9F", "88F03575", "5A045BD1",
        "13EFE7F5", "3F09E20A", "DABBC2C0", "71F4C717", "6005CDE1", "3B27C780",
        # audited sysPrx batch (round 8): prx_load x4, mmapper map/unmap/free,
        # spu_image_close, spu_printf init/finalize
        "26090058", "EF68C17C", "AA6D9BFF", "A330AD84", "409AD939", "45FE2FCE",
        "4643BA6E", "4F7172C9", "B257540B", "DC578057", "DD3B27AC", "E0DA8EFD",
        # Stage-2 gate batch (audited library handlers, generated HLE)
        "48436B2D", "73E06F91", "8A85674D", "918288FB", "B53C54FA", "D3790A86",
        "BAEDF689", "FF0A21B7",
    }
    assert inventory.complete is True
    assert inventory.source_registration_count == 44   # 19 sysprx + 5 fs + 20 net
    assert inventory.nids == expected
    # These two runtime registrations target a generic unconditional-success
    # placeholder and must not make their imports look implemented.
    assert compute_ps3_nid("_sys_process_atexitspawn") not in inventory.nids
    assert "2C847572" not in inventory.nids


def test_runtime_hle_inventory_fails_closed_on_unwired_or_unparsed_source(tmp_path):
    root = tmp_path / "ps3recomp"
    _write_sysprx_runtime_fixture(root, include_boot_call=False)
    inventory = scan_sysprx_runtime_hle(root)
    assert inventory.complete is False
    assert inventory.nids == frozenset()

    _write_sysprx_runtime_fixture(root, add_unparsed_registration=True)
    inventory = scan_sysprx_runtime_hle(root)
    assert inventory.complete is False
    assert inventory.nids == frozenset()


def test_runtime_hle_inventory_rejects_placeholder_for_audited_handler(tmp_path):
    root = tmp_path / "ps3recomp"
    _write_sysprx_runtime_fixture(root, fake_thread_create=True)
    inventory = scan_sysprx_runtime_hle(root)
    assert inventory.complete is False
    assert inventory.nids == frozenset()


def test_runtime_hle_resolution_uses_registered_behavior_not_symbol_candidates(tmp_path):
    root = tmp_path / "ps3recomp"
    _write_sysprx_runtime_fixture(root)
    inventory = scan_sysprx_runtime_hle(root)
    candidates = recompile_game.load_hle_symbol_candidates()
    modules = [{
        "path": "EBOOT.BIN", "kind": "EBOOT", "import_inventory_complete": True,
        "export_inventory_complete": True,
        "imports": [
            {"library": "sysPrxForUser", "nid": "24A1EA07"},
            {"library": "sysPrxForUser", "nid": "2C847572"},
        ],
        "exports": [],
    }]

    result = recompile_game.resolve_module_dependencies(modules, set(inventory.nids), candidates)
    assert [edge["status"] for edge in result["edges"]] == ["hle-handler", "unresolved"]
    assert result["unresolved_imports"] == 1
    assert result["edges"][1]["symbol_candidate"] == "_sys_process_atexitspawn"


def test_pamf_symbol_candidate_stays_unresolved_until_verified_overlay_nid_is_registered():
    from hle_overlays import PAMF_NID, PAMF_SYMBOL

    candidates = recompile_game.load_hle_symbol_candidates()
    modules = [{
        "path": "EBOOT.BIN", "kind": "EBOOT", "import_inventory_complete": True,
        "export_inventory_complete": True,
        "imports": [{"library": "cellPamf", "nid": PAMF_NID}],
        "exports": [],
    }]
    unresolved = recompile_game.resolve_module_dependencies(modules, set(), candidates)
    assert unresolved["edges"][0]["status"] == "unresolved"
    assert unresolved["edges"][0]["symbol_candidate"] == PAMF_SYMBOL

    verified = recompile_game.resolve_module_dependencies(
        modules, set(HLE_OVERLAY_NIDS), candidates)
    assert verified["edges"][0]["status"] == "hle-handler"
    assert verified["unresolved_imports"] == 0


def test_hle_symbol_candidate_database_has_hash_valid_names_for_all_known_imports():
    candidates = recompile_game.load_hle_symbol_candidates()
    # 42 Ice Age + 43 Contrast (round 8) + 6 names resolved from the user's device
    # log itself: their sha1(name + salt) equals a nid= the runtime printed in a
    # [GSTACK] dump (tools/guest_threads.py), so they name where a thread is parked.
    assert len(candidates) == 91, len(candidates)
    for nid, symbol in (("2A6D9D51", "sys_lwcond_wait"),
                        ("0B4B62D5", "cellGcmSetPrepareFlip"),
                        ("21AC3697", "cellGcmAddressToOffset"),
                        ("9D98AFA0", "cellSysutilRegisterCallback")):
        assert candidates[("sysprxforuser" if symbol.startswith("sys_")
                           else "cellgcmsys" if "Gcm" in symbol else "cellsysutil")
                          .casefold(), nid]["symbol"] == symbol, nid
    assert candidates[("cellgcmSys".casefold(), "15BAE46B")]["symbol"] == "_cellGcmInitBody"
    assert candidates[("celll10n".casefold(), "A298CAD2")]["symbol"] == "l10n_convert_str"
    assert candidates[("cellsail", "3A2D806C")]["symbol"] == "cellSailFutureGet"
    assert candidates[("sysprxforuser", "24A1EA07")]["symbol"] == "sys_ppu_thread_create"


def test_verified_hle_overlay_is_content_addressed_and_idempotent(tmp_path):
    original = b"exact upstream anchor\n"
    patched = b"verified runtime handler\n"
    overlay = FileOverlay(
        path="libs/codec/example.c",
        base_sha256=hashlib.sha256(original).hexdigest(),
        patched_sha256=hashlib.sha256(patched).hexdigest(),
        replacements=(("exact upstream anchor", "verified runtime handler"),),
    )
    target = tmp_path / overlay.path
    target.parent.mkdir(parents=True)
    target.write_bytes(original)

    assert _apply_file_overlays(tmp_path, (overlay,)) == (overlay.path,)
    assert target.read_bytes() == patched
    assert _apply_file_overlays(tmp_path, (overlay,)) == (overlay.path,)
    assert target.read_bytes() == patched


def test_verified_hle_overlay_refuses_unrecognized_source_without_writing(tmp_path):
    original = b"locally modified upstream source\n"
    overlay = FileOverlay(
        path="libs/codec/example.c",
        base_sha256=hashlib.sha256(b"expected source\n").hexdigest(),
        patched_sha256=hashlib.sha256(b"patched source\n").hexdigest(),
        replacements=(("expected source", "patched source"),),
    )
    target = tmp_path / overlay.path
    target.parent.mkdir(parents=True)
    target.write_bytes(original)

    try:
        _apply_file_overlays(tmp_path, (overlay,))
    except HleOverlayError as exc:
        assert "refusing to patch an unverified revision" in str(exc)
    else:
        raise AssertionError("unrecognized source must fail closed")
    assert target.read_bytes() == original


def test_verified_pamf_overlay_nid_matches_symbol_hash():
    from hle_overlays import OVERLAY_SPECS, PAMF_NID

    noop_nids = frozenset({
        "0D3C22CE", "3A33C1FD", "4DD03A4E",
        "2C847572", "96328741", "42B23552",
        "3E22CB4B", "48BD97C7"})
    assert noop_nids <= HLE_OVERLAY_NIDS
    cellsail_nids = frozenset({
        "0247C69E",
        "0D0C2F0C",
        "17932B26",
        "1872331B",
        "18B4629D",
        "3A2D806C",
        "44A20E79",
        "47632810",
        "4AE979DF",
        "4CC54F8E",
        "5783A454",
        "752F8585",
        "76488BB1",
        "7EB8D6B5",
        "9553AF65",
        "A37FED15",
        "C044FAB1",
        "C2D90EC9",
        "D1462438",
        "D1D55A90",
        "DDEBD2A5",
        "EEC22809",
        "F25F197D",
        "FFD58AA4",
    })
    assert HLE_OVERLAY_NIDS == (
        frozenset({PAMF_NID, "2AD091C6", "A298CAD2", "CC1633CC"})
        | cellsail_nids | noop_nids)
    assert [spec.name for spec in OVERLAY_SPECS] == [
        "cellPamf", "cellL10n", "cellSail", "cellResc", "cellGcmSys", "cellSaveData",
        "sysPrxForUser", "cellMsgDialog", "sceNpTrophy"]
    for spec in OVERLAY_SPECS:
        nids = {nid for nid, _symbol in spec.registrations}
        assert len(nids) == len(spec.registrations), spec.name
        for nid, symbol in spec.registrations:
            assert compute_ps3_nid(symbol) == nid


def test_hle_overlay_specs_reference_existing_guest_fixtures():
    from hle_overlays import OVERLAY_SPECS

    for spec in OVERLAY_SPECS:
        fixture = Path(__file__).parent / spec.fixture.removeprefix("tools/")
        assert fixture.is_file(), spec.fixture
        text = fixture.read_text(encoding="utf-8")
        assert f"#include {spec.source_define}" in text
        for nid, symbol in spec.registrations:
            assert f'0x{nid}u' in text, symbol
            assert symbol in text


def test_hle_symbol_candidate_database_rejects_a_hash_mismatch(tmp_path):
    database_path = Path(__file__).with_name("hle_nid_symbols.json")
    database = json.loads(database_path.read_text(encoding="utf-8"))
    database["symbols"][0]["symbol"] = "not_the_registered_symbol"
    bad_path = tmp_path / "bad-symbol-map.json"
    bad_path.write_text(json.dumps(database), encoding="utf-8")
    try:
        recompile_game.load_hle_symbol_candidates(bad_path)
    except ValueError as exc:
        assert "NID hash mismatch" in str(exc)
    else:
        raise AssertionError("hash-inconsistent symbol candidate must be rejected")


def test_unresolved_hle_symbol_candidate_is_diagnostic_only():
    candidates = recompile_game.load_hle_symbol_candidates()
    modules = [{
        "path": "EBOOT.BIN", "kind": "EBOOT", "import_inventory_complete": True,
        "export_inventory_complete": True,
        "imports": [{"library": "cellSail", "nid": "3A2D806C"}],
        "exports": [],
    }]
    inventory = recompile_game.resolve_module_dependencies(modules, set(), candidates)
    edge = inventory["edges"][0]
    assert edge["status"] == "unresolved"
    assert edge["symbol_candidate"] == "cellSailFutureGet"
    assert inventory["unresolved_imports"] == 1


def test_unresolved_hle_symbol_annotations_include_candidates_without_addresses():
    candidates = recompile_game.load_hle_symbol_candidates()
    edges = []
    for (library, nid), candidate in candidates.items():
        edges.append({"status": "unresolved", "library": library, "nid": nid,
                      "symbol_candidate": candidate["symbol"]})
    messages = recomp_diagnostics.format_unresolved_dependency_summaries(edges)
    rendered = "\n".join(messages)
    assert len(messages) >= 1
    assert all(len(message) <= 3500 for message in messages)
    assert len({entry for entry in rendered.split(",") if entry}) >= 42
    assert "cellSailFutureGet" in rendered
    assert "sys_ppu_thread_create" in rendered
    assert not re.search(r"0x[0-9A-Fa-f]{6,}", rendered)
    assert "raw=" not in rendered.lower()


def test_dependency_inventory_marks_duplicate_exports_ambiguous():
    modules = [
        {
            "path": "EBOOT.BIN", "kind": "EBOOT", "import_inventory_complete": True,
            "export_inventory_complete": True,
            "imports": [{"library": "game-library", "nid": "00001234", "stub": "0x1000"}],
            "exports": [],
        },
        {
            "path": "first.sprx", "kind": "PRX", "import_inventory_complete": True,
            "export_inventory_complete": True, "imports": [],
            "exports": [{"library": "game-library", "nid": "00001234", "symbol": "first_func"}],
        },
        {
            "path": "second.sprx", "kind": "PRX", "import_inventory_complete": True,
            "export_inventory_complete": True, "imports": [],
            "exports": [{"library": "game-library", "nid": "00001234", "symbol": "second_func"}],
        },
    ]
    inventory = recompile_game.resolve_module_dependencies(modules, set())
    assert inventory["ambiguous_imports"] == 1
    assert inventory["edges"][0]["status"] == "ambiguous-export"


def test_recomp_gate_fails_when_eboot_exports_were_not_scanned(tmp_path):
    manifest = _complete_manifest()
    manifest["dependencies"]["eboot_exports_scanned"] = False
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    passed, reason = recomp_stats.gate(recomp_stats.collect(tmp_path))
    assert passed is False
    assert "EBOOT export table" in reason


def test_recomp_gate_fails_without_dependency_inventory(tmp_path):
    manifest = _complete_manifest()
    manifest["dependencies"]["inventory_complete"] = False
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    passed, reason = recomp_stats.gate(recomp_stats.collect(tmp_path))
    assert passed is False
    assert "dependency inventory" in reason


def test_recomp_gate_fails_on_unlinked_module_import(tmp_path):
    manifest = _complete_manifest()
    manifest["dependencies"]["internal_imports_unlinked"] = 1
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    passed, reason = recomp_stats.gate(recomp_stats.collect(tmp_path))
    assert passed is False
    assert "PRX exports" in reason


def test_recomp_gate_fails_on_unresolved_hle_import(tmp_path):
    manifest = _complete_manifest()
    manifest["hle"].update(imports_with_handler=1, imports_without_handler=1)
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    passed, reason = recomp_stats.gate(recomp_stats.collect(tmp_path))
    assert passed is False
    assert "NID" in reason


def test_recomp_gate_fails_without_hle_inventory(tmp_path):
    manifest = _complete_manifest()
    manifest["hle"]["inventory_complete"] = False
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    passed, reason = recomp_stats.gate(recomp_stats.collect(tmp_path))
    assert passed is False
    assert "HLE inventory" in reason


def test_recomp_gate_fails_without_confirmed_spu_inventory(tmp_path):
    manifest = _complete_manifest()
    manifest["spu"].update(candidate_count=0, programs=[], no_candidates_confirmed=False)
    (tmp_path / "recompile-manifest.json").write_text(json.dumps(manifest))
    assert recomp_stats.gate(recomp_stats.collect(tmp_path))[0] is False


def test_recomp_gate_fails_without_actual_run_report(tmp_path):
    stats = recomp_stats.collect(tmp_path)
    assert recomp_stats.gate(stats)[0] is False


# ---------------------------------------------------------------- B-022 r17:
# device-vs-ISO digest comparison (fs_digest_compare)

import fs_digest_compare as fdc


def test_fs_digest_compare_parses_both_sides():
    dev = "[fs] sha256 fd=3 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILELIST.BIN' " \
          "bytes=26144 digest=" + "a" * 64
    parsed = fdc.parse_device_log(dev)
    assert len(parsed) == 1
    assert parsed[0].fd == 3 and parsed[0].bytes == 26144
    iso = fdc.parse_iso_list(f"{'a' * 64}       26144  DATA/FILELIST.BIN\n")
    assert len(iso) == 1 and iso[0].relpath == "DATA/FILELIST.BIN"


def test_fs_digest_compare_ok_verdict():
    iso = fdc.parse_iso_list(f"{'a' * 64}       26144  DATA/FILELIST.BIN\n")
    dev = fdc.parse_device_log(
        "[fs] sha256 fd=3 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILELIST.BIN' "
        f"bytes=26144 digest={'a' * 64}")
    rows, corrupt = fdc.compare(iso, dev)
    assert rows[0]["verdict"] == "OK" and corrupt == 0


def test_fs_digest_compare_corrupt_verdict():
    iso = fdc.parse_iso_list(f"{'a' * 64}       1000  DATA/FILE_RUS.BIN\n")
    dev = fdc.parse_device_log(
        "[fs] sha256 fd=4 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILE_RUS.BIN' "
        f"bytes=1000 digest={'b' * 64}")
    rows, corrupt = fdc.compare(iso, dev)
    assert rows[0]["verdict"] == "CORRUPT" and corrupt == 1


def test_fs_digest_compare_partial_and_unknown():
    iso = fdc.parse_iso_list(f"{'a' * 64}       5000  DATA/FILE_COM.BIN\n"
                             f"{'c' * 64}       5000  DATA/FILELIST.000\n")
    dev = fdc.parse_device_log(
        "[fs] sha256 fd=5 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILE_COM.BIN' "
        f"bytes=4096 digest={'a' * 64}\n"
        "[fs] sha256 fd=6 path='/dev_hdd0/OTHER/NOT_IN_ISO.BIN' "
        f"bytes=10 digest={'d' * 64}")
    rows, corrupt = fdc.compare(iso, dev)
    assert [r["verdict"] for r in rows] == ["PARTIAL", "UNKNOWN"]
    assert corrupt == 0


def test_fs_digest_compare_cli_exit_codes(tmp_path, capsys):
    iso = tmp_path / "iso.txt"
    iso.write_text(f"{'a' * 64}       1000  DATA/FILE_RUS.BIN\n", encoding="utf-8")
    log = tmp_path / "err.txt"
    log.write_text(
        "[fs] sha256 fd=4 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILE_RUS.BIN' "
        f"bytes=1000 digest={'b' * 64}\n", encoding="utf-8")
    rc = fdc.main(["--iso", str(iso), "--device-log", str(log)])
    assert rc == 1
    ok_log = tmp_path / "ok.txt"
    ok_log.write_text(
        "[fs] sha256 fd=4 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILE_RUS.BIN' "
        f"bytes=1000 digest={'a' * 64}\n", encoding="utf-8")
    rc = fdc.main(["--iso", str(iso), "--device-log", str(ok_log)])
    assert rc == 0


def test_fs_digest_compare_device_list_mode(tmp_path, capsys):
    # The device's «Проверка файлов» output has the same format as the ISO list.
    iso = tmp_path / "iso.txt"
    iso.write_text(f"{'a' * 64}       26144  DATA/FILELIST.BIN\n"
                   f"{'b' * 64}  4700000000  DATA/FILE_RUS.000\n", encoding="utf-8")
    dev = tmp_path / "filelist-sha256.txt"
    dev.write_text(f"{'a' * 64}       26144  DATA/FILELIST.BIN\n"
                   f"{'b' * 64}  4700000000  DATA/FILE_RUS.000\n", encoding="utf-8")
    rc = fdc.main(["--iso", str(iso), "--device-list", str(dev)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "OK             DATA/FILELIST.BIN" in out
    assert "OK             DATA/FILE_RUS.000" in out
    # corrupt archive on the device -> CORRUPT, exit 1
    dev.write_text(f"{'a' * 64}       26144  DATA/FILELIST.BIN\n"
                   f"{'c' * 64}  4700000000  DATA/FILE_RUS.000\n", encoding="utf-8")
    rc = fdc.main(["--iso", str(iso), "--device-list", str(dev)])
    out = capsys.readouterr().out
    assert rc == 1 and "CORRUPT" in out


def test_fs_digest_compare_requires_a_source():
    with pytest.raises(SystemExit):
        fdc.main(["--iso", "whatever.txt"])


# --- Contrast NPUB31364: PS3 PKG (tools/pkg_analyzer.py) ------------------------

import pkg_analyzer as pka


def _build_sfo(values: dict) -> bytes:
    """Синтетический PARAM.SFO (PSF LE) из строки key->str."""
    items = list(values.items())
    key_blob = b""
    key_offsets = []
    for key, _ in items:
        key_offsets.append(len(key_blob))
        key_blob += key.encode("ascii") + b"\x00"
    key_start = 0x14 + 0x10 * len(items)
    data_start = key_start + len(key_blob)
    while data_start % 4:
        key_blob += b"\x00"
        data_start += 1
    rows = b""
    data_blob = b""
    for index, (_, value) in enumerate(items):
        raw = value.encode("utf-8") + b"\x00"
        rows += struct.pack("<HHIII", key_offsets[index], 0x0204, len(raw), len(raw),
                            len(data_blob))
        data_blob += raw
    header = b"\x00PSF" + struct.pack("<IIII", 0x00000101, key_start, data_start, len(items))
    return header + rows + key_blob + data_blob


def _build_pkg(entries: dict, *, rev=1, pkg_type=1,
               content_id="UP4133-NPUB31364_00-CONTRASTGAME0001",
               riv=b"\x00" * 15 + b"\x01", qa=b"\x42" * 16, key=None,
               kind="finalized") -> bytes:
    """Синтетический PS3 PKG: таблица+имена+файлы зашифрованы keystream'ом."""
    items = list(entries.items())
    name_blob = b"".join(name.encode("ascii") for name, _ in items)
    table_size = 0x20 * len(items)
    payload = b"".join(blob for _, blob in items)
    rows = bytearray()
    name_cursor = 0
    file_cursor = table_size + len(name_blob)
    for name, blob in items:
        raw_name = name.encode("ascii")
        rows += struct.pack(">IIQQII", table_size + name_cursor, len(raw_name),
                            file_cursor, len(blob), 0, 0)
        name_cursor += len(raw_name)
        file_cursor += len(blob)
    plain = bytes(rows) + name_blob + payload
    use_key = key or pka.PS3_GPKG_KEY
    ks = pka.generate_keystream(kind, riv, qa, 0, (len(plain) + 15) // 16, key=use_key)
    enc = bytes(a ^ b for a, b in zip(plain, ks))
    header = bytearray(0x80)
    header[0:4] = b"\x7fPKG"
    struct.pack_into(">HH", header, 4, rev, pkg_type)
    struct.pack_into(">I", header, 0x14, len(items))
    struct.pack_into(">Q", header, 0x18, 0x80 + len(enc))
    struct.pack_into(">Q", header, 0x20, 0x80)
    struct.pack_into(">Q", header, 0x28, len(enc))
    cid = content_id.encode("ascii")[:0x30]
    header[0x30:0x30 + len(cid)] = cid
    header[0x60:0x70] = qa
    header[0x70:0x80] = riv
    return bytes(header) + enc


CONTRAST_SFO = {
    "TITLE_ID": "NPUB31364",
    "TITLE": "Contrast",
    "APP_VER": "01.00",
}
CONTRAST_EBOOT = b"SCE\x00" + bytes(range(60))
# ELF32 big-endian, e_machine=0x17 (SPU) — как ждёт iso_analyzer._is_spu_elf
SPU_ELF_PREFIX = (b"\x7fELF\x01\x02\x01" + b"\x00" * 9 +
                  b"\x00\x01\x00\x17" + b"\x00" * 44)


def test_aes128_block_matches_fips197_vector(monkeypatch):
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    block = bytes.fromhex("00112233445566778899aabbccddeeff")
    want = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
    monkeypatch.setattr(pka, "_HAVE_PYCRYPTO", False)  # чистый-python путь
    assert pka.aes128_encrypt_block(key, block) == want
    if pka._AES is not None:  # кросс-проверка с pycryptodome, если установлен
        monkeypatch.setattr(pka, "_HAVE_PYCRYPTO", True)
        assert pka.aes128_encrypt_block(key, block) == want


def test_pkg_reader_parses_finalized_contrast_package():
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
        "USRDIR/DATA/BANK.000": b"bank-data" * 32,
    })
    # PkgReader работает с файлом: фикстура пишется во временный файл
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pkg") as handle:
        handle.write(blob)
        handle.flush()
        reader = pka.PkgReader(pka.Path(handle.name))
        entries = reader.parse_table()
        assert reader.keystream_kind == "finalized"
        assert reader.content_id == "UP4133-NPUB31364_00-CONTRASTGAME0001"
        assert [e.name for e in entries] == [
            "PARAM.SFO", "USRDIR/EBOOT.BIN", "USRDIR/DATA/BANK.000"]
        sfo = pka.parse_param_sfo(reader.read_entry(entries[0]))
        assert sfo["TITLE_ID"] == "NPUB31364"
        assert reader.read_entry(entries[2], 9) == b"bank-data"
        # seekable keystream: чтение середины файла совпадает с полным байтом
        full = reader.read_entry(entries[2])
        assert reader.read_entry_range(entries[2], 4, 8) == full[4:12]
        reader.close()


def test_pkg_reader_uses_debug_keystream_for_rev0():
    blob = _build_pkg({"PARAM.SFO": _build_sfo(CONTRAST_SFO)},
                      rev=0, kind="debug", qa=b"\x11" * 16)
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pkg") as handle:
        handle.write(blob)
        handle.flush()
        reader = pka.PkgReader(pka.Path(handle.name))
        entries = reader.parse_table()
        assert reader.keystream_kind == "debug"
        assert entries[0].name == "PARAM.SFO"
        reader.close()


def test_pkg_rejects_non_pkg_and_psp_type():
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pkg") as handle:
        handle.write(b"not a package at all" * 16)
        handle.flush()
        try:
            pka.PkgReader(pka.Path(handle.name))
        except ValueError as exc:
            assert "не является PS3 PKG" in str(exc)
        else:
            raise AssertionError("ожидался ValueError для не-PKG")
    blob = _build_pkg({"PARAM.SFO": _build_sfo(CONTRAST_SFO)}, pkg_type=2)
    with tempfile.NamedTemporaryFile(suffix=".pkg") as handle:
        handle.write(blob)
        handle.flush()
        try:
            pka.PkgReader(pka.Path(handle.name))
        except ValueError as exc:
            assert "PSP" in str(exc)
        else:
            raise AssertionError("ожидался ValueError для pkg_type=2")


def test_pkg_truncated_file_is_detected():
    blob = _build_pkg({"PARAM.SFO": _build_sfo(CONTRAST_SFO)})[:-64]
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pkg") as handle:
        handle.write(blob)
        handle.flush()
        try:
            pka.PkgReader(pka.Path(handle.name))
        except ValueError as exc:
            assert "обрезан" in str(exc)
        else:
            raise AssertionError("ожидался ValueError для обрезанного PKG")


def test_pkg_table_never_decrypts_with_wrong_key():
    blob = _build_pkg({"PARAM.SFO": _build_sfo(CONTRAST_SFO)},
                      key=bytes(range(16)), kind="finalized")
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pkg") as handle:
        handle.write(blob)
        handle.flush()
        reader = pka.PkgReader(pka.Path(handle.name))
        try:
            reader.parse_table()
        except ValueError as exc:
            assert "не расшифровалась" in str(exc)
        else:
            raise AssertionError("ожидался ValueError для чужого ключа")
        reader.close()


def test_pkg_expectations_match_is_complete(tmp_path):
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    import hashlib
    expected = {
        "title_id": "NPUB31364",
        "content_id": "UP4133-NPUB31364_00-CONTRASTGAME0001",
        "pkg_size": len(blob),
        "pkg_md5": hashlib.md5(blob).hexdigest(),
    }
    report = pka.analyze_pkg(pkg, expected=expected, want_md5=True)
    assert report["analysis_complete"] is True
    assert report["analysis_blockers"] == []
    assert report["title_id"] == "NPUB31364"
    assert report["region"]["value"] == "North America"
    assert report["verification"]["title_id_ok"] is True
    assert report["verification"]["content_id_ok"] is True
    assert report["verification"]["pkg_size_ok"] is True
    assert report["verification"]["pkg_md5_ok"] is True


def test_pkg_expectations_mismatches_become_blockers(tmp_path):
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    expected = {
        "title_id": "NPEB01847",       # другой титул
        "content_id": "UP4133-NPUB31364_00-WRONGCONTENT01",
        "pkg_size": len(blob) + 1,
        "pkg_md5": "0" * 32,
    }
    report = pka.analyze_pkg(pkg, expected=expected, want_md5=True)
    assert report["analysis_complete"] is False
    assert report["verification"]["title_id_ok"] is False
    assert report["verification"]["content_id_ok"] is False
    assert report["verification"]["pkg_size_ok"] is False
    assert report["verification"]["pkg_md5_ok"] is False
    joined = "; ".join(report["analysis_blockers"])
    assert "не тот титул" in joined
    assert "не совпадает" in joined
    assert "повреждён" in joined


def test_pkg_extraction_writes_modules_and_blocks_traversal(tmp_path):
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
        "USRDIR/sound.spu.elf": SPU_ELF_PREFIX + b"spu-code",
        "../evil.txt": b"hostile",
        "USRDIR/DATA/BANK.000": b"bank",
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    out = tmp_path / "extracted"
    report = pka.analyze_pkg(pkg, extract_dir=out)
    assert (out / "PARAM.SFO").is_file()
    assert (out / "USRDIR/EBOOT.BIN").read_bytes() == CONTRAST_EBOOT
    assert (out / "USRDIR/sound.spu.elf").is_file()
    assert report["unsafe_names"] == 1
    assert not (out / "evil.txt").exists()
    assert not list(tmp_path.glob("evil.txt"))
    # обычные data-файлы в Stage 1 не извлекаются — только модули
    assert not (out / "USRDIR/DATA/BANK.000").exists()
    assert report["spu_candidates"] and report["spu_candidates"][0]["spu_elf"] is True
    assert report["eboot"]["kind"].startswith("PS3 SELF/SCE")


def test_pkg_analysis_blockers_for_missing_sfo_or_eboot(tmp_path):
    blob = _build_pkg({"USRDIR/DATA/BANK.000": b"bank"})
    pkg = tmp_path / "nosfo.pkg"
    pkg.write_bytes(blob)
    report = pka.analyze_pkg(pkg)
    assert report["analysis_complete"] is False
    assert any("PARAM.SFO" in item for item in report["analysis_blockers"])
    assert any("EBOOT.BIN" in item for item in report["analysis_blockers"])

    blob2 = _build_pkg({"PARAM.SFO": _build_sfo(CONTRAST_SFO),
                        "USRDIR/EBOOT.BIN": b"NOTSELF" + b"\x00" * 64})
    pkg2 = tmp_path / "badeboot.pkg"
    pkg2.write_bytes(blob2)
    report2 = pka.analyze_pkg(pkg2)
    assert any("неподтверждённый формат" in item for item in report2["analysis_blockers"])


def test_pkg_analyzer_cli_end_to_end(tmp_path, capsys):
    import hashlib
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    config = tmp_path / "contrast.json"
    config.write_text(json.dumps({
        "title_id": "NPUB31364",
        "content_id": "UP4133-NPUB31364_00-CONTRASTGAME0001",
        "pkg_size_bytes": len(blob),
        "pkg_md5": hashlib.md5(blob).hexdigest(),
    }), encoding="utf-8")
    rc = pka.main([str(pkg), "--expect-config", str(config),
                   "--out", str(tmp_path / "report.md"),
                   "--json-out", str(tmp_path / "report.json"),
                   "--extract-dir", str(tmp_path / "x"), "--md5"])
    assert rc == 0
    assert (tmp_path / "report.md").stat().st_size > 0
    assert json.loads((tmp_path / "report.json").read_text())[0]["analysis_complete"] is True

    # повреждённый PKG (битый MD5) -> exit 1 с блокерами
    config.write_text(json.dumps({
        "title_id": "NPUB31364",
        "content_id": "UP4133-NPUB31364_00-CONTRASTGAME0001",
        "pkg_size_bytes": len(blob),
        "pkg_md5": "F" * 32,
    }), encoding="utf-8")
    rc = pka.main([str(pkg), "--expect-config", str(config),
                   "--out", str(tmp_path / "report2.md"),
                   "--json-out", str(tmp_path / "report2.json")])
    assert rc == 1
    # не-PKG -> exit 2
    bad = tmp_path / "bad.pkg"
    bad.write_bytes(b"garbage")
    rc = pka.main([str(bad), "--out", str(tmp_path / "r3.md"),
                   "--json-out", str(tmp_path / "r3.json")])
    assert rc == 2


def test_safe_entry_parts_rejects_hostile_names():
    assert pka.safe_entry_parts("USRDIR/EBOOT.BIN") == ["USRDIR", "EBOOT.BIN"]
    assert pka.safe_entry_parts("USRDIR\\DATA\\A") == ["USRDIR", "DATA", "A"]
    assert pka.safe_entry_parts("./a//b") == ["a", "b"]
    assert pka.safe_entry_parts("../evil") is None
    assert pka.safe_entry_parts("a/../../evil") is None
    assert pka.safe_entry_parts("/etc/passwd") is None
    assert pka.safe_entry_parts("C:/windows/x") is None
    assert pka.safe_entry_parts("..") is None
    assert pka.safe_entry_parts("   ") is None


def test_contrast_config_matches_task_constants_without_urls():
    config = json.loads((Path(__file__).parents[1] / "config/contrast.json").read_text(encoding="utf-8"))
    assert config["title_id"] == "NPUB31364"
    assert config["content_id"] == "UP4133-NPUB31364_00-CONTRASTGAME0001"
    assert config["pkg_size_bytes"] == 899578848
    assert config["pkg_md5"] == "D9CF42D8E7F824C4730304BA54F095DE"
    profile = json.loads((Path(__file__).parents[1] / "compat/contrast_profiles.json").read_text(encoding="utf-8"))
    for source in (config, *[item for item in profile["profiles"]]):
        for key, value in source.items():
            if isinstance(value, str):
                assert "http" not in value.lower() or key == "notes", f"{key} не должен нести URL"
            if key.endswith("_url") or "key" in key.lower() and key != "title_id":
                assert key in ("notes",), f"приватное поле {key} в публичном конфиге"
    assert "MEGA_LINK" not in json.dumps(config)


def test_pkg_extract_all_mode_writes_every_safe_entry(tmp_path):
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
        "USRDIR/DATA/BANK.000": b"bank-bytes",
        "../evil.txt": b"hostile",
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    only = tmp_path / "only-modules"
    report = pka.analyze_pkg(pkg, extract_dir=only)
    assert not (only / "USRDIR/DATA/BANK.000").exists()
    full = tmp_path / "everything"
    report2 = pka.analyze_pkg(pkg, extract_dir=full, extract_all=True)
    assert (full / "USRDIR/DATA/BANK.000").read_bytes() == b"bank-bytes"
    assert (full / "PARAM.SFO").is_file()
    # враждебное имя не извлекается и в режиме extract_all
    assert not list(full.rglob("evil*"))
    assert report["extraction"]["files"] == 2   # PARAM.SFO + EBOOT (модули)
    assert report2["extraction"]["files"] == 3  # + банк


def test_pkg_report_feeds_recompile_lift_interface(tmp_path):
    """Отчёт pkg_analyzer принимается входом recompile_game (Stage 2): извлечённые
    модули проходят safe_extract_record с проверкой SHA-256 из отчёта."""
    import recompile_game
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    out = tmp_path / "extracted"
    report = pka.analyze_pkg(pkg, extract_dir=out)
    assert report["analysis_complete"] is True
    eboot_record = report["eboot"]
    resolved = recompile_game.safe_extract_record(eboot_record, out,
                                                  eboot_record["sha256"])
    assert resolved.is_file()
    assert resolved.read_bytes() == CONTRAST_EBOOT
    # несовпадение хеша — fail-closed
    try:
        recompile_game.safe_extract_record(eboot_record, out, "0" * 64)
    except recompile_game.PipelineError:
        pass
    else:
        raise AssertionError("ожидался PipelineError при несовпадении SHA-256")


def test_pkg_extraction_handles_directory_marker_entries(tmp_path):
    """Реальные PS3 PKG содержат записи-каталоги (например USRDIR нулевого
    размера): извлечение не должно падать [Errno 17] ни в каком порядке записей."""
    for order in ("marker-first", "marker-last"):
        items = []
        if order == "marker-first":
            items.append(("USRDIR", b""))
        items += [("USRDIR/EBOOT.BIN", CONTRAST_EBOOT),
                  ("USRDIR/DATA/BANK.000", b"bank-bytes")]
        if order == "marker-last":
            items.append(("USRDIR", b""))
        blob = _build_pkg(dict([("PARAM.SFO", _build_sfo(CONTRAST_SFO))] + items))
        pkg = tmp_path / ("contrast-%s.pkg" % order)
        pkg.write_bytes(blob)
        out = tmp_path / order
        report = pka.analyze_pkg(pkg, extract_dir=out, extract_all=True)
        assert report["analysis_complete"] is True
        assert (out / "USRDIR").is_dir()
        assert (out / "USRDIR/EBOOT.BIN").read_bytes() == CONTRAST_EBOOT
        assert (out / "USRDIR/DATA/BANK.000").read_bytes() == b"bank-bytes"
        # маркер-каталог не считается извлечённым файлом
        assert report["extraction"]["files"] == 3  # PARAM.SFO + EBOOT + BANK


def test_pkg_variant_mode_records_md5_mismatch_without_blocking(tmp_path):
    """Режим вариант (B-017): идентичность строго, иной MD5 — наблюдение."""
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
    })
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    expected = {
        "title_id": "NPUB31364",
        "content_id": "UP4133-NPUB31364_00-CONTRASTGAME0001",
        "pkg_size": len(blob),
        "pkg_md5": "0" * 32,
    }
    # строгий режим — блокер
    strict = pka.analyze_pkg(pkg, expected=expected, want_md5=True)
    assert strict["analysis_complete"] is False
    assert any("MD5" in b for b in strict["analysis_blockers"])
    # режим вариант — наблюдение, анализ завершён
    variant = pka.analyze_pkg(pkg, expected=expected, want_md5=True,
                              allow_md5_mismatch=True)
    assert variant["analysis_complete"] is True
    assert variant["verification"]["pkg_md5_ok"] is False
    assert variant["file_variant"]["digest_variant"] is True
    assert variant["file_variant"]["actual_md5"]
    # идентичность остаётся строгой и в режиме вариант
    wrong = dict(expected, title_id="BLES00000")
    guard = pka.analyze_pkg(pkg, expected=wrong, want_md5=True,
                            allow_md5_mismatch=True)
    assert guard["analysis_complete"] is False
    assert any("не тот титул" in b for b in guard["analysis_blockers"])


# ---------------------------------------------------------------------------
# Contrast (NPUB31364) NID research + SPR diagnostics (round 8)
# ---------------------------------------------------------------------------

def test_contrast_unresolved_import_names_validate():
    """The 43 Contrast unresolved imports carry hash-validated names.

    Each name was recovered by searching the PS3 NID hash preimage over the
    RPCS3 module-source name space; the loader already rejects any entry whose
    NID does not match compute_ps3_nid(symbol), so merely loading the table is
    the proof. The sets below are the exact unresolved-import NID list of the
    first fully-decrypted Contrast run (49126071419).
    """
    from hle_nid_symbols import load_hle_symbol_candidates
    candidates = load_hle_symbol_candidates()
    expected = {
        "cellPngDec": {"48436B2D"},
        "cellSpurs": {"73E06F91", "8A85674D"},
        "cellSysutil": {"918288FB", "B53C54FA", "D3790A86"},
        "sceNpTrophy": {"BAEDF689"},
        "sysPrxForUser": {"26090058", "409AD939", "45FE2FCE", "4643BA6E",
                          "4F7172C9", "A330AD84", "AA6D9BFF", "B257540B",
                          "DC578057", "DD3B27AC", "E0DA8EFD", "EF68C17C"},
        "sys_fs": {"2796FDF3", "6D3BB15B", "967A162B", "B1840B53", "BEF554A4"},
        "sys_io": {"FF0A21B7"},
        "sys_net": {"13EFE7F5", "1F953B9F", "28E208BB", "3B27C780", "3F09E20A",
                    "5A045BD1", "6005CDE1", "64F66D35", "6DB6E8CD", "71F4C717",
                    "88F03575", "9647570B", "9C056962", "B0A59804", "C94F6939",
                    "DABBC2C0", "DC751B40", "FBA04F37"},
    }
    total = 0
    for library, nids in expected.items():
        for nid in nids:
            key = (library.lower(), nid)
            assert key in candidates, f"{library}:{nid} без имени"
            symbol = candidates[key]["symbol"]
            assert compute_ps3_nid(symbol) == nid, f"{library}:{nid} {symbol}"
            total += 1
    assert total == 43


def test_spu_lifter_word_data_classifier_overlay_contract():
    """SPU `.word`/data-word classification overlay: structure + interpreter parity."""
    import hle_overlays
    overlays = hle_overlays.SPU_LIFTER_FILE_OVERLAYS
    assert len(overlays) == 1
    overlay = overlays[0]
    assert overlay.path == "tools/spu_lifter.py"
    assert re.fullmatch(r"[0-9a-f]{64}", overlay.base_sha256)
    assert re.fullmatch(r"[0-9a-f]{64}", overlay.patched_sha256)
    assert overlay.base_sha256 != overlay.patched_sha256
    assert len(overlay.replacements) == 13
    for old, new in overlay.replacements:
        assert old and new and old != new
    # reachability helper introduced with the classification
    assert "def _reachable_addrs" in hle_overlays.SPU_LIFTER_HELPER_NEW
    assert "self.data_words = 0" in hle_overlays.SPU_LIFTER_DATAWORDS_NEW
    # the lift loop must skip words outside the reach set
    assert "reach = self._reachable_addrs" in hle_overlays.SPU_LIFTER_LOOPFILTER_NEW
    assert "insn.addr not in reach" in hle_overlays.SPU_LIFTER_LOOPFILTER_NEW
    # a `.word` terminates flow for tail chaining like a hard stop
    assert '_TERMINATORS | {".word"}' in hle_overlays.SPU_LIFTER_CHAINING_NEW
    # a reached undecodable word stops at its own pc -- the spu_interp.c default
    # case ("A word no table claims stops here") -- with NO TODO marker
    word_case = hle_overlays.SPU_LIFTER_WORDCASE_NEW
    assert 'if mn == ".word":' in word_case
    assert "unimplemented op" in word_case
    assert "SPU_STATUS_STOPPED_BY_HALT" in word_case
    assert "spu_interp.c" in word_case
    assert "/* TODO spu:" not in word_case.split("# ---- fallthrough")[0]
    assert "self.invalid_ops" in word_case
    # diagnostics carry the classification counts
    assert '"data_words"' in hle_overlays.SPU_LIFTER_REPORT_NEW
    assert '"invalid_ops"' in hle_overlays.SPU_LIFTER_REPORT_NEW
    # computed bi tail jumps: set membership + literal-target recovery + the
    # fail-safe fallback that never skips code on an unrecovered jump
    assert "bi_r0_jump" in hle_overlays.SPU_LIFTER_BIFAMILY_NEW
    assert "work.extend(by_addr)" in hle_overlays.SPU_LIFTER_BIFAMILY_NEW
    assert "def _computed_bi_target" in hle_overlays.SPU_LIFTER_BITARGET_NEW
    # branches/calls to never-seeded PCs hand over to spu_indirect_branch
    # (the extern-stub semantics) without fabricating function entries
    for nm in ("CALLSTUB", "CONDSTUB", "UNCONDSTUB"):
        stub = getattr(hle_overlays, f"SPU_LIFTER_{nm}_NEW")
        assert "spu_indirect_branch" in stub
        assert "func_starts" in stub


def _spu_reach_fn():
    import textwrap
    import hle_overlays
    src = hle_overlays.SPU_LIFTER_HELPER_NEW
    assert src.count(hle_overlays.SPU_LIFTER_BIFAMILY_OLD) == 1
    src = src.replace(hle_overlays.SPU_LIFTER_BIFAMILY_OLD,
                      hle_overlays.SPU_LIFTER_BIFAMILY_NEW)
    b2 = hle_overlays.SPU_LIFTER_BITARGET_NEW
    b2 = b2[:b2.rindex("\n    @staticmethod")]
    body = src[src.index("    def _reachable_addrs"):src.index("\n    @staticmethod")]
    ns = {"LV2_RESUMING_STOPS": {0x100, 0x110, 0x111}}
    exec(textwrap.dedent(body + b2.rstrip() + "\n"), ns)
    return ns


def test_spu_lifter_reachable_addrs_marks_unreachable_data():
    """Words on no executed path are data; a reached `.word` stops the flow."""
    ns = _spu_reach_fn()

    class Insn:
        def __init__(self, addr, mnemonic, operands="", raw=0):
            self.addr, self.mnemonic, self.operands, self.raw = (
                addr, mnemonic, operands, raw)

    class Fake:
        bi_r0_jump = set()
        _computed_bi_target = staticmethod(ns["_computed_bi_target"])

        @staticmethod
        def _branch_target(insn):
            if insn.mnemonic not in ("br", "brsl", "bra", "brasl",
                                     "brz", "brnz", "brhz", "brhnz"):
                return None
            tok = insn.operands.split(",")[-1].strip()
            return int(tok, 16) if tok.startswith("0x") else None

    insns = [
        Insn(0x00, "lnop"),
        Insn(0x04, "br", "0x10"),
        Insn(0x08, ".word", "0x0A0B0C0D", 0x0A0B0C0D),
        Insn(0x0C, ".word", "0x0A0B0C0D", 0x0A0B0C0D),
        Insn(0x10, ".word", "0x0A0B0C0D", 0x0A0B0C0D),
        Insn(0x14, "stop", "0x0"),
    ]
    reach = ns["_reachable_addrs"](Fake(), insns, 0x00, 0x18)
    assert reach == {0x00, 0x04, 0x10}
    # the `.word` reached via `br` stops the flow: stop at 0x14 is not reachable
    # and the data words between the branch pair are classified as data
    data = [i.addr for i in insns if i.addr not in reach]
    assert data == [0x08, 0x0C, 0x14]

    # a resuming stop falls through; a plain stop does not
    insns = [Insn(0x00, "stop", "0x100", 0x100), Insn(0x04, "lnop")]
    assert ns["_reachable_addrs"](Fake(), insns, 0x00, 0x08) == {0x00, 0x04}
    insns = [Insn(0x00, "stop", "0x0", 0x0), Insn(0x04, "lnop")]
    assert ns["_reachable_addrs"](Fake(), insns, 0x00, 0x08) == {0x00}

    # a plain `bi` return ends the path
    insns = [Insn(0x00, "bi", "$r3", 3), Insn(0x04, "lnop")]
    assert ns["_reachable_addrs"](Fake(), insns, 0x00, 0x08) == {0x00}


def test_spu_lifter_computed_bi_follows_literal_or_fails_safe():
    """`ila $r0, <tgt> / bi $r0` is a tail jump to tgt; unknown targets must
    never cause code to be skipped (fail-safe full reachability)."""
    ns = _spu_reach_fn()

    class Insn:
        def __init__(self, addr, mnemonic, operands="", raw=0):
            self.addr, self.mnemonic, self.operands, self.raw = (
                addr, mnemonic, operands, raw)

    class Fake:
        bi_r0_jump = set()
        _computed_bi_target = staticmethod(ns["_computed_bi_target"])

        @staticmethod
        def _branch_target(insn):
            return None

    # recoverable literal target: the data pool between is skipped, the target
    # continues the flow
    fake = Fake()
    fake.bi_r0_jump = {0x04}
    insns = [
        Insn(0x00, "ila", "$r0, 0x10", 0x00),      # r0 = literal 0x10
        Insn(0x04, "bi", "$r0", 0),                # computed tail jump
        Insn(0x08, ".word", "0x0A0B0C0D", 0x0A0B0C0D),
        Insn(0x0C, ".word", "0x0A0B0C0D", 0x0A0B0C0D),
        Insn(0x10, "lnop", "", 0),
    ]
    assert ns["_reachable_addrs"](fake, insns, 0x00, 0x14) == {0x00, 0x04, 0x10}

    # unrecovered target (r0 loaded from memory): fail safe -- nothing skipped
    fake = Fake()
    fake.bi_r0_jump = {0x04}
    insns = [
        Insn(0x00, "lqd", "$r0, 0x10($sp)", 0x00),
        Insn(0x04, "bi", "$r0", 0),
        Insn(0x08, ".word", "0x0A0B0C0D", 0x0A0B0C0D),
        Insn(0x0C, "lnop", "", 0),
    ]
    assert ns["_reachable_addrs"](fake, insns, 0x00, 0x10) == {0x00, 0x04, 0x08, 0x0C}

    # block boundary: an r0 writer before a stop does not classify the site
    fake = Fake()
    fake.bi_r0_jump = set()
    insns = [
        Insn(0x00, "ila", "$r0, 0x10", 0x00),
        Insn(0x04, "stop", "0x0", 0),
        Insn(0x08, "bi", "$r0", 0),
    ]
    # the stop itself executes (it is reachable) but nothing after it does
    assert ns["_reachable_addrs"](fake, insns, 0x00, 0x0C) == {0x00, 0x04}


def test_lifter_spr_tb_overlay_covers_tbl_encoding():
    """mfspr TBL/TBU (268/269) must lift to the same clock mftb/mftbu use."""
    import hle_overlays
    new = hle_overlays.LIFTER_SPR_TB_NEW
    assert 'if s in ("TBL", "268"):' in new
    assert 'if s in ("TBU", "269"):' in new
    assert "ctx->gpr[{g}] = ppu_timebase_now();" in new
    assert "(ppu_timebase_now() >> 32)" in new
    old, new_pair = hle_overlays.LIFTER_FILE_OVERLAYS[0].replacements[-1]
    assert "if spr_field is None:" in old
    assert "if spr_field is None:" in new_pair
    # mtspr to the time base must stay an explicit unsupported marker (2
    # occurrences in the new text) plus the shared fallback (1 more)
    assert new_pair.count("unsupported SPR") == 3


def test_unsupported_spr_operand_diagnostics_extract():
    line = "        /* mfspr r3, 268: unsupported SPR -- no-op */;"
    match = recompile_game.UNSUPPORTED_SPR_OPERANDS.search(line)
    assert match is not None
    assert match.group(1).strip() == "mfspr r3, 268"
    assert recompile_game.UNSUPPORTED_SPR.search(line)


def test_recomp_stats_merges_spr_operand_counters():
    merged = recomp_stats._merge_operand_counters([
        {"mfspr r3, 268": 3, "mfspr r4, 269": 1},
        {"mfspr r3, 268": 2},
        None,
    ])
    assert merged == {"mfspr r3, 268": 5, "mfspr r4, 269": 1}


def test_runtime_hle_inventory_never_audits_net_placeholders(tmp_path):
    """h_ok (CELL_OK under any name) can never satisfy a net import."""
    root = tmp_path / "ps3recomp"
    _write_sysprx_runtime_fixture(root)
    net = root / "libs/network/sysNet.c"
    content = net.read_text(encoding="utf-8")
    # swap the real get_sockinfo shim for the placeholder target
    content = content.replace("{ \"sys_net_get_sockinfo\", h_get_sockinfo },",
                              "{ \"sys_net_get_sockinfo\", h_ok },")
    net.write_text(content, encoding="utf-8")
    inventory = scan_sysprx_runtime_hle(root)
    assert inventory.complete is False
    assert inventory.nids == frozenset()


def test_runtime_hle_inventory_fails_closed_on_unparsed_net_table(tmp_path):
    root = tmp_path / "ps3recomp"
    _write_sysprx_runtime_fixture(root)
    net = root / "libs/network/sysNet.c"
    content = net.read_text(encoding="utf-8")
    content = content.replace('{ "shutdown", h_shutdown },',
                              '{ "shutdown", dynamic_fn() },')
    net.write_text(content, encoding="utf-8")
    inventory = scan_sysprx_runtime_hle(root)
    assert inventory.complete is False
    assert inventory.nids == frozenset()


def test_net_get_sockinfo_overlay_matches_sdk_contract():
    import hle_overlays
    new = hle_overlays.NET_IMPL_NEW
    # SDK struct order (cell/libnet.h): s, proto, queues, local, remote, state
    assert "sys_net_get_sockinfo" in new
    assert "SYS_NET_STATE_ESTABLISHED" in new and "SYS_NET_STATE_LISTEN" in new
    assert "vm_write32(e + 32, (uint32_t)state);" in new
    assert "return written;" in new
    # the -1 all-sockets sentinel from the SDK diagnostics wrapper
    assert "(s == -1)" in new


def test_md5_gate_uses_rap_password_semantics(tmp_path):
    """«МД5» прошлой версии — пароль лицензии в hex-виде (просьба пользователя:
    сверка точь-в-точь). Дайджест PKG — наблюдение, не ворота."""
    blob = _build_pkg({
        "PARAM.SFO": _build_sfo(CONTRAST_SFO),
        "USRDIR/EBOOT.BIN": CONTRAST_EBOOT,
    })
    pkg = tmp_path / "t.pkg"
    pkg.write_bytes(blob)
    import hashlib
    real_md5 = hashlib.md5(blob).hexdigest().upper()
    password = "00112233445566778899AABBCCDDEEFF"   # тестовый пароль, не лицензия
    expected = {
        "title_id": "NPUB31364",
        "content_id": "UP4133-NPUB31364_00-CONTRASTGAME0001",
        "pkg_size": len(blob),
        "pkg_md5": password,
    }
    report = pka.analyze_pkg(pkg, expected=expected, want_md5=True, rap_hex=password)
    assert report["verification"]["pkg_md5_ok"] is True
    assert report["verification"]["pkg_md5_kind"] == "rap-password"
    assert report["verification"]["pkg_file_md5"] == real_md5
    assert not report["analysis_blockers"]
    wrong = pka.analyze_pkg(pkg, expected=expected, want_md5=True,
                            rap_hex="FF" * 16)
    assert wrong["verification"]["pkg_md5_ok"] is False
    assert any("пароль лицензии" in b for b in wrong["analysis_blockers"])
    # без .rap — классическое сравнение дайджеста файла с эталоном
    classic = pka.analyze_pkg(pkg, expected=expected, want_md5=True)
    assert classic["verification"]["pkg_md5_ok"] is False
    assert any("MD5 PKG" in b for b in classic["analysis_blockers"])
    variant = pka.analyze_pkg(pkg, expected=expected, want_md5=True,
                              rap_hex="FF" * 16, allow_md5_mismatch=True)
    assert variant["analysis_blockers"] == []
    assert variant["file_variant"]["digest_variant"] is True


def _build_elf64_be_sections(sections):
    """Tiny ELF64 BE with the given [(name_off, flags, addr, size)] sections."""
    import struct
    ehdr = bytearray(0x40)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = 2      # ELFCLASS64
    ehdr[5] = 2      # ELFDATA2MSB
    ehdr[6] = 1
    struct.pack_into(">H", ehdr, 0x10, 2)       # ET_EXEC
    struct.pack_into(">H", ehdr, 0x12, 0x15)    # EM_PPC64
    shoff = 0x40
    shentsize = 0x40
    struct.pack_into(">Q", ehdr, 0x28, shoff)
    struct.pack_into(">H", ehdr, 0x3A, shentsize)
    struct.pack_into(">H", ehdr, 0x3C, len(sections) + 1)  # + NULL section
    blob = bytearray(ehdr)
    null_sh = bytearray(shentsize)              # section 0: SHT_NULL
    blob += null_sh
    for name_off, flags, addr, size in sections:
        sh = bytearray(shentsize)
        struct.pack_into(">I", sh, 0x00, name_off)
        struct.pack_into(">I", sh, 0x04, 1)     # SHT_PROGBITS
        struct.pack_into(">Q", sh, 0x08, flags)
        struct.pack_into(">Q", sh, 0x10, addr)
        struct.pack_into(">Q", sh, 0x20, size)
        blob += sh
    return bytes(blob)


def test_elf_exec_sections_end_prefers_sections_over_segments(tmp_path):
    import recompile_game as rg
    blob = _build_elf64_be_sections([
        (7, 0x6, 0x10000, 0x1000),    # .text: ALLOC|EXECINSTR
        (13, 0x2, 0x11000, 0x9000),   # .rodata: ALLOC (в R-X сегменте по ошибке)
        (21, 0x4, 0x20000, 0x40),     # exec-хвост: конец искомой границы
    ])
    elf = tmp_path / "g.elf"
    elf.write_bytes(blob)
    assert rg._elf_exec_sections_end(elf) == 0x20040
    no_sections = tmp_path / "s.elf"
    no_sections.write_bytes(_build_elf64_be_sections([])[:0x40])
    assert rg._elf_exec_sections_end(no_sections) is None
    not_elf = tmp_path / "x.bin"
    not_elf.write_bytes(b"MZ" + b"\x00" * 62)
    assert rg._elf_exec_sections_end(not_elf) is None


def test_failclosed7_queue_presence_chain_links_and_delivers_events():
    """D34 (FAILCLOSED7): the queue push must plant the consumer's
    work-presence bytes and deliver the received-event words.

    Run #9 proved the wake chain works (parked/bound both fire) while the
    reader never pops: the +0x20..+0x2F shift-register front byte and the
    object+0x30 event words were never written. This test pins the overlay's
    chain position (its base must be exactly FAILCLOSED6's output) and the
    two deliveries, so neither can be dropped silently."""
    import hle_overlays
    f6 = [o for o in hle_overlays.FAILCLOSED6_FILE_OVERLAYS
          if o.path == "libs/spurs/cellSpurs.c"][0]
    f7 = [o for o in hle_overlays.FAILCLOSED7_FILE_OVERLAYS
          if o.path == "libs/spurs/cellSpurs.c"][0]
    assert f7.base_sha256 == f6.patched_sha256
    assert re.fullmatch(r"[0-9a-f]{64}", f7.patched_sha256)
    assert f7.patched_sha256 != f7.base_sha256
    joined = "\n".join(new for _, new in f7.replacements)
    # the shift-register presence bytes (front + the element's ring distance)
    assert "vm_base[q + 0x20] = 1;" in joined
    assert "vm_base[q + 0x20 + (used & 15u)] = 1;" in joined
    # the received-event words at object+0x30 (bits=0x0001, all 16 slots)
    assert "vm_base[q + 0x30 + 2 * ei]" in joined
    assert "0x30 + 2 * ei + 1] = 1;" in joined
    # the placements are reported to the log
    assert "presence" in joined and "front_before" in joined
    for old, new in f7.replacements:
        assert old and new and old != new


def test_failclosed13_queue_push_notifies_every_push():
    """D45 (FAILCLOSED13): an LFQueue push must notify the SPU consumer on
    EVERY push, not only on the empty->non-empty transition.

    The released build still starved: run 51396024983's census reports
    `ebusy=492|stallflag=111` and its tail `[flip] hb ... delivered
    vb/flip=29283/313` -- 29283 vblanks is ~480 s of the emulated 61 Hz, so
    only ~0.65 frames/s reached the screen after the first window (the gate's
    `fps=35.2` came from that window). Cause: the title's task loop asks POLL
    (SPURS taskset syscall 3) before it waits, and this runtime answers
    "success, nothing pending" (spu_channels.c), so the reader parks after a
    single pass; a push landing while the ring still holds an element saw
    `used != 0` and notified nobody, leaving its descriptor queued while the
    producer returned AGAIN. Both notification halves are idempotent --
    signal_parked_obj_any() otherwise latches exactly one bit, and
    signal_queue_consumers() sets the reader's own guest bit -- so per-push
    notification cannot duplicate a job.
    """
    import hle_overlays
    f10 = [o for o in hle_overlays.FAILCLOSED10_FILE_OVERLAYS
           if o.path == "libs/spurs/cellSpurs.c"][0]
    f13 = [o for o in hle_overlays.FAILCLOSED13_FILE_OVERLAYS
           if o.path == "libs/spurs/cellSpurs.c"][0]
    assert f13.base_sha256 == f10.patched_sha256
    assert re.fullmatch(r"[0-9a-f]{64}", f13.patched_sha256)
    assert f13.patched_sha256 != f13.base_sha256
    old, new = f13.replacements[0]
    assert "if (used == 0) {" in old           # the gate that lost the wakeups
    assert "if (used == 0) {" not in new       # is gone
    assert "spu_taskset_signal_parked_obj_any(q);" in new
    assert "spu_workload_signal_queue_consumers(q);" in new
    assert "PS3_LOG_FIRST(wake_n, 40)" in new  # capped: FAILCLOSED12's lesson
    assert "push wake" in new
    assert new.count("int w = spu_taskset_signal_parked_obj_any(q);") == 1


def test_no_raster_is_diagnostic_only_and_default_off():
    """PS3_NO_RASTER is a measurement switch, not a shipping behaviour.

    It exists because the CI runner rasterises on the CPU (lavapipe) and the
    frame-clock thread that pays for that is also the thread writing the RSX
    fence labels the guest blocks on -- so a CI frame rate is not the game's.
    If it ever took effect by default, the APK would present nothing and the
    gate would be measuring a frame the player never sees.
    """
    import re

    repo = Path(__file__).parents[1]
    src = (repo / "android" / "native" / "main.cpp").read_text()
    assert "if (!g_no_raster) rsx_backend_present();" in src, "present must be the default"
    # resolved from the environment only, and only to a nonzero-and-not-'0' value
    m = re.search(r"g_no_raster = \(e && \*e && \*e != '0'\) \? 1 : 0;", src)
    assert m, "PS3_NO_RASTER must be opt-in with an explicit off spelling"
    assert src.count("g_no_raster = (e && *e && *e != '0') ? 1 : 0;") == 2, \
        "both present_guest_frame and frame_clock must resolve it the same way"

    wf = (repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text()
    boots = [l for l in wf.splitlines() if "xvfb-run -a" in l and "build_host/main" in l]
    # 2 raster-ON boots (walker/regression signal) + the judged guest boot + the
    # SPURS_EF_FORCE probe + the D62 reservation A/B + the 3 D72 device-envelope boots:
    # CPU BC decode, BC decode + the reservation window the device cannot cover, and BC
    # decode + the engine's low-VRAM policy (the candidate fix, measured the same run).
    assert len(boots) == 8, f"2 raster boots + judged boot + 6 probes, got {len(boots)}"
    assert sum(1 for l in boots if "RSX_VK_NO_BC" in l) == 3, \
        "D72 boots are the only ones that may force CPU BC decoding, and each must be explicit"
    assert sum(1 for l in boots if "RSX_LOW_VRAM" in l) == 1, \
        "the low-VRAM variant must always run beside the variant that broke, or the fix is untested"
    # The invariant that matters more than the count: only the JUDGED boot may write the
    # log the gates read, so no probe can be mistaken for the verdict's sample. It is
    # written twice because that boot is retried (run 128: attempt 1 OOM'd, attempt 2
    # passed) -- both lines are the same boot, and every probe writes its own file.
    judged_writes = [l for l in boots if '"$BOOTLOG"' in l]
    assert len(judged_writes) == 2, \
        f"the judged boot is written by its two attempts and nothing else: {len(judged_writes)}"
    d72 = wf.split('- name: "D72:')[1].split("\n      - name:")[0] \
        if '- name: "D72:' in wf else ""
    assert "BOOTLOG" not in d72, "the D72 envelope boots must write their own logs"
    assert "$NB" in d72 and "$NC" in d72
    skip = [l for l in boots if "PS3_NO_RASTER=1" in l]
    assert len(skip) == 3, "only guest-side measurement boots may skip the raster"
    # The judged boot is the one whose log the gates read, and it forces nothing;
    # every A/B probe writes its own file so it can never be mistaken for it.
    # the judged boot redirects to "$BOOTLOG", which the step sets to
    # game-boot-guest.log a few lines above (asserted below); an A/B probe must write
    # its OWN file, so a probe can never be mistaken for the judged sample.
    judged = [l for l in skip if '"$BOOTLOG"' in l]
    assert len(judged) == 1, f"exactly one boot may write the judged log: {len(judged)}"
    assert not any("SPURS_EF_FORCE" in l for l in judged), "the judged boot forces nothing"
    for probe in [l for l in skip if l is not judged[0]]:
        assert ("$FLOG" in probe or "$AB" in probe), \
            "an A/B raster-skip boot must write its own log"
    assert 'BOOTLOG="$RUN_DIR/logs/game-boot-guest.log"' in wf, \
        "the judged boot's log must be the guest-side one the gates read"
    forced = [l for l in skip if "SPURS_EF_FORCE" in l]
    assert len(forced) == 1, "the fake-flag boot must be a single A/B probe"
    assert 'FLOG="$RUN_DIR/logs/game-boot-force.log"' in wf, \
        "the A/B probe must write its own log, never the judged one"
    assert all("PS3_POLLTOP" not in l for l in boots), \
        "PS3_POLLTOP instruments every guest usleep and perturbed the timing it measured"
    # every [frametime] count in the workflow must be an escaped literal, not a
    # character class: grep -c "[frametime]" matches any line with those letters
    bad = [l for l in wf.splitlines() if 'grep -c "[frametime]"' in l]
    assert not bad, f"unescaped [frametime] grep counts noise: {bad[:1]}"


def test_failclosed14_oversized_reservation_window():
    """D48: a title's big address-space reservation must not be refused.

    Contrast's own OOM print ended the game on build 728b04f
    (last_run_out-10.txt:109 `OOM 1342177200 ...`, preceded by
    `[sys_memory] allocate(size=0x50000000) -> ENOMEM`).  1280 MB cannot fit the
    existing pools, so the overlay adds a reservation window -- and it must stay
    an EXCEPTION: ordinary allocations keep the old windows, and the new one must
    stay below the guest thread stacks (sp=0xD001AF10 in the same log).
    """
    from hle_overlays import FAILCLOSED14_FILE_OVERLAYS, pre_fc14_groups
    ovl = [o for o in FAILCLOSED14_FILE_OVERLAYS if o.path == "runtime/syscalls/sys_memory.c"]
    assert len(ovl) == 1
    o = ovl[0]
    assert o.base_sha256 != o.patched_sha256

    joined_old = "".join(old for old, _ in o.replacements)
    joined_new = "".join(new for _, new in o.replacements)
    # the fatal path is what gets a second chance
    assert "-> ENOMEM: window exhausted" in joined_old
    assert "goto reserved;" in joined_new
    assert "#define SYS_MEM_RESERVE_BASE 0x80000000u" in joined_new
    assert "#define SYS_MEM_RESERVE_END  0xD0000000u" in joined_new
    # addresses handed out there must still read as user memory (syscall 14)
    assert "(addr >= SYS_MEM_RESERVE_BASE && addr < sys_mem_reserve_end());" in joined_new
    # the pool bump is untouched: the reservation has its own pointer
    assert "static uint32_t g_sys_mem_reserve_ptr = 0;" in joined_new
    assert "g_sys_mem_bump_ptr = SYS_MEM_RESERVE_BASE" not in joined_new
    # env-tunable ceiling, guarded against inversion
    assert 'getenv("SYS_MEM_RESERVE_END")' in joined_new
    assert "if (s_rsv_end <= SYS_MEM_RESERVE_BASE)" in joined_new

    # base must be the pristine file: no earlier group may touch it, or the
    # chain (one-way by construction) would fail closed at the wrong hash.
    for group in pre_fc14_groups():
        assert all(x.path != o.path for x in group), f"{o.path} touched twice"


def test_device_fps_gates_the_real_device_logs(tmp_path):
    """D50: the >=30 fps acceptance bar is executed on the device log, not on a
    GPU-less runner. Both fixtures are the user's own logs, and they must land on
    opposite sides of the rule -- that is what makes the rule checkable."""
    from device_fps import analyze, verdict
    root = Path(__file__).resolve().parents[1] / "docs" / "run-logs"

    working = analyze([root / "last_run_err-7.txt"])
    assert working["windows"] >= 10
    assert working["median"] >= 30 and working["last"] >= 30
    assert working["oom"] == 0 and working["enomem"] == 0 and working["process_exit"] == []
    assert working["edat_refused"] == 0 and working["edat_ok"] >= 1
    assert verdict(working, 10, 30.0) == []

    crashing = analyze([root / "last_run_err-10.txt", root / "last_run_out-10.txt"])
    assert crashing["oom"] >= 1                      # `OOM 1342177200 ...` (1280 MB)
    assert crashing["enomem"] >= 1                   # sys_memory refused 0x50000000
    assert crashing["process_exit"] and crashing["process_exit"][0] == 0
    assert crashing["windows"] < 10                  # it never established a rate
    problems = " | ".join(verdict(crashing, 10, 30.0))
    for needle in ("OOM", "ENOMEM", "exited by itself"):
        assert needle in problems, problems
    # the crash is NOT the D21 EDAT family: no EDAT was even opened before it died
    assert crashing["drm_checks"] == 0 and crashing["edat_refused"] == 0


def test_boot_gate_bars_fatal_signatures_not_host_fps(tmp_path):
    """D50/D51: the headless boot judgement must bar the crash signatures and the
    absence of sustained progress -- never an absolute host frame rate -- and it now
    lives in tools/boot_gate.sh, so this test executes it for real instead of hoping
    a CI run will reveal a broken regex (it did: an anchored '^[0-9] fps' silently
    reported windows=0/median=NA on a log with 17 good windows)."""
    repo = Path(__file__).resolve().parents[1]
    data = yaml.safe_load((repo / ".github" / "workflows" / "build-contrast-apk.yml")
                          .read_text(encoding="utf-8"))
    # the step that JUDGES the boot, not one that merely mentions the gate
    step = [s for s in data["jobs"]["apk"]["steps"]
            if "boot_gate.sh" in str(s.get("run", "")) and "for ATT in" in str(s.get("run", ""))]
    assert len(step) == 1, "exactly one step judges the boot"
    run = step[0]["run"]
    seq = re.search(r"for ATT in ([\d ]+); do", run)
    assert seq, "the boot must be re-attempted: its depth is nondeterministic"
    attempts = seq.group(1).split()
    assert len(attempts) >= 3, f"the host boot is bimodal (2 windows or 100+), {attempts} samples is not enough"
    # the give-up sentinel must name the loop's own last attempt, or a bounded retry
    # becomes an infinite one that only the job timeout stops
    assert f'"$ATT" = "{attempts[-1]}"' in run, "the retry bound must match the attempt list"
    assert re.search(r"refused all \d+ boots", run), "the retry is bounded and still able to fail"
    assert "acceptance needs 30 (frames=" not in run
    # HARD platform limit, measured, not guessed: `gh workflow run` on 9232281 answered
    # HTTP 422 "failed to parse workflow: (Line: 516, Col: 14): Exceeded max expression
    # length 21000" -- and since the FILE then does not parse, every later run is broken,
    # not just that step. Calibrated on this step: 20,080 chars (51167a3) dispatched,
    # 20,810 (8fa69b2) was refused, so 21000 is NOT a safe ceiling. Evidence blocks live
    # in a separate `if: always()` step now; this one stays well below.
    assert len(run) < 16000, f"boot step body grew to {len(run)} chars -- move evidence out"

    gate = repo / "tools" / "boot_gate.sh"
    assert gate.is_file()

    def frames(n, fps):
        return [f"[frametime] t={5 * (i + 1)}s {fps} fps, mean 16 ms, worst 20 ms, "
                f"1 of 30 frames over 34 ms" for i in range(n)]

    def write(name, lines):
        path = tmp_path / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def run_gate(path):
        return subprocess.run(["bash", str(gate), str(path)], capture_output=True, text=True)

    ok = write("ok.log", ["[evt] LFQueuePush q=5"] + frames(12, "5.3"))
    r = run_gate(ok)
    assert r.returncode == 0 and "GATE PASS" in r.stdout, r.stdout
    assert "windows=12" in r.stdout and "median=5.30" in r.stdout, r.stdout

    for name, line in (
        ("oom.log", "OOM 1342177200 1310719.875000 1279.999878"),
        ("enom.log", "[sys_memory] allocate(size=0x50000000) -> ENOMEM: window exhausted (bump 0x70000000)"),
        ("exit.log", "[sysPrxForUser] sys_process_exit(code=0)"),
        ("edat.log", "[edat] COALESCED_INT.BIN.EDAT: REFUSED (wrong key, block hash mismatch)"),
    ):
        path = write(name, ["[evt] LFQueuePush q=5"] + frames(12, "60") + [line])
        res = run_gate(path)
        assert res.returncode == 1, (name, res.stdout)
        assert "GATE FAIL" in res.stdout, (name, res.stdout)

    few = write("few.log", ["[evt] LFQueuePush q=5"] + frames(3, "60"))
    r = run_gate(few)
    assert r.returncode == 1 and "only 3 [frametime] windows" in r.stdout

    wedged = write("wedged.log", ["[evt] LFQueuePush q=5"] + frames(11, "40") + ["[frametime] t=600s 0.4 fps, mean 2500 ms, worst 9000 ms, 1 of 2 frames over 34 ms"])
    r = run_gate(wedged)
    assert r.returncode == 1 and "boot wedged" in r.stdout, r.stdout

    # "REFUSED" from another subsystem must not be read as an EDAT refusal: the old
    # census field conflated them (D41 logs AddressToOffset REFUSED), which is how a
    # healthy build came to be reported as edatrefused=8.
    other = write("gcm.log", ["[evt] LFQueuePush q=5"] + frames(12, "60")
                  + ["[cellGcmSys] AddressToOffset REFUSED: ea 0x00000000 is not a mappable offset"])
    assert run_gate(other).returncode == 0, run_gate(other).stdout

    missing = run_gate(tmp_path / "nope.log")
    assert missing.returncode == 2 and "no such log" in missing.stdout


def test_boot_gate_reads_the_committed_device_logs():
    """The script and the device rule must agree on the user's own evidence: the
    working build passes, the crashing one does not, and the reason named in the
    crashing log is the D48 signature rather than an EDAT refusal."""
    repo = Path(__file__).resolve().parents[1]
    logs = repo / "docs" / "run-logs"
    working = subprocess.run(["bash", str(repo / "tools" / "boot_gate.sh"),
                              str(logs / "last_run_err-7.txt")],
                             capture_output=True, text=True)
    assert working.returncode == 0, working.stdout
    assert "windows=17" in working.stdout

    crashing = subprocess.run(["bash", str(repo / "tools" / "boot_gate.sh"),
                               str(logs / "last_run_err-10.txt")],
                              capture_output=True, text=True)
    assert crashing.returncode == 1
    assert "enomem=2" in crashing.stdout and "edatrefused=0" in crashing.stdout, crashing.stdout


def test_d52_freed_guest_memory_is_returned_to_the_os():
    """D52: sys_memory must give freed ranges back to the operating system.

    The behavioural half of the fix for the crash the user reported on «Проверка
    файлов» (docs/menu-audit.md): run 26c10990b8 booted at 144 fps and then died
    with a climbing resident set and no error line at all -- freed guest memory
    stayed committed. The script compiles the real overlaid sys_memory.c, faults
    150 MB in, frees it, and measures RSS; it also runs the A/B
    (SYS_MEM_FREE_DONTNEED=0), which has to fail the drop, so the result is
    attributable to this overlay and not to a lucky container.

    Skips when the fork sources are not in the tree (the same condition the
    overlay chain itself needs), so it stays runnable from a bare checkout.
    """
    script = Path(__file__).parent / "test_d52_free_returns_memory.py"
    assert script.is_file()
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=900)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "PASS" in out or "SKIP" in out, out
    if "SKIP" not in out:
        assert "reuse after reap ok" in out, out        # the reuse path still works


def test_device_fps_reads_the_memory_axis_of_the_committed_logs():
    """D52/D53: the frame-rate rule cannot see a low-memory kill; the [mem] lines can.

    The delivered build holds 144 fps and still dies (docs/run-logs/last_run_err-11.txt),
    so the tool has to report the resident-set picture and --gate-memory has to fail it,
    while the healthy fixture (last_run_err-7.txt, 60 fps) must NOT: that one ran 85 s and
    grew 0 MB, which is what "the player quit" looks like.
    """
    repo = Path(__file__).resolve().parents[1]
    logs = repo / "docs" / "run-logs"

    def run(log, *extra):
        r = subprocess.run([sys.executable, str(repo / "tools" / "device_fps.py"),
                            str(logs / log), *extra], capture_output=True, text=True)
        return r.returncode, r.stdout

    code, out = run("last_run_err-11.txt")
    assert code == 0, out                                  # fps verdict unchanged by default
    assert "grew=709 MB" in out and "peak=1452" in out, out
    assert "reaped=0 MB" in out and "pressure=0" in out, out
    assert "lifetime=65s" in out, out

    code, out = run("last_run_err-11.txt", "--gate-memory")
    assert code == 1, out
    assert "reaper never fired" in out and "low-memory kill" in out, out

    code, out = run("last_run_err-7.txt", "--gate-memory")
    assert code == 0, out                                  # the healthy run is not accused
    assert "grew=0 MB" in out, out

    # An older build has no [mem] lines at all: say so instead of inventing a verdict.
    code, out = run("last_run_err-10.txt", "--gate-memory")
    assert "the build predates D52" in out, out


def test_device_fps_memory_problems_are_measured_not_assumed(tmp_path):
    """A synthetic log proves each new signal fires only on its own evidence."""
    repo = Path(__file__).resolve().parents[1]
    script = repo / "tools" / "device_fps.py"
    healthy = ["[frametime] t=%ds 60.0 fps, mean 16.6 ms, worst 20.0 ms, 0 of 300 frames over 34 ms" % i
               for i in range(5, 160, 5)]
    healthy += ["[mem] VmHWM 500 MB, VmRSS 500 MB", "[mem] VmHWM 502 MB, VmRSS 502 MB"]

    def check(lines, *extra):
        log = tmp_path / "l.txt"
        log.write_bytes(("\n".join(lines) + "\n").encode())
        r = subprocess.run([sys.executable, str(script), str(log), *extra],
                           capture_output=True, text=True)
        return r.returncode, r.stdout

    # 1. reaper fired and the set came back down -> no memory problem
    reaped = healthy + ["[mem] pressure: VmRSS 1000 MB >= 990 MB (device 2976 MB), "
                        "reaper dropped 300 MB idle, now 700 MB"]
    code, out = check(reaped, "--gate-memory")
    assert code == 0, out
    # two different numbers, on purpose: reaped= is the allocator's own running total,
    # dropped= is what the host's pressure watch reclaimed in its events.
    assert "pressure=1" in out and "dropped=300 MB" in out, out

    # 2. the file check finished -> nothing is claimed about it
    done = reaped + ["[filecheck] start: 0/4310 files, 0 MB hashed, 0 s (VmRSS 712 MB)",
                     "[filecheck] done: 4310/4310 files, 4210 MB hashed, 128 s (VmRSS 730 MB)"]
    code, out = check(done, "--gate-memory")
    assert code == 0, out
    assert "filecheck events=2 last=done" in out, out

    # 3. the check still running when the log ends -> that is D53's failure shape
    stuck = done[:-1] + ["[filecheck] running: 1200/4310 files, 1532 MB hashed, 41 s (VmRSS 1180 MB)"]
    code, out = check(stuck, "--gate-memory")
    assert code == 1, out
    assert "still hashing" in out and "1200/4310" in out, out

    # 4. growth WITHOUT the reaper is the pre-D52 signature (and only then)
    ballooning = healthy + ["[sys_memory] free(0x4E200000) size=0x440000 "
                            "(live=226 MB, free 4 MB in 1 blocks, reaped 0 MB)",
                            "[mem] VmHWM 1452 MB, VmRSS 1170 MB"]
    code, out = check(ballooning, "--gate-memory")
    assert code == 1, out
    assert "reaper never fired" in out, out


def test_release_step_survives_a_read_only_token(tmp_path):
    """D56b: a 403 from the releases API is an account policy, not a build failure.

    The signed APK is produced two steps earlier and uploaded as an artifact; when the
    account keeps Actions at Read-only, CI cannot write a release at all. The step used
    to exit 1 there, so every build looked broken although the deliverable existed. This
    executes the real step body against a stub gh and checks both verdicts.
    """
    import os

    repo = Path(__file__).resolve().parents[1]
    data = yaml.safe_load((repo / ".github" / "workflows" / "build-contrast-apk.yml")
                          .read_text(encoding="utf-8"))
    steps = [x for x in data["jobs"]["apk"]["steps"]
             if "Release" in str(x.get("name", "")) and "APK" in str(x.get("name", ""))]
    assert len(steps) == 1, "exactly one step publishes the release"
    script = tmp_path / "step.sh"
    script.write_text(steps[0]["run"], encoding="utf-8")

    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("sleep",):
        f = bindir / name
        f.write_text("#!/bin/bash\nexit 0\n")
        f.chmod(0o755)
    gh = bindir / "gh"
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
           "GITHUB_RUN_ID": "123", "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "a" * 40}

    def run_stub(code):
        gh.write_text(code)
        gh.chmod(0o755)
        return subprocess.run(["bash", "-e", "-o", "pipefail", str(script)],
                              capture_output=True, text=True, env=env, cwd=str(tmp_path))

    blocked = run_stub('#!/bin/bash\ncase "$1 $2" in\n "release view") exit 1;;\n'
                       ' "release create") echo "HTTP 403: Resource not accessible by integration" >&2; exit 1;;\n'
                       ' "release upload") echo "upload without a release" >&2; exit 1;;\nesac\nexit 0\n')
    assert blocked.returncode == 0, blocked.stdout + blocked.stderr
    assert "::warning title=" in blocked.stdout, blocked.stdout
    assert "contrast-apk-123" in blocked.stdout and "actions/runs/123" in blocked.stdout, blocked.stdout
    assert "::error" not in blocked.stdout, blocked.stdout

    other = run_stub('#!/bin/bash\ncase "$1 $2" in\n "release view") exit 1;;\n'
                     ' "release create") echo "gh: could not resolve host" >&2; exit 1;;\nesac\nexit 0\n')
    assert other.returncode != 0, other.stdout
    assert "gh release create failed after 3 attempts" in other.stdout, other.stdout


def test_d58_boot_step_reports_the_census_and_survives_a_crash():
    """D58: one unlucky segfault must not hide the census answer or the build.

    Run 52136292800 (51167a3) died in the guest boot with rc=139 on its FIRST
    attempt, so the step failed, no APK was built -- and the crash turned out to
    be intermittent (the successful run 52079306703 shows boot2rc=139 too). The
    boot step therefore collects a signal exit as an observation, keeps retrying,
    and publishes the [rsx-census] result per attempt as an annotation, because
    artifact blobs cannot be downloaded from the analysis sandbox at all.
    """
    import yaml as _yaml
    import subprocess as _sp

    wf = Path(".github/workflows/build-contrast-apk.yml")
    data = _yaml.safe_load(wf.read_text(encoding="utf-8"))
    steps = data["jobs"]["apk"]["steps"]
    boot = [x for x in steps if "boot" in str(x.get("name", "")) and x.get("run")]
    assert boot, "no boot step found"
    body = max((x["run"] for x in boot), key=len)

    # still five samples, and the refusal path is unchanged
    assert "for ATT in 1 2 3 4 5" in body
    assert "boot_gate.sh" in body
    # a signal exit no longer aborts the step, it is reported
    assert "guest-side boot exited" not in body
    assert 'died rc=$rcg' in body
    # the decisive number travels as an annotation (see the census step below)
    # D58 fix: the notice cannot live in the boot step -- the file then will not even
    # parse (HTTP 422 "Exceeded max expression length 21000"). It must sit in a step that
    # still runs when the boot step fails.
    census_steps = [x for x in steps if "::notice::drawprobe" in (x.get("run") or "")]
    assert len(census_steps) == 1, "exactly one step publishes the census"
    assert "always()" in str(census_steps[0].get("if", "")), census_steps[0].get("if")
    assert "game-boot-guest.log" in census_steps[0]["run"]
    for key in ("beginmax=", "rsx-census", "nullcall=", "bctrnull="):
        assert key in census_steps[0]["run"], key
    # read-only diagnostics so the next log names the caller and the pump
    assert "PS3_NULL_READ_STACK=1" in body and "GCM_PUMP_DBG=1" in body

    # every run block still parses -- the boot step grew by ~2 kB this decision
    for x in steps:
        r = x.get("run")
        if r:
            chk = _sp.run(["bash", "-n"], input=r, text=True, capture_output=True)
            assert chk.returncode == 0, (x["name"], chk.stderr[:200])


def test_ci_fetch_walks_three_routes_and_validates_before_writing(tmp_path):
    """D59: three builds died on one flaky CDN; the fetcher must not stop at the first.

    Runs 51858646804, 51937113327 and 52150117631 all failed because
    raw.githubusercontent.com answered >=400 for a blob other hosts serve -- so
    tools/ci_fetch.py asks raw, then api.github.com, then jsdelivr for the SAME
    pinned commit, and validates size / marker / sha256 before it writes anything,
    because a 200 OK carrying an HTML error page is the other way this has broken.
    """
    import urllib.error
    import ci_fetch

    url = ("https://raw.githubusercontent.com/RPCS3/rpcs3/4e688e77212368e439317df"
           "e913fb58ff9a1a10e/rpcs3/Crypto/key_vault.h")
    rs = ci_fetch.routes_for(url)
    assert [n for n, _, _ in rs] == ["raw", "api", "jsdelivr"], rs
    assert rs[0][1] == url
    assert "contents/rpcs3/Crypto/key_vault.h?ref=4e688e77" in rs[1][1], rs[1][1]
    assert "github.raw" in rs[1][2].get("Accept", "")
    assert "rpcs3@4e688e77212368e439317dfe913fb58ff9a1a10e/rpcs3/Crypto/key_vault.h" in rs[2][1]
    for bad in ("https://example.com/x", "https://raw.githubusercontent.com/o/r"):
        try:
            ci_fetch.routes_for(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad}")

    good = b"static const u8 RAP_KEY[0x10] = { 0x76 };" + b"x" * 100
    calls = []

    def opener(url, headers, timeout):
        calls.append(url)
        if "raw.githubusercontent" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if "jsdelivr" in url:
            return b"<html>404 not found</html>"          # a wrong-but-200 body
        return good

    data, route = ci_fetch.fetch(url, min_bytes=50, marker="RAP_KEY[0x10]", opener=opener)
    assert route == "api", (route, calls)
    assert data == good
    # raw is tried first (and retried), api comes after it -- the order is the fix
    assert "raw.githubusercontent" in calls[0]
    assert any("api.github.com" in c for c in calls[1:])
    assert "jsdelivr" not in "".join(calls), "a working api answer must not fall through"

    # every route wrong -> no silent success
    try:
        ci_fetch.fetch(url, min_bytes=50, marker="NOPE",
                       opener=lambda u, h, t: b"y" * 200)   # right size, wrong file
    except RuntimeError as exc:
        assert "marker" in str(exc), exc
    else:
        raise AssertionError("accepted a payload without the marker")
    assert ci_fetch.verify(good, min_bytes=0, marker="", sha256="deadbeef") == "sha256 mismatch"
    assert "only 5 bytes" in ci_fetch.verify(b"short", min_bytes=50, marker="", sha256="")

    # the vendored substitute keeps the step alive, and still has to be sane
    vend = tmp_path / "tools" / "rap2rifkey.py"
    vend.parent.mkdir(parents=True)
    vend.write_text("def rap_to_rifkey(rap):\n    return ''\n" + "#pad\n" * 200,
                    encoding="utf-8")
    dest = tmp_path / "deps" / "rap2rifkey.py"
    # hermetic: the sandbox really can reach api.github.com, so block the transport
    # instead of hoping a route is down
    real_get = ci_fetch._get
    ci_fetch._get = lambda u, h, t: (_ for _ in ()).throw(urllib.error.URLError("blocked"))
    try:
        rc = ci_fetch.main([
        "--url", "https://raw.githubusercontent.com/SamiEnazi/infamous2-port/bb088e18"
                 "/base/infamous2-lle/tools/rap2rifkey.py",
        "--dest", str(dest), "--min", "100", "--marker", "RAP_KEY_SHA256",
        "--fallback-file", str(vend), "--fallback-marker", "def rap_to_rifkey",
            "--retries", "1"])
    finally:
        ci_fetch._get = real_get
    assert rc == 0, rc
    assert b"def rap_to_rifkey" in dest.read_bytes()
    assert dest.parent.is_dir(), "the deps/<port>/tools/ directory must be created"

    # --url must be a raw URL, and a fallback that fails its check still exits 1
    assert ci_fetch.main(["--url", "https://example.com/a", "--dest", str(dest)]) == 2
    (tmp_path / "empty.py").write_text("", encoding="utf-8")
    assert ci_fetch.main([
        "--url", "https://raw.githubusercontent.com/o/r/abc/path.py", "--dest",
        str(tmp_path / "out.py"), "--min", "10", "--marker", "M",
        "--fallback-file", str(tmp_path / "empty.py"), "--retries", "1"]) == 1


def test_workflow_step_shapes_survive_editing():
    """D58: splitting the boot step chopped two lines out of the JDK step's `with:`.

    A python patch that deletes a line RANGE by marker search can straddle a step
    boundary, and GitHub then rejects the whole file with "Unexpected value ''" --
    or, worse, accepts a job whose setup-java step silently lost its version. Check
    the structural shape of every step instead of trusting that an edit stayed put.
    """
    import yaml as _yaml

    repo = Path(__file__).resolve().parents[1]
    data = _yaml.safe_load(
        (repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text(encoding="utf-8"))
    steps = data["jobs"]["apk"]["steps"]
    assert len(steps) >= 33

    uses = [x for x in steps if x.get("uses")]
    assert uses, "the job is expected to use actions"
    for x in uses:
        w = x.get("with") or {}
        if x["uses"].startswith("actions/checkout@") and len(steps) and x is steps[0]:
            continue                                  # the bare self-checkout
        assert w, f"{x.get('name')} ({x['uses']}) lost its with:"
    java = [x for x in uses if str(x["uses"]).startswith("actions/setup-java")]
    assert java and java[0]["with"].get("java-version") == "17", java
    assert java[0]["with"].get("distribution") == "temurin"
    for x in uses:
        if str(x["uses"]).startswith("actions/upload-artifact"):
            assert x["with"].get("name") and x["with"].get("path"), x.get("name")

    # a run: body must not be empty, and none may approach GitHub's refusal point
    for x in steps:
        if x.get("run") is not None:
            assert x["run"].strip(), x.get("name")
        assert not (x.get("run") and len(x["run"]) >= 16000 and "boot_gate.sh" in x["run"]), \
            "the judging boot step must stay small"


def test_d57_draw_census_is_registered_and_reports_begin_end(tmp_path):
    """D57: the census that answers "who never drew" has to ship and has to print.

    Every device log says "0.0 draws" (docs/black-screen.md), which is two different
    faults seen from the outside: the title never submitting NV4097_SET_BEGIN_END, or
    the engine receiving it and dropping it. rsx_dispatch_method() is the single place
    every FIFO word arrives, so the counters live there. This checks the overlay is
    registered and executes the injected block for real when a compiler exists.
    """
    import hle_overlays
    import shutil

    src = Path(hle_overlays.__file__).read_text(encoding="utf-8")
    d57 = hle_overlays.D57_CENSUS_FILE_OVERLAYS[0]
    assert d57.path == "libs/video/rsx_dispatch.c"
    # nothing else in the chain touches this file, so it starts at the pinned source
    assert d57.base_sha256 == "18e6ac53006e1ba593f2f7452f02f280255682f7617830eec3d708a8dee3f479"
    # D70: 2459e767.. -> 260ac4f1.. when the census gained its block-composition
    # fields (blk_prims / blk_methods / top=). Verified by applying the overlay to a
    # clean 7c346c0a checkout: the file lands on exactly this hash, and gcc
    # -fsyntax-only -Wall -Wextra is clean on it.
    assert d57.patched_sha256 == "260ac4f137809ab114635a6a83a7cfc619b792727ed6691d1468c0b4af27cf55"
    assert d57.compile is False
    old, new = d57.replacements[0]
    assert "NV4097_SET_BEGIN_END" in new and "rsx-census" in new
    assert "0x1808u" in new, "the census must count the only method that can draw"
    assert src.count("_apply_file_overlays(root, D57_CENSUS_FILE_OVERLAYS)") == 1
    # D67 appended its own group to the same final_states tuple, so match the
    # registration itself rather than the closing parenthesis.
    assert src.count("*D57_CENSUS_FILE_OVERLAYS") == 1

    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        return
    block = new[new.index("/* D57: the geometry census."):new.index("const u32 idx = method >> 2;")]
    tu = tmp_path / "census.c"
    tu.write_text(
        "#include <stdio.h>\n#include <string.h>\n"
        "typedef unsigned int u32;\ntypedef unsigned short u16;\n"
        "static void cens(u32 method, u32 arg) {\n    method &= 0xFFFFC;\n" + block + "}\n"
        "int main(void){ for (int i = 0; i < 4097; i++) cens(0x1808u, 3u); return 0; }\n",
        encoding="utf-8")
    r = subprocess.run([cc, "-std=gnu17", "-Wall", "-Wextra", "-Werror",
                        "-o", str(tmp_path / "census"), str(tu)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = subprocess.run([str(tmp_path / "census")], capture_output=True, text=True).stderr
    assert "first SET_BEGIN_END(0x3) at word 1" in out, out
    # the print fires on the 4096th word, one call before that word is counted as a
    # primitive -- said exactly, because a future "off by one" edit must show up here
    # D70: the printed line is matched in full, because every field of it is read by
    # something else (device_fps CENSUS_RE, the CI notices) and a silent reformat is a
    # blind instrument. The block is counted one call before the print, exactly like
    # begin/end, so blk_prims/top agree with begin=4095.
    assert "[rsx-census] words=4096 begin=4095 end=0 blk_prims=4095 " \
           "blk_methods=1 top=0x1808x4095" in out, out
    # the block fields must not shadow the totals the greps look for, and the whole
    # line has to survive the CI notice's cut -c1-120
    assert "blk_begin" not in new and "blk_end" not in new, \
        "begin=[0-9]* / end=[0-9]* greps would read a block number as the total"
    line = out.strip().splitlines()[-1]
    assert len(line) <= 120, f"census line is {len(line)} chars, notices cut at 120"
    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root / "tools"))
    import device_fps
    assert device_fps.CENSUS_RE.search(line).groups() == ("4096", "4095", "0")


def test_device_fps_can_fail_a_black_screen(tmp_path):
    """D55: "0.0 draws" in every frame has to be a verdict, not a footnote.

    last_run_err-11.txt ran the game at 144-217 fps while the screen stayed black,
    because each frame was a clear and nothing else -- 146 of 146 [vk-stats] lines
    read "0.0 draws". A frame-rate rule cannot see that at all, so the tool now
    reports the geometry on every run (which leaves the committed fixtures' verdicts
    alone) and fails it only when --gate-draws asks for it.
    """
    repo = Path(__file__).resolve().parents[1]
    script = repo / "tools" / "device_fps.py"

    def check(lines, *extra):
        log = tmp_path / "l.txt"
        log.write_bytes(("\n".join(lines) + "\n").encode())
        r = subprocess.run([sys.executable, str(script), str(log), *extra],
                           capture_output=True, text=True)
        return r.returncode, r.stdout

    windows = ["[frametime] t=%ds 60.0 fps, mean 16.6 ms, worst 20.0 ms, 0 of 300 frames over 34 ms"
               % i for i in range(5, 160, 5)]
    black = windows + ["[vk-stats] a frame: 0.0 draws, 1.0 records, 1.0 submits"] * 3
    lit = windows + ["[vk-stats] a frame: 12.0 draws, 30.0 records",
                     "[vk-stats] a frame: 9.5 draws, 22.0 records"]

    # 1. default: said out loud, never changes the verdict
    code, out = check(black)
    assert code == 0, out
    assert "vk_frames=3" in out and "max_draws=0" in out and "frames_with_geometry=0" in out, out

    # 2. --gate-draws: the same log is a FAIL, and the reason names the screen
    code, out = check(black, "--gate-draws")
    assert code == 1, out
    assert "3 [vk-stats] frames report 0.0 draws" in out, out

    # 3. geometry present -> nothing is claimed
    code, out = check(lit, "--gate-draws")
    assert code == 0, out
    assert "max_draws=12" in out and "frames_with_geometry=2" in out, out

    # 4. a build that never printed [vk-stats] is called out, not guessed about
    code, out = check(windows, "--gate-draws")
    assert code == 1 and "no [vk-stats] lines" in out, out

    # 5. the real black-screen fixture: unchanged PASS by default, FAIL when gated
    r = subprocess.run([sys.executable, str(script),
                        str(repo / "docs" / "run-logs" / "last_run_err-11.txt"), "--gate-draws"],
                       capture_output=True, text=True)
    assert r.returncode == 1, r.stdout
    assert "146 [vk-stats] frames report 0.0 draws" in r.stdout, r.stdout


def test_d55_fifo_wakeup_simulator_agrees_with_the_overlay():
    import hle_overlays

    repo = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, str(repo / "tools" / "test_d55_fifo_wakeup.py")],
        check=True,
        capture_output=True,
        text=True,
    )

    src = Path(hle_overlays.__file__).read_text(encoding="utf-8")
    d55 = hle_overlays.D55_FEA_FILE_OVERLAYS[0]
    assert d55.path == "libs/video/cellGcmSys.c"
    # measured, not asserted: replaying RUNTIME -> ... -> FAILCLOSED12 on the pinned fork
    # source yields exactly this hash (tools/test_d55_fifo_wakeup.py does it when the tree
    # is extracted, and the full apply_runtime_sdk_overlays() chain lands on patched).
    assert d55.base_sha256 == "8b90ee9b3fe80bf318424cf1982a511e6631aba7948f56e659b617a642a4aa14"
    assert d55.patched_sha256 == "c8a8d97ed264d71824059a228a281418c5f1e0d3585798ca251aa4928e68863f"
    prev = [o for o in hle_overlays.FAILCLOSED12_FILE_OVERLAYS if o.path.endswith("cellGcmSys.c")][0]
    assert d55.base_sha256 == prev.patched_sha256, "D55 must chain on the shipped FC12 state"
    assert len(d55.replacements) == 5
    # registered where it must be: the overlay installer AND the post-patch state chain
    assert src.count("_apply_file_overlays(root, D55_FEA_FILE_OVERLAYS)") == 1
    assert src.count("*D55_FEA_FILE_OVERLAYS") == 1   # installer + final-state chain


def test_d52_overlay_group_is_registered_and_chains_on_d48():
    """The hash chain alone must prove D52 ships, even where no C toolchain exists.

    tools/test_d52_free_returns_memory.py skips without a POSIX compiler or without the
    extracted fork sources -- the runner that builds the gate has neither. This is the
    part that can always be checked: the group exists, it starts exactly where the D48
    reservation ends, it is in the apply order, and its pairs say the things the fix is
    made of (madvise, the reap export, the log line the device rule greps).
    """
    import hle_overlays

    d48 = [o for o in hle_overlays.FAILCLOSED14_FILE_OVERLAYS
           if o.path == "runtime/syscalls/sys_memory.c"][0]
    assert len(hle_overlays.D52_MEMORY_FILE_OVERLAYS) == 1
    d52 = hle_overlays.D52_MEMORY_FILE_OVERLAYS[0]
    assert d52.path == "runtime/syscalls/sys_memory.c"
    assert d52.base_sha256 == d48.patched_sha256, "D52 must chain on D48's output"
    assert re.fullmatch(r"[0-9a-f]{64}", d52.patched_sha256)
    assert d52.patched_sha256 != d52.base_sha256
    for old, new in d52.replacements:
        assert old and new and old != new

    joined = "\n".join(new for _, new in d52.replacements)
    assert "MADV_DONTNEED" in joined and "sys_mem_dontneed" in joined
    assert "uint64_t sys_memory_reap_freed(void)" in joined      # what android_main.cpp calls
    assert "uint32_t sys_memory_reaped_mb(void)" in joined       # what the panel row reads
    assert "SYS_MEM_FREE_DONTNEED" in joined                     # the A/B that settles it
    assert "reaped %u MB" in joined                              # device_fps.py's signal
    assert "sys_mem_dontneed(addr, size);" in joined             # actually called on free
    # and the group is really applied, not just defined
    src = (Path(__file__).parent / "hle_overlays.py").read_text()
    assert src.count("_apply_file_overlays(root, D52_MEMORY_FILE_OVERLAYS)") == 1
    assert "*D52_MEMORY_FILE_OVERLAYS" in src                   # the final-state chain


def test_device_fps_judges_cadence_by_coverage_not_window_count(tmp_path):
    """D61: last_run_err-12.txt held 45 s of steady 30 fps in NINE windows, and the
    old rules called that a failure -- while the suppression also hid the one fact
    that mattered (nothing ever drew). Coverage is measured in seconds, the fps floor
    carries the vsync tolerance, and the geometry rule is sized by [vk-stats]."""
    from device_fps import analyze, verdict

    def run(lines, *flags, windows=10, fps=30.0, span=None):
        log = tmp_path / "l.txt"
        log.write_bytes(("\n".join(lines) + "\n").encode())
        return subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] /
                            "tools" / "device_fps.py"), str(log), *flags],
                             capture_output=True, text=True)

    # 1. the real log: cadence accepted, geometry still the only complaint
    root = Path(__file__).resolve().parents[1] / "docs" / "run-logs"
    report = analyze([root / "last_run_err-12.txt", root / "last_run_out-12.txt"])
    assert report["windows"] < 10 and report["span_s"] >= 40
    assert report["median"] < 30.0 and report["mean_ms"] and report["mean_ms"] < 34.0
    cadence = verdict(report, 10, 30.0)
    assert [p for p in cadence if "fps" in p or "window" in p] == [], cadence
    gated = verdict(report, 10, 30.0, gate_draws=True)
    # D66 added the *why* next to the *what*: this device log carries the same
    # main-thread poll (site 008D8280, 645/s) that the run-125 build repeats, so the
    # complaint list is now the symptom plus its owner. Cadence must still be silent.
    assert len(gated) == 2, gated
    assert any("0.0 draws" in x for x in gated), gated
    assert any("busy-polling guest thread" in x and "tid 1 main" in x for x in gated), gated

    # 2. a genuine stall is still a stall: short capture, low rate
    short = ["[frametime] t=%ds 25.0 fps, mean 40.0 ms, worst 60.0 ms, 0 of 125 frames over 34 ms"
             % i for i in (5, 10)]
    out = run(short).stdout + run(short).stderr
    code = run(short).returncode
    assert code == 1, out
    assert "extend the capture" in out and "vsync tolerance" in out, out

    # 3. the geometry gate no longer waits for cadence windows (2 windows, 3 vk frames)
    tiny = (["[frametime] t=%ds 60.0 fps, mean 16.6 ms, worst 20.0 ms, 0 of 300 frames over 34 ms"
             % i for i in (5, 10)]
            + ["[vk-stats] a frame: 0.0 draws, 1.0 records, 1.0 submits"] * 3)
    res = run(tiny, "--gate-draws", "--windows", "2", "--span", "8")
    assert res.returncode == 1 and "3 [vk-stats] frames report 0.0 draws" in res.stdout, res.stdout


def test_guest_threads_names_the_parked_title_threads(tmp_path):
    """tools/guest_threads.py must turn a device log into a named thread census.

    Every name it prints is proven by a hash preimage: compute_ps3_nid(symbol) ==
    the nid= the runtime printed, so a wrong candidate cannot survive the database
    loader.  last_run_err-12.txt is the user's own log: its threads are exactly the
    ones that showed the title is alive but never submits geometry.
    """
    from guest_threads import census, read_lines
    root = Path(__file__).resolve().parents[1] / "docs" / "run-logs"
    result = census(read_lines([root / "last_run_err-12.txt"]))
    threads = result["threads"]
    assert len(threads) >= 9, sorted(threads)
    named = {info["name"]: info for info in threads.values()}
    for expect in ("FlipPump", "PendingAsync", "PoolThread", "TrophyInfo",
                   "_SPU_printf_server", "fios scheduler 1"):
        assert expect in named, sorted(named)
    # the CRI pool parks in a cond wait, the pump threads in an event queue
    assert named["fios scheduler 1"]["parked"][0]["func"] == "sys_lwcond_wait"
    assert named["TrophyInfo"]["parked"][0]["func"] == "sys_event_queue_receive"
    # the dump's nid= resolves to the HLE call the thread sits inside
    inside = {(h["symbol"] or "") for info in threads.values() for h in info["in_hle"]}
    assert "sys_lwcond_wait" in inside and "cellGcmSetPrepareFlip" in inside, inside
    assert result["unresolved_nids"] == [], result["unresolved_nids"]
    # main is NOT parked in a wait: it is the loop that keeps flipping
    main = [i for i in threads.values() if i["name"] in ("main", "tid1")][0]
    assert main["parked"] == [] and main["calls_per_s"], main

    # and the tool refuses an empty log rather than inventing a census
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"nothing here\n")
    assert census(read_lines([empty]))["threads"] == {}


def test_no_yaml_keys_are_inside_a_run_body(tmp_path):
    """ERROR #48 came back as ERROR #55, and this time it cost a passing boot.

    When the D58 evidence block was moved into its own step, the two child keys of the
    JDK step's `with:` block were left inside the new step's SHELL body.  PyYAML was
    happy (they are just text), `bash -n` was happy (`distribution: temurin` parses as
    a command word), and GitHub ran it: `distribution: command not found`, exit 127,
    step 25 red, APK steps skipped -- after a GATE PASS with 117 frame windows.

    So the shape test has to look at what a run body CONTAINS, not only at the step
    list: no mapping key may appear at the start of a shell line.
    """
    wf = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "build-contrast-apk.yml"
    doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
    keys = ("distribution", "java-version", "uses", "with", "timeout-minutes",
            "runs-on", "if", "env", "name", "steps", "jobs")
    offenders = []
    for step in doc["jobs"]["apk"]["steps"]:
        body = step.get("run")
        if not isinstance(body, str):
            continue
        for line in body.split("\n"):
            if re.match(rf"^\s*({'|'.join(keys)})\s*:\s*$", line) or \
               re.match(rf"^\s*({'|'.join(keys)})\s*:\s+\S", line):
                offenders.append((step.get("name"), line.strip()[:60]))
    assert not offenders, f"YAML keys inside a run: run body: {offenders[:4]}"


def _has_bare_pipe(text: str) -> bool:
    """True when `text` pipes between commands -- ignoring `|` inside quotes, which
    grep -E patterns are full of."""
    inq = ""
    for ch in text:
        if inq:
            if ch == inq:
                inq = ""
        elif ch in "\"'":
            inq = ch
        elif ch == "|":
            return True
    return False


def _substitution_statements(body: str) -> list[tuple[str, str]]:
    """Yield (assignment-name, full-substitution-text) for every `NAME=$(...)` in a
    run: body, following quotes and nested parentheses so a statement that spans
    several physical lines is judged as one statement."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(body)
    pat = re.compile(r"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*)=\$\(")
    while i < n:
        # Only an assignment that STARTS a statement can abort the step: inside
        # `echo "x=$(pipeline)"` the substitution's status is discarded by echo, and a
        # whole diagnostic line is built that way (the stallmap notice).
        m = pat.search(body, i)
        if not m:
            break
        j = m.end()
        depth, inq = 1, ""
        while j < n and depth:
            ch = body[j]
            if inq:
                if ch == inq:
                    inq = ""
                elif ch == "\\" and inq == '"':
                    j += 1
            elif ch in "\"'":
                inq = ch
            elif body.startswith("$(", j):
                depth += 1
                j += 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            j += 1
        out.append((m.group(1), body[m.end():j - 1]))
        i = m.start() + 1
    return out


def test_standalone_command_substitutions_cannot_abort_a_step():
    """Actions runs every run: block with `bash -e -o pipefail` (ERROR #11), so a
    bare `X=$(grep ... | head -1)` aborts the whole step the moment grep finds
    nothing (rc=1) or head closes the pipe (rc=141) -- that is what killed run 122's
    evidence block too. Every assignment-from-substitution must swallow its status."""
    wf = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "build-contrast-apk.yml"
    doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
    loose = []
    for step in doc["jobs"]["apk"]["steps"]:
        body = step.get("run")
        if not isinstance(body, str):
            continue
        # Only the steps that exist to report regardless of what happened before them
        # (`if: always()` / `if: failure()`) may not abort: a build-critical step is
        # ALLOWED to fail closed, e.g. CONTRAST_RAP_HEX=$(od ... | tr ...) must stop the
        # boot step rather than continue without the user's key.
        guard = str(step.get("if") or "")
        if "always()" not in guard and "failure()" not in guard:
            continue
        # A substitution WITHOUT a pipe is allowed to fail closed on purpose (e.g.
        # RIFKEY=$(python3 tools/rap2rifkey.py ...)); the class that bit runs 121/122
        # is a PIPED one, because Actions runs the block with `bash -e -o pipefail`:
        # grep with no match (rc=1) or closed by head (rc=141) aborts the step.
        for _name, text in _substitution_statements(body):
            if text.lstrip().startswith("("):      # $(( arithmetic
                continue
            if not _has_bare_pipe(text):
                continue
            swallowed = any(t in text for t in ("|| true", "|| :", "|| echo", "|| printf"))
            swallowed = swallowed or re.search(r"\|\|\s*[A-Za-z_][A-Za-z0-9_]*=\$\?", text)
            if not swallowed:
                loose.append((step.get("name"), _name + "=" + text.strip()[:70]))
    assert not loose, f"unguarded substitutions: {loose[:5]}"


def test_always_steps_cannot_end_the_job(tmp_path):
    """ERROR #56: run 124 lost its APK because the D62 A/B step -- `if: always()`,
    pure evidence -- hit `bash -e` on a command that legitimately returns 1 (a grep
    with no match, guest_threads.py exiting 1 on an empty census).

    The rule now: a step that runs `if: always()` or `if: failure()` either turns
    errexit off (`set +e`, so it reports whatever it found) or guards every bare
    pipeline whose first command can fail. Evidence steps must not be able to end a
    build -- the steps that decide are the gated ones.
    """
    wf = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "build-contrast-apk.yml"
    doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
    fragile = []
    for step in doc["jobs"]["apk"]["steps"]:
        body = step.get("run")
        if not isinstance(body, str):
            continue
        guard = str(step.get("if") or "")
        if "always()" not in guard and "failure()" not in guard:
            continue
        if re.search(r"^\s*set \+e\s*$", body, re.M):
            continue
        for line in body.split("\n"):
            text = line.strip()
            if not text or text.startswith(("#", "if", "else", "fi", "for", "done", "while")):
                continue
            if text.startswith("echo") or re.match(r"^\S*=", text):
                continue
            if re.match(r"^(grep|python3|awk|sed|tail|head)\b", text) and "|" in text:
                if "|| true" not in text and "|| rc" not in text and "|| frc" not in text:
                    fragile.append((step.get("name"), text[:78]))
    assert not fragile, f"`if: always()` steps that can still abort: {fragile[:4]}"


# D66: the first device log from the run-125 build said "0.0 draws" AND begin=0, which
# means the title never submitted a primitive -- a rule that only reads [vk-stats] leaves
# that as a black box, and the old wording ("nothing was rasterised") invited a fix in the
# Vulkan encode path that could not have worked. The census and [waitprof] now say who is
# silent and what the title is doing instead:
#   [waitprof] calls: tid  1 main  sys_timer_usleep site 008D8280  274 calls/s  141.3 us
# while FlipPump (30/s at 33 ms) and the fios workers (881/s at 1.1 ms) are healthy.
D66_LOG = """\
[frametime] t=10s 29.7 fps (mean 33.7 ms) of 297 frames over 10000 ms
[frametime] t=20s 29.7 fps (mean 33.7 ms) of 297 frames over 10000 ms
[rsx-census] words=4096 begin=0 end=0
[vk-stats] a frame: 0.0 draws, 0.9 records, 1.0 submits, 2.0 CmdClearColorImage
[vk-stats] a frame: 0.0 draws, 0.9 records, 1.0 submits, 2.0 CmdClearColorImage
[vk-stats] a frame: 0.0 draws, 0.9 records, 1.0 submits, 2.0 CmdClearColorImage
[waitprof] calls: tid  1 main                     sys_timer_usleep             site 008D8280      274 calls/s     141.3 us avg
[waitprof] calls: tid  3 FlipPump                 sys_timer_usleep             site 0083B4D0       30 calls/s   33494.9 us avg
[waitprof] calls: tid  2 PendingAsync             sys_timer_usleep             site 00841F28       66 calls/s   15160.8 us avg
[waitprof] calls: tid  7 fios mediathread 3       sys_lwcond_wait              site 008BA0B0      881 calls/s    1127.5 us avg
"""


def _d66_problems(tmp_path, text):
    repo = Path(__file__).resolve().parents[1]
    log = tmp_path / "device.txt"
    log.write_text(text, encoding="utf-8")
    r = subprocess.run(
        [sys.executable, str(repo / "tools" / "device_fps.py"), str(log),
         "--windows", "2", "--gate-draws"],
        capture_output=True, text=True, check=False)
    return r.stdout + r.stderr


def test_device_fps_blames_the_guest_when_the_census_is_silent(tmp_path):
    out = _d66_problems(tmp_path, D66_LOG)
    assert "census words=4096 begin=0 end=0" in out
    assert "never submitted SET_BEGIN_END" in out        # not the encode path
    assert "tid 1 main sys_timer_usleep site 0x008D8280" in out   # the spin it found
    assert "FlipPump" not in out and "PendingAsync" not in out    # long sleeps, not a spin
    assert "fios mediathread 3" not in out                # 881/s but 1.1 ms each: parked
    assert "FAIL" in out


def test_device_fps_blames_the_engine_when_the_title_submitted(tmp_path):
    out = _d66_problems(tmp_path, D66_LOG.replace("words=4096 begin=0 end=0",
                                                  "words=2240512 begin=313806 end=313805"))
    assert "never submitted SET_BEGIN_END" not in out
    assert "the engine drops what the title submits" in out


# D67: the device consumed the FIFO (get=000496E0 == put) while the D57 census stayed at
# words=4096, so the methods are eaten between the walker and the dispatcher. The fix is a
# measurement, not a guess -- and a measurement only helps if the build that ships carries
# it, because the phone is the only place the bug reproduces and its log is the only
# evidence that arrives. Pin all three parts of that.
def test_d67_ingress_overlay_is_hash_gated_and_registered():
    repo = Path(__file__).resolve().parents[1]
    src = (repo / "tools" / "hle_overlays.py").read_text(encoding="utf-8")
    assert "D67_INGRESS_FILE_OVERLAYS" in src
    block = src[src.index("D67_INGRESS_FILE_OVERLAYS"):]
    path_m = re.search(r'path="libs/video/rsx_live_draw\.c"', block)
    assert path_m, "the ingress counter must sit on the walker's funnel"
    for label in ("base_sha256", "patched_sha256"):
        assert re.search(label + r'="[0-9a-f]{64}"', block), f"{label} missing"
    # registered twice: in the apply chain AND in the post-patch state check of main()
    assert "_apply_file_overlays(root, D67_INGRESS_FILE_OVERLAYS)" in src
    # the re-check tuple in main(); D71 appended itself after D67, so match either
    # a comma or the closing paren -- pinning the exact ")" was already wrong once
    assert re.search(r"\*D67_INGRESS_FILE_OVERLAYS[,)]", src), \
        "main() must re-check the post-patch hash"
    assert re.search(r"\*D71_ENGINE_INGRESS_FILE_OVERLAYS\)", src), \
        "D71's overlay must be in the same re-check tuple"
    # and it must not sit behind the census it interprets
    assert src.index("D57_CENSUS_FILE_OVERLAYS)") < src.index(
        "_apply_file_overlays(root, D67_INGRESS_FILE_OVERLAYS)")


def test_android_ships_the_wait_probes():
    repo = Path(__file__).resolve().parents[1]
    src = (repo / "android" / "android_main.cpp").read_text(encoding="utf-8")
    assert 'def("PS3_POLLTOP", "6");' in src, "the usleep poll histogram must ship (D67)"
    assert 'def("GCM_PUMP_DBG", "1");' in src, "handler delivery must be countable (D67)"
    # PS3_WAIT_OBJ faults on an unbounded register deref, so it must stay opt-in --
    # and the reason has to survive in the source, not only in DECISIONS.md.
    assert "PS3_WAIT_OBJ" in src and "opt-in" in src
    assert src.count('def("PS3_POLLTOP"') == 1 and src.count('def("GCM_PUMP_DBG"') == 1


def test_pkg_download_retries_and_annotates_its_reason(tmp_path):
    """A transient CDN throttle may not cost a 2.5-hour run silently (run 52289475684)."""
    repo = Path(__file__).resolve().parents[1]
    wf = (repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text(encoding="utf-8")
    import yaml as _yaml
    steps = _yaml.safe_load(wf)["jobs"]["apk"]["steps"]
    body = [x["run"] for x in steps
            if x.get("run") and "CONTRAST_PKG_URL" in x["run"] and "contrast.pkg" in x["run"]]
    assert body, "the PKG download step disappeared"
    b = body[0]
    assert "for try in 1 2 3" in b, "the download must retry"
    assert "pkg-download.log" in b, "the tool's own stderr has to reach the logs artifact"
    assert "::error::PKG" in b and "tail -c" in b, "the reason must be in an annotation"
    assert "::warning::pkg download attempt=" in b, "each attempt is counted where it is readable"


# D68: "тек сенімді тәсілдер" -- every published APK has to say what went into it, and a
# returned device log has to be attributable to that build. This is not ceremony: a log
# without [rsx-census] once read as "the RSX was silent" when it meant "this build has no
# census", and run 52289475684 died mid-download while the manifest-carrying steps still
# assumed a verified image.
def _manifest(tmp_path, *extra):
    repo = Path(__file__).resolve().parents[1]
    apk = tmp_path / "app-release.apk"
    apk.write_bytes(b"PK\x03\x04not-a-real-apk")
    out = tmp_path / "build-manifest.json"
    r = subprocess.run(
        [sys.executable, str(repo / "tools" / "build_manifest.py"), "write",
         "--out", str(out), "--root", str(repo), "--apk", str(apk),
         "--env", "GITHUB_SHA=cafe1234deadbeef", "--env", "RUNTIME_SDK_REF=7c346c0a",
         "--env", "PS3RECOMP_REF=e85647a3", *extra],
        capture_output=True, text=True, check=False)
    return r, out


def test_build_manifest_records_pins_probes_and_the_expected_image(tmp_path):
    r, out = _manifest(tmp_path)
    assert r.returncode == 0, r.stderr
    m = json.loads(out.read_text())
    assert m["schema"] == "contrast-build-manifest/1"
    assert m["repo"]["commit"].startswith("cafe1234")
    assert m["pins"]["runtime_sdk_fork"] == "7c346c0a", "the runtime pin must be recorded"
    assert m["pins"]["ps3recomp_toolkit"] == "e85647a3"
    # the diagnostics a log will be judged by, asserted against THIS tree
    assert m["probes"]["rsx_census"] and m["probes"]["ld_ingress"] and m["probes"]["waitprof"]
    # D71: the Android-path funnel probe, and the note that says ld_ingress cannot
    # speak on a device log (rsx_live_draw.c is D3D12-only)
    assert m["probes"]["eng_ingress"]
    assert "ld_ingress" in m["probe_notes"]
    assert m["probes"]["guest_threads"] and m["probes"]["device_fps"]
    assert m["probes"]["guest_anchor_dump"], "D74 must be declared in the build's own probes"
    # what the launcher sets for itself, so a device log maps to settings
    assert m["runtime_defaults"]["PS3_POLLTOP"] == "6", m["runtime_defaults"]
    assert m["runtime_defaults"]["GCM_PUMP_DBG"] == "1"
    assert m["game"]["title_id"] == "NPUB31364"
    assert m["game"]["expected_size"] == 899578848
    assert m["game"]["integrity"] == "not-measured"       # no --pkg given
    assert m["artifacts"]["apk"]["size"] == 18


def test_build_manifest_records_a_bad_pkg_instead_of_suppressing_it(tmp_path):
    """Run 129 lost its APK on this branch: rc=3 for a non-matching PKG.

    A wrong or truncated image is the most valuable sentence a provenance file can
    contain -- "this APK was built against something that is not the documented
    Contrast image" is a finding, and deleting the manifest hides both the finding
    and the build. So: record it, shout `::error::`, exit 0. Failing closed is
    reserved for the case where there is nothing to measure at all.
    """
    fake = tmp_path / "contrast.pkg"
    fake.write_bytes(b"x" * 4096)
    r, out = _manifest(tmp_path, "--pkg", str(fake), "--require-pkg")
    assert r.returncode == 0, r.stdout + r.stderr
    # 4 KiB is not the documented length, so it is named SIZE-MISMATCH -- a different
    # statement from "right length, different bytes" (D75), and the message carries both
    # the expected size and the recorded digest anchor
    assert "PKG integrity is SIZE-MISMATCH" in r.stderr, r.stderr[:220]
    assert "expected 899578848" in r.stderr, r.stderr[:220]
    m = json.loads(out.read_text())
    assert m["game"]["integrity"] == "SIZE-MISMATCH"
    assert m["game"]["actual_size"] == 4096
    assert m["artifacts"]["pkg"]["size"] == 4096

    # --require-pkg still fails when the promised file cannot be measured
    r2, out2 = _manifest(tmp_path, "--pkg", str(tmp_path / "absent.pkg"), "--require-pkg")
    assert r2.returncode == 3, r2.stdout + r2.stderr
    assert json.loads(out2.read_text())["game"]["integrity"] == "not-measured"


def test_verify_log_does_not_blame_a_probe_that_cannot_fire(tmp_path) -> None:
    """D67 shipped [ld-ingress] into every APK; D69 found the layer it sits in is
    D3D12-only, so on a device log it can never print. A verifier that said "this log
    should have printed it" would send the next reader chasing a phantom -- the exact
    mistake that made a frozen census look like engine silence. It must be a NOTE, and
    the probes that CAN speak must still be demanded.
    """
    repo = Path(__file__).resolve().parents[1]
    tool = str(repo / "tools" / "build_manifest.py")
    log = tmp_path / "last_run_err.txt"
    log.write_text("[build] libmain.so from commit cafe12\n[rsx-census] words=4096 begin=0\n"
                   "[waitprof] calls: tid  1 main sys_timer_usleep site 008D8280 x\n"
                   "[eng-ingress] in=4096 notready=0 store=0 rest=4096\n", encoding="utf-8")
    _, out = _manifest(tmp_path)
    r = subprocess.run([sys.executable, tool, "verify-log", "--manifest", str(out),
                        "--log", str(log)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr          # no [ld-ingress] line, no problem
    assert "inert on Android" in r.stdout, r.stdout
    # and a probe that CAN fire is still demanded
    silent = tmp_path / "quiet.txt"
    silent.write_text("[build] libmain.so from commit cafe12\n[rsx-census] words=4096 begin=0\n",
                      encoding="utf-8")
    r2 = subprocess.run([sys.executable, tool, "verify-log", "--manifest", str(out),
                         "--log", str(silent)], capture_output=True, text=True)
    assert "[eng-ingress]" in r2.stderr and r2.returncode == 1, r2.stderr[:300]


def test_build_manifest_attributes_a_device_log(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    tool = str(repo / "tools" / "build_manifest.py")
    log = tmp_path / "last_run_err.txt"
    log.write_text("[build] libmain.so from commit cafe12\n[rsx-census] words=4096 begin=0\n"
                   "[waitprof] calls: tid  1 main sys_timer_usleep site 008D8280 x\n"
                   "[eng-ingress] in=4096 notready=0 store=0 rest=4096\n", encoding="utf-8")
    _, out = _manifest(tmp_path)
    ok = subprocess.run([sys.executable, tool, "verify-log", "--manifest", str(out),
                         "--log", str(log)], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # a log from ANOTHER build: named as such, and the missing-probe complaint is
    # suppressed, because the mismatch alone explains it (the run-125 log has no
    # [ld-ingress] for exactly this reason)
    other = tmp_path / "old.txt"
    other.write_text("[build] libmain.so from commit 8c99a26\n[rsx-census] words=4096\n",
                     encoding="utf-8")
    bad = subprocess.run([sys.executable, tool, "verify-log", "--manifest", str(out),
                          "--log", str(other)], capture_output=True, text=True)
    assert bad.returncode == 1 and "different builds" in bad.stderr, bad.stderr
    assert "[ld-ingress]" not in bad.stderr

    # a log with no build stamp cannot be attributed at all
    blank = tmp_path / "blank.txt"
    blank.write_text("[hitch] frame 1: 34 ms\n", encoding="utf-8")
    n = subprocess.run([sys.executable, tool, "verify-log", "--manifest", str(out),
                        "--log", str(blank)], capture_output=True, text=True)
    assert n.returncode == 1 and "cannot be attributed" in n.stderr


def test_evidence_notices_report_values_instead_of_blanks(tmp_path):
    r"""ERROR #59: a `\"` around a pattern with no quote characters empties a notice.

    Run 52299237552 printed `drawprobe beginmax=`, `waitsites lrs=`, `probeB ... ref=` and
    `jobdump|bt=` -- all empty. Inside `echo "x=$(grep -o \"pat\" f)"` bash does not treat
    `\"` as quoting: it puts literal quote characters around the FILENAME, so grep opens a
    path that does not exist, the substitution still exits 0 through `|| true`, and the
    field reads like a measurement of zero. Plain quotes inside `$( ... )` need no escaping.

    A backslash-quote IS legitimate where the pattern itself must contain quotes (the
    `reg=` greps for `"status": "registered`), which is why this is tested behaviourally
    against a committed device log instead of by banning the sequence.
    """
    repo = Path(__file__).resolve().parents[1]
    wf = (repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text(encoding="utf-8")
    fixture = repo / "docs" / "run-logs" / "last_run_err_head-4.txt"
    prelude = (f'BOOTLOG="{fixture}"; ATT=1; C1=x; C2=y; RUN_DIR="{repo}"; '
               "SAN() { cat; }\n")
    wanted = {
        "waitsites attempt=": ["read=991", "waitlines=60", "dev8D82B8=56"],
        "drawprobe beginmax=": ["beginmax=0", "census=1"],
        "guestboot attempt=": ["lines=991", "frames="],
    }
    seen = set()
    for line in wf.splitlines():
        for tag, need in wanted.items():
            if tag in line and line.strip().startswith('echo "::notice::'):
                r = subprocess.run(["bash", "-c", prelude + line.strip()],
                                   capture_output=True, text=True, cwd=str(repo))
                out = r.stdout + r.stderr
                assert r.returncode == 0, (tag, r.stderr[:200])
                for want in need:
                    assert want in out, f"{tag!r} did not report {want!r}: {out[:300]}"
                seen.add(tag)
    assert seen == set(wanted), f"notice lines disappeared: {set(wanted) - seen}"


def _workflow_step_bodies(text: str) -> list[tuple[int, str]]:
    """Every ``run: |`` body in the workflow, as (line of the run: key, body).

    Picked out by indentation rather than with a YAML library on purpose: the
    point is to hand the shell exactly the script the runner would paste, and a
    YAML round-trip normalises the very thing under test.
    """
    lines = text.split("\n")
    out: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)run: *\|[-+\d]*\s*$", lines[i])
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        body, j = [], i + 1
        while j < len(lines):
            ln = lines[j]
            if ln.strip() and len(ln) - len(ln.lstrip()) <= indent:
                break
            body.append(ln)
            j += 1
        out.append((i + 1, "\n".join(body)))
        i = j
    return out


def test_every_workflow_step_body_is_valid_bash(tmp_path) -> None:
    """One unbalanced quote cost run 129 its APK.

    Two failures in a row came from the same place: a ``\\"`` inside a
    double-quoted ``$( ... )`` (ERROR #59 -- four evidence fields reported
    nothing, and reported it as success) and a dropped closing ``"`` in an
    ``echo`` I added to the manifest step (run 129 -- the job died in that step,
    which sat before the artifact upload, so no APK shipped and the log could
    not be downloaded afterwards). A YAML parse cannot see either: the runner
    pastes the body into ``bash -e``, so that is the only thing worth asking.
    """
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    text = (repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text(encoding="utf-8")
    bodies = _workflow_step_bodies(text)
    assert len(bodies) > 20, f"expected dozens of run: blocks, found {len(bodies)}"
    bad = []
    for line, body in bodies:
        script = tmp_path / f"step_{line}.sh"
        script.write_text(body, encoding="utf-8")
        proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        if proc.returncode:
            first = (proc.stderr.strip().splitlines() or [""])[-1]
            bad.append(f"run: at workflow line {line}: {first[:160]}")
    assert not bad, "workflow step bodies bash cannot parse:\n  " + "\n  ".join(bad)


def test_workflow_only_names_tools_that_exist() -> None:
    """Run 129's other half: my step called ``tools/pkg_gate.py``, a tool that has
    never existed in this repository. It survived in a step of someone else's
    because that one ends in ``|| echo WARN``; in mine it was the build. Steps
    may not invoke a tool we do not ship. ``deps/<repo>/tools/...`` is a pinned
    third-party checkout and is exempt -- hence the lookbehind.
    """
    repo = Path(__file__).resolve().parents[1]
    text = (repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text(encoding="utf-8")
    names = set(re.findall(r"(?<![\w/])tools/([A-Za-z0-9_\-]+\.py)", text))
    assert names, "no tools/*.py references found -- did the idiom change?"
    missing = sorted(n for n in names if not (repo / "tools" / n).is_file())
    assert not missing, f"workflow calls tools that do not exist: {missing}"




def test_d71_engine_ingress_overlay_compiles_and_reports_the_funnel(tmp_path) -> None:
    """D67's ingress probe sat in rsx_live_draw_method, which cannot run on Android
    (rsx_live_draw.c is D3D12-only, D69) -- its silence would have been read as
    "the funnel is clean". D71 counts the function the device really calls, and this
    test compiles and runs that counter so the line the device prints is known here
    rather than discovered in a log.

    What the line must let us tell apart, from the same boot:
      in growing while [rsx-census] words stays frozen -> the engine ate the stream
      in frozen as well                              -> the walker stopped calling
    """
    import shutil
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / "tools"))
    import hle_overlays as ho

    overlay = next(o for o in ho.D71_ENGINE_INGRESS_FILE_OVERLAYS
                   if o.path.endswith("rsx_draw_engine.c"))
    assert overlay.base_sha256 == "1c03ccdf4781c7ff998a40095b7f077aa109793e833f4e2022488ac446b534e8"
    assert overlay.patched_sha256 == "f04453f5311a155149906b42b4ac6435d70af7c9d7ef2a61914ede80294568bd"
    entry, store = overlay.replacements
    assert entry[0].endswith("    if (!g.ready) return;\n"), "the entry gate is the anchor"
    assert "[eng-ingress]" in entry[1] and "notready" in entry[1]
    assert store[1] == store[0].replace("; return; }", "; ++e_store; return; }"), \
        "the store exit must be counted without changing what it does"
    # the guard is about the EMITTED fields, not the prose (the comment quotes the
    # census's begin=0 on purpose): nothing this patch prints may contain begin= or
    # end=, because device_fps.CENSUS_RE and the CI `begin=[0-9]*` greps would read a
    # funnel number as the draw total.
    fmt = re.search(r'fprintf\(stderr, "(\[eng-ingress\][^"]*)"', entry[1])
    assert fmt, "no [eng-ingress] format string found"
    assert "begin=" not in fmt.group(1) and "end=" not in fmt.group(1), fmt.group(1)

    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        return
    body = entry[1][entry[1].index("    static u32 e_in"):]
    tu = tmp_path / "ingress.c"
    tu.write_text(
        "#include <stdio.h>\ntypedef unsigned int u32;\n"
        "static struct { int ready; } g;\n"
        "static void eng(u32 method, u32 arg) {\n"
        "    (void)method; (void)arg;\n" + body + "\n}\n"
        "int main(void){ g.ready = 1; for (int i = 0; i < 8193; i++) eng(0x404u, 7u); return 0; }\n",
        encoding="utf-8")
    r = subprocess.run([cc, "-std=gnu17", "-Wall", "-Wextra", "-Werror",
                        "-o", str(tmp_path / "ingress"), str(tu)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:900]
    out = subprocess.run([str(tmp_path / "ingress")], capture_output=True, text=True).stderr
    assert "[eng-ingress] in=4096 notready=0 store=0 rest=4096" in out, out
    assert "[eng-ingress] in=8192 notready=0 store=0 rest=8192" in out, out
    assert len(out.strip().splitlines()[-1]) <= 120, "notices cut the line at 120 chars"


def test_d72_shared_memory_reserves_the_gpu_heap_knob() -> None:
    """rsx_vulkan_engine.c capped its device-memory budget with RSX_GPU_HEAP_MB and then
    threw the cap away whenever the GPU reported shared memory -- which is every
    integrated SoC, including the target (Mali, ums9230, 2788 MB total). The one class
    of hardware that needs backpressure was the one where the knob did nothing, and
    BC-decoded RGBA8 textures (4-8x the memory, same file) are what spends it.

    The patch must be a no-op when nothing is asked for: byte-for-byte the old behaviour
    with no env var, cap honoured with one. Asserted as text because the Vulkan headers
    are not vendored here -- CI's NDK and host builds are the compile gate for this file.
    """
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / "tools"))
    import hle_overlays as ho

    src = Path(ho.__file__).read_text(encoding="utf-8")
    assert ho.RUNTIME_COMPAT_FILE_OVERLAYS, "the runtime compat group must still exist"
    overlay = next(o for o in ho.RUNTIME_COMPAT_FILE_OVERLAYS
                   if o.path.endswith("rsx_vulkan_engine.c"))
    assert overlay.patched_sha256 == "18ddada406dd5e9b4df4909b36bc3668de60747d47512c4b68316323e7f69111"
    pairs = dict(overlay.replacements)
    hits = [(o, n) for o, n in overlay.replacements if "s_gpu_limit = ~0ull" in o]
    assert len(hits) == 1, f"exactly one pair may touch the shared-memory cap: {len(hits)}"
    old, new = hits[0]
    assert new.count("s_gpu_limit = ~0ull") == 1
    assert "if (s_shared_mem && !(e && *e)) s_gpu_limit = ~0ull;" in new, new
    assert "RSX_GPU_HEAP_MB" in new, "the comment must name the knob this makes usable"
    assert pairs  # every old anchor still appears once in the source of record


def test_d73_the_judge_names_the_layer_from_the_two_funnels(tmp_path) -> None:
    """A probe nobody interprets is a log line away from being ignored.

    D66's verdict said "the title never submitted" from the census alone; D71 added the
    measurement one layer up, so the judge must now distinguish four situations and say
    which one it saw -- including the honest one, where the build predates the probe and
    the census must not be read as an engine verdict.
    """
    cases = [
        # the engine never became ready: nothing can draw, and it is not the guest's fault
        ("[eng-ingress] in=4096 notready=4096 store=0 rest=0\n", "NOT READY"),
        # methods entered and were neither forwarded nor stored: the engine ate them
        ("[eng-ingress] in=32768 notready=0 store=4096 rest=28672\n", "the engine ate"),
        # the stream is state writes: guest-side, said from the engine side
        ("[eng-ingress] in=4096 notready=0 store=4000 rest=96\n", "plain register stores"),
    ]
    for line, want in cases:
        out = _d66_problems(tmp_path, D66_LOG + line)
        assert want in out, f"{want!r} not reported for {line.strip()}: {out[-500:]}"

    # no funnel probe in the build -> the census must not be over-read
    out = _d66_problems(tmp_path, D66_LOG)
    assert "predates D71" in out, out[-500:]
    assert "never submitted SET_BEGIN_END" in out        # D66's finding still stands

    # block composition: a tight loop on one method, no primitive
    block = D66_LOG.replace("[rsx-census] words=4096 begin=0 end=0",
                            "[rsx-census] words=4096 begin=0 end=0 blk_prims=0 "
                            "blk_methods=2 top=0x404x4090")
    out = _d66_problems(tmp_path, block + "[eng-ingress] in=4096 notready=0 store=4000 rest=96\n")
    assert "top=0x404x4090" in out and "tight loop" in out, out[-500:]
    # and the same numbers must be on the summary line even without --gate-draws,
    # so a plain reading of a log cannot miss which side the methods stopped on
    repo = Path(__file__).resolve().parents[1]
    log = tmp_path / "plain.txt"
    log.write_text(block + "[eng-ingress] in=4096 notready=0 store=4000 rest=96\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(repo / "tools" / "device_fps.py"), str(log)],
                       capture_output=True, text=True, check=False)
    assert "census words=4096 begin=0 end=0" in r.stdout, r.stdout[-400:]
    assert "eng=4096/0/4000/96" in r.stdout, r.stdout[-400:]
    assert "blk=0/2/0x404x4090" in r.stdout, r.stdout[-400:]


def _elf32be(vaddr: int, code: list[int]) -> bytes:
    """A minimal big-endian ELF32 with one executable PT_LOAD at `vaddr`.

    Hand-built because the point of tools/guest_anchor_dump.py is the vaddr -> file
    offset mapping: a PS3 guest backtrace reports effective addresses, and reading them
    as file offsets would print someone else's code with total confidence.
    """
    import struct

    phoff = 52
    code_off = phoff + 32
    hdr = (b"\x7fELF" + bytes([1, 2, 1, 0]) + b"\x00" * 8
           + struct.pack(">HHIIIIIHHHHHH",
                         2,                 # e_type    = ET_EXEC
                         20,                # e_machine = EM_PPC
                         1,                 # e_version
                         0x800000,          # e_entry
                         phoff,             # e_phoff
                         0,                 # e_shoff (no sections: the parser must not need them)
                         0,                 # e_flags
                         52, 32, 1,         # e_ehsize, e_phentsize, e_phnum
                         40, 0, 0))         # e_shentsize, e_shnum, e_shstrndx
    ph = struct.pack(">6I", 1, code_off, vaddr, vaddr, 4 * len(code), 4 * len(code))
    ph += struct.pack(">I", 5) + struct.pack(">I", 4)      # flags=RX, align=4
    body = b"".join(struct.pack(">I", w) for w in code)
    return hdr + ph + body


def test_guest_anchor_dump_maps_effective_addresses_not_file_offsets(tmp_path) -> None:
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / "tools"))
    import guest_anchor_dump as ga

    code = [0x4BFFFFFC, 0x80010000, 0x44000002, 0x4E800020, 0x38600001, 0x90010000,
            0x7C0004AC, 0x7C2004AC]
    blob = _elf32be(0x800000, code)
    elf = tmp_path / "EBOOT.elf"
    elf.write_bytes(blob)
    segs = ga.elf32_segments(blob)
    assert segs[0]["vaddr"] == 0x800000
    assert ga.locate(segs, 0x800000) == 52 + 32, "vaddr must map through p_offset, not equal it"
    with pytest.raises(ga.AnchorError):
        ga.locate(segs, 0x900000)

    out = ga.dump(blob, 0x800000, len(code))
    text = "\n".join(out)
    assert "b  -4" in text and "lwz r0,0(r1)" in text and "sc" in text and "blr" in text
    assert "li r3,1" in text and "stw r0,0(r1)" in text
    assert "sync" in text and "lwsync" in text
    assert "anchor 0x" not in text            # dump() returns the lines only

    # a backtrace line becomes addresses, and the CLI prints them
    chain = "[GSTACK:stuck-caller] chain: func_00901E2C+0x20C func_008FDCA8+0x34"
    assert ga.chain_addresses(chain) == [0x901E2C + 0x20C, 0x8FDCA8 + 0x34]
    r = subprocess.run([sys.executable, str(repo / "tools" / "guest_anchor_dump.py"),
                        str(elf), "--addr", "0x800004", "--count", "2"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "lwz r0,0(r1)" in r.stdout
    assert "anchor 0x00800004:" in r.stdout
    # an address outside the image must fail loudly, not print an empty block
    r2 = subprocess.run([sys.executable, str(repo / "tools" / "guest_anchor_dump.py"),
                         str(elf), "--addr", "0x00097444"], capture_output=True, text=True)
    assert r2.returncode == 1 and "no PT_LOAD" in r2.stderr, r2.stderr[:200]


def test_no_evidence_step_can_lose_the_apk() -> None:
    """D70, generalised: run 129 lost its APK because a step between the build and the
    upload exited non-zero, and run 131 was cancelled while queued — so when a build does
    finish, it must not be one evidence step away from producing nothing.

    Every step from «Подписанный APK» up to the APK artifact upload must therefore be
    incapable of failing the job: `continue-on-error: true`, or a body whose last executed
    command is a guaranteed success (`true` / `exit 0`). Evidence may shout; it may not
    decide.
    """
    import yaml

    repo = Path(__file__).resolve().parents[1]
    wf = yaml.safe_load((repo / ".github" / "workflows" / "build-contrast-apk.yml").read_text())
    steps = wf["jobs"]["apk"]["steps"]
    names = [str(s.get("name") or s.get("uses") or "") for s in steps]
    start = next((i for i, n in enumerate(names) if "Подписанный APK" in n), None)
    end = next((i for i, n in enumerate(names) if "Загрузка APK" in n), None)
    assert start is not None and end is not None and end > start, (names, start, end)
    risky = []
    for i in range(start + 1, end):        # the APK build itself may and must fail
        s = steps[i]
        if s.get("continue-on-error") is True or s.get("if"):
            continue
        body = (s.get("run") or "").strip()
        if not body:
            continue                      # a `uses:` action, not our evidence code
        last = [l.strip() for l in body.splitlines() if l.strip()][-1]
        if not (last == "true" or last.startswith("exit 0")):
            risky.append(f"{names[i]!r} ends with: {last[:60]!r}")
    assert not risky, ("steps between the APK and its upload must not be able to fail the job:\n  "
                       + "\n  ".join(risky))


def _manifest_root(tmp_path, cfg: dict) -> Path:
    """A repo root whose config/contrast.json is `cfg`, with the two other inputs the
    manifest reads (launcher defaults, overlay markers) copied in."""
    import hashlib
    import shutil

    repo = Path(__file__).resolve().parents[1]
    root = tmp_path / "root"
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "android").mkdir(parents=True, exist_ok=True)
    (root / "tools").mkdir(parents=True, exist_ok=True)
    (root / "config" / "contrast.json").write_text(json.dumps(cfg), encoding="utf-8")
    shutil.copy(repo / "android" / "android_main.cpp", root / "android")
    shutil.copy(repo / "tools" / "hle_overlays.py", root / "tools")
    return root


def test_pkg_digest_and_license_rap_are_different_things(tmp_path) -> None:
    """D75. Run 135's manifest said PKG integrity MISMATCH on an image whose size matched
    to the byte, and it was right to be suspicious of the ANCHOR, not the file:
    config/contrast.json's "pkg_md5" is the license RAP the user supplied -- said outright
    by test_md5_gate_uses_rap_password_semantics -- because a .rap is 16 bytes and so is an
    MD5, which is exactly how the two get mixed. The manifest must never compare a digest
    to a password, and it must say which of the two it checked.
    """
    import hashlib
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    tool = str(repo / "tools" / "build_manifest.py")
    blob = b"contrast-image" * 97
    md5 = hashlib.md5(blob).hexdigest()
    pkg = tmp_path / "contrast.pkg"
    pkg.write_bytes(blob)
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"PK\x03\x04x")

    def run(**over):
        cfg = {
            "title_id": "NPUB31364", "content_id": "UP4133-NPUB31364_00-CONTRASTGAME0001",
            "pkg_size_bytes": len(blob),
            "pkg_md5": "D9CF42D8E7F824C4730304BA54F095DE",   # the RAP, unchanged meaning
            "pkg_md5_observed": md5.upper(),
            "license_rap_hex": "D9CF42D8E7F824C4730304BA54F095DE",
        }
        cfg.update(over)
        root = _manifest_root(tmp_path, cfg)
        out = tmp_path / f"m-{abs(hash(tuple(sorted(over.items()))))}.json"
        r = subprocess.run([sys.executable, tool, "write", "--out", str(out), "--root", str(root),
                            "--pkg", str(pkg), "--apk", str(apk), "--require-pkg"],
                           capture_output=True, text=True, check=False)
        return r, json.loads(out.read_text())

    r, m = run()
    assert m["game"]["integrity"] == "match", m["game"]
    assert m["game"]["license_rap_hex"] == "d9cf42d8e7f824c4730304ba54f095de"
    assert m["game"]["expected_md5"] == md5, "the digest anchor is pkg_md5_observed, not the RAP"
    assert not m["game"]["rap_equals_pkg_digest"]

    # wrong length -> named separately from a digest disagreement
    _, m = run(pkg_size_bytes=len(blob) + 1)
    assert m["game"]["integrity"] == "SIZE-MISMATCH", m["game"]

    # right length, different image -> MISMATCH, still exit 0 (D70: record, do not suppress)
    r, m = run(pkg_md5_observed="0" * 32)
    assert m["game"]["integrity"] == "MISMATCH" and r.returncode == 0, r.stderr[:200]

    # no recorded digest at all -> the honest answer is "size-only", never "match"
    r, m = run(pkg_md5_observed="")
    assert m["game"]["integrity"] == "size-only", m["game"]
    assert r.returncode == 0

    # and the confusion itself is detectable: if a config compares equal to the digest,
    # the manifest says so instead of reporting a clean match
    _, m = run(pkg_md5=md5.upper())
    assert m["game"]["rap_equals_pkg_digest"] is True, m["game"]
