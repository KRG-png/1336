# RMG `more_stacks` — evidence tools (not a finished mod)

## Current status

The requested change is **not implemented or runtime-validated**. No game EXE,
RMG template, map, or UserMOD has been changed by these tools, and no candidate
map has been generated. Do not install or publish anything from this folder as a
finished `more_stacks` mod.

The reference census is 372 neutral `AdvMapMonster` placements, 770 army slots,
and 31,242 units. The requested target is 744 placements with every original
slot's creature, count, custom flag, and strength preserved, fresh unique item
IDs, and clone positions disjoint from all 372 original positions. Terrain and
all-object occupancy, minimap regeneration, deterministic LAN/hotseat creation,
and save/load remain required checks, not completed results.

## What is here

- `Collect_RMG_Evidence.ps1` — read-only file/archive/process collector. Use
  `-AllObjectShared` to resolve every object Shared XDB and `-IncludeCurrentMap`
  to copy the actual map, terrain, and minimap evidence.
- `Collect_RMG_Runtime_Memory.ps1` — opt-in read-only Windows memory probe. It
  uses `OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ)` and
  `ReadProcessMemory`; it does not write memory, inject code, call game
  functions, or modify files in the game. It records structural monster and
  CBindStruct candidates, DBID strings, refcounts, pointers, and raw bytes.
- `build_shared_map.py` — exact href/path lookup in the collector's extracted
  files. It refuses missing files, wrong roots, and conflicting versions instead
  of guessing from archive or document order.
- `rmg_map_tool.py` and `test_rmg_map_tool.py` — semantic map census/verifier
  and synthetic tests. Passing synthetic fixtures is not game-runtime proof.
- `test_build_shared_map.py` — tests for exact lookup, identical duplicates,
  conflicts, wrong roots, and unsafe hrefs.

## Run on the Windows installation

Use **`RMG_Evidence_Tool.zip`**, not the older
`Collect_RMG_Evidence_tool.zip`; the older archive contains only the file
collector and cannot run the runtime probe. After extracting the new archive,
open its extracted **`RMG_Tools`** directory in PowerShell before using the
relative `.\...ps1` commands below:

```powershell
cd "C:\path\to\the\extracted\RMG_Tools"
Get-ChildItem -File *.ps1
```

Both `Collect_RMG_Evidence.ps1` and `Collect_RMG_Runtime_Memory.ps1` must be
listed. `.\script.ps1` does not search subdirectories; alternatively, pass the
script's full path to `powershell.exe -File`.

Use the same elevation as the game. The defaults below pin the runtime probe to
the known Combined EXE SHA256
`1347287AC219A02FBB514AC89A9ED116417D279FECE63CEBBB45EFF96490E388`.
If the running EXE differs, the probe skips it unless `-AllowUnknownBuild` is
explicitly supplied; unknown-build output is unvalidated evidence only.

1. Generate and load the map with the current game. Leave it running for the
   memory probe. Do not replace the EXE or install a mod for this evidence step.
2. Run the file collector (adjust the game/map/output paths):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect_RMG_Evidence.ps1 `
     -GameRoot "D:\Games\Heroes V online" `
     -MapPath "D:\Games\Heroes V online\Data\RMGTemp\CurrentMap\map.xdb" `
     -OutputRoot "$env:USERPROFILE\Desktop" -AllObjectShared -IncludeCurrentMap
   ```

3. While that map is still loaded, run the runtime probe:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect_RMG_Runtime_Memory.ps1 `
     -OutputRoot "$env:USERPROFILE\Desktop" -MaxScanMB 1536
   ```

   `-ProcessId <pid>` selects a particular game process. `-NoDbidStrings`
   reduces output. A nonzero probe result means the evidence is incomplete or
   was skipped; read `report.txt` and each `pid_*/summary.txt`. A zero result
   means the scan mechanics completed, **not** that the mod works or that every
   live object was found. The scan is limited by `-MaxScanMB` and reports
   truncation/read errors explicitly.

4. Build exact Shared maps from the newly produced evidence folder (replace the
   timestamped folder name):

   ```powershell
   py -3 .\build_shared_map.py `
     --map "$env:USERPROFILE\Desktop\RMG_evidence_YYYYMMDD_HHMMSS\CurrentMap\map.xdb" `
     --evidence-root "$env:USERPROFILE\Desktop\RMG_evidence_YYYYMMDD_HHMMSS" `
     --all-object-shared
   ```

   The default `shared-map.json` contains only `AdvMapMonsterShared` records and
   can be passed to `rmg_map_tool.py`. `object-shared-map.json` is a generic
   inventory for all object Shared hrefs and is intended for footprint and
   occupancy analysis; it is not a monster-verifier input.

5. Send the two evidence ZIPs (or their `report.txt`/`summary.txt` files if the
   ZIP is too large), the running EXE hash, and the actual map path. Do not send
   `data.pak`, credentials, or unrelated personal files.

## Verification already performed here

- `python3 -m unittest -v test_build_shared_map.py`: 4/4 passed.
- Existing `test_rmg_map_tool.py`: valid synthetic doubling passed its core
  checks; defective army/original/position/insert fixtures failed as intended.
- The embedded C# in the runtime probe was parsed with tree-sitter with no
  syntax errors. PowerShell and the Windows API probe have **not** been executed
  in this Linux workspace; no Windows runtime outcome is claimed.
- `git diff --check` and Python compilation pass for the tools.

The previous reference bundle has only order-mapped monster Shared documents,
not proof of all 510 object Shared records from the current Windows
installation. The new collector and exact lookup are intended to close that
evidence gap. LAN/hotseat and save/load tests still require the actual Windows
game (and a second PC for a real host+client LAN test).
