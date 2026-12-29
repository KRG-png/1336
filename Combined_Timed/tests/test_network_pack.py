# -*- coding: utf-8 -*-
"""Tests for the private-LAN package and its offline preflight."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
NETWORK = HERE / "network"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(NETWORK))

import build_network_pack as pack_builder  # noqa: E402
import network_preflight as preflight  # noqa: E402

EXPECTED_PACK_SHA256 = "f787ab9bbf2d14226ce8cd12380c9830e9e6c81780db345d6a192c6efacfc713"


class NetworkPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.combined = ROOT / "H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe"
        cls.original = ROOT / "H5_Game.exe"
        cls.timed_only = ROOT / "H5_Game_Timed_EXPERIMENTAL_NOT_READY.exe"
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.zip_path = Path(cls.temporary.name) / "pack.zip"
        cls.sidecar_path = Path(cls.temporary.name) / "pack.zip.sha256"
        cls.pack_report = pack_builder.build_pack(cls.zip_path, cls.sidecar_path)

    def test_manifest_matches_target_and_actual_candidate(self) -> None:
        manifest = json.loads((NETWORK / "network-manifest.json").read_text(encoding="utf-8"))
        target = json.loads((HERE / "target.json").read_text(encoding="utf-8"))
        candidate = manifest["candidate"]
        self.assertEqual(candidate["sha256"], target["combined_exe_sha256"])
        self.assertEqual(candidate["size"], target["combined_size"])
        self.assertEqual(candidate["original_exe_sha256"], target["source_exe_sha256"])
        data = self.combined.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), candidate["sha256"])
        self.assertEqual(len(data), candidate["size"])
        self.assertEqual(manifest["offline_validation"]["status"], "user_reported_working")
        self.assertFalse(manifest["network_validation"]["lan_tested"])
        self.assertFalse(manifest["network_validation"]["ready"])

    def test_preflight_accepts_exact_pair_without_claiming_network_readiness(self) -> None:
        report = preflight.preflight(self.combined, self.original, [self.original], "PC1")
        self.assertEqual(report["status"], "pass")
        self.assertTrue(report["file_preflight_passed"])
        self.assertTrue(all(check["passed"] for check in report["checks"]))
        self.assertFalse(report["network_tested"])
        self.assertFalse(report["lan_tested"])
        self.assertFalse(report["desync_tested"])
        self.assertFalse(report["ready_for_network"])
        self.assertNotIn(str(ROOT), json.dumps(report))

    def test_preflight_rejects_timed_only_game_exe(self) -> None:
        report = preflight.preflight(self.timed_only, self.original, [])
        self.assertEqual(report["status"], "fail")
        checks = {check["check"]: check for check in report["checks"]}
        self.assertFalse(checks["game_exe"]["passed"])
        self.assertTrue(checks["original_exe"]["passed"])
        self.assertFalse(checks["pe_sections"]["passed"])
        self.assertFalse(report["ready_for_network"])

    def test_preflight_rejects_wrong_original_and_missing_data(self) -> None:
        wrong_original = preflight.preflight(self.combined, self.timed_only, [])
        self.assertEqual(wrong_original["status"], "fail")
        checks = {check["check"]: check for check in wrong_original["checks"]}
        self.assertTrue(checks["game_exe"]["passed"])
        self.assertFalse(checks["original_exe"]["passed"])
        missing = preflight.preflight(self.combined, self.original, [ROOT / "missing-data.pak"])
        self.assertEqual(missing["status"], "fail")
        data_check = next(check for check in missing["checks"] if check["check"] == "data_file")
        self.assertFalse(data_check["passed"])

    def test_pack_contents_are_exact_and_hash_verified(self) -> None:
        expected_names = [
            "H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe",
            "network-manifest.json",
            "network_preflight.py",
            "README_LAN_TEST.md",
            "network-test-report.template.json",
            "PACK_CONTENTS.json",
        ]
        with zipfile.ZipFile(self.zip_path) as archive:
            self.assertEqual(archive.namelist(), expected_names)
            self.assertIsNone(archive.testzip())
            contents = json.loads(archive.read("PACK_CONTENTS.json"))
            self.assertFalse(contents["network_validated"])
            self.assertEqual([item["name"] for item in contents["files"]], expected_names[:-1])
            for item in contents["files"]:
                data = archive.read(item["name"])
                self.assertEqual(len(data), item["size"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
                self.assertFalse(item["name"].startswith(("/", "\\")))
                self.assertNotIn("..", Path(item["name"]).parts)
            self.assertEqual(archive.read(expected_names[0]), self.combined.read_bytes())
            self.assertNotIn("H5_Game.exe", archive.namelist())

    def test_pack_is_deterministic_and_sidecar_matches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            second = Path(directory) / "second.zip"
            second_report = pack_builder.build_pack(second)
            self.assertEqual(second.read_bytes(), self.zip_path.read_bytes())
            self.assertEqual(second_report["output_sha256"], self.pack_report["output_sha256"])
        zip_hash = hashlib.sha256(self.zip_path.read_bytes()).hexdigest()
        self.assertEqual(self.pack_report["output_sha256"], zip_hash)
        self.assertEqual(self.sidecar_path.read_text(encoding="utf-8"), f"{zip_hash}  {self.zip_path.name}\n")
        self.assertFalse(self.pack_report["network_tested"])
        self.assertFalse(self.pack_report["ready_for_network"])
        if EXPECTED_PACK_SHA256:
            self.assertEqual(zip_hash, EXPECTED_PACK_SHA256)

    def test_pack_refuses_overwrite(self) -> None:
        with self.assertRaisesRegex(pack_builder.PackError, "refusing to overwrite"):
            pack_builder.build_pack(self.zip_path)
        with self.assertRaisesRegex(pack_builder.PackError, "sidecar already exists"):
            pack_builder.build_pack(Path(self.temporary.name) / "new.zip", self.sidecar_path)


if __name__ == "__main__":
    unittest.main()
