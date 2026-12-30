#!/usr/bin/env python3
"""Integration tests for rmg_map_tool.py using temporary synthetic maps.

Run from any directory with:
    python RMG_Tools/test_rmg_map_tool.py

The repository map is read-only. Large candidate fixtures are created in a
temporary directory and removed automatically. No game files are needed.
"""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "RMGTemp/CurrentMap/map.xdb"
TOOL = ROOT / "RMG_Tools/rmg_map_tool.py"
SHARED = ROOT / "RMG_Tools/evidence/neutral-shared-map.json"
OPEN_CHECKS = {
    "terrain_passability_and_all_object_occupancy",
    "minimap_regeneration",
    "lan_hotseat_save_load_runtime",
}


def write_map(root, original_objects, items, path):
    result = copy.deepcopy(root)
    objects = result.find("objects")
    attributes = dict(objects.attrib)
    objects.clear()
    objects.attrib.update(attributes)
    objects.extend(items)
    ET.ElementTree(result).write(path, encoding="UTF-8", xml_declaration=True)


def verify(case, candidate, temp, expected_rc, expected_core_failures):
    output = temp / f"{case}-verification.json"
    command = [
        sys.executable, str(TOOL), "verify",
        "--baseline-map", str(BASE), "--candidate-map", str(candidate),
        "--shared-map", str(SHARED), "--output", str(output),
    ]
    process = subprocess.run(command, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
    data = json.loads(output.read_text(encoding="utf-8"))
    core_failures = {x["name"] for x in data["checks"] if x["core"] and not x["pass"]}
    open_failures = {x["name"] for x in data["checks"] if not x["core"] and not x["pass"]}
    print(f"{case}: rc={process.returncode}; core failures={sorted(core_failures)}")
    assert process.returncode == expected_rc, (case, process.stdout)
    assert core_failures == expected_core_failures, (case, core_failures)
    assert open_failures == OPEN_CHECKS, (case, open_failures)
    return data


def main():
    tree = ET.parse(BASE)
    root = tree.getroot()
    objects = root.find("objects")
    original = list(objects)
    monsters = [x for x in original if len(x) and x[0].tag == "AdvMapMonster"]
    assert len(monsters) == 372

    used = set()
    for monster in monsters:
        body = monster[0]
        pos = body.find("Pos")
        used.add((int(pos.findtext("x")), int(pos.findtext("y")),
                  int(pos.findtext("z")), int(body.findtext("Floor"))))
    free = [(x, y) for y in range(256) for x in range(256)
            if (x, y, 0, 0) not in used]
    assert len(free) >= len(monsters)

    clones = []
    for index, monster in enumerate(monsters):
        clone = copy.deepcopy(monster)
        clone.set("id", f"item_synthetic_clone_{index:04d}")
        pos = clone[0].find("Pos")
        x, y = free[index]
        pos.find("x").text = str(x)
        pos.find("y").text = str(y)
        pos.find("z").text = "0"
        clones.append(clone)

    with tempfile.TemporaryDirectory(prefix="rmg-map-tool-test-") as directory:
        temp = Path(directory)
        valid = temp / "valid-double.xdb"
        write_map(root, original, original + clones, valid)
        data = verify("valid", valid, temp, 0, set())
        assert data["candidate_summary"]["monster_count"] == 744
        assert data["candidate_summary"]["army_slots"] == 1540
        assert data["candidate_summary"]["total_amount_sum"] == 62484
        assert data["core_xml_checks_pass"] is True
        assert data["all_checks_pass"] is False  # runtime/occupancy remain open

        bad_clones = copy.deepcopy(clones)
        amount = bad_clones[0][0].find("Amount")
        amount.text = str(int(amount.text) + 1)
        bad_army = temp / "bad-army.xdb"
        write_map(root, original, original + bad_clones, bad_army)
        verify("bad-army", bad_army, temp, 1, {
            "each_original_settings_and_army_record_cloned_exactly_once",
            "army_slot_multiset_exactly_multiplied",
            "army_amounts_exactly_multiplied",
        })

        bad_original = copy.deepcopy(original)
        first = next(x for x in bad_original if len(x) and x[0].tag == "AdvMapMonster")
        first[0].find("Amount").text = "999999"
        bad_original_path = temp / "bad-original.xdb"
        write_map(root, original, bad_original + clones, bad_original_path)
        verify("bad-original", bad_original_path, temp, 1, {
            "all_baseline_items_are_unchanged_semantic_prefix",
            "army_slot_multiset_exactly_multiplied",
            "army_amounts_exactly_multiplied",
        })

        bad_clones = copy.deepcopy(clones)
        source = monsters[0][0].find("Pos")
        destination = bad_clones[0][0].find("Pos")
        for tag in ("x", "y", "z"):
            destination.find(tag).text = source.findtext(tag)
        bad_position = temp / "bad-position.xdb"
        write_map(root, original, original + bad_clones, bad_position)
        verify("bad-position", bad_position, temp, 1, {
            "appended_positions_unique_and_disjoint_from_baseline",
        })

        bad_insert = temp / "bad-insert.xdb"
        write_map(root, original, [clones[0]] + original + clones[1:], bad_insert)
        process_output = temp / "bad-insert-verification.json"
        command = [
            sys.executable, str(TOOL), "verify", "--baseline-map", str(BASE),
            "--candidate-map", str(bad_insert), "--shared-map", str(SHARED),
            "--output", str(process_output),
        ]
        process = subprocess.run(command, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
        data = json.loads(process_output.read_text(encoding="utf-8"))
        failures = {x["name"] for x in data["checks"] if x["core"] and not x["pass"]}
        print(f"bad-insert: rc={process.returncode}; core failures={sorted(failures)}")
        assert process.returncode == 1
        assert "all_baseline_items_are_unchanged_semantic_prefix" in failures
        assert "all_appended_items_are_monsters" in failures

    print("ALL SYNTHETIC TEST EXPECTATIONS MET")
    print("Runtime, terrain/occupancy, and minimap checks remain intentionally open.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
