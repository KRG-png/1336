#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the timed mod from a hash-pinned layout for the user's own game.

Example (after a target-specific layout has been verified):

    python build_timed.py --exe "C:\\Games\\H5\\bin\\H5_Game.exe" \
        --pak "C:\\Games\\H5\\data\\a2p1-data.pak" \
        --layout verified-layout.json --output-dir dist

No game-build addresses are built into this script.  Without a verified
layout it stops rather than substituting PEST, vanilla ToE, or MMH55 addresses.

The default build creates the EXE and the data-fallback H5U.  ``--native-only``
builds just the hash-pinned EXE and manifest when the supplied PAK has no
standalone DefaultStats.xdb; it never silently skips a requested data mod.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from curve import BASE, FINAL_STEP, INTERVAL_DAYS, STEP, TIMED_LIMIT, boundary_schedule
from data_mod import DataModError, build_data_mod
from native_patch import PatchError, load_layout, write_patched_copy


EXE_NAME = "H5_Game_Timed.exe"
H5U_NAME = "DarkEnergy_Timed.h5u"
MANIFEST_NAME = "manifest.json"


class BuildError(Exception):
    pass


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_pak_hash(layout: dict[str, Any]) -> str:
    value = layout.get("pak_sha256")
    if not isinstance(value, str) or len(value) != 64:
        raise BuildError("The verified layout must include pak_sha256 for the user's exact a2p1-data.pak")
    try:
        bytes.fromhex(value)
    except ValueError as exc:
        raise BuildError("Layout pak_sha256 is not valid hex") from exc
    return value.lower()


def _schedule_json() -> list[dict[str, int]]:
    return [
        {"elapsed_day": day, "lua_day": lua_day, "timed_base": value, "increment": increment}
        for day, lua_day, value, increment in boundary_schedule()
    ]


def build(args: argparse.Namespace) -> dict[str, Any]:
    exe_path = args.exe.resolve()
    pak_argument = getattr(args, "pak", None)
    pak_path = pak_argument.resolve() if pak_argument is not None else None
    native_only = bool(getattr(args, "native_only", False))
    layout_path = args.layout.resolve()
    output_dir = args.output_dir.resolve()
    if not exe_path.is_file():
        raise BuildError(f"EXE not found: {exe_path}")
    if not native_only and pak_path is None:
        raise BuildError("--pak is required unless --native-only is explicitly selected")
    if native_only and pak_path is not None:
        raise BuildError("--pak is not used with --native-only; omit --pak for an EXE-only build")
    if pak_path is not None and not pak_path.is_file():
        raise BuildError(f"PAK not found: {pak_path}")
    layout = load_layout(layout_path)
    pak_hash = None if native_only else _require_pak_hash(layout)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_names = [EXE_NAME]
    if not native_only:
        output_names.append(H5U_NAME)
    output_names.append(MANIFEST_NAME)
    final_paths = {name: output_dir / name for name in output_names}
    for path in final_paths.values():
        if path.exists():
            raise BuildError(f"Output already exists: {path}; refusing to overwrite it")

    # Build in a sibling temporary directory.  A failed hash/signature/PE check
    # therefore cannot leave a seemingly installable partial deliverable.
    staging = Path(tempfile.mkdtemp(prefix=".timed-build-", dir=output_dir.parent))
    moved: list[Path] = []
    try:
        native_report = write_patched_copy(exe_path, staging / EXE_NAME, layout)
        native_report["output_path"] = str(final_paths[EXE_NAME])
        data_report = None
        if not native_only:
            if pak_path is None or pak_hash is None:
                raise BuildError("PAK and its pinned hash are required for the data fallback")
            data_report = build_data_mod(pak_path, staging / H5U_NAME, pak_hash)
            data_report["output_path"] = str(final_paths[H5U_NAME])

        verification = layout.get("verification", {})
        if not isinstance(verification, dict):
            verification = {}
        warnings = [
            "Use only the EXE hash pinned by the verified target layout",
            "Test a separate copy offline before online play",
            "For multiplayer, every participant must use the same mod and game data",
        ]
        if not native_only:
            warnings.insert(1, "Use only the PAK hash pinned by the verified target layout")
        else:
            warnings.insert(
                1,
                "Native-only mode: no H5U data fallback was built; a native fallback retains the EXE's original EnergyBase",
            )
        if verification.get("runtime_tested") is False:
            warnings.append("Runtime gameplay, refill, save/load, and multiplayer have not been tested")
        if verification.get("target_identity_confirmed") is False:
            warnings.append("The exact Pioneer target identity has not been independently confirmed")

        manifest: dict[str, Any] = {
            "format": 1,
            "mode": "native-only" if native_only else "exe+data-fallback",
            "target": layout.get("target", "unspecified target"),
            "verification": verification,
            "layout_sha256": _hash_file(layout_path),
            "source_exe_sha256": native_report["source_sha256"],
            "source_pak_sha256": data_report["pak_sha256"] if data_report is not None else None,
            "native_patch": native_report,
            "data_mod": data_report,
            "curve": {
                "base": BASE,
                "step": STEP,
                "interval_elapsed_days": INTERVAL_DAYS,
                "timed_limit": TIMED_LIMIT,
                "final_increment": FINAL_STEP,
                "day_numbering": "elapsed day 0 = first game day; Lua GetDate(DAY) = elapsed day + 1",
                "additional_terms": f"hero, amplifier and grail terms are preserved and are not capped by {TIMED_LIMIT}",
                "schedule": _schedule_json(),
            },
            "installation": "Not installed by this command; original EXE and PAK are unchanged",
            "warnings": warnings,
        }
        for name in (EXE_NAME, H5U_NAME):
            if name not in final_paths:
                continue
            os.replace(staging / name, final_paths[name])
            moved.append(final_paths[name])
        manifest_path = final_paths[MANIFEST_NAME]
        temporary_manifest = staging / MANIFEST_NAME
        temporary_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary_manifest, manifest_path)
        moved.append(manifest_path)
        return manifest
    except Exception:
        # Only remove files moved by this invocation; never touch pre-existing
        # user files (the preflight above refuses all existing destinations).
        for path in reversed(moved):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exe", type=Path, required=True, help="The user's actual Pioneer bin/H5_Game.exe")
    parser.add_argument("--pak", type=Path, help="The user's actual data/a2p1-data.pak (required without --native-only)")
    parser.add_argument("--layout", type=Path, required=True, help="Hash-pinned, format-2 target-specific native layout JSON")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent / "dist")
    parser.add_argument(
        "--native-only",
        action="store_true",
        help="Build only EXE+manifest; do not require or silently skip the DefaultStats.xdb data fallback",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        manifest = build(args)
    except (BuildError, PatchError, DataModError, OSError, ValueError) as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 1
    print("Сборка проверена и сохранена; исходные файлы не изменены.")
    print(f"Patched copy: {Path(manifest['native_patch']['output_path'])}")
    if manifest["data_mod"] is not None:
        print(f"Data fallback: {Path(manifest['data_mod']['output_path'])}")
    else:
        print("Data fallback: не создавался (явный режим --native-only).")
    print(f"Manifest: {Path(manifest['native_patch']['output_path']).parent / MANIFEST_NAME}")
    print("Это ещё не установка и не игровой тест. Сначала сделайте backup и проверьте отдельную копию offline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
