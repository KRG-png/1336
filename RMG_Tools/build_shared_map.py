#!/usr/bin/env python3
"""Build href -> extracted XDB evidence maps without guessing archive order.

The input is a map.xdb and the directory produced by Collect_RMG_Evidence.ps1.
Only files actually extracted by that collector are considered. Duplicate
copies are accepted only when their bytes are identical; conflicting versions
are a hard error. The default output is suitable for rmg_map_tool.py and
contains AdvMapMonsterShared records only. --all-object-shared additionally
writes a generic inventory for every object Shared href (510 in the reference
map), for footprint/occupancy work; it is not a monster verifier input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import xml.etree.ElementTree as ET


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def norm_href(value: str) -> str:
    path = value.split("#", 1)[0].replace("\\", "/").lstrip("/")
    parts = PurePosixPath(path).parts
    if not path or ".." in parts or path.endswith("/"):
        raise ValueError(f"unsafe or empty XDB href: {value!r}")
    return str(PurePosixPath(*parts))


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def shared_hrefs(map_path: Path, monsters_only: bool) -> list[str]:
    root = ET.parse(map_path).getroot()
    if local_name(root.tag) != "AdvMapDesc":
        raise ValueError(f"{map_path} has root {root.tag}, not AdvMapDesc")
    if monsters_only:
        nodes = root.findall(".//AdvMapMonster/Shared")
    else:
        objects = root.find("objects")
        if objects is None:
            raise ValueError(f"{map_path} has no objects element")
        nodes = [child for item in list(objects) if len(item)
                 for child in list(item[0]) if local_name(child.tag) == "Shared"]
    result = sorted({norm_href(node.get("href", "")) for node in nodes})
    if not result:
        raise ValueError("no Shared hrefs found")
    return result


def extracted_index(evidence_root: Path) -> dict[str, list[Path]]:
    files_root = evidence_root / "files"
    if not files_root.is_dir():
        raise ValueError(f"collector files directory not found: {files_root}")
    index: dict[str, list[Path]] = {}
    for path in files_root.rglob("*"):
        if not path.is_file() or path.suffix.lower() != ".xdb":
            continue
        relative = path.relative_to(files_root)
        parts = relative.parts
        if not parts:
            continue
        # archive_NNN_name/<game path> or loose_N_name/<game path>.
        if parts[0].startswith(("archive_", "loose_")) and len(parts) > 1:
            game_parts = parts[1:]
        else:
            game_parts = parts
        key = str(PurePosixPath(*game_parts)).replace("\\", "/").lstrip("/").lower()
        if ".." in PurePosixPath(key).parts:
            continue
        index.setdefault(key, []).append(path)
    for paths in index.values():
        paths.sort(key=lambda p: str(p).lower())
    return index


def relative_document(path: Path, output: Path) -> str:
    try:
        return path.resolve().relative_to(output.resolve().parent).as_posix()
    except ValueError:
        return str(path.resolve())


def build_records(hrefs: list[str], index: dict[str, list[Path]], output: Path,
                  monsters_only: bool) -> tuple[list[dict], list[dict], list[dict]]:
    records = []
    missing = []
    conflicts = []
    for href in hrefs:
        key = href.lower()
        candidates = index.get(key, [])
        if not candidates:
            missing.append({"href": href, "path": href})
            continue
        versions = {}
        for path in candidates:
            digest = sha256(path)
            versions.setdefault(digest, []).append(path)
        if len(versions) != 1:
            conflicts.append({
                "href": href,
                "versions": [{"sha256": digest,
                              "documents": [str(p) for p in paths]}
                             for digest, paths in sorted(versions.items())],
            })
            continue
        digest, paths = next(iter(versions.items()))
        document = paths[0]
        try:
            root = ET.parse(document).getroot()
        except (ET.ParseError, OSError) as exc:
            conflicts.append({"href": href, "error": f"{document}: {exc}"})
            continue
        root_tag = local_name(root.tag)
        if monsters_only and root_tag != "AdvMapMonsterShared":
            conflicts.append({"href": href, "error":
                              f"{document} has root {root_tag}, expected AdvMapMonsterShared"})
            continue
        record = {
            "href": href,
            "path": href,
            "document": relative_document(document, output),
            "bytes": document.stat().st_size,
            "sha256": digest,
            "root": root_tag,
            "sources": [relative_document(path, output) for path in paths],
        }
        if monsters_only:
            record["creature"] = (root.findtext("Creature") or "").strip()
        records.append(record)
    return records, missing, conflicts


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", required=True, type=Path, dest="map_path")
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--output", type=Path, help="monster shared-map JSON (default: EVIDENCE_ROOT/shared-map.json)")
    parser.add_argument("--all-object-shared", action="store_true",
                        help="also write EVIDENCE_ROOT/object-shared-map.json for every object Shared href")
    args = parser.parse_args(argv)
    evidence_root = args.evidence_root.resolve()
    output = (args.output or evidence_root / "shared-map.json").resolve()
    try:
        index = extracted_index(evidence_root)
        monster_hrefs = shared_hrefs(args.map_path.resolve(), True)
        records, missing, conflicts = build_records(monster_hrefs, index, output, True)
        report = {
            "schema": 1,
            "provenance": "Exact href/path lookup in files extracted by Collect_RMG_Evidence.ps1; identical duplicates allowed, conflicting versions rejected. No archive-order or document-order inference.",
            "map": {"path": str(args.map_path.resolve()), "sha256": sha256(args.map_path.resolve())},
            "evidence_root": str(evidence_root),
            "records": records,
            "missing": missing,
            "conflicts": conflicts,
        }
        object_report = None
        if args.all_object_shared:
            all_hrefs = shared_hrefs(args.map_path.resolve(), False)
            all_records, all_missing, all_conflicts = build_records(all_hrefs, index, output, False)
            object_report = {
                "schema": 1,
                "provenance": report["provenance"],
                "map": report["map"],
                "evidence_root": str(evidence_root),
                "scope": "Generic object Shared inventory for footprint/occupancy analysis; not an AdvMapMonsterShared verifier input.",
                "records": all_records,
                "missing": all_missing,
                "conflicts": all_conflicts,
            }
        write_json(output, report)
        if object_report is not None:
            write_json(evidence_root / "object-shared-map.json", object_report)
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "output": str(output),
        "monster_records": len(records),
        "missing": len(missing),
        "conflicts": len(conflicts),
        "object_records": None if object_report is None else len(object_report["records"]),
        "object_missing": None if object_report is None else len(object_report["missing"]),
        "object_conflicts": None if object_report is None else len(object_report["conflicts"]),
    }, indent=2))
    return 1 if missing or conflicts or (object_report is not None and
               (object_report["missing"] or object_report["conflicts"])) else 0


if __name__ == "__main__":
    raise SystemExit(main())
