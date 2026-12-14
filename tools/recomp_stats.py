#!/usr/bin/env python3
"""Проверка фактической полноты статического PPU/SPU-лифтинга (Этап 2).

Гейт требует отчёт реального `tools/recompile_game.py`, 100% обнаруженных PPU
функций, полного PPU dependency inventory, нуля неподдержанных инструкций/
потерянных продолжений, известных HLE handlers и полного SPU-конвейера.
Отсутствующие данные, непроверенные EBOOT exports, ноль SPU-кандидатов без
подтверждения и любая ошибка означают FAIL; синтетические `total/lifted` поля
сами по себе PASS не дают.

Запуск:
    python3 tools/recomp_stats.py --dir /tmp/recompiled --out recomp-stats.json

Этот же гейт повторно проверяется workflow'ом Android beta build (Stage 3)
перед сборкой APK: отчёт из artifact успешного Recomp run того же commit.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load_json(path: Path) -> dict | list | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _merge_operand_counters(blocks) -> dict:
    """Sum per-module ``{operand: count}`` diagnostics, most frequent first."""
    totals: dict[str, int] = {}
    for block in blocks:
        if not isinstance(block, dict):
            continue
        for key, value in block.items():
            count = _nonnegative_int(value)
            if count:
                totals[str(key)] = totals.get(str(key), 0) + count
    return dict(sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:16])


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
        return number if number >= 0 else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def collect(directory: Path) -> dict:
    manifest_path = directory / "recompile-manifest.json"
    manifest = load_json(manifest_path)
    if not isinstance(manifest, dict):
        return {
            "manifest_present": False,
            "manifest_status": "missing-or-invalid",
            "ppu": {"modules": 0, "functions_found": 0, "functions_emitted": 0,
                    "missing_functions": 0, "unsupported_instructions": 0,
                    "unsupported_spr": 0, "missing_continuations": 0},
            "spu": {"candidates": 0, "registered": 0, "unsupported": 0,
                    "inventory_complete": False, "no_candidates_confirmed": False},
            "hle": {"inventory_complete": False, "unique_import_nids": 0,
                    "imports_with_handler": 0, "imports_without_handler": 0},
            "dependencies": {"inventory_complete": False, "eboot_exports_scanned": False,
                             "internal_imports_unlinked": 0, "unresolved_imports": 0,
                             "ambiguous_imports": 0},
            "errors": ["recompile-manifest.json отсутствует или повреждён; фактический запуск не подтверждён"],
            "_manifest": None,
        }

    ppu_root = manifest.get("ppu") if isinstance(manifest.get("ppu"), dict) else {}
    modules = ppu_root.get("modules") if isinstance(ppu_root.get("modules"), list) else []
    ppu = {
        "modules": len(modules),
        "expected_modules": _nonnegative_int(ppu_root.get("expected_module_count")),
        "functions_found": sum(_nonnegative_int(m.get("functions_found"))
                                for m in modules if isinstance(m, dict)),
        "functions_emitted": sum(_nonnegative_int(m.get("functions_emitted"))
                                  for m in modules if isinstance(m, dict)),
        "missing_functions": sum(_nonnegative_int(m.get("missing_function_count"))
                                  for m in modules if isinstance(m, dict)),
        "unsupported_instructions": sum(_nonnegative_int(m.get("unsupported_instruction_count"))
                                         for m in modules if isinstance(m, dict)),
        "unsupported_spr": sum(_nonnegative_int(m.get("unsupported_spr_count"))
                                for m in modules if isinstance(m, dict)),
        "unsupported_spr_operands": _merge_operand_counters(
            m.get("unsupported_spr_operands") for m in modules if isinstance(m, dict)),
        "missing_continuations": sum(_nonnegative_int(m.get("missing_continuation_count"))
                                      for m in modules if isinstance(m, dict)),
        "relocations_failed": sum(1 for m in modules
                                  if not isinstance(m, dict) or m.get("relocations_applied") is not True),
        "unresolved_external_targets": sum(_nonnegative_int(m.get("unresolved_external_target_count"))
                                            for m in modules if isinstance(m, dict)),
        "failed_modules": sum(1 for m in modules
                              if not isinstance(m, dict) or m.get("status") != "lifted"),
    }

    spu_root = manifest.get("spu") if isinstance(manifest.get("spu"), dict) else {}
    programs = spu_root.get("programs") if isinstance(spu_root.get("programs"), list) else []
    statuses = [p.get("status") for p in programs if isinstance(p, dict)]
    spu = {
        "candidates": _nonnegative_int(spu_root.get("candidate_count", len(programs))),
        "registered": sum(1 for status in statuses if status == "registered"),
        "unsupported": sum(1 for status in statuses if status not in {"registered", "handled"}),
        "inventory_complete": spu_root.get("inventory_complete") is True,
        "no_candidates_confirmed": spu_root.get("no_candidates_confirmed") is True,
        "program_statuses": statuses,
        "program_details": [
            "{sha} entry={entry} size={size} status={status}{reason}".format(
                sha=str(p.get("sha256", ""))[:8],
                entry=p.get("entry") if isinstance(p.get("entry"), int) else "?",
                size=p.get("size") if isinstance(p.get("size"), int) else "?",
                status=p.get("status", "?"),
                reason="; " + str(p.get("reason", ""))[:160] if p.get("reason") else "")
            for p in programs if isinstance(p, dict)
        ],
    }
    dependencies_root = manifest.get("dependencies") if isinstance(manifest.get("dependencies"), dict) else {}
    dependencies = {
        "inventory_complete": dependencies_root.get("inventory_complete") is True,
        "eboot_exports_scanned": dependencies_root.get("eboot_exports_scanned") is True,
        "internal_imports_unlinked": _nonnegative_int(dependencies_root.get("internal_imports_unlinked")),
        "unresolved_imports": _nonnegative_int(dependencies_root.get("unresolved_imports")),
        "ambiguous_imports": _nonnegative_int(dependencies_root.get("ambiguous_imports")),
    }
    hle_root = manifest.get("hle") if isinstance(manifest.get("hle"), dict) else {}
    hle = {
        "inventory_complete": hle_root.get("inventory_complete") is True,
        "unique_import_nids": _nonnegative_int(hle_root.get("unique_import_nids")),
        "imports_with_handler": _nonnegative_int(hle_root.get("imports_with_handler")),
        "imports_without_handler": _nonnegative_int(hle_root.get("imports_without_handler")),
    }
    errors = manifest.get("errors") if isinstance(manifest.get("errors"), list) else []
    normalized_errors = [str(error) for error in errors if str(error)]
    return {
        "manifest_present": True,
        "manifest_status": str(manifest.get("status", "unknown")),
        "ppu": ppu,
        "spu": spu,
        "hle": hle,
        "dependencies": dependencies,
        "errors": normalized_errors,
        "scope": "Статический лифтинг не подтверждает запуск, проходимость, графику, звук или производительность игры.",
        "_manifest": manifest,
    }


def gate(stats: dict) -> tuple[bool, str]:
    if not stats.get("manifest_present"):
        return False, "Нет отчёта фактического запуска конвейера рекомпиляции"
    if stats.get("manifest_status") != "complete":
        errors = stats.get("errors", [])
        detail = f": {errors[0]}" if errors else ""
        return False, f"Конвейер помечен как {stats.get('manifest_status')!r}, а не complete{detail}"

    ppu = stats.get("ppu", {})
    modules = ppu.get("modules", 0)
    if modules == 0:
        return False, "PPU-модули не найдены/не обработаны"
    expected_modules = ppu.get("expected_modules", 0)
    if expected_modules == 0 or modules != expected_modules:
        return False, f"Обработано PPU-модулей {modules}, ожидалось {expected_modules}"
    if ppu.get("failed_modules", 0):
        return False, f"PPU-модулей с ошибкой: {ppu['failed_modules']}"
    found, emitted = ppu.get("functions_found", 0), ppu.get("functions_emitted", 0)
    if found == 0:
        return False, "PPU-функции не обнаружены"
    if ppu.get("missing_functions", 0) or emitted < found:
        return False, f"PPU-лифтинг неполон: выведено {emitted}/{found}, пропущено {ppu.get('missing_functions', 0)}"
    for key, label in (("unsupported_instructions", "неподдержанных PPU-инструкций"),
                       ("unsupported_spr", "неподдержанных PPU SPR"),
                       ("missing_continuations", "потерянных PPU-продолжений"),
                       ("relocations_failed", "PPU-модулей без подтверждённых релокаций"),
                       ("unresolved_external_targets", "внешних PPU-целей без рекомпилированной функции")):
        if ppu.get(key, 0):
            return False, f"Обнаружено {label}: {ppu[key]}"

    dependencies = stats.get("dependencies", {})
    if not dependencies.get("eboot_exports_scanned"):
        return False, "EBOOT export table не проверена; PPU dependency inventory неполный"
    if not dependencies.get("inventory_complete"):
        return False, "PPU import/PRX export dependency inventory неполный"
    if dependencies.get("internal_imports_unlinked", 0):
        return False, (f"импорты на игровые PRX exports не связаны со статическими функциями: "
                       f"{dependencies['internal_imports_unlinked']}")
    if dependencies.get("ambiguous_imports", 0):
        return False, f"неоднозначных PPU dependencies: {dependencies['ambiguous_imports']}"
    if dependencies.get("unresolved_imports", 0):
        return False, f"нераспознанных PPU dependencies: {dependencies['unresolved_imports']}"

    hle = stats.get("hle", {})
    if not hle.get("inventory_complete"):
        return False, "PPU import/HLE inventory не подтверждён как полный"
    resolved = hle.get("imports_with_handler", 0)
    unresolved = hle.get("imports_without_handler", 0)
    if resolved + unresolved != hle.get("unique_import_nids", 0):
        return False, "число обработанных NID не сходится с PPU import inventory"
    if unresolved:
        return False, f"PPU NID без найденного HLE-обработчика: {unresolved}"

    spu = stats.get("spu", {})
    if not spu.get("inventory_complete"):
        return False, "SPU inventory не подтверждён как полный"
    if spu.get("candidates", 0) == 0:
        if not spu.get("no_candidates_confirmed"):
            return False, "SPU ELF не найден; отсутствие SPU-кода не подтверждено"
    elif spu.get("registered", 0) != spu.get("candidates", 0) or spu.get("unsupported", 0):
        return False, (f"SPU-лифтинг неполон: зарегистрировано {spu.get('registered', 0)}/"
                       f"{spu.get('candidates', 0)}, неподдержано {spu.get('unsupported', 0)}")
    if stats.get("errors"):
        return False, f"В отчёте остались ошибки: {stats['errors'][0]}"
    return True, "PPU-функции/импорты и обнаруженные SPU-кандидаты прошли проверки статического лифтинга"


def main() -> int:
    parser = argparse.ArgumentParser(description="Строгая проверка PPU/SPU-рекомпиляции")
    parser.add_argument("--dir", default="recompiled", help="Каталог с recompile-manifest.json")
    parser.add_argument("--out", default="recomp-stats.json", help="Путь JSON-результата")
    args = parser.parse_args()
    stats = collect(Path(args.dir))
    passed, reason = gate(stats)
    stats["gate"] = {"passed": passed, "reason": reason,
                     "criterion": "PPU/SPU/dependencies; ноль неподдержанных операций, unlinked imports и неизвестных HLE NID",
                     "stage2_only": True}
    # Internal input manifest is not duplicated into the public summary.
    stats.pop("_manifest", None)
    destination = Path(args.out)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"[stats] Гейт: {'PASS' if passed else 'FAIL'} — {reason}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
