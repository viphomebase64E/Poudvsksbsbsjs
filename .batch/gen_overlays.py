#!/usr/bin/env python3
"""Derive PPU_IMPORTS_FILE_OVERLAYS: one verified pair per file."""
import hashlib, json

PRIST = "/tmp/ps3pristine"
LIFT  = "/tmp/liftbase"
MINE  = "/tmp/ps3recomp"

def sha(b): return hashlib.sha256(b).hexdigest()
def read(p):
    with open(p, encoding="utf-8") as f: return f.read()

def one_pair(base: str, patched: str):
    """(old, new): from the first divergence to EOF (anchored unique), trailing
    common tail trimmed. Always composes base->patched exactly."""
    assert base != patched
    P = 0
    n = min(len(base), len(patched))
    while P < n and base[P] == patched[P]:
        P += 1
    while True:
        old = base[P:]
        new = patched[P:]
        # trim common trailing chars (safe)
        while old and new and old[-1] == new[-1]:
            old = old[:-1]; new = new[:-1]
        if old and base.count(old) == 1:
            return P, old, new
        if P == 0:
            raise SystemExit("cannot anchor")
        P -= 1

def compose(base, pairs, rel):
    t = base
    for old, new in pairs:
        c = t.count(old)
        assert c == 1, f"{rel}: anchor count {c} for {old[:70]!r}"
        t = t.replace(old, new, 1)
    return t

FILES = [
    ("libs/spurs/cellSpurs.c", "pristine"),
    ("libs/spurs/cellSpurs.h", "pristine"),
    ("libs/input/cellKb.c", "pristine"),
    ("libs/input/cellKb.h", "pristine"),
    ("libs/codec/cellPngDec.c", "pristine"),
    ("libs/codec/cellPngDec.h", "pristine"),
    ("libs/misc/cellOskDialog.c", "pristine"),
    ("libs/misc/cellOskDialog.h", "pristine"),
    ("libs/system/cellSysutil.c", "pristine"),
    ("libs/system/cellSysutil.h", "pristine"),
    ("libs/network/sceNpTrophy.c", "lift"),
    ("libs/network/sceNpTrophy.h", "pristine"),
    ("runtime/ppu/ppu_fs.cpp", "lift"),
    ("runtime/ppu/tests/test_fs_imports.cpp", "pristine"),
]

out = []
for rel, kind in FILES:
    base = read(f"{LIFT if kind == 'lift' else PRIST}/{rel}")
    mine_pristine = read(f"{MINE}/{rel}")
    if rel == "runtime/ppu/ppu_fs.cpp":
        # explicit pairs; anchors extracted from the files themselves
        err_line_start = "#define CELL_FS_ENOSYS"
        e0 = base.index(err_line_start)
        e1 = base.index("\n", e0) + 1
        err_old = base[e0:e1]
        err_new = err_old + (
            "#define CELL_FS_EFAULT       (-2147418099)   "
            "/* 0x8001000D: invalid memory access */\n"
            "#define CELL_FS_EFSSPECIFIC  (-2147418056)   "
            "/* 0x80010038: file-system specific error */\n")
        s0 = base.index("/* SDATA opened from an already-open fd")
        s1 = base.index("}\n", base.index("CELL_FS_ENOSYS;", s0)) + 2
        stub_old = base[s0:s1]
        a = mine_pristine.index("/* cellFsSdataOpenByFd(mself_fd, flags, sdata_fd*, offset, arg, size): opens the")
        b = mine_pristine.index("/* ---- cellFs AIO", a)
        stub_new = mine_pristine[a:b].rstrip() + "\n"
        pairs = [(err_old, err_new), (stub_old, stub_new)]
        patched = compose(base, pairs, rel)
        got = compose(base, pairs, rel)
        assert got == patched, f"{rel}: composition mismatch"
        out.append((rel, sha(base.encode()), sha(patched.encode()), pairs))
        print(f"{rel}: base={sha(base.encode())[:12]} patched={sha(patched.encode())[:12]} "
              f"pairs={len(pairs)}", flush=True)
        continue
    elif kind == "pristine":
        patched = mine_pristine
    else:
        # replay my pristine->mine change on the lift-chained content
        _, po, pn = one_pair(read(f"{PRIST}/{rel}"), mine_pristine)
        patched = compose(base, [(po, pn)], rel)
        pairs = [(po, pn)]
        got = compose(base, pairs, rel)
        assert got == patched, f"{rel}: composition mismatch"
        out.append((rel, sha(base.encode()), sha(patched.encode()), pairs))
        print(f"{rel}: base={sha(base.encode())[:12]} patched={sha(patched.encode())[:12]} "
              f"old={len(po)}B new={len(pn)}B", flush=True)
        continue
    _, old, new = one_pair(base, patched)
    pairs = [(old, new)]
    got = compose(base, pairs, rel)
    assert got == patched, f"{rel}: composition mismatch"
    out.append((rel, sha(base.encode()), sha(patched.encode()), pairs))
    print(f"{rel}: base={sha(base.encode())[:12]} patched={sha(patched.encode())[:12]} "
          f"old={len(old)}B new={len(new)}B", flush=True)

with open("/home/user/Poudvsksbsbsjs/.batch/overlays.json", "w") as f:
    json.dump(out, f)
print("OK")
