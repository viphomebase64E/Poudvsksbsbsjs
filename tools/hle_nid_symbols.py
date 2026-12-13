"""Validated symbol-name candidates for unresolved PS3 HLE imports.

Names are diagnostic hints only: they never make an import resolved and do not
claim that a matching HLE implementation exists or has correct behavior.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

# Matches RPCS3's ppu_generate_id and the pinned ps3recomp nid_database.py.
_NID_SUFFIX = bytes.fromhex("6759659904250490566427499489741A")
_LIBRARY = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}")
_NID = re.compile(r"[0-9A-F]{8}")
_SYMBOL = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


def compute_ps3_nid(symbol: str) -> str:
    """Compute the 32-bit PS3 NID using the documented RPCS3 byte order."""
    digest = hashlib.sha1(symbol.encode("utf-8") + _NID_SUFFIX).digest()
    return f"{int.from_bytes(digest[:4], 'little'):08X}"


def load_hle_symbol_candidates(path: Path | None = None) -> dict[tuple[str, str], dict[str, str]]:
    """Load, validate and index curated symbol candidates by (library, NID).

    A malformed, duplicate, or hash-inconsistent entry raises ValueError so
    diagnostic output cannot silently present an incorrect name as a match.
    """
    if path is None:
        path = Path(__file__).with_name("hle_nid_symbols.json")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid HLE symbol candidate database: {exc}") from exc
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise ValueError("unsupported HLE symbol candidate database schema")
    sources = document.get("sources")
    rows = document.get("symbols")
    if not isinstance(sources, dict) or not isinstance(rows, list):
        raise ValueError("HLE symbol candidate database is missing sources or symbols")

    indexed: dict[tuple[str, str], dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("HLE symbol candidate record must be an object")
        library = row.get("library")
        nid = row.get("nid")
        symbol = row.get("symbol")
        source = row.get("source")
        source_path = row.get("path")
        if (not isinstance(library, str) or not _LIBRARY.fullmatch(library)
                or not isinstance(nid, str) or not _NID.fullmatch(nid)
                or not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol)
                or not isinstance(source, str) or source not in sources
                or not isinstance(source_path, str) or not source_path
                or source_path.startswith("/") or ".." in Path(source_path).parts):
            raise ValueError("invalid field in HLE symbol candidate record")
        if compute_ps3_nid(symbol) != nid:
            raise ValueError(f"NID hash mismatch for symbol candidate {library}:{nid}")
        key = (library.casefold(), nid)
        if key in indexed:
            raise ValueError(f"duplicate HLE symbol candidate for {library}:{nid}")
        indexed[key] = {"symbol": symbol, "source": source, "path": source_path}
    return indexed
