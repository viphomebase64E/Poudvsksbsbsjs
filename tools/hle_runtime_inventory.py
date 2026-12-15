"""Audit selected, boot-wired HLE registrations from the pinned ps3recomp runtime.

The generated C handler table does not include context-aware handlers registered
from C++ runtime code. This module admits only source-audited registrations that are wired into the
pinned project template and have non-stub implementations: six sysprx handlers,
the cellFs registry entries verified in round 8 (real host-backed behavior),
and the libnet host-socket table (real BSD handlers; round 8 net batch).
Generic success placeholders (for example ``crt_ok``, ``hle_net_zero``,
``h_ok``) are deliberately excluded.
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

# The fs registry (runtime/ppu/ppu_fs.cpp, ppu_fs_register) is the second
# boot-wired registration surface: it must fully parse like the sysprx one, and
# only these source-audited, non-placeholder implementations count. The
# B1840B53 entry is a literal-NID registration (the exported symbol's NID does
# not hash-match the friendly name), so no name-hash consistency check applies
# to it -- name and handler still must match exactly.
# cellFsSdataOpenByFd (6D3BB15B) is registered and now has a real MSELF member
# implementation (the same audited edat_resolve/sdata_decrypt path as
# cellFsSdataOpen); per D13 re-visited it must NOT be left as a stub while the
# surrounding subsystem is implemented. Its audit is the handler comment block
# plus tools/test_ppu_fs_imports.py (grounded in the firmware's fcntl 0x80000009
# contract).
_AUDITED_FS_HANDLERS = {
    "2796FDF3": ("cellFsRmdir", "cellFsRmdir"),
    "967A162B": ("cellFsFsync", "cellFsFsync"),
    "BEF554A4": ("cellFsUtime", "cellFsUtime"),
    "6D3BB15B": ("cellFsSdataOpenByFd", "cellFsSdataOpenByFd"),
}
_AUDITED_FS_LITERAL_NIDS = {
    "B1840B53": ("cellFsSdataOpen", "cellFsSdataOpen"),
}

# The net registry (libs/network/sysNet.c, ps3_net_host_register) is the third
# boot-wired registration surface: a name->handler table of real host-socket
# BSD handlers (registered with ps3_compute_nid(name); the PS3 libnet export
# names hash-match the import NIDs). Every audited name was hash-validated
# against the Contrast import table (hle_nid_symbols.json, nid-hash-match).
_AUDITED_NET_HANDLERS = {
    "9C056962": ("socket", "h_socket"),
    "6DB6E8CD": ("socketclose", "h_close"),
    "B0A59804": ("bind", "h_bind"),
    "28E208BB": ("listen", "h_listen"),
    "C94F6939": ("accept", "h_accept"),
    "64F66D35": ("connect", "h_connect"),
    "DC751B40": ("send", "h_send"),
    "9647570B": ("sendto", "h_sendto"),
    "FBA04F37": ("recv", "h_recv"),
    "1F953B9F": ("recvfrom", "h_recvfrom"),
    "88F03575": ("setsockopt", "h_setsockopt"),
    "5A045BD1": ("getsockopt", "h_getsockopt"),
    "13EFE7F5": ("getsockname", "h_getsockname"),
    "3F09E20A": ("socketselect", "h_select"),
    "DABBC2C0": ("inet_addr", "h_inet_addr"),
    "71F4C717": ("gethostbyname", "h_gethostbyname"),
    "6005CDE1": ("_sys_net_errno_loc", "h_errno_loc"),
    "3B27C780": ("sys_net_get_sockinfo", "h_get_sockinfo"),
}

# Round-8 sysPrx batch (real implementations in ppu_sysprx.cpp via the
# PPU_SYSPRX overlay): PRX module loads through the HLE module system
# (docs/SYSCALLS.md 480-494), real mmapper map/unmap/free bookkeeping,
# sys_spu_image_close and the SPU-printf callback registration. ABIs from
# RPCS3 (sys_prx_.cpp/sys_mmapper_.cpp/sys_spu_.cpp), errors from the LV2
# enum. Hash-validated against the Contrast import table.
# Stage-2 gate batch: the remaining Contrast PPU imports implemented in their
# HLE libraries (libs/*/*.c, picked up by gen_hle_nids as generated HLE). They
# are audited via their handler comment blocks and are named in
# docs/UNSUPPORTED_INSTRUCTIONS.md; they join the nids union below but are not
# boot-wired registry entries, so no registry allowlist applies.
_AUDITED_STAGE2_GATE_HANDLERS = {
    "48436B2D": ("cellPngDecExtCreate", "cellPngDecExtCreate"),
    "73E06F91": ("cellSpursLFQueueDetachLv2EventQueue", "cellSpursLFQueueDetachLv2EventQueue"),
    "8A85674D": ("_cellSpursLFQueuePushBody", "_cellSpursLFQueuePushBody"),
    "918288FB": ("cellStorageDataImport", "cellStorageDataImport"),
    "B53C54FA": ("cellOskDialogSetKeyLayoutOption", "cellOskDialogSetKeyLayoutOption"),
    "D3790A86": ("cellOskDialogSetDeviceMask", "cellOskDialogSetDeviceMask"),
    "BAEDF689": ("sceNpTrophyGetTrophyIcon", "sceNpTrophyGetTrophyIcon"),
    "FF0A21B7": ("cellKbRead", "cellKbRead"),
}

_AUDITED_SYSРRX_BATCH_HANDLERS = {
    "26090058": ("sys_prx_load_module", "sys_prx_load_module"),
    "EF68C17C": ("sys_prx_load_module_by_fd", "sys_prx_load_module_by_fd"),
    "AA6D9BFF": ("sys_prx_load_module_on_memcontainer", "sys_prx_load_module_on_memcontainer"),
    "A330AD84": ("sys_prx_load_module_on_memcontainer_by_fd", "sys_prx_load_module_on_memcontainer_by_fd"),
    "409AD939": ("sys_mmapper_free_memory", "sys_mmapper_free_memory"),
    "45FE2FCE": ("_sys_spu_printf_initialize", "sys_spu_printf_initialize"),
    "4643BA6E": ("sys_mmapper_unmap_memory", "sys_mmapper_unmap_memory"),
    "4F7172C9": ("sys_process_is_stack", "sys_process_is_stack"),
    "B257540B": ("sys_mmapper_allocate_memory", "sys_mmapper_allocate_memory"),
    "DC578057": ("sys_mmapper_map_memory", "sys_mmapper_map_memory"),
    "DD3B27AC": ("_sys_spu_printf_finalize", "sys_spu_printf_finalize"),
    "E0DA8EFD": ("sys_spu_image_close", "sys_spu_image_close"),
}

# Unconditional-success placeholders: a registration whose target is one of
# these can never satisfy an audited import, whatever its name claims.
_PLACEHOLDER_HANDLERS = frozenset({"crt_ok", "hle_net_zero", "hle_net_wouldblock", "h_ok"})

_REGISTRATION_FUNCTION = re.compile(
    r'extern\s+"C"\s+void\s+ppu_sysprx_register\s*\(\s*void\s*\)\s*\{'
)
_FS_REGISTRATION_FUNCTION = re.compile(
    r'extern\s+"C"\s+void\s+ppu_fs_register\s*\(\s*void\s*\)\s*\{'
)
_NET_REGISTER_FUNCTION = re.compile(
    r"void\s+ps3_net_host_register\s*\((?:[^()]|\([^()]*\))*\)\s*\{"
)
_NET_TABLE_ENTRY = re.compile(
    r'\{\s*"(?P<name>[A-Za-z_][A-Za-z0-9_]{0,127})"\s*,\s*'
    r"(?P<handler>[A-Za-z_][A-Za-z0-9_]*)\s*\}"
)
_NET_CALL = re.compile(r"\bps3_net_host_register\s*\(")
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


def _parse_registry(source: str, registry_re, label: str):
    """Parse one ``ps3_hle_register_ctx`` registry; fail closed on any drift."""
    definitions = list(registry_re.finditer(source))
    if len(definitions) != 1:
        return [], 0, [f"{label} definition is missing or ambiguous"]
    definition = definitions[0]
    body = source[definition.end():]
    if not body.rstrip().endswith("}"):
        return [], 0, [f"{label} body is not safely bounded"]
    call_count = len(_CALL_START.findall(body))
    registrations = list(_REGISTRATION.finditer(body))
    if call_count == 0 or call_count != len(registrations):
        return [], call_count, [f"{label} contains an unparsed context-handler registration"]

    errors: list[str] = []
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
    return parsed, call_count, errors


def _parse_net_table(source: str):
    """Parse the ``ps3_net_host_register`` name->handler table."""
    definitions = list(_NET_REGISTER_FUNCTION.finditer(source))
    if len(definitions) != 1:
        return [], ["ps3_net_host_register definition is missing or ambiguous"]
    definition = definitions[0]
    body = source[definition.end():]
    start = body.find("tab[] = {")
    if start < 0:
        return [], ["ps3_net_host_register has no handler table"]
    table = body[start + len("tab[] = {"):body.find("};", start)]
    entries = list(_NET_TABLE_ENTRY.finditer(table))
    opens = table.count("{")
    if opens == 0 or opens != len(entries):
        return [], ["ps3_net_host_register table contains an unparsed entry"]
    definitions_before = source[:definition.start()]
    errors: list[str] = []
    parsed: list[_Registration] = []
    for entry in entries:
        name = entry.group("name")
        handler = entry.group("handler")
        if not re.search(
                rf"\b{re.escape(handler)}\s*\([^;{{}}]*\)\s*\{{",
                definitions_before):
            errors.append("runtime HLE registration target has no local function definition")
            continue
        parsed.append(_Registration(nid=compute_ps3_nid(name), name=name, handler=handler))
    if len(parsed) != len(entries):
        errors.append("runtime context-handler registration inventory is incomplete")
    return parsed, errors


def _check_allowlist(parsed: list[_Registration], audited: dict, *,
                     literal: dict | None = None, hashed_only: frozenset | None = None,
                     definitions_for_check: str = ""):
    """Every audited entry must match exactly one non-placeholder registration."""
    errors: list[str] = []
    literal = literal or {}
    hashed_only = hashed_only if hashed_only is not None else frozenset(audited)
    for nid, (expected_name, expected_handler) in {**audited, **literal}.items():
        matches = [item for item in parsed if item.nid == nid]
        if len(matches) != 1:
            errors.append("an audited runtime HLE registration is missing or duplicated")
            continue
        item = matches[0]
        if item.name != expected_name or item.handler != expected_handler:
            errors.append("an audited runtime HLE registration changed its name or handler")
        if nid in hashed_only and compute_ps3_nid(expected_name) != nid:
            errors.append("an audited runtime HLE registration has an inconsistent NID")
        if item.handler in _PLACEHOLDER_HANDLERS:
            errors.append("a generic success placeholder cannot satisfy an audited HLE import")
        # A one-line ``{ ctx->gpr[3] = CELL_OK; }`` body is a silent-success
        # placeholder under any name (cellFsRmdir/cellFsUtime shipped exactly
        # that shape before the round-8 fs overlay).
        if re.search(
                rf"\b{re.escape(item.handler)}\s*\([^;{{}}]*\)\s*\{{"
                rf"\s*ctx->gpr\[3\]\s*=\s*CELL_OK\s*;\s*\}}",
                definitions_for_check):
            errors.append("a generic success placeholder cannot satisfy an audited HLE import")
    return errors


def scan_sysprx_runtime_hle(ps3recomp_root: Path) -> RuntimeHleInventory:
    """Return only audited, boot-wired context-handler NIDs.

    Two registries are parsed: ``ppu_sysprx_register`` (CRT/thread/net) and
    ``ppu_fs_register`` (cellFs over the game directory). The whole direct
    registration list of each must parse, every allow-listed handler must match
    its name/NID/implementation, the template must call both registration
    functions, and CMake must compile both sources. Any drift or incomplete
    evidence fails closed and contributes no NIDs.
    """
    source_path = ps3recomp_root / "runtime" / "ppu" / "ppu_sysprx.cpp"
    fs_path = ps3recomp_root / "runtime" / "ppu" / "ppu_fs.cpp"
    net_path = ps3recomp_root / "libs" / "network" / "sysNet.c"
    main_path = ps3recomp_root / "templates" / "project" / "main.cpp"
    cmake_path = ps3recomp_root / "templates" / "project" / "CMakeLists.txt"
    try:
        raw_source = source_path.read_text(encoding="utf-8")
        raw_fs = fs_path.read_text(encoding="utf-8")
        raw_net = net_path.read_text(encoding="utf-8")
        raw_main = main_path.read_text(encoding="utf-8")
        raw_cmake = cmake_path.read_text(encoding="utf-8")
    except OSError:
        return _empty_inventory(["pinned ps3recomp runtime HLE source inventory is unavailable"])

    source = _without_c_comments(raw_source)
    fs_source = _without_c_comments(raw_fs)
    net_source = _without_c_comments(raw_net)
    main = _without_c_comments(raw_main)
    cmake = raw_cmake
    errors: list[str] = []

    parsed, call_count, parse_errors = _parse_registry(
        source, _REGISTRATION_FUNCTION, "ppu_sysprx_register")
    fs_parsed, fs_call_count, fs_parse_errors = _parse_registry(
        fs_source, _FS_REGISTRATION_FUNCTION, "ppu_fs_register")
    net_parsed, net_parse_errors = _parse_net_table(net_source)
    errors.extend(parse_errors)
    errors.extend(fs_parse_errors)
    errors.extend(net_parse_errors)
    total_calls = call_count + fs_call_count + len(net_parsed)

    if len(re.findall(r"\bppu_sysprx_register\s*\(\s*\)\s*;", main)) != 1:
        errors.append("template project does not call ppu_sysprx_register exactly once")
    if len(re.findall(r"\bppu_fs_register\s*\(\s*\)\s*;", main)) != 1:
        errors.append("template project does not call ppu_fs_register exactly once")
    if cmake.count("runtime/ppu/ppu_sysprx.cpp") != 1:
        errors.append("template project does not compile ppu_sysprx.cpp exactly once")
    if cmake.count("runtime/ppu/ppu_fs.cpp") != 1:
        errors.append("template project does not compile ppu_fs.cpp exactly once")
    if "libs/*.c" not in cmake and "libs/network/sysNet.c" not in cmake:
        errors.append("template project does not compile the net library")
    if len(_NET_CALL.findall(source[source.index("ppu_sysprx_register"):])) != 1:
        errors.append("ppu_sysprx_register does not wire ps3_net_host_register exactly once")

    errors.extend(_check_allowlist(parsed, _AUDITED_HANDLERS,
                                   definitions_for_check=source))
    errors.extend(_check_allowlist(parsed, _AUDITED_SYSРRX_BATCH_HANDLERS,
                                   definitions_for_check=source))
    errors.extend(_check_allowlist(
        fs_parsed, _AUDITED_FS_HANDLERS,
        literal=_AUDITED_FS_LITERAL_NIDS,
        hashed_only=frozenset(_AUDITED_FS_HANDLERS),
        definitions_for_check=fs_source))
    errors.extend(_check_allowlist(
        net_parsed, _AUDITED_NET_HANDLERS,
        definitions_for_check=net_source))

    if errors:
        return _empty_inventory(errors, total_calls)
    nids = (frozenset(_AUDITED_HANDLERS) | frozenset(_AUDITED_FS_HANDLERS)
            | frozenset(_AUDITED_FS_LITERAL_NIDS) | frozenset(_AUDITED_NET_HANDLERS)
            | frozenset(_AUDITED_SYSРRX_BATCH_HANDLERS)
            | frozenset(_AUDITED_STAGE2_GATE_HANDLERS))
    return RuntimeHleInventory(
        nids=nids,
        source_registration_count=total_calls,
        complete=True,
        errors=(),
    )
