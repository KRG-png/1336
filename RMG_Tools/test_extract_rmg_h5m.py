import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import extract_rmg_h5m as tool


MAP = """<AdvMapDesc>
  <sRMGProps><RMGstartseed>1798560000</RMGstartseed><InitialParams>
    <MapName>test map</MapName><Template href=\"/RMG/Templates/Test.xdb#xpointer(/RMGTemplate)\" />
    <ResourceMultiplier>RESOURCE_LITTLE</ResourceMultiplier><ExpMultiplier>EXP_LITTLE</ExpMultiplier>
  </InitialParams></sRMGProps>
  <objects>
    <Item id=\"item_1\"><AdvMapMonster><Pos><x>1</x><y>2</y><z>0</z></Pos><Floor>0</Floor><Amount>10</Amount>
      <AdditionalStacks><Item><Creature>CREATURE_A</Creature><Amount>5</Amount></Item></AdditionalStacks>
    </AdvMapMonster></Item>
    <Item id=\"item_2\"><AdvMapMonster><Pos><x>3</x><y>4</y><z>0</z></Pos><Floor>0</Floor><Amount>7</Amount></AdvMapMonster></Item>
  </objects>
</AdvMapDesc>"""


class ExtractH5MTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "input.h5m"
        self.output = self.root / "out"

    def tearDown(self):
        self.temp.cleanup()

    def make_archive(self, entries):
        with zipfile.ZipFile(self.source, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, value in entries.items():
                archive.writestr(name, value)

    def valid_entries(self):
        return {
            "Maps/RMG/GUID/map.xdb": MAP,
            "Maps/RMG/GUID/GroundTerrain.bin": b"terrain",
            "Maps/RMG/GUID/map-tag.xdb": "<AdvMapDescTag/>",
            "Maps/RMG/GUID/minimap_floor_01.dds": b"dds",
            "Unrelated/ignore.txt": b"do not extract",
        }

    def test_extracts_map_directory_and_reports_census(self):
        self.make_archive(self.valid_entries())
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        report = tool.extract_h5m(self.source, self.output)
        self.assertEqual(before, hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(report["census"]["monster_count"], 2)
        self.assertEqual(report["census"]["army_slots"], 3)
        self.assertEqual(report["census"]["total_amount_sum"], 22)
        self.assertEqual(report["census"]["seed"], "1798560000")
        self.assertEqual(report["census"]["exp_multiplier"], "EXP_LITTLE")
        self.assertTrue((self.output / "CurrentMap/map.xdb").is_file())
        self.assertTrue((self.output / "CurrentMap/GroundTerrain.bin").is_file())
        self.assertFalse((self.output / "CurrentMap/Unrelated/ignore.txt").exists())
        self.assertFalse((self.output / "Unrelated/ignore.txt").exists())
        on_disk = json.loads((self.output / "extraction.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["map_path"], str(self.output / "CurrentMap/map.xdb"))
        self.assertEqual(on_disk["source_archive_sha256"], before)
        self.assertEqual(len(on_disk["files"]), 4)

    def test_multiple_map_xdb_fail_closed(self):
        entries = self.valid_entries()
        entries["Maps/RMG/OTHER/map.xdb"] = MAP
        self.make_archive(entries)
        with self.assertRaisesRegex(tool.ExtractionError, "exactly one"):
            tool.extract_h5m(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_missing_map_xdb_fail_closed(self):
        self.make_archive({"Maps/RMG/GUID/map-tag.xdb": "<AdvMapDescTag/>"})
        with self.assertRaisesRegex(tool.ExtractionError, "exactly one"):
            tool.extract_h5m(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_parent_traversal_is_rejected_before_extraction(self):
        entries = self.valid_entries()
        entries["Maps/RMG/GUID/../escape.txt"] = b"bad"
        self.make_archive(entries)
        with self.assertRaisesRegex(tool.ExtractionError, "traversal"):
            tool.extract_h5m(self.source, self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.root / "escape.txt").exists())

    def test_case_insensitive_duplicate_output_is_rejected(self):
        entries = self.valid_entries()
        entries["Maps/RMG/GUID/MAP-TAG.XDB"] = "<AdvMapDescTag/>"
        self.make_archive(entries)
        with self.assertRaisesRegex(tool.ExtractionError, "duplicate"):
            tool.extract_h5m(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_existing_output_is_never_overwritten(self):
        self.make_archive(self.valid_entries())
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(tool.ExtractionError, "already exists"):
            tool.extract_h5m(self.source, self.output)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_repository_reference_census_when_available(self):
        reference = Path(__file__).resolve().parents[1] / "RMGTemp/CurrentMap/map.xdb"
        if not reference.is_file():
            self.skipTest("repository reference map is not included in the evidence ZIP")
        with zipfile.ZipFile(self.source, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(reference, "Maps/RMG/GUID/map.xdb")
            archive.writestr("Maps/RMG/GUID/GroundTerrain.bin", b"terrain")
        report = tool.extract_h5m(self.source, self.output)
        self.assertEqual(report["census"]["monster_count"], 372)
        self.assertEqual(report["census"]["unique_monster_positions"], 372)
        self.assertEqual(report["census"]["army_slots"], 770)
        self.assertEqual(report["census"]["total_amount_sum"], 31242)
        self.assertEqual(report["census"]["seed"], "1798560000")
        self.assertEqual(report["census"]["resource_multiplier"], "RESOURCE_LITTLE")
        self.assertEqual(report["census"]["exp_multiplier"], "EXP_LITTLE")


if __name__ == "__main__":
    unittest.main()
