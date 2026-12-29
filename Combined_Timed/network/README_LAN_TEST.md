# Private-LAN test pack — NOT network-validated

## Status and scope

This pack is for a **controlled private-LAN test with permission**, not for public servers. The user reports that both artifact descriptions and Dark Energy work offline with the combined EXE. That offline report does not prove multiplayer compatibility.

Only one Windows PC is currently available, so the required host+client test **cannot be completed yet**. At least two Windows PCs are needed. This pack does not bypass a launcher, anti-cheat, server rule, or access control.

## Contents

- `H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe` — the only game executable to test.
- `network-manifest.json` — expected hashes, sizes, PE sections, curve, and validation status.
- `network_preflight.py` — local, standard-library-only file checker; makes no network connections and does not modify the game.
- `network-test-report.template.json` — host/client evidence template.
- `PACK_CONTENTS.json` — size and SHA-256 of every other file in the ZIP.

The ZIP's own SHA-256 is in the **external** `.sha256` sidecar, not inside the ZIP. No original EXE, game PAK, save file, credentials, or personal data is included.

## 1. Prepare every PC independently

1. Use a private LAN and obtain permission from everyone running the game/server.
2. Close the game and launcher. Back up the original unmodified `H5_Game.exe` and any current modded EXE.
3. Confirm that the original backup has SHA-256
   `d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21` and size `13,089,792` bytes. If it differs, stop; this pack targets only that original.
4. Disable other gameplay mods for this isolation test. Do not mix this candidate with another EXE patch.
5. Install the supplied combined file as the game's `H5_Game.exe`. Its required SHA-256 is
   `1347287ac219a02fbb514ac89a9ed116417d279fece63cebbb45eff96490e388` and its size is `13,090,816` bytes.
6. Use identical game data on every PC. Localization may change visible text, but different gameplay data can invalidate the test.

## 2. Run preflight on every PC after installation

Example for Windows PowerShell or Command Prompt, adjusting paths:

```bat
py -3 network_preflight.py ^
  --game-exe "C:\path\to\game\H5_Game.exe" ^
  --original-exe "C:\path\to\backup\H5_Game.original.exe" ^
  --data-file "C:\path\to\game\data\a2p1-data.pak" ^
  --player "PC1" ^
  --output "preflight-PC1.json"
```

Repeat `--data-file` for every gameplay data archive used by the launcher. The script records file names, sizes, and hashes without recording absolute paths. It refuses to overwrite an input file or an existing report.

- Exit code `0` / `status: pass`: file identity and required PE sections match.
- Exit code `1` / `status: fail`: do not start the network test; fix the mismatch first.
- Even on pass, the report intentionally retains `network_tested: false` and `ready_for_network: false`.

Send every `preflight-PC*.json` to the coordinator. The coordinator must confirm:

- every game EXE has the same required combined hash;
- every original backup has the required original hash;
- every corresponding gameplay data file has the same hash on all PCs;
- all required `.h5art` and `.h5timed` sections passed.

## 3. Run the two-PC private-LAN test

Use `network-test-report.template.json` and attach screenshots/logs as evidence.

| Step | What to record |
|---|---|
| Join | Host and client join without kick, crash, or desync. Confirm that the launcher/server permits the mod. |
| Artifact UI | Descriptions and bonuses render on each PC. UI-only differences are recorded separately from gameplay desync. |
| Lua day 1 | Timed term should be `200` plus ordinary bonuses. Record current pool and cap for each player. |
| Lua day 8 | After elapsed day 7, timed term should be `1200` plus ordinary bonuses. Compare identical heroes/builds; different heroes and buildings can legitimately produce different raw pools. |
| Spend/refill | Record spending, clamp, current pool, and cap before/after identical actions. Do not assume that a cap-term increase immediately refills the current pool. |
| Save/load/reconnect | Test around Lua days 7/8 and reconnect if supported. Look for duplication, loss, kick, crash, or desync. |
| Later cap, optional | With a legitimate test scenario: Lua day 204 = `29200`; Lua day 211 = `30000` with final `+800`; Lua day 218 remains `30000`. |

Stop immediately on a mismatch, crash, kick, or desync. Do not continue to a public server. A successful file preflight alone is not a successful network test.

## 4. Completion criteria

Mark `network_validated: true` only when there is evidence from **at least two Windows PCs** that:

- all preflight reports pass and corresponding game-data hashes match;
- the launcher/server permits the exact mod;
- host and client remain synchronized through the steps above;
- timed terms and current-pool behavior are consistent after accounting for ordinary bonuses;
- save/load and reconnect do not cause loss, duplication, kick, crash, or desync.

Until then, keep `network_validated: false` and `ready_for_public_server: false`. Public-server compatibility requires a separate permission and test process.
