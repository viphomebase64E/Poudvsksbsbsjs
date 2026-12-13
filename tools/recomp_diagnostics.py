"""Safe, compact diagnostic summaries for GitHub Actions annotations."""
from __future__ import annotations

import re

_GROUP_PATTERN = re.compile(r"op[0-9A-F]{2}(?:_(?:vx|xo|sub|ds)[0-9A-F]{1,3})?")
_MNEMONIC_PATTERN = re.compile(r"[A-Za-z0-9_.+-]{1,32}")
_HLE_LIBRARY_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}")
_HLE_SYMBOL_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_HLE_NID_PATTERN = re.compile(r"[0-9A-Fa-f]{8}")
_MAX_ANNOTATION_CHARS = 3500
_MAX_DETAILED_FAMILIES = 32


def _count(value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return str(value)
    return "unknown"


def _mnemonic_summary(value: object) -> str:
    if not isinstance(value, dict):
        return "none"
    pairs = [
        (mnemonic, count)
        for mnemonic, count in value.items()
        if isinstance(mnemonic, str)
        and _MNEMONIC_PATTERN.fullmatch(mnemonic)
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count > 0
    ]
    pairs.sort(key=lambda item: (-item[1], item[0]))
    if not pairs:
        return "none"
    return ",".join(f"{mnemonic}:{count}" for mnemonic, count in pairs[:6])


def _chunk_messages(label: str, category: str, items: list[str], separator: str) -> list[str]:
    if not items:
        return []

    # Reserve space for the longest expected chunk index, so the final message
    # remains below the Actions annotation limit after the index is added.
    prefix = f"{label}; {category} 999/999: "
    chunks: list[list[str]] = []
    current: list[str] = []
    for item in items:
        candidate = prefix + separator.join([*current, item])
        if current and len(candidate) > _MAX_ANNOTATION_CHARS:
            chunks.append(current)
            current = [item]
        else:
            current.append(item)
    if current:
        chunks.append(current)

    total = len(chunks)
    return [
        f"{label}; {category} {index}/{total}: " + separator.join(chunk)
        for index, chunk in enumerate(chunks, start=1)
    ]


def format_unresolved_dependency_summaries(edges: object) -> list[str]:
    """Format unresolved library/NID pairs with optional name candidates.

    Candidate names are hints only; this annotation deliberately does not imply
    that an HLE implementation exists or is behaviorally correct. It includes
    no function addresses, instruction words, or generated source.
    """
    if not isinstance(edges, list):
        return []
    pairs = set()
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("status") != "unresolved":
            continue
        library = edge.get("library")
        nid = edge.get("nid")
        if (not isinstance(library, str) or not _HLE_LIBRARY_PATTERN.fullmatch(library)
                or not isinstance(nid, str) or not _HLE_NID_PATTERN.fullmatch(nid)):
            continue
        symbol = edge.get("symbol_candidate")
        rendered = f"{library}:{nid.upper()}"
        if isinstance(symbol, str) and _HLE_SYMBOL_PATTERN.fullmatch(symbol):
            rendered += f"={symbol}"
        pairs.add(rendered)
    items = sorted(pairs)
    return _chunk_messages(
        "unresolved PPU dependencies", "library:NID=symbol-candidate", items, ",")


def format_opcode_family_detail_summaries(module: object, label: object) -> list[str]:
    """Summarize all validated opcode groups in bounded, safe annotations.

    The 32 largest groups retain full aggregate details. Remaining groups are
    listed compactly as family/count pairs so their TODO counts are accounted
    for without overflowing GitHub's 4096-character annotation limit. No raw
    instruction words, addresses, or generated source are included.
    """
    if not isinstance(module, dict):
        return []
    groups = module.get("unsupported_instruction_opcode_groups", {})
    details = module.get("unsupported_instruction_opcode_group_details", {})
    if not isinstance(groups, dict) or not isinstance(details, dict):
        return []

    pairs = [
        (name, count)
        for name, count in groups.items()
        if isinstance(name, str)
        and _GROUP_PATTERN.fullmatch(name)
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count > 0
    ]
    pairs.sort(key=lambda item: (-item[1], item[0]))

    safe_label = re.sub(r"[^A-Za-z0-9_.-]", "?", str(label))[:64] or "module"
    decoder_available = (
        isinstance(module.get("unsupported_instruction_reference_decoder"), str)
        and bool(module["unsupported_instruction_reference_decoder"])
    )

    top_pairs = pairs[:_MAX_DETAILED_FAMILIES]
    other_pairs = pairs[_MAX_DETAILED_FAMILIES:]
    grouped_todo = sum(count for _, count in pairs)
    top_todo = sum(count for _, count in top_pairs)
    other_todo = grouped_todo - top_todo
    module_todo = module.get("unsupported_instruction_count")
    module_todo_valid = (
        isinstance(module_todo, int)
        and not isinstance(module_todo, bool)
        and module_todo >= 0
    )
    ungrouped_todo = max(0, module_todo - grouped_todo) if module_todo_valid else "unknown"
    excess_todo = max(0, grouped_todo - module_todo) if module_todo_valid else "unknown"
    unlisted_group_entries = len(groups) - len(pairs)
    coverage = (
        f"{safe_label}; family-coverage groups={len(pairs)}; "
        f"grouped-TODO={grouped_todo}; module-TODO={_count(module_todo)}; "
        f"top-{_MAX_DETAILED_FAMILIES}-TODO={top_todo}; "
        f"other-groups={len(other_pairs)}; other-TODO={other_todo}; "
        f"ungrouped-TODO={ungrouped_todo}; grouped-excess={excess_todo}; "
        f"unlisted-group-entries={unlisted_group_entries}"
    )

    rendered_details = []
    for group, todo_count in top_pairs:
        detail = details.get(group)
        if not isinstance(detail, dict):
            detail = {}
        if decoder_available:
            reference = (
                f"{_count(detail.get('reference_decoded_count'))} recognized/"
                f"{_count(detail.get('reference_unrecognized_count'))} unrecognized"
            )
        else:
            reference = "unavailable"
        tops = detail.get("top_encodings")
        top_render = ""
        if isinstance(tops, list) and tops:
            parts = []
            for item in tops[:6]:
                if isinstance(item, dict):
                    parts.append(
                        f"{item.get('isa_name') or 'unnamed'}:{_count(item.get('count'))}")
            if parts:
                top_render = f";top-names={','.join(parts)}"
        rendered_details.append(
            f"{group}(TODO={todo_count};"
            f"distinct={_count(detail.get('distinct_encoding_count'))};"
            f"zero={_count(detail.get('zero_encoding_count'))};"
            f"max-repeat={_count(detail.get('max_encoding_repeat_count'))};"
            f"reference={reference};"
            "generic-QEMU-ATTN-exact-pattern="
            f"{_count(detail.get('generic_qemu_attn_exact_pattern_match_count'))};"
            f"mnemonics={_mnemonic_summary(detail.get('reference_decoded_mnemonics'))}"
            f"{top_render})"
        )

    messages = [coverage]
    messages.extend(
        _chunk_messages(safe_label, "family-details", rendered_details, " | ")
    )
    compact_other = [f"{group}:{count}" for group, count in other_pairs]
    messages.extend(
        _chunk_messages(safe_label, "other-family-TODO", compact_other, ",")
    )
    return messages
