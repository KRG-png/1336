# Artifact map tooltip — EXPERIMENTAL, NOT READY

**Status: static analysis and x86 emulation only. No genuine Windows/Pioneer gameplay validation has been performed. This is a test candidate, not a completed fix.**

The requested behavior is: on the adventure map, an artifact's RMB tooltip must keep its complete existing short description and additionally show its bonuses/characteristics. The hero window is out of scope. `RightClickEnabled` and RMB enablement are not changed.

## Candidate

- Source: `H5_Game.exe`
- Source SHA-256: `d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21`
- Static version string: `3.1.2.98 (a2-p1 r28793)`; the installation is identified as Pioneer 3.1.7, but runtime behavior still needs confirmation on the user's Windows installation.
- Candidate: `H5_Game_ArtifactTooltip_EXPERIMENTAL_NOT_READY.exe`
- Candidate SHA-256: `fd1ded46ec607e0a9be6f905fc2864f1dcc1d83f2b0112695c6888e51024f5cc`
- Reference PAK SHA-256: `ba4fabbd4cb74f92964447371603eaddf60963812a6714cef2e64ae85835779f`

The builder refuses a different EXE hash, an overlay, a dynamic-base/ASLR image, unexpected verified code bytes, an existing output file, or an inconsistent cave/layout. It writes a separate file and never modifies the source EXE.

## What the hook changes

Only the five-byte direct call at VA `0x4ed7d4` in the adventure-map producer is redirected to a 232-byte cave in a new `.h5art` section. The original call was to `0xca6f70`. Two single-artifact branches (`0x4ed7cc` and `0x4ed6ab`) converge before this call, so both use the hook.

The cave:

1. Calls the untouched original builder `0xca6f70` exactly once.
2. Calls the existing validated accessor `0xca63b0`, which checks the artifact ID and returns `record+0x40` (`HeroStatsModif`).
3. Appends each nonzero bonus to the fresh tooltip's owning UTF-16 description string at `SObjCommonTooltip+0x18`.
4. Returns the original tooltip pointer with the original `ret 4` stack contract, preserves callee-saved registers, and keeps the original builder's entry stack alignment modulo 16 unchanged.

The following are not patched:

- shared artifact builder `0xca6f70` or its other callers;
- common converter `0x5f87c0` / `0x5f8a50`;
- hero-window code;
- `RightClickEnabled` or any RMB option;
- the multi-artifact branch that manually concatenates names. **That branch is currently unchanged and is an explicit limitation to assess during gameplay testing.**

The original builder still produces the name, complete short description, spell/charge information, and artifact-set text. The hook does not replace or truncate those fields. Title `+0x0c`, additional text `+0x24`, and structured text `+0x30` are not edited. The converter subsequently copies the description and deep-copies structured text as before.

### Bonus fields and offset domains

`0xca63b0` returns a pointer already adjusted to `record+0x40`. Therefore the cave uses accessor-relative offsets, not absolute record offsets:

| Display order | Characteristic | UIGameRoot array index | Accessor-relative | Absolute record |
|---|---|---:|---:|---:|
| 1 | Attack | 0 | `+0x04` | `+0x44` |
| 2 | Defence | 1 | `+0x08` | `+0x48` |
| 3 | SpellPower | 2 | `+0x10` | `+0x50` |
| 4 | Knowledge | 3 | `+0x0c` | `+0x4c` |
| 5 | Morale | 4 | `+0x14` | `+0x54` |
| 6 | Luck | 5 | `+0x18` | `+0x58` |

This covers all six fields in `HeroStatsModif`; zero values are omitted. Spell/charge/set characteristics already produced by the original builder remain present rather than being silently dropped. No claim is made that unrelated gold/AI values are tooltip bonuses.

The displayed form is a new line followed by `Localized name: +N` for a positive value or `Localized name: -N` for a negative value. An originally empty description does not gain a leading blank line.

### Localization and string ownership

Visible stat names are not hardcoded in the cave. The existing 12-byte narrow-string array at `0xfd9990` is indexed in display order. `0x7c3f50` looks up the ID in `UIGameRoot` and tail-calls `0x4c7430` for the referenced text. The reference `UI/UIGameRoot.(UIGameRoot).xdb` maps the six IDs to:

- `HeroScreen2/HeroArmy/Attack.txt`
- `HeroScreen2/HeroArmy/Defence.txt`
- `HeroScreen2/HeroArmy/SpellPower.txt`
- `HeroScreen2/HeroArmy/Knowledge.txt`
- `HeroScreen2/HeroArmy/Morale.txt`
- `HeroScreen2/HeroArmy/Luck.txt`

The reference PAK is partial and has no `Text/` entries, so actual localized rendering in the full Pioneer installation remains a runtime check.

Appending uses existing game routines: `0x4ed7f0` for a wide-string object, `0x4ed810` for a null-terminated wide string, and `0x4957c0` for a range with growth through `0x4035a0`. Signed decimal formatting uses the existing `MSVCR71!_itow` import at `0xe0a33c`; no import is added.

## Build and verify

The builder and verifier need only Python's standard library. Run from this directory:

```bat
py -3 build_artifact_tooltip.py --source C:\path\H5_Game.exe --output build\rebuilt.exe --report build\report.json
py -3 verify_artifact_tooltip.py --source C:\path\H5_Game.exe --candidate H5_Game_ArtifactTooltip_EXPERIMENTAL_NOT_READY.exe
py -3 verify_artifact_tooltip.py --source C:\path\H5_Game.exe --candidate build\rebuilt.exe
```

An existing output/report is not overwritten; choose a new path or remove the generated file deliberately. `cave.asm` is the reviewable source. `cave.json` contains its deterministic assembled bytes so a Windows build does not need a compiler or assembler.

Optional tests use the packages in `tests/requirements.txt`:

```bat
py -3 -m pip install -r tests/requirements.txt
set PYTHONPATH=.
set PIONEER_DATA_PAK=C:\path\a2p1-data.pak
py -3 -m unittest discover -s tests -v
```

On the current Linux workspace the equivalent test command was:

```sh
PIONEER_DATA_PAK=/tmp/a2p1-data.pak \
PYTHONPATH=ArtifactTooltip_Timed:/tmp/timed-deps:/tmp/artifact-deps \
  python3 -m unittest discover -s ArtifactTooltip_Timed/tests -v
```

Result on 2026-12-19: **20/20 tests passed**. These include deterministic byte-for-byte builds, PE/import/diff checks, wrong-target rejection, cave reassembly/disassembly, reference PAK oracles, and seven x86 emulation cases. Emulation executes the real cave and real append/growth routines, with game/localization boundaries stubbed. It does **not** prove Windows rendering, virtual dispatch, full-install localization, or gameplay stability.

## Mandatory genuine Windows/Pioneer validation

Do not rename the candidate as ready until all of the following are recorded on the actual Windows installation:

1. **Sword of Ruins first oracle.** On the adventure map, open its RMB tooltip. Compare against the original EXE side by side: the complete original short description must remain, and the tooltip must additionally show localized `Attack: +2`. Do not use the hero window for this test.
2. **Zero and multi-stat oracles.** Evercold Icicle (`[0,0,0,0,0,0]`) must remain unchanged. Crown of Courage must show Morale `+2` and Luck `+2`. Plate Mail of Stability must show Attack, Defence, SpellPower, and Knowledge `+2`. Sandals of the Saint must show all six at `+1`.
3. **Negative values.** Bonestudded Leather must show Morale `-1`, Helm of Chaos Defence `-1`, and Skull of Markal Morale `-2`, without an extra plus sign.
4. **Existing characteristics.** Check Wand of X (reference index `0x03`), Scroll of Spell X (`0x34`), and Rune of Flame (`0x56`, SpellPower `+1`) so existing spell/charge text is preserved. Check a set-artifact tooltip as well and verify that its existing set block is neither lost nor duplicated.
5. **Scope and stability.** Repeat open/close across different artifacts, check the unchanged multi-artifact branch and decide whether it is acceptable for the request, and verify that hero-window tooltips are unchanged. Look for crashes, broken formatting, empty localized names, and memory errors.
6. Record Windows version, exact game build, localization, screenshots, and the result of every step. Static tests and emulation are not substitutes for this evidence.

## Workspace separation

This directory is independent of the completed `DarkEnergy_Timed/` work and the unfinished `SkillWheel_Timed/` work. The root `README.md` modification and `SkillWheel_Timed/` are intentionally untouched and are not part of this artifact patch. Generated reports and rebuilds are ignored through `build/`. At the user's request, the experimental candidate EXE is included in this directory as a downloadable artifact; its NOT READY status still applies.
