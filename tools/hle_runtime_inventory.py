"""Audit selected, boot-wired HLE registrations from the pinned ps3recomp runtime.

The generated C handler table does not include context-aware handlers registered
from C++ runtime code. This module admits only six source-audited registrations
that are wired into the pinned project template and have non-stub implementations.
Generic success placeholders (for example ``crt_ok``) are deliberately excluded.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from hle_nid_symbols import compute_ps3_nid


@dataclass(frozen=True)
class _Registration:
    nid: str
    name: str
    handler: str


@dataclass(frozen=True)
class RuntimeHleInventory:
    nids: frozenset[str]
    source_registration_count: int
    complete: bool
    errors: tuple[str, ...]


# Exact source contract verified against the pinned ps3recomp revision. These
# entries are intentionally allow-listed: other runtime registrations are not
# promoted to resolved merely because they have a symbol or a registration call.
_AUDITED_HANDLERS = {
    "15BAE46B": ("_cellGcmInitBody", "hle_cellGcmInitBody"),
    "24A1EA07": ("sys_ppu_thread_create", "hle_ppu_thread_create"),
    "350D454E": ("sys_ppu_thread_get_id", "sys_ppu_thread_get_id"),
    "744680A2": ("sys_initialize_tls", "sys_initialize_tls"),
    "8461E528": ("sys_time_get_system_time", "sys_time_get_system_time"),
    "AFF080A4": ("sys_ppu_thread_exit", "hle_ppu_thread_exit"),
}

_REGISTRATION_FUNCTION = re.compile(
    r'extern\s+"C"\s+void\s+ppu_sysprx_register\s*\(\s*void\s*\)\s*\{'
)
_CALL_START = re.compile(r"\bps3_hle_register_ctx\s*\(")
_REGISTRATION = re.compile(
    r'\bps3_hle_register_ctx\s*\(\s*'
    r'(?:ps3_compute_nid\s*\(\s*"(?P<hashed_name>[A-Za-z_][A-Za-z0-9_]*)"\s*\)'
    r'|0x(?P<literal_nid>[0-9A-Fa-f]{8})u)\s*,\s*'
    r'"(?P<registered_name>[A-Za-z_][A-Za-z0-9_]*)"\s*,\s*'
    r'(?P<handler>[A-Za-z_][A-Za-z0-9_]*)\s*\)',
    re.S,
)


def _without_c_comments(source: str) -> str:
    """Remove C/C++ comments while preserving literals and line boundaries."""
    output: list[str] = []
    index = 0
    state = "code"
    while index < len(source):
        char = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if state == "code":
            if char == '"':
                state = "string"
                output.append(char)
                index += 1
            elif char == "'":
                state = "character"
                output.append(char)
                index += 1
            elif char == "/" and following == "/":
                state = "line-comment"
                output.extend("  ")
                index += 2
            elif char == "/" and following == "*":
                state = "block-comment"
                output.extend("  ")
                index += 2
            else:
                output.append(char)
                index += 1
        elif state in {"string", "character"}:
            output.append(char)
            if char == "\\" and index + 1 < len(source):
                output.append(source[index + 1])
                index += 2
            else:
                if (state == "string" and char == '"') or (state == "character" and char == "'"):
                    state = "code"
                index += 1
        elif state == "line-comment":
            if char == "\n":
                output.append(char)
                state = "code"
            else:
                output.append(" ")
            index += 1
        else:  # block-comment
            if char == "*" and following == "/":
                output.extend("  ")
                index += 2
                state = "code"
            else:
                output.append("\n" if char == "\n" else " ")
                index += 1
    return "".join(output)


def _empty_inventory(errors: list[str], source_registration_count: int = 0) -> RuntimeHleInventory:
    return RuntimeHleInventory(frozenset(), source_registration_count, False, tuple(errors))


def scan_sysprx_runtime_hle(ps3recomp_root: Path) -> RuntimeHleInventory:
    """Return only audited, boot-wired context-handler NIDs from ps3_sysprx.

    The whole direct registration list in ``ppu_sysprx_register`` must parse,
    each allowed handler must match its name/NID/implementation, the template
    must call the registration function, and CMake must compile the source.
    Any drift or incomplete evidence fails closed and contributes no NIDs.
    """
    source_path = ps3recomp_root / "runtime" / "ppu" / "ppu_sysprx.cpp"
    main_path = ps3recomp_root / "templates" / "project" / "main.cpp"
    cmake_path = ps3recomp_root / "templates" / "project" / "CMakeLists.txt"
    try:
        raw_source = source_path.read_text(encoding="utf-8")
        raw_main = main_path.read_text(encoding="utf-8")
        raw_cmake = cmake_path.read_text(encoding="utf-8")
    except OSError:
        return _empty_inventory(["pinned ps3recomp runtime HLE source inventory is unavailable"])

    source = _without_c_comments(raw_source)
    main = _without_c_comments(raw_main)
    cmake = raw_cmake
    errors: list[str] = []

    definitions = list(_REGISTRATION_FUNCTION.finditer(source))
    if len(definitions) != 1:
        return _empty_inventory(["ppu_sysprx_register definition is missing or ambiguous"])
    definition = definitions[0]
    body = source[definition.end():]
    if not body.rstrip().endswith("}"):
        return _empty_inventory(["ppu_sysprx_register body is not safely bounded"])

    call_count = len(_CALL_START.findall(body))
    registrations = list(_REGISTRATION.finditer(body))
    if call_count == 0 or call_count != len(registrations):
        return _empty_inventory(
            ["ppu_sysprx_register contains an unparsed context-handler registration"],
            call_count,
        )

    if len(re.findall(r"\bppu_sysprx_register\s*\(\s*\)\s*;", main)) != 1:
        errors.append("template project does not call ppu_sysprx_register exactly once")
    if cmake.count("runtime/ppu/ppu_sysprx.cpp") != 1:
        errors.append("template project does not compile ppu_sysprx.cpp exactly once")

    parsed: list[_Registration] = []
    definitions_before_registry = source[:definition.start()]
    for match in registrations:
        hashed_name = match.group("hashed_name")
        registered_name = match.group("registered_name")
        handler = match.group("handler")
        if hashed_name is not None:
            if hashed_name != registered_name:
                errors.append("runtime HLE registration name differs from its hashed symbol")
                continue
            nid = compute_ps3_nid(hashed_name)
        else:
            nid = match.group("literal_nid").upper()

        if not re.search(
                rf"\b{re.escape(handler)}\s*\([^;{{}}]*\)\s*\{{",
                definitions_before_registry):
            errors.append("runtime HLE registration target has no local function definition")
            continue
        parsed.append(_Registration(nid=nid, name=registered_name, handler=handler))

    if len(parsed) != call_count:
        errors.append("runtime context-handler registration inventory is incomplete")

    allowlist_errors: list[str] = []
    for nid, (expected_name, expected_handler) in _AUDITED_HANDLERS.items():
        matches = [item for item in parsed if item.nid == nid]
        if len(matches) != 1:
            allowlist_errors.append("an audited runtime HLE registration is missing or duplicated")
            continue
        item = matches[0]
        if item.name != expected_name or item.handler != expected_handler:
            allowlist_errors.append("an audited runtime HLE registration changed its name or handler")
        if compute_ps3_nid(expected_name) != nid:
            allowlist_errors.append("an audited runtime HLE registration has an inconsistent NID")
        if item.handler == "crt_ok":
            allowlist_errors.append("a generic success placeholder cannot satisfy an audited HLE import")
    errors.extend(allowlist_errors)

    if errors:
        return _empty_inventory(errors, call_count)
    return RuntimeHleInventory(
        nids=frozenset(_AUDITED_HANDLERS),
        source_registration_count=call_count,
        complete=True,
        errors=(),
    )
