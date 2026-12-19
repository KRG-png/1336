#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the small data fallback from the user's own a2p1-data.pak.

Only EnergyBase is changed to 200.  In particular, this module never zeros or
caps EnergyPerNecromancerLevel, EnergyPerNecromancyAmplifier, or
EnergyForGrailBuilding.  The native patch supplies the timed changes later.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any


TARGET_IN_PAK = "GameMechanics/RPGStats/DefaultStats.xdb"
ZIP_DATE = (2026, 12, 19, 12, 0, 0)
BONUS_TAGS = (
    "EnergyPerNecromancerLevel",
    "EnergyPerNecromancyAmplifier",
    "EnergyForGrailBuilding",
)


class DataModError(Exception):
    """A safe, user-facing data archive error."""


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_entry(zip_file: zipfile.ZipFile, target: str = TARGET_IN_PAK) -> str | None:
    normalized = target.replace("\\", "/").lower()
    for name in zip_file.namelist():
        if name.replace("\\", "/").lower() == normalized:
            return name
    return None


def read_default_stats(pak_path: Path) -> tuple[bytes, str]:
    if not pak_path.is_file():
        raise DataModError(f"PAK file not found: {pak_path}")
    try:
        with zipfile.ZipFile(pak_path) as archive:
            entry = find_entry(archive)
            if entry is None:
                raise DataModError(f"{pak_path} does not contain {TARGET_IN_PAK}")
            return archive.read(entry), entry
    except zipfile.BadZipFile as exc:
        raise DataModError(f"{pak_path} is not a readable ZIP/PAK archive: {exc}") from exc
    except OSError as exc:
        raise DataModError(f"Cannot read {pak_path}: {exc}") from exc


def _tag_pattern(tag: str) -> re.Pattern[bytes]:
    encoded = re.escape(tag.encode("ascii"))
    return re.compile(rb"<" + encoded + rb">\s*(\d+)\s*</" + encoded + rb">")


def patch_energy_base(data: bytes, value: int = 200) -> tuple[bytes, int]:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DataModError("EnergyBase must be a non-negative integer")
    pattern = _tag_pattern("EnergyBase")
    matches = list(pattern.finditer(data))
    if len(matches) != 1:
        raise DataModError(f"Expected exactly one EnergyBase tag, found {len(matches)}")
    old_value = int(matches[0].group(1))
    replacement = f"<EnergyBase>{value}</EnergyBase>".encode("ascii")
    patched = data[:matches[0].start()] + replacement + data[matches[0].end():]
    if len(list(pattern.finditer(patched))) != 1 or int(pattern.search(patched).group(1)) != value:
        raise DataModError("Post-patch EnergyBase verification failed")
    return patched, old_value


def bonus_values(data: bytes) -> dict[str, int | None]:
    result: dict[str, int | None] = {}
    for tag in BONUS_TAGS:
        match = _tag_pattern(tag).search(data)
        result[tag] = int(match.group(1)) if match else None
    return result


def write_h5u(output_path: Path, data: bytes) -> None:
    if output_path.exists():
        raise DataModError(f"Output already exists: {output_path}; refusing to overwrite it")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=output_path.parent, prefix=output_path.name + ".", delete=False) as handle:
            temporary_name = handle.name
        with zipfile.ZipFile(temporary_name, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            info = zipfile.ZipInfo(TARGET_IN_PAK, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
        os.replace(temporary_name, output_path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass


def build_data_mod(
    pak_path: Path,
    output_path: Path,
    expected_pak_sha256: str | None = None,
) -> dict[str, Any]:
    actual_pak_hash = hash_file(pak_path)
    if expected_pak_sha256 is not None and actual_pak_hash.lower() != expected_pak_sha256.lower():
        raise DataModError(
            "PAK hash does not match the verified layout.\n"
            f"Expected: {expected_pak_sha256.lower()}\nActual:   {actual_pak_hash}\n"
            "No data mod was written."
        )
    original, entry = read_default_stats(pak_path)
    before_bonuses = bonus_values(original)
    patched, old_base = patch_energy_base(original, 200)
    after_bonuses = bonus_values(patched)
    if before_bonuses != after_bonuses:
        raise DataModError("A bonus term changed unexpectedly; refusing to write the data mod")
    write_h5u(output_path, patched)
    written = output_path.read_bytes()
    with zipfile.ZipFile(output_path) as archive:
        if archive.read(TARGET_IN_PAK) != patched:
            raise DataModError("Written H5U content verification failed")
    return {
        "pak_path": str(pak_path),
        "pak_sha256": actual_pak_hash,
        "source_entry": entry,
        "energy_base_before": old_base,
        "energy_base_after": 200,
        "bonus_terms_unchanged": after_bonuses,
        "output_path": str(output_path),
        "output_sha256": hashlib.sha256(written).hexdigest(),
        "note": "Data fallback only; the hash-pinned native EXE patch supplies the timed curve.",
    }
