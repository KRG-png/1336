# Combined Artifact Tooltip + Timed Dark Energy — EXPERIMENTAL, NOT READY

## Почему отдельные EXE давали symptom «описание работает, энергия нет»

artifact tooltip и timed Dark Energy были собраны как **два независимых EXE** от одного оригинала:

| Candidate | `.h5art` tooltip | `.h5timed` Dark Energy |
|---|---|---|
| `ArtifactTooltip_Timed/H5_Game_ArtifactTooltip_EXPERIMENTAL_NOT_READY.exe` | есть | **нет** |
| `H5_Game_Timed_EXPERIMENTAL_NOT_READY.exe` | **нет** | есть |
| `H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe` | есть | есть |

Поэтому запуск artifact EXE мог сохранить работающие описания артефактов, но физически не содержал timed hook Dark Energy. Combined builder применяет patchers в порядке **original → artifact → timed** и проверяет оба patch site.

## Combined candidate

- File: `H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe` in the repository root.
- Size: `13,090,816` bytes.
- SHA-256: `1347287ac219a02fbb514ac89a9ed116417d279fece63cebbb45eff96490e388`.
- Original source SHA-256: `d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21`.
- Artifact intermediate SHA-256: `fd1ded46ec607e0a9be6f905fc2864f1dcc1d83f2b0112695c6888e51024f5cc`.
- Standalone timed SHA-256: `4bfe1329c03763197779d0fa5844597c6f2a659ddded597b1c600bab23ed453c`.
- `.h5art`: VA `0x11d9000`, 232 bytes; its complete cave and call site are byte-identical to the artifact candidate.
- `.h5timed`: VA `0x11da000`, 156 bytes; its hook targets this new address.
- Timed curve: start `200`, `+1000` every seven elapsed days, timed cap `30000`; elapsed day 203 / Lua day 204 gives `29200`, elapsed day 210 / Lua day 211 gives `30000` with final `+800`, then flat.

**Status remains EXPERIMENTAL_NOT_READY.** Static integration checks and synthetic x86 emulation passed. The user subsequently reported that both artifact descriptions and Dark Energy work offline with the combined EXE; this is a user report, not independent runtime proof collected here. Multiplayer remains untested.

## What to test on Windows

1. Close the game and launcher. Back up both the current game EXE and the original unmodified EXE.
2. Use this combined candidate **only if the original, unpatched EXE from that installation** has SHA-256 `d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21`. If the hash is different or unknown, do not replace the game EXE; provide the hash for a new target layout.
3. Replace the game's `H5_Game.exe` with the combined candidate, keeping a backup. Launch through the same launcher/setup in which artifact descriptions worked.
4. First open an artifact RMB tooltip and confirm that its description/bonuses still work.
5. Then record the game day and both current Dark Energy and its cap before and after a weekly boundary/recalc. Useful checks are Lua days 1, 8, 204, 210, 211 and 218. A cap-term change does not prove that the current pool refills immediately; actual refill behavior remains a runtime question.
6. If energy still does not change, send: SHA-256 of the **running** EXE (combined should be `1347287a…90e388`), original EXE hash, game day, current energy/cap values, screenshot, and whether a launcher replaced or blocked the file. Also test the standalone timed EXE as an A/B isolation step. That would indicate a timed runtime-hook issue rather than a missing combined patch.

Do not use the combined candidate for online play until launcher/anti-cheat compatibility and multiplayer behavior are validated. Every participant would need identical game data.

## Private-LAN test pack

- ZIP: `H5_Game_Combined_LAN_TEST_PACK.zip` in the repository root.
- Size: `5,576,668` bytes.
- SHA-256: `f787ab9bbf2d14226ce8cd12380c9830e9e6c81780db345d6a192c6efacfc713`.
- External sidecar: `H5_Game_Combined_LAN_TEST_PACK.zip.sha256`.
- Contents: the combined EXE, manifest, offline preflight, LAN instructions, report template, and per-file hashes. No original EXE, PAK, saves, or credentials are included.
- Instructions: [`network/README_LAN_TEST.md`](network/README_LAN_TEST.md).

The user selected a private-LAN test and reported that only one Windows PC is currently available. Therefore the pack is prepared, but the required host+client test has **not** been performed and needs at least two Windows PCs. It is not public-server preparation and does not bypass launcher/anti-cheat.

## Reproducible build and verification

Run from the repository root with the confirmed original EXE:

```bat
py -3 Combined_Timed\build_combined.py --source C:\path\original\H5_Game.exe --output Combined_Timed\build\combined.exe --report Combined_Timed\build\report.json
py -3 Combined_Timed\verify_combined.py --source C:\path\original\H5_Game.exe --candidate H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe
py -3 Combined_Timed\verify_combined.py --source C:\path\original\H5_Game.exe --candidate Combined_Timed\build\combined.exe
py -3 Combined_Timed\build_network_pack.py --output Combined_Timed\build\lan-pack.zip --sha256-output Combined_Timed\build\lan-pack.zip.sha256
```

Existing output/report files are never overwritten. `target.json` pins the original, both intermediate candidates, combined output, every component source/config hash, section layout, and curve constants. The builder refuses hash mismatches, unexpected byte differences, an invalid PE layout, or overwrite attempts.

```bat
py -3 -m unittest discover -s Combined_Timed\tests -v
```

Current results:

- **15/15 Combined_Timed tests passed**: 8/8 combined integration and 7/7 network-pack/preflight tests.
- **30/30 timed**, **20/20 artifact**, and **9/9 legacy static** component tests passed.
- Real target timed cave was emitted at combined VA `0x11da000` and passed synthetic Unicorn execution, register/flag preservation, curve boundaries, and six fallback cases.
- Independent combined rebuild matched byte-for-byte; `verify_combined.py` reports `byte_for_byte_match: true`.
- Independent LAN ZIP rebuild matched byte-for-byte and the package hash is pinned in `tests/test_network_pack.py`.

These checks do not prove real CPlayer/CWorld dispatch, current-pool refill, save/load, launcher compatibility, multiplayer, or visible gameplay.
