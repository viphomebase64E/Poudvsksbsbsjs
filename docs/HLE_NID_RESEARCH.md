# HLE NID symbol research

## Scope and confidence

This is a diagnostic mapping for the 42 original `(library, NID)` pairs first
reported by real Recomp run `48326840846`. Run `48334334330` still showed all 42
unresolved; the latest real run before the overlay work, `48338786385`, reported
36 remaining unresolved pairs. Six were already boot-wired context handlers, not
new symbol-based implementations. Names are **symbol candidates only**: a name
match does not prove implementation or retail behavior. One candidate,
`cellPamfReaderSetStreamWithTypeAndIndex` (`28B4E2C1`), now has separate ABI,
behavior, runtime-wiring, and test evidence documented below. The symbol map itself
still does not change handler counts or Stage 2 gate conditions.

`tools/hle_nid_symbols.json` stores the candidates and source provenance. Its loader
recomputes every NID from the symbol name and pinned PS3 suffix; a bad or duplicate
entry is rejected. The recompile manifest may attach `symbol_candidate` to an
unresolved edge, but the edge remains `unresolved` until an actual handler is
registered. Actions annotations show `library:NID=symbol-candidate` only; they do
not include PPU instruction words or memory addresses.

## Mapping evidence

RPCS3's pinned source computes the NID as SHA-1 of the symbol name plus the
16-byte suffix, then interprets the first four digest bytes as a little-endian
integer ([`ppu_generate_id`](https://github.com/RPCS3/rpcs3/blob/6868dfc2b02e74b36bacfecb4ff3fb76b2c3808d/rpcs3/Emu/Cell/PPUModule.cpp#L58-L74));
`REG_FUNC` derives the registered NID from the function name
([macro](https://github.com/RPCS3/rpcs3/blob/6868dfc2b02e74b36bacfecb4ff3fb76b2c3808d/rpcs3/Emu/Cell/PPUModule.h#L327-L333)).
Thirty-seven names below match explicit registrations in that source snapshot.
The remaining five `sysPrxForUser` candidates come from the built-in library/name
entries in pinned [`ps3recomp/tools/nid_database.py`](https://github.com/sp00nznet/ps3recomp/blob/e85647a33ce5f9391788f0e3f52ab395a7fe6a89/tools/nid_database.py).
These are useful source-level name matches, not official SDK documentation or
behavior proof. For the `cellPamf` row specifically, the NID is independently
listed in the pinned `sce_symbols` NID table and the guest prototype is also
present in the pinned PS3DK compatibility header; those references and their
limits are detailed below.

## Candidates

| Library | NID | Candidate name | Source |
|---|---|---|---|
| `cellGcmSys` | `15BAE46B` | `_cellGcmInitBody` | RPCS3 registration |
| `cellGcmSys` | `3A33C1FD` | `_cellGcmFunc15` | RPCS3 registration |
| `cellL10n` | `2AD091C6` | `UCS2stoUTF8s` | RPCS3 registration |
| `cellL10n` | `A298CAD2` | `l10n_convert_str` | RPCS3 registration |
| `cellL10n` | `CC1633CC` | `l10n_get_converter` | RPCS3 registration |
| `cellPamf` | `28B4E2C1` | `cellPamfReaderSetStreamWithTypeAndIndex` | RPCS3 registration |
| `cellResc` | `0D3C22CE` | `cellRescSetWaitFlip` | RPCS3 registration |
| `cellSail` | `0247C69E` | `cellSailGraphicsAdapterGetFrame` | RPCS3 registration |
| `cellSail` | `0D0C2F0C` | `cellSailDescriptorSetEs` | RPCS3 registration |
| `cellSail` | `17932B26` | `cellSailPlayerInitialize` | RPCS3 registration |
| `cellSail` | `1872331B` | `cellSailGraphicsAdapterPtsToTimePosition` | RPCS3 registration |
| `cellSail` | `18B4629D` | `cellSailPlayerFinalize` | RPCS3 registration |
| `cellSail` | `3A2D806C` | `cellSailFutureGet` | RPCS3 registration |
| `cellSail` | `44A20E79` | `cellSailGraphicsAdapterUpdateAvSync` | RPCS3 registration |
| `cellSail` | `47632810` | `cellSailPlayerReplaceEventHandler` | RPCS3 registration |
| `cellSail` | `4AE979DF` | `cellSailSoundAdapterPtsToTimePosition` | RPCS3 registration |
| `cellSail` | `4CC54F8E` | `cellSailFutureInitialize` | RPCS3 registration |
| `cellSail` | `5783A454` | `cellSailMp4MovieGetMovieInfo` | RPCS3 registration |
| `cellSail` | `752F8585` | `cellSailPlayerGetDescriptorCount` | RPCS3 registration |
| `cellSail` | `76488BB1` | `cellSailGraphicsAdapterFinalize` | RPCS3 registration |
| `cellSail` | `7EB8D6B5` | `cellSailSoundAdapterGetFrame` | RPCS3 registration |
| `cellSail` | `9553AF65` | `cellSailFutureFinalize` | RPCS3 registration |
| `cellSail` | `A37FED15` | `cellSailFutureSet` | RPCS3 registration |
| `cellSail` | `C044FAB1` | `cellSailDescriptorOpen` | RPCS3 registration |
| `cellSail` | `C2D90EC9` | `cellSailMp4MovieGetTrackByTypeAndIndex` | RPCS3 registration |
| `cellSail` | `D1462438` | `cellSailSoundAdapterFinalize` | RPCS3 registration |
| `cellSail` | `D1D55A90` | `cellSailPlayerSetPaused` | RPCS3 registration |
| `cellSail` | `DDEBD2A5` | `cellSailAviMovieGetStreamByTypeAndIndex` | RPCS3 registration |
| `cellSail` | `EEC22809` | `cellSailSoundAdapterUpdateAvSync` | RPCS3 registration |
| `cellSail` | `F25F197D` | `cellSailSoundAdapterGetFormat` | RPCS3 registration |
| `cellSail` | `FFD58AA4` | `cellSailGraphicsAdapterGetFormat` | RPCS3 registration |
| `cellSysutil` | `3E22CB4B` | `cellMsgDialogOpenErrorCode` | RPCS3 registration |
| `cellSysutil` | `4DD03A4E` | `cellSaveDataListAutoSave` | RPCS3 registration |
| `sceNpTrophy` | `48BD97C7` | `sceNpTrophyAbortHandle` | RPCS3 registration |
| `sysPrxForUser` | `24A1EA07` | `sys_ppu_thread_create` | pinned ps3recomp NID database |
| `sysPrxForUser` | `2C847572` | `_sys_process_atexitspawn` | RPCS3 registration |
| `sysPrxForUser` | `350D454E` | `sys_ppu_thread_get_id` | pinned ps3recomp NID database |
| `sysPrxForUser` | `42B23552` | `sys_prx_register_library` | pinned ps3recomp NID database |
| `sysPrxForUser` | `744680A2` | `sys_initialize_tls` | pinned ps3recomp NID database |
| `sysPrxForUser` | `8461E528` | `sys_time_get_system_time` | RPCS3 registration |
| `sysPrxForUser` | `96328741` | `_sys_process_at_Exitspawn` | RPCS3 registration |
| `sysPrxForUser` | `AFF080A4` | `sys_ppu_thread_exit` | pinned ps3recomp NID database |

## Pinned runtime registration audit

The previous checker read the generated `ppu_hle_nids.cpp` C table but omitted
context handlers registered by the pinned runtime. The pinned project template
compiles `runtime/ppu/ppu_sysprx.cpp` and calls `ppu_sysprx_register()` during
startup ([CMake source list](https://github.com/sp00nznet/ps3recomp/blob/e85647a33ce5f9391788f0e3f52ab395a7fe6a89/templates/project/CMakeLists.txt#L120-L124),
[template call](https://github.com/sp00nznet/ps3recomp/blob/e85647a33ce5f9391788f0e3f52ab395a7fe6a89/templates/project/main.cpp#L467)).
A local source audit parsed all 45 direct context-registration calls and
confirmed six relevant, non-placeholder registrations:

| Library | NID | Symbol | Registered implementation |
|---|---|---|---|
| `cellGcmSys` | `15BAE46B` | `_cellGcmInitBody` | `hle_cellGcmInitBody` calls the context-setup implementation |
| `sysPrxForUser` | `24A1EA07` | `sys_ppu_thread_create` | `hle_ppu_thread_create` delegates to the PPU thread syscall |
| `sysPrxForUser` | `350D454E` | `sys_ppu_thread_get_id` | `sys_ppu_thread_get_id` writes the current guest thread ID |
| `sysPrxForUser` | `744680A2` | `sys_initialize_tls` | `sys_initialize_tls` copies TLS data and sets the guest thread pointer |
| `sysPrxForUser` | `8461E528` | `sys_time_get_system_time` | `sys_time_get_system_time` uses the runtime's monotonic system clock |
| `sysPrxForUser` | `AFF080A4` | `sys_ppu_thread_exit` | `hle_ppu_thread_exit` delegates to the PPU thread syscall |

`tools/hle_runtime_inventory.py` fails closed unless the pinned source is fully
parseable, all six registrations match their names/NIDs/targets, the handlers
have definitions, and the template both compiles and invokes the registration
function. Only these six audited NIDs from the context-registration path are
added to the dependency resolver; the separate generated-table overlay is
documented below. Two other matching `sysPrxForUser` registrations route to generic `crt_ok`
(success-only) code; they remain unresolved under the no-placeholder rule.
`sys_prx_register_library` also has no audited runtime registration. This is
source-based availability evidence, not a new runtime build or gameplay result.

## Verified `cellPamf` overlay

One unresolved import now passes the required identity, ABI, implementation,
behavior, wiring, and test checks:

- **NID:** `cellPamfReaderSetStreamWithTypeAndIndex` is registered by RPCS3 in
  the pinned `cellPamf` module at
  [`REG_FUNC`](https://github.com/RPCS3/rpcs3/blob/6868dfc2b02e74b36bacfecb4ff3fb76b2c3808d/rpcs3/Emu/Cell/Modules/cellPamf.cpp#L1650).
  Its computed NID `28B4E2C1` independently matches the pinned
  [`sce_symbols` NID list](https://github.com/zecoxao/sce_symbols/blob/6fd62a1ecd9574ee3394343fff84e3b4568217c1/nids.txt#L5687).
- **Guest ABI:** the pinned RPCS3 implementation takes
  `CellPamfReader*`, `u8 streamType`, `u8 streamIndex` and returns an error
  code ([definition](https://github.com/RPCS3/rpcs3/blob/6868dfc2b02e74b36bacfecb4ff3fb76b2c3808d/rpcs3/Emu/Cell/Modules/cellPamf.cpp#L969-L1028)).
  The same prototype appears in the pinned PS3DK compatibility header
  ([`pamf.h`](https://github.com/FirebirdTA01/PS3DK/blob/96a58e9ae866b2ffc1c69ef600726b2d4360a390/sdk/include/cell/codec/pamf.h#L309-L319)).
  The runtime passes guest EAs through its generic eight-GPR adapter; the local
  handler follows the existing `cellPamf` reader-table convention and resolves
  the reader EA with `pamf_get` rather than dereferencing it as a host pointer.
- **Behavior:** the index is zero-based among streams of `streamType`, but a
  successful selection stores the matching absolute stream index. A null or
  uninitialized reader, or an index at/above the total stream count, returns
  `CELL_PAMF_ERROR_INVALID_ARG`; a valid type with no matching type-relative
  index returns `CELL_PAMF_ERROR_STREAM_NOT_FOUND` and leaves the selected
  stream unchanged. The implementation uses the pinned parser's
  `get_stream_sdk_type` conversion.
- **Error-code correction:** the pinned local `cellPamf.h` used `0x806103xx`
  values that conflict with both RPCS3's pinned
  [`cellPamf.h`](https://github.com/RPCS3/rpcs3/blob/6868dfc2b02e74b36bacfecb4ff3fb76b2c3808d/rpcs3/Emu/Cell/Modules/cellPamf.h#L9-L16)
  and the PS3DK header. The guarded overlay corrects the shared libpamf values
  (`INVALID_ARG=0x80610503`, `INVALID_PAMF=0x80610502`,
  `STREAM_NOT_FOUND=0x80610501`, `EP_NOT_FOUND=0x80610507`,
  `NOT_AVAILABLE=0x80610508`); the existing local `INVALID_HEADER` name remains
  as an alias for `INVALID_PAMF`.
- **Wiring and count:** `tools/hle_overlays.py` applies the code/header change
  only when both pinned source files match their reviewed SHA-256 base hashes.
  It compiles and runs `tools/fixtures/test_cell_pamf_type_index.c` through the
  same eight-argument generic handler-call shape. A cellPamf-only generated
  registration table is linked to the actual C implementation; the fixture
  calls its registered handler. The all-module generated table must contain
  exactly one `28B4E2C1` registration and compile, and the helper checks the
  pinned CMake glob, project table source, dispatcher,
  and boot-time HLE initialization. The normal Recomp pipeline repeats these
  checks and refuses to continue if the generated runtime table omits the
  verified overlay NID; only then can the existing dependency resolver count
  it. The pinned runtime includes `libs/codec/*.c` in `HLE_SOURCES`, generates
  `ppu_hle_nids.cpp` from all HLE modules, compiles that table into the project,
  and reaches `ppu_hle_register_all()` from `ppu_hle_init()`.

This remains a host-side HLE implementation check, not evidence of a successful
game run or retail gameplay equivalence. It does not change the strict Stage 2
gate.

## Other remaining HLE candidates

The `cellL10n` candidates remain unsafe to register:

- RPCS3 registers `l10n_convert_str` with a five-argument contract whose first
  argument is the converter descriptor (`cd`); the pinned local
  `libs/font/cellL10n.h`/`.c` declaration instead has six arguments and separate
  source/destination encoding arguments.
- The pinned local `l10n_get_converter` currently returns `CELL_OK` for some
  supported pairs, while RPCS3's registered implementation returns the packed
  source and destination encoding descriptor.
- `UCS2stoUTF8s` is a distinct UCS-2 routine; the existence of
  `UTF16stoUTF8s` is not grounds to alias it.

Apart from the six previously audited context handlers and the verified
`cellPamf` overlay above, no remaining candidate is being counted. RPCS3 names,
NID-list entries, near-name functions, and success-only stubs are not sufficient
without a compatible implementation and checked runtime wiring.

The first real Recomp on the overlaid source, run `48350480632` on commit
`d329172` (check-run `148469319629`), confirms the expected change: the
"Unresolved PPU dependencies" annotation now lists 35 pairs, and
`cellPamf:28B4E2C1` is no longer among them — the verified overlay handler is
the only reason the count moved. PPU evidence is unchanged (`TODO=15556`, one
failed PPU module, strict Stage 2 FAIL), so the gate still blocks. The tools
CI run `48350480522` on the same commit passed. Downloading the run log ZIP
again returned `EOF`, so source-specific manifest counters were not directly
inspected; annotation counts remain the published evidence. Next investigate
the remaining imports and PPU instruction families from evidence-backed
sources. Do not insert empty handlers, return fabricated `CELL_OK`, or treat
symbol candidates as a Stage 2 pass.
