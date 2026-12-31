#!/usr/bin/env python3
"""Extract one Heroes V H5M map for the read-only RMG evidence collector.

The source H5M is opened read-only. Exactly one map.xdb is required; ambiguous
archives, unsafe paths, duplicate case-insensitive output names, and existing
output directories are rejected. Only the directory containing that map.xdb is
extracted, into OUTPUT/CurrentMap. No game file is modified.

Example:
    py -3 extract_rmg_h5m.py --map "D:\\Games\\Heroes V online\\Maps\\map.h5m" \
        --output "$env:USERPROFILE\\Desktop\\RMG_h5m_input"

The resulting OUTPUT/CurrentMap/map.xdb can be passed to
Collect_RMG_Evidence.ps1 with -MapPath. The extraction report is written to
OUTPUT/extraction.json and a short JSON summary is printed to stdout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

SCHEMA = 1
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024
MAX_EXTRACTED_FILES = 4096


class ExtractionError(ValueError):
    """An input archive cannot be extracted without guessing or overwriting."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def children(element: ET.Element, name: str):
    return [child for child in list(element) if local_name(child.tag) == name]


def first(element: ET.Element, name: str):
    return next((node for node in element.iter() if local_name(node.tag) == name), None)


def text(element: ET.Element, name: str, default: str = "") -> str:
    node = first(element, name)
    return (node.text or "").strip() if node is not None else default


def integer(value: str | None, default: int = 0) -> int:
    if value is None or not value.strip():
        return default
    return int(value.strip(), 0)


def normalize_entry(name: str) -> str:
    """Return a safe, relative ZIP path or raise ExtractionError."""
    if not name or "\x00" in name:
        raise ExtractionError("empty or NUL-containing ZIP entry name")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise ExtractionError(f"absolute ZIP entry path is not allowed: {name!r}")
    parts = normalized.split("/")
    if any(part == ".." for part in parts):
        raise ExtractionError(f"parent traversal in ZIP entry path: {name!r}")
    # Empty and '.' components are not needed in an H5M and make duplicate
    # detection ambiguous on Windows. Reject them rather than normalizing silently.
    if any(part in ("", ".") for part in parts[:-1]) or parts[-1] in ("", "."):
        if not name.endswith("/"):
            raise ExtractionError(f"ambiguous ZIP entry path: {name!r}")
    normalized = "/".join(part for part in parts if part not in ("", "."))
    if not normalized:
        raise ExtractionError(f"empty ZIP entry path: {name!r}")
    return normalized


def map_census(root: ET.Element) -> dict:
    if local_name(root.tag) != "AdvMapDesc":
        raise ExtractionError(f"map.xdb root is {local_name(root.tag)}, expected AdvMapDesc")
    monsters = [node for node in root.iter() if local_name(node.tag) == "AdvMapMonster"]
    positions = set()
    army_slots = 0
    total_amount = 0
    for monster in monsters:
        pos = next((node for node in list(monster) if local_name(node.tag) == "Pos"), None)
        def pos_text(name: str) -> str:
            node = next((n for n in list(pos) if local_name(n.tag) == name), None) if pos is not None else None
            return (node.text or "").strip() if node is not None else ""
        floor_node = next((node for node in list(monster) if local_name(node.tag) == "Floor"), None)
        floor = (floor_node.text or "").strip() if floor_node is not None else ""
        positions.add((pos_text("x"), pos_text("y"), floor))
        army_slots += 1
        amount_node = next((node for node in list(monster) if local_name(node.tag) == "Amount"), None)
        total_amount += integer((amount_node.text or "") if amount_node is not None else "")
        additional = next((node for node in list(monster) if local_name(node.tag) == "AdditionalStacks"), None)
        stacks = children(additional, "Item") if additional is not None else []
        army_slots += len(stacks)
        for stack in stacks:
            amount_node = next((node for node in list(stack) if local_name(node.tag) == "Amount"), None)
            total_amount += integer((amount_node.text or "") if amount_node is not None else "")
    template = first(root, "Template")
    return {
        "monster_count": len(monsters),
        "unique_monster_positions": len(positions),
        "army_slots": army_slots,
        "total_amount_sum": total_amount,
        "seed": text(root, "RMGstartseed"),
        "template": template.get("href", "") if template is not None else "",
        "map_name": text(root, "MapName"),
        "resource_multiplier": text(root, "ResourceMultiplier"),
        "exp_multiplier": text(root, "ExpMultiplier"),
    }


def extract_h5m(map_path: Path, output_root: Path) -> dict:
    source = map_path.expanduser().resolve()
    output = output_root.expanduser().resolve()
    if not source.is_file():
        raise ExtractionError(f"H5M not found: {source}")
    if output.exists():
        raise ExtractionError(f"output already exists; choose a new directory: {output}")
    if source.suffix.lower() != ".h5m":
        raise ExtractionError(f"expected an .h5m file: {source}")

    archive_hash = sha256_file(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output.name}.tmp-", dir=str(output.parent)))
    committed = False
    try:
        with zipfile.ZipFile(source, "r") as archive:
            infos = archive.infolist()
            normalized = {}
            for info in infos:
                # Validate every entry before creating any extracted file.
                normalized[info] = normalize_entry(info.filename)
            candidates = [info for info in infos
                          if not info.filename.endswith("/")
                          and (normalized[info].casefold() == "map.xdb"
                               or normalized[info].casefold().endswith("/map.xdb"))]
            if len(candidates) != 1:
                names = [normalized[info] for info in candidates]
                raise ExtractionError(
                    f"expected exactly one map.xdb, found {len(candidates)}: {names}"
                )
            map_info = candidates[0]
            map_entry = normalized[map_info]
            prefix = map_entry[:-len("map.xdb")]
            prefix_folded = prefix.casefold()
            selected = []
            seen_outputs = set()
            total_bytes = 0
            for info in infos:
                entry = normalized[info]
                if info.filename.endswith("/") or not entry.casefold().startswith(prefix_folded):
                    continue
                relative = entry[len(prefix):]
                if not relative or relative.endswith("/"):
                    continue
                # normalize_entry already rejected traversal and absolute paths;
                # check the relative path again before using it as a destination.
                relative_path = PurePosixPath(relative)
                if relative_path.is_absolute() or ".." in relative_path.parts:
                    raise ExtractionError(f"unsafe map-relative path: {info.filename!r}")
                key = relative.casefold()
                if key in seen_outputs:
                    raise ExtractionError(f"duplicate case-insensitive map output path: {relative}")
                seen_outputs.add(key)
                selected.append((info, relative))
                total_bytes += info.file_size
            if len(selected) > MAX_EXTRACTED_FILES:
                raise ExtractionError(f"too many map files: {len(selected)}")
            if total_bytes > MAX_EXTRACTED_BYTES:
                raise ExtractionError(f"map extraction exceeds {MAX_EXTRACTED_BYTES} bytes")
            map_bytes = archive.read(map_info)
            try:
                root = ET.fromstring(map_bytes)
            except ET.ParseError as exc:
                raise ExtractionError(f"invalid map.xdb XML: {exc}") from exc
            try:
                census = map_census(root)
            except ExtractionError:
                raise
            except (TypeError, ValueError) as exc:
                raise ExtractionError(f"invalid map census: {exc}") from exc

            current_map = temporary / "CurrentMap"
            current_map.mkdir()
            files = []
            for info, relative in selected:
                destination = current_map.joinpath(*PurePosixPath(relative).parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                # 'xb' prevents accidental replacement even if a platform or
                # archive behaves unexpectedly with case-insensitive names.
                with archive.open(info, "r") as src, destination.open("xb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                files.append({
                    "path": relative,
                    "bytes": destination.stat().st_size,
                    "sha256": sha256_file(destination),
                })
            extracted_map = current_map / "map.xdb"
            if not extracted_map.is_file():
                raise ExtractionError("selected map.xdb was not extracted")
            report = {
                "schema": SCHEMA,
                "source_archive": str(source),
                "source_archive_sha256": archive_hash,
                "source_entry": map_entry,
                "map_path": str(extracted_map),
                "map_sha256": sha256_bytes(map_bytes),
                "files": sorted(files, key=lambda item: item["path"].casefold()),
                "census": census,
                "source_modified": False,
            }
            (temporary / "extraction.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        # Rename only after the complete archive has passed all checks. The
        # destination was required not to exist, so retries never overwrite data.
        temporary.rename(output)
        committed = True
        report["map_path"] = str(output / "CurrentMap" / "map.xdb")
        # Keep the on-disk report consistent with the final destination path.
        report_path = output / "extraction.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return report
    finally:
        if not committed and temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", required=True, type=Path, dest="map_path")
    parser.add_argument("--output", required=True, type=Path, dest="output_root")
    args = parser.parse_args(argv)
    try:
        report = extract_h5m(args.map_path, args.output_root)
    except (ExtractionError, OSError, zipfile.BadZipFile, zipfile.LargeZipFile,
            RuntimeError, NotImplementedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "map_path": report["map_path"],
        "source_archive_sha256": report["source_archive_sha256"],
        "map_sha256": report["map_sha256"],
        "source_entry": report["source_entry"],
        "files": len(report["files"]),
        **report["census"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
