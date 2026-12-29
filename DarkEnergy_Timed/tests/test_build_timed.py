import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

TEST_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST_DIR.parent))
sys.path.insert(0, str(TEST_DIR))

from build_timed import BuildError, build  # noqa: E402
from data_mod import TARGET_IN_PAK  # noqa: E402
from test_data_mod import SAMPLE  # noqa: E402
from test_native_patch import make_layout, make_pe  # noqa: E402


class BuildTimedTests(unittest.TestCase):
    def test_staged_build_outputs_manifest_and_leaves_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "H5_Game.exe"
            pak = root / "a2p1-data.pak"
            layout_path = root / "layout.json"
            output = root / "dist"
            source = make_pe()
            exe.write_bytes(source)
            with zipfile.ZipFile(pak, "w") as archive:
                archive.writestr(TARGET_IN_PAK, SAMPLE)
            layout = make_layout(source)
            layout["pak_sha256"] = hashlib.sha256(pak.read_bytes()).hexdigest()
            layout_path.write_text(json.dumps(layout), encoding="utf-8")
            args = SimpleNamespace(exe=exe, pak=pak, layout=layout_path, output_dir=output)
            manifest = build(args)
            self.assertEqual(exe.read_bytes(), source)
            self.assertTrue((output / "H5_Game_Timed.exe").is_file())
            self.assertTrue((output / "DarkEnergy_Timed.h5u").is_file())
            saved = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["curve"]["base"], 200)
            self.assertEqual(saved["curve"]["step"], 1000)
            self.assertEqual(saved["curve"]["interval_elapsed_days"], 7)
            self.assertEqual(saved["curve"]["timed_limit"], 30000)
            self.assertEqual(saved["curve"]["final_increment"], 800)
            self.assertIn("not capped by 30000", saved["curve"]["additional_terms"])
            self.assertEqual(saved["curve"]["schedule"][-2]["elapsed_day"], 203)
            self.assertEqual(saved["curve"]["schedule"][-2]["timed_base"], 29200)
            self.assertEqual(saved["curve"]["schedule"][-1]["increment"], 800)
            self.assertEqual(saved["curve"]["schedule"][-1]["lua_day"], 211)
            self.assertEqual(saved["source_exe_sha256"], hashlib.sha256(source).hexdigest())
            self.assertEqual(manifest["target"], "synthetic test only")

    def test_native_only_needs_no_pak_and_marks_missing_data_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "H5_Game.exe"
            layout_path = root / "layout.json"
            output = root / "dist"
            source = make_pe()
            exe.write_bytes(source)
            layout = make_layout(source)
            layout["verification"] = {"runtime_tested": False, "target_identity_confirmed": False}
            layout_path.write_text(json.dumps(layout), encoding="utf-8")
            args = SimpleNamespace(
                exe=exe,
                pak=None,
                layout=layout_path,
                output_dir=output,
                native_only=True,
            )
            manifest = build(args)
            self.assertEqual(exe.read_bytes(), source)
            self.assertTrue((output / "H5_Game_Timed.exe").is_file())
            self.assertFalse((output / "DarkEnergy_Timed.h5u").exists())
            self.assertEqual(manifest["mode"], "native-only")
            self.assertIsNone(manifest["data_mod"])
            self.assertIsNone(manifest["source_pak_sha256"])
            self.assertTrue(any("no H5U" in warning for warning in manifest["warnings"]))
            self.assertTrue(any("Runtime gameplay" in warning for warning in manifest["warnings"]))
            saved = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["mode"], "native-only")

    def test_pak_is_required_unless_native_only_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "H5_Game.exe"
            layout_path = root / "layout.json"
            source = make_pe()
            exe.write_bytes(source)
            layout_path.write_text(json.dumps(make_layout(source)), encoding="utf-8")
            args = SimpleNamespace(
                exe=exe,
                pak=None,
                layout=layout_path,
                output_dir=root / "dist",
                native_only=False,
            )
            with self.assertRaisesRegex(BuildError, "native-only"):
                build(args)
            self.assertFalse((root / "dist" / "H5_Game_Timed.exe").exists())

            args.native_only = True
            args.pak = root / "unused.pak"
            with self.assertRaisesRegex(BuildError, "not used"):
                build(args)
            self.assertFalse((root / "dist" / "H5_Game_Timed.exe").exists())

    def test_layout_must_pin_pak(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "H5_Game.exe"
            pak = root / "a2p1-data.pak"
            layout_path = root / "layout.json"
            source = make_pe()
            exe.write_bytes(source)
            with zipfile.ZipFile(pak, "w") as archive:
                archive.writestr(TARGET_IN_PAK, SAMPLE)
            layout_path.write_text(json.dumps(make_layout(source)), encoding="utf-8")
            args = SimpleNamespace(exe=exe, pak=pak, layout=layout_path, output_dir=root / "dist")
            with self.assertRaisesRegex(BuildError, "pak_sha256"):
                build(args)
            self.assertFalse((root / "dist" / "H5_Game_Timed.exe").exists())


if __name__ == "__main__":
    unittest.main()
