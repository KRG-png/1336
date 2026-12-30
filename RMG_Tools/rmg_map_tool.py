#!/usr/bin/env python3
"""Read-only census and strict before/after checks for Heroes V RMG maps.

This tool does not generate or modify maps.  It uses only the Python standard
library.  A shared-map JSON file supplies the AdvMapMonsterShared document for
each monster Shared href; without it, primary creature enums and footprints
cannot be recovered from map.xdb because they are inherited from that document.

Examples:
  python rmg_map_tool.py census --map map.xdb \
      --shared-map neutral-shared-map.json --output census.json
  python rmg_map_tool.py verify --baseline-map before.xdb \
      --candidate-map after.xdb --shared-map neutral-shared-map.json \
      --output verification.json

The verifier intentionally requires an append-only semantic prefix.  It checks
map XML semantics, not byte formatting.  It does not prove terrain/passability,
minimap, LAN, hotseat, or save/load correctness; those need separate tests.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

SCHEMA = 1


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value) -> str:
    return sha256_bytes(canonical(value))


def norm_href(href: str) -> str:
    return href.split("#", 1)[0].replace("\\", "/").lstrip("/")


def integer(text, default=0):
    if text is None or not text.strip():
        return default
    return int(text.strip(), 0)


def boolean(text):
    return (text or "").strip().lower() == "true"


def semantic(element: ET.Element, skip_root_children=frozenset()):
    """Return a formatting-independent XML tuple, preserving child order."""
    children = tuple(
        semantic(child) for child in list(element)
        if child.tag not in skip_root_children
    )
    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        (element.text or "").strip(),
        children,
    )


def semantic_root(element: ET.Element, skip_root_children=frozenset()):
    """Semantic tuple with exclusions applied only to the root's direct children."""
    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        (element.text or "").strip(),
        tuple(semantic(child) for child in list(element)
              if child.tag not in skip_root_children),
    )


def file_record(path: Path):
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": sha256_file(path)}


def load_shared_map(path: Path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    records = data.get("records", [])
    result = {}
    for record in records:
        href = record["href"]
        key = norm_href(href)
        if key in result:
            raise ValueError(f"duplicate shared-map href: {key}")
        document = Path(record["document"])
        if not document.is_absolute():
            document = path.parent / document
        document = document.resolve()
        root = ET.parse(document).getroot()
        if root.tag != "AdvMapMonsterShared":
            raise ValueError(f"{document} has root {root.tag}, not AdvMapMonsterShared")
        item = dict(record)
        item.update({
            "resolved_document": str(document),
            "document_sha256": sha256_file(document),
            "root_creature": root.findtext("Creature", "").strip(),
            "root_semantic_fingerprint": digest(semantic(root)),
            "root": root,
        })
        result[key] = item
    return data, result


def tile_list(root: ET.Element, tag: str):
    parent = root.find(tag)
    if parent is None:
        return None
    result = []
    for item in parent.findall("Item"):
        result.append({"x": integer(item.findtext("x")),
                       "y": integer(item.findtext("y"))})
    return result


def footprint(root: ET.Element):
    marker = root.find("PossessionMarkerTile")
    return {
        "activeTiles": tile_list(root, "activeTiles"),
        "blockedTiles": tile_list(root, "blockedTiles"),
        "holeTiles": tile_list(root, "holeTiles"),
        "passableTiles": tile_list(root, "passableTiles"),
        "PossessionMarkerTile": None if marker is None else {
            "x": integer(marker.findtext("x")),
            "y": integer(marker.findtext("y")),
        },
        "WaterBased": boolean(root.findtext("WaterBased")),
        "ApplyHeroTrace": boolean(root.findtext("ApplyHeroTrace")),
        "TerrainAligned": boolean(root.findtext("TerrainAligned")),
        "FlyPassable": boolean(root.findtext("FlyPassable")),
    }


def without_root(record):
    return {k: v for k, v in record.items() if k != "root"}


def placement_key(item: ET.Element):
    """Identity of a clone: everything except item id and monster Pos."""
    body = item[0]
    item_attributes = tuple(sorted((k, v) for k, v in item.attrib.items() if k != "id"))
    return digest({
        "item_attributes": item_attributes,
        "body": semantic_root(body, {"Pos"}),
    })


def parse_map(path: Path, shared_records):
    raw = path.read_bytes()
    root = ET.fromstring(raw)
    if root.tag != "AdvMapDesc":
        raise ValueError(f"{path} has root {root.tag}, not AdvMapDesc")
    objects = root.find("objects")
    if objects is None:
        raise ValueError(f"{path} has no objects element")

    monsters = []
    non_monster = []
    empty_items = []
    type_counts = Counter()
    shared_counts = Counter()
    all_ids = set()
    duplicate_ids = []
    missing_ids = []

    for index, item in enumerate(list(objects)):
        item_id = item.get("id", "")
        if not len(item):
            # Empty placeholders commonly have no id; they are not objects and
            # must not be reported as duplicate object identifiers.
            empty_items.append({"index": index, "id": item_id})
            continue
        if not item_id:
            missing_ids.append(index)
        if item_id in all_ids:
            duplicate_ids.append(item_id)
        all_ids.add(item_id)
        body = item[0]
        type_counts[body.tag] += 1
        shared = body.find("Shared")
        href = "" if shared is None else shared.get("href", "")
        if href:
            shared_counts[norm_href(href)] += 1
        if body.tag != "AdvMapMonster":
            non_monster.append({
                "index": index, "id": item_id,
                "fingerprint": digest(semantic(item)),
            })
            continue

        key = norm_href(href)
        if key not in shared_records:
            raise ValueError(f"monster {item_id} has no shared-map record for {href}")
        shared_record = shared_records[key]
        shared_root = shared_record["root"]
        pos = body.find("Pos")
        position = {
            "x": integer(None if pos is None else pos.findtext("x")),
            "y": integer(None if pos is None else pos.findtext("y")),
            "z": integer(None if pos is None else pos.findtext("z")),
        }
        floor = integer(body.findtext("Floor"))
        primary = {
            "slot": 0,
            "creature": shared_record["root_creature"],
            "mode": "Custom",
            "custom": boolean(body.findtext("Custom")),
            "amount": integer(body.findtext("Amount")),
            "amount2": integer(body.findtext("Amount2")),
        }
        slots = [primary]
        additional = []
        additional_parent = body.find("AdditionalStacks")
        if additional_parent is not None:
            for additional_index, stack in enumerate(additional_parent.findall("Item"), 1):
                slot = {
                    "slot": additional_index,
                    "creature": stack.findtext("Creature", "").strip(),
                    "mode": "CustomAmount",
                    "custom": boolean(stack.findtext("CustomAmount")),
                    "amount": integer(stack.findtext("Amount")),
                    "amount2": integer(stack.findtext("Amount2")),
                }
                slots.append(slot)
                additional.append(slot)

        monster = {
            "index": index,
            "item_id": item_id,
            "item_href": item.get("href", ""),
            "position": position,
            "floor": floor,
            "rot": body.findtext("Rot", "").strip(),
            "shared_href": href,
            "shared_document": shared_record["document"],
            "shared_document_sha256": shared_record["document_sha256"],
            "shared_semantic_fingerprint": shared_record["root_semantic_fingerprint"],
            "primary": primary,
            "additional_stacks": additional,
            "army_slots": slots,
            "army_fingerprint": digest(slots),
            "object_fingerprint": digest(semantic(item)),
            "placement_fingerprint": placement_key(item),
            "footprint": footprint(shared_root),
        }
        monsters.append(monster)

    positions = [(m["position"]["x"], m["position"]["y"], m["position"]["z"],
                  m["floor"]) for m in monsters]
    primary_sum = sum(m["primary"]["amount"] for m in monsters)
    additional_sum = sum(s["amount"] for m in monsters for s in m["additional_stacks"])
    primary_amount2 = sum(m["primary"]["amount2"] for m in monsters)
    additional_amount2 = sum(s["amount2"] for m in monsters for s in m["additional_stacks"])
    template = root.find(".//sRMGProps/InitialParams/Template")
    seed = root.find(".//sRMGProps/RMGstartseed")

    # Hash actual non-monster objects only. Empty items are reported separately
    # and may be consumed by an append-only generator without changing an object.
    non_monster_material = [[x["index"], x["id"], x["fingerprint"]] for x in non_monster]
    result = {
        "schema": SCHEMA,
        "map": file_record(path),
        "settings": {
            "tile_x": integer(root.findtext("TileX")),
            "tile_y": integer(root.findtext("TileY")),
            "has_underground": root.findtext("HasUnderground", "").strip(),
            "has_surface": root.findtext("HasSurface", "").strip(),
            "initial_floor": integer(root.findtext("InitialFloor")),
            "seed": None if seed is None else seed.text.strip(),
            "template": None if template is None else template.get("href", ""),
            "map_settings_fingerprint": digest(semantic_root(root, {"objects"})),
        },
        "summary": {
            "object_items": len(list(objects)),
            "nonempty_objects": sum(type_counts.values()),
            "empty_items": len(empty_items),
            "object_type_counts": dict(sorted(type_counts.items())),
            "shared_references": sum(shared_counts.values()),
            "unique_shared_paths": len(shared_counts),
            "monster_count": len(monsters),
            "unique_monster_positions": len(set(positions)),
            "duplicate_item_ids": duplicate_ids,
            "nonempty_items_missing_ids": missing_ids,
            "army_slots": sum(len(m["army_slots"]) for m in monsters),
            "additional_slots": sum(len(m["additional_stacks"]) for m in monsters),
            "primary_amount_sum": primary_sum,
            "additional_amount_sum": additional_sum,
            "total_amount_sum": primary_sum + additional_sum,
            "primary_amount2_sum": primary_amount2,
            "additional_amount2_sum": additional_amount2,
            "custom_primary_count": sum(m["primary"]["custom"] for m in monsters),
            "custom_additional_count": sum(s["custom"] for m in monsters for s in m["additional_stacks"]),
            "non_monster_objects_fingerprint": digest(non_monster_material),
            "original_items_prefix_fingerprint": digest(semantic(objects)),
        },
        "empty_items": empty_items,
        "non_monster_objects": non_monster,
        "shared_footprint_coverage": {
            "monster_hrefs_covered": len({norm_href(m["shared_href"]) for m in monsters}),
            "all_map_shared_paths": len(shared_counts),
            "scope": "AdvMapMonsterShared records only; other object footprints are not supplied",
        },
        "monsters": monsters,
    }
    return root, objects, result


def public_census(census, shared_data, shared_path: Path):
    result = dict(census)
    result["shared_map"] = {
        **file_record(shared_path),
        "provenance": shared_data.get("provenance", "unspecified"),
        "records": [without_root(x) for x in shared_data.get("records", [])],
    }
    # Root elements are runtime-only and must never be serialized.
    result["monsters"] = [dict(m) for m in census["monsters"]]
    return result


def command_census(args):
    shared_path = Path(args.shared_map).resolve()
    shared_data, shared_records = load_shared_map(shared_path)
    _, _, census = parse_map(Path(args.map).resolve(), shared_records)
    output = public_census(census, shared_data, shared_path)
    text = json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    s = census["summary"]
    print(json.dumps({
        "map_sha256": census["map"]["sha256"],
        "monsters": s["monster_count"],
        "unique_positions": s["unique_monster_positions"],
        "army_slots": s["army_slots"],
        "total_amount": s["total_amount_sum"],
        "amount2_sum": s["primary_amount2_sum"] + s["additional_amount2_sum"],
        "shared_paths": s["unique_shared_paths"],
        "monster_shared_coverage": census["shared_footprint_coverage"],
    }, indent=2))
    return 0


def check(checks, name, passed, core=True, **details):
    checks.append({"name": name, "pass": bool(passed), "core": core, "details": details})


def command_verify(args):
    shared_path = Path(args.shared_map).resolve()
    shared_data, shared_records = load_shared_map(shared_path)
    baseline_root, baseline_objects, baseline = parse_map(Path(args.baseline_map).resolve(), shared_records)
    candidate_root, candidate_objects, candidate = parse_map(Path(args.candidate_map).resolve(), shared_records)
    checks = []
    b_items = list(baseline_objects)
    c_items = list(candidate_objects)
    b_monsters = baseline["monsters"]
    c_monsters = candidate["monsters"]
    multiplier = args.multiplier
    expected_monsters = len(b_monsters) * multiplier
    extra_count = len(c_monsters) - len(b_monsters)

    check(checks, "candidate_monster_count", len(c_monsters) == expected_monsters,
          expected=expected_monsters, actual=len(c_monsters))
    check(checks, "exact_additional_monster_count", extra_count == len(b_monsters) * (multiplier - 1),
          expected=len(b_monsters) * (multiplier - 1), actual=extra_count)
    check(checks, "map_settings_unchanged",
          baseline["settings"]["map_settings_fingerprint"] == candidate["settings"]["map_settings_fingerprint"],
          baseline=baseline["settings"]["map_settings_fingerprint"],
          candidate=candidate["settings"]["map_settings_fingerprint"])
    check(checks, "seed_and_template_unchanged",
          all(baseline["settings"][k] == candidate["settings"][k] for k in ("seed", "template")),
          baseline={k: baseline["settings"][k] for k in ("seed", "template")},
          candidate={k: candidate["settings"][k] for k in ("seed", "template")})

    prefix_length = min(len(b_items), len(c_items))
    prefix_mismatches = []
    prefix_equal = len(c_items) >= len(b_items)
    for i in range(prefix_length):
        if semantic(b_items[i]) != semantic(c_items[i]):
            prefix_equal = False
            prefix_mismatches.append(i)
            if len(prefix_mismatches) >= 20:
                break
    check(checks, "all_baseline_items_are_unchanged_semantic_prefix",
          prefix_equal and not prefix_mismatches,
          baseline_items=len(b_items), candidate_items=len(c_items),
          first_mismatches=prefix_mismatches)

    extra_items = c_items[len(b_items):] if len(c_items) >= len(b_items) else []
    check(checks, "all_appended_items_are_monsters",
          len(extra_items) == extra_count and all(len(x) and x[0].tag == "AdvMapMonster" for x in extra_items),
          appended_items=len(extra_items))

    baseline_ids = {x.get("id", "") for x in b_items}
    extra_ids = [x.get("id", "") for x in extra_items]
    check(checks, "appended_item_ids_unique_and_new",
          len(extra_ids) == len(set(extra_ids)) and not baseline_ids.intersection(extra_ids) and "" not in extra_ids,
          count=len(extra_ids), unique=len(set(extra_ids)))

    baseline_placement = Counter(placement_key(x) for x in b_items if len(x) and x[0].tag == "AdvMapMonster")
    extra_placement = Counter(placement_key(x) for x in extra_items if len(x) and x[0].tag == "AdvMapMonster")
    check(checks, "each_original_settings_and_army_record_cloned_exactly_once",
          extra_placement == baseline_placement,
          baseline_distinct=len(baseline_placement), extra_distinct=len(extra_placement),
          missing=sum((baseline_placement - extra_placement).values()),
          unexpected=sum((extra_placement - baseline_placement).values()))

    baseline_armies = Counter(m["army_fingerprint"] for m in b_monsters)
    candidate_armies = Counter(m["army_fingerprint"] for m in c_monsters)
    expected_armies = Counter({k: v * multiplier for k, v in baseline_armies.items()})
    check(checks, "army_slot_multiset_exactly_multiplied", candidate_armies == expected_armies,
          baseline_slots=baseline["summary"]["army_slots"],
          candidate_slots=candidate["summary"]["army_slots"],
          expected_slots=baseline["summary"]["army_slots"] * multiplier)
    check(checks, "army_amounts_exactly_multiplied",
          candidate["summary"]["total_amount_sum"] == baseline["summary"]["total_amount_sum"] * multiplier and
          candidate["summary"]["primary_amount2_sum"] == baseline["summary"]["primary_amount2_sum"] * multiplier and
          candidate["summary"]["additional_amount2_sum"] == baseline["summary"]["additional_amount2_sum"] * multiplier,
          baseline_amount=baseline["summary"]["total_amount_sum"],
          candidate_amount=candidate["summary"]["total_amount_sum"],
          expected_amount=baseline["summary"]["total_amount_sum"] * multiplier)

    def pos_key(m):
        p = m["position"]
        return p["x"], p["y"], p["z"], m["floor"]

    baseline_positions = {pos_key(m) for m in b_monsters}
    extra_monsters = c_monsters[len(b_monsters):]
    extra_positions = [pos_key(m) for m in extra_monsters]
    all_positions = [pos_key(m) for m in c_monsters]
    width = baseline["settings"]["tile_x"]
    height = baseline["settings"]["tile_y"]
    out_of_bounds = [p for p in extra_positions if not (0 <= p[0] < width and 0 <= p[1] < height)]
    check(checks, "appended_positions_unique_and_disjoint_from_baseline",
          len(extra_positions) == len(set(extra_positions)) and
          not baseline_positions.intersection(extra_positions) and
          len(all_positions) == len(set(all_positions)),
          appended=len(extra_positions), unique_appended=len(set(extra_positions)),
          collisions_with_baseline=len(baseline_positions.intersection(extra_positions)))
    check(checks, "appended_positions_inside_map_bounds", not out_of_bounds,
          width=width, height=height, out_of_bounds=out_of_bounds[:20])
    check(checks, "no_duplicate_or_missing_item_ids_anywhere",
          not candidate["summary"]["duplicate_item_ids"] and not candidate["summary"]["nonempty_items_missing_ids"],
          duplicates=candidate["summary"]["duplicate_item_ids"][:20],
          missing=candidate["summary"]["nonempty_items_missing_ids"][:20])

    # These are deliberately reported, never silently treated as proven.
    check(checks, "terrain_passability_and_all_object_occupancy", False, core=False,
          status="NOT CHECKED by this XML verifier; requires GroundTerrain.bin and all object Shared records")
    check(checks, "minimap_regeneration", False, core=False,
          status="NOT CHECKED; requires runtime/map-file inspection")
    check(checks, "lan_hotseat_save_load_runtime", False, core=False,
          status="NOT CHECKED; requires Windows game runtime tests")

    result = {
        "schema": SCHEMA,
        "baseline_map": baseline["map"],
        "candidate_map": candidate["map"],
        "shared_map": file_record(shared_path),
        "shared_map_provenance": shared_data.get("provenance", "unspecified"),
        "multiplier": multiplier,
        "baseline_summary": baseline["summary"],
        "candidate_summary": candidate["summary"],
        "checks": checks,
        "core_xml_checks_pass": all(x["pass"] for x in checks if x["core"]),
        "all_checks_pass": all(x["pass"] for x in checks),
        "scope_caveat": "False runtime/occupancy checks are explicit unperformed checks, not observed game failures.",
    }
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    for item in checks:
        print(("PASS " if item["pass"] else "FAIL/OPEN ") + item["name"])
    return 0 if result["core_xml_checks_pass"] else 1


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    census = sub.add_parser("census", help="write a read-only map/army/footprint census")
    census.add_argument("--map", required=True)
    census.add_argument("--shared-map", required=True)
    census.add_argument("--output")
    census.set_defaults(func=command_census)
    verify = sub.add_parser("verify", help="strictly compare baseline and candidate maps")
    verify.add_argument("--baseline-map", required=True)
    verify.add_argument("--candidate-map", required=True)
    verify.add_argument("--shared-map", required=True)
    verify.add_argument("--multiplier", type=int, default=2)
    verify.add_argument("--output")
    verify.set_defaults(func=command_verify)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if hasattr(args, "multiplier") and args.multiplier < 2:
        raise ValueError("multiplier must be at least 2")
    return args.func(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
