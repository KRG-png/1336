#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline file preflight for the combined private-LAN test package.

This script never changes the game, accesses the network, or bypasses a
launcher/anti-cheat.  A passing result means only that the EXE files and PE
sections match.  It is NOT evidence of multiplayer or desync compatibility.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Any

EXPECTED_GAME_SHA256 = "1347287ac219a02fbb514ac89a9ed116417d279fece63cebbb45eff96490e388"
EXPECTED_GAME_SIZE = 13090816
EXPECTED_ORIGINAL_SHA256 = "d35af89615857b2c313c06abb238c6af8033f75d4c64fe101a2d8f84a91e6c21"
EXPECTED_ORIGINAL_SIZE = 13089792
EXPECTED_SECTIONS = [
    {"name": ".h5art", "va": 0x11D9000, "size": 232},
    {"name": ".h5timed", "va": 0x11DA000, "size": 156},
]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def pe_sections(data: bytes) -> list[dict[str, Any]]:
    """Return name, absolute VA, and virtual size for a PE32 image."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("not an MZ executable")
    pe_offset = _u32(data, 0x3C)
    if pe_offset + 24 > len(data) or data[pe_offset:pe_offset + 4] != b"PE\0\0":
        raise ValueError("missing PE signature")
    coff = pe_offset + 4
    if _u16(data, coff) != 0x14C:
        raise ValueError("not a 32-bit x86 executable")
    section_count = _u16(data, coff + 2)
    optional_size = _u16(data, coff + 16)
    optional = coff + 20
    if optional_size < 96 or optional + optional_size > len(data):
        raise ValueError("truncated PE optional header")
    if _u16(data, optional) != 0x10B:
        raise ValueError("not a PE32 optional header")
    section_table = optional + optional_size
    if section_table + section_count * 40 > len(data):
        raise ValueError("truncated PE section table")
    image_base = _u32(data, optional + 28)
    result = []
    for index in range(section_count):
        offset = section_table + index * 40
        raw_name = data[offset:offset + 8].rstrip(b"\0")
        try:
            name = raw_name.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("non-ASCII PE section name") from exc
        result.append({
            "name": name,
            "va": image_base + _u32(data, offset + 12),
            "size": _u32(data, offset + 8),
        })
    return result


def _read_record(path: Path, check: str, expected_hash: str | None, expected_size: int | None) -> tuple[dict[str, Any], bytes | None]:
    record: dict[str, Any] = {"check": check, "file": path.name}
    try:
        data = path.read_bytes()
    except OSError:
        record.update({"passed": False, "error": "file is missing or not readable"})
        return record, None
    actual_hash = sha256(data)
    record.update({"size": len(data), "sha256": actual_hash})
    passed = True
    if expected_hash is not None:
        record["expected_sha256"] = expected_hash
        passed = passed and actual_hash.lower() == expected_hash.lower()
    if expected_size is not None:
        record["expected_size"] = expected_size
        passed = passed and len(data) == expected_size
    record["passed"] = passed
    return record, data


def preflight(game_exe: Path, original_exe: Path, data_files: list[Path], player: str = "") -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    game_record, game_data = _read_record(game_exe, "game_exe", EXPECTED_GAME_SHA256, EXPECTED_GAME_SIZE)
    original_record, _ = _read_record(original_exe, "original_exe", EXPECTED_ORIGINAL_SHA256, EXPECTED_ORIGINAL_SIZE)
    checks.extend((game_record, original_record))

    if game_data is None:
        checks.append({"check": "pe_sections", "passed": False, "error": "game EXE is unavailable"})
    else:
        try:
            actual_sections = pe_sections(game_data)
            expected_names = [section["name"] for section in EXPECTED_SECTIONS]
            actual_by_name = {section["name"]: section for section in actual_sections}
            sections_passed = all(
                name in actual_by_name
                and actual_by_name[name]["va"] == expected["va"]
                and actual_by_name[name]["size"] == expected["size"]
                for name, expected in zip(expected_names, EXPECTED_SECTIONS)
            )
            checks.append({
                "check": "pe_sections",
                "passed": sections_passed,
                "expected": EXPECTED_SECTIONS,
                "actual": [actual_by_name.get(name) for name in expected_names],
            })
        except (ValueError, struct.error) as exc:
            checks.append({"check": "pe_sections", "passed": False, "error": str(exc)})

    for path in data_files:
        record, _ = _read_record(path, "data_file", None, None)
        record["comparison"] = "coordinator must compare this hash with every other player"
        checks.append(record)

    passed = all(check.get("passed") is True for check in checks)
    return {
        "format": 1,
        "player": player,
        "status": "pass" if passed else "fail",
        "file_preflight_passed": passed,
        "checks": checks,
        "network_tested": False,
        "lan_tested": False,
        "desync_tested": False,
        "ready_for_network": False,
        "next_step": "Coordinator compares all reports, then runs a private-LAN test on at least two Windows PCs",
        "warnings": [
            "A pass covers file identity and PE sections only",
            "Launcher/anti-cheat compatibility is not tested",
            "Gameplay, refill, save/load, multiplayer, and desync are not tested",
            "Data-file hashes are recorded but must be compared across players by the coordinator",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-exe", type=Path, required=True, help="Installed combined H5_Game.exe")
    parser.add_argument("--original-exe", type=Path, required=True, help="Backup of the original unmodified H5_Game.exe")
    parser.add_argument("--data-file", type=Path, action="append", default=[], help="Game data file to hash; repeat as needed")
    parser.add_argument("--player", default="", help="Optional player/PC label for the report")
    parser.add_argument("--output", type=Path, help="New JSON report path; existing files are not overwritten")
    args = parser.parse_args(argv)
    if args.output is not None:
        inputs = {path.resolve() for path in [args.game_exe, args.original_exe, *args.data_file]}
        if args.output.resolve() in inputs:
            print("error: report path must not overwrite an input file", file=sys.stderr)
            return 1
        if args.output.exists():
            print(f"error: report already exists: {args.output}", file=sys.stderr)
            return 1
    report = preflight(args.game_exe, args.original_exe, args.data_file, args.player)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write report: {exc}", file=sys.stderr)
            return 1
    print(text, end="")
    return 0 if report["file_preflight_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
