import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

import build_shared_map as tool


MONSTER = """<AdvMapMonsterShared><Creature>CREATURE_TEST</Creature><activeTiles><Item><x>1</x><y>2</y></Item></activeTiles></AdvMapMonsterShared>"""
OTHER = """<AdvMapStaticShared><activeTiles><Item><x>3</x><y>4</y></Item></activeTiles></AdvMapStaticShared>"""
MAP = """<AdvMapDesc><objects>
<Item id="item_1"><AdvMapMonster><Shared href="/MapObjects/Test/Monster.xdb#xpointer(/AdvMapMonsterShared)" /></AdvMapMonster></Item>
<Item id="item_2"><AdvMapStatic><Shared href="/MapObjects/Test/Static.xdb#xpointer(/AdvMapStaticShared)" /></AdvMapStatic></Item>
</objects></AdvMapDesc>"""


class BuildSharedMapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.map_path = self.root / "map.xdb"
        self.map_path.write_text(MAP, encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def put(self, archive, relative, text):
        path = self.evidence / "files" / archive / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_exact_lookup_and_identical_duplicates(self):
        self.put("archive_001_data", "MapObjects/Test/Monster.xdb", MONSTER)
        self.put("archive_002_data", "MapObjects/Test/Monster.xdb", MONSTER)
        self.put("archive_001_data", "MapObjects/Test/Static.xdb", OTHER)
        output = self.evidence / "shared-map.json"
        rc = tool.main(["--map", str(self.map_path), "--evidence-root", str(self.evidence),
                        "--output", str(output), "--all-object-shared"])
        self.assertEqual(rc, 0)
        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(len(data["records"]), 1)
        self.assertEqual(data["records"][0]["creature"], "CREATURE_TEST")
        self.assertEqual(len(data["records"][0]["sources"]), 2)
        objects = json.loads((self.evidence / "object-shared-map.json").read_text(encoding="utf-8"))
        self.assertEqual(len(objects["records"]), 2)
        self.assertEqual({r["root"] for r in objects["records"]},
                         {"AdvMapMonsterShared", "AdvMapStaticShared"})

    def test_conflicting_versions_fail_closed(self):
        self.put("archive_001_data", "MapObjects/Test/Monster.xdb", MONSTER)
        self.put("archive_002_data", "MapObjects/Test/Monster.xdb",
                 MONSTER.replace("CREATURE_TEST", "CREATURE_OTHER"))
        rc = tool.main(["--map", str(self.map_path), "--evidence-root", str(self.evidence)])
        self.assertEqual(rc, 1)
        data = json.loads((self.evidence / "shared-map.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["conflicts"]), 1)
        self.assertEqual(data["records"], [])

    def test_missing_and_wrong_root_fail_closed(self):
        self.put("archive_001_data", "MapObjects/Test/Monster.xdb", OTHER)
        rc = tool.main(["--map", str(self.map_path), "--evidence-root", str(self.evidence)])
        self.assertEqual(rc, 1)
        data = json.loads((self.evidence / "shared-map.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["conflicts"]), 1)
        self.assertIn("expected AdvMapMonsterShared", data["conflicts"][0]["error"])

    def test_parent_href_is_rejected(self):
        self.map_path.write_text(MAP.replace("/MapObjects/Test/Monster.xdb", "/../Monster.xdb"), encoding="utf-8")
        with self.assertRaises(ValueError):
            tool.shared_hrefs(self.map_path, True)


if __name__ == "__main__":
    unittest.main()
