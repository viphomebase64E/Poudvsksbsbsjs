#!/usr/bin/env python3
"""check_java_syntax.py — проверка Java-синтаксиса без javac/SDK.

Используется локально и в CI (contrast-ci.yml) для всех Java-исходников
android-проектов: дерево tree-sitter-java разбирается без ошибок (hasError
должен быть False). Это синтаксическая проверка, не компиляция против
android.jar — полная сборка идёт отдельным шагом CI.

Зависимости: `pip install tree_sitter tree_sitter_java`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def check_files(paths: list[Path]) -> int:
    try:
        import tree_sitter_java as tsj
        from tree_sitter import Language, Parser
    except ImportError:
        print("[java] Нужны зависимости: pip install tree_sitter tree_sitter_java",
              file=sys.stderr)
        return 2

    parser = Parser(Language(tsj.language()))
    failures = 0
    checked = 0
    for path in paths:
        source = path.read_bytes()
        tree = parser.parse(source)
        checked += 1
        if tree.root_node.has_error:
            failures += 1
            lines = source.decode("utf-8", "replace").splitlines()
            report = []
            stack = [tree.root_node]
            while stack:
                node = stack.pop()
                if node.has_error and node.is_error:
                    start = node.start_point[0]
                    snippet = lines[start].strip() if start < len(lines) else ""
                    report.append(f"строка {start + 1}: {snippet}")
                stack.extend(node.children)
            print(f"[java] ОШИБКА синтаксиса: {path}")
            for item in report[:5]:
                print(f"    {item}")
        else:
            print(f"[java] OK {path}")
    print(f"[java] Проверено файлов: {checked}, с ошибками: {failures}")
    return 1 if failures else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Синтаксис Java (tree-sitter)")
    parser.add_argument("paths", nargs="+", help="Java-файлы или каталоги")
    args = parser.parse_args(argv)

    files: list[Path] = []
    for value in args.paths:
        path = Path(value)
        if path.is_dir():
            files.extend(sorted(path.rglob("*.java")))
        elif path.suffix == ".java":
            files.append(path)
        else:
            print(f"[java] пропущено (не .java): {path}", file=sys.stderr)
    if not files:
        print("[java] нет Java-файлов для проверки", file=sys.stderr)
        return 2
    return check_files(files)


if __name__ == "__main__":
    raise SystemExit(main())
