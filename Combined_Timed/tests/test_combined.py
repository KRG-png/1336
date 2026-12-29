# -*- coding: utf-8 -*-
"""Integrity and regression tests for the combined artifact + timed EXE."""

from __future__ import annotations

import copy
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import build_combined as combined_builder  # noqa: E402


class CombinedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.inputs = combined_builder.load_inputs(HERE / "target.json")
        cls.source_path = ROOT / "H5_Game.exe"
        cls.source = cls.source_path.read_bytes()
        cls.combined, cls.report = combined_builder.build_combined(cls.source, cls.inputs)

    def build_artifact(self) -> bytes:
        artifact, _ = self.inputs["artifact"].build_patched_exe(
            self.source, self.inputs["artifact_target"], self.inputs["artifact_cave"]
        )
        return artifact

    def build_timed(self) -> bytes:
        timed, _ = self.inputs["timed"].build_patched_exe(self.source, self.inputs["timed_layout"])
        return timed

    def test_real_source_is_deterministic_and_pinned(self) -> None:
        second, report = combined_builder.build_combined(self.source, self.inputs)
        self.assertEqual(second, self.combined)
        self.assertEqual(combined_builder.sha256(second), self.inputs["config"]["combined_exe_sha256"])
        self.assertEqual(report["output_sha256"], self.report["output_sha256"])
        self.assertEqual(len(second), self.inputs["config"]["combined_size"])
        self.assertFalse(report["runtime_tested"])
        self.assertFalse(report["windows_pioneer_gameplay_tested"])
        self.assertFalse(report["ready"])

    def test_separate_candidates_explain_the_reported_symptom(self) -> None:
        artifact_bytes = self.build_artifact()
        timed_bytes = self.build_timed()
        artifact_pe = self.inputs["artifact"].PE32(artifact_bytes)
        timed_pe = self.inputs["timed"].PE32(timed_bytes)
        self.assertNotIn(".h5timed", [section.name for section in artifact_pe.sections])
        self.assertNotIn(".h5art", [section.name for section in timed_pe.sections])
        timed_site = self.inputs["timed_layout"]["base_load_va"]
        self.assertEqual(
            artifact_pe.read_va(timed_site, 6).hex(),
            self.inputs["timed_layout"]["base_load_original_hex"],
        )
        artifact_call = int(self.inputs["artifact_target"]["call_site_va"], 0)
        self.assertEqual(
            timed_pe.read_va(artifact_call, 5).hex(),
            self.inputs["artifact_target"]["call_site_original_hex"],
        )

    def test_combined_preserves_artifact_and_adds_timed(self) -> None:
        artifact_bytes = self.build_artifact()
        artifact_pe = self.inputs["artifact"].PE32(artifact_bytes)
        pe = self.inputs["timed"].PE32(self.combined)
        self.assertEqual([section.name for section in pe.sections[-2:]], [".h5art", ".h5timed"])
        artifact_va = self.report["artifact_cave_va"]
        timed_va = self.report["timed_cave_va"]
        artifact_size = self.inputs["config"]["expected_layout"]["artifact_cave_size"]
        self.assertEqual(pe.read_va(artifact_va, artifact_size), artifact_pe.read_va(artifact_va, artifact_size))
        artifact_call = self.report["artifact_call_site_va"]
        self.assertEqual(pe.read_va(artifact_call, 5), artifact_pe.read_va(artifact_call, 5))
        for va, opcode, expected in (
            (artifact_call, 0xE8, artifact_va),
            (self.report["timed_patch_site_va"], 0xE9, timed_va),
        ):
            code = pe.read_va(va, 6)
            self.assertEqual(code[0], opcode)
            self.assertEqual(va + 5 + struct.unpack_from("<i", code, 1)[0], expected)
        self.assertTrue(self.report["artifact_cave_preserved"])
        self.assertTrue(self.report["double_patch_diff_scope"].startswith("passed:"))

    def test_curve_boundaries_and_emitted_immediates(self) -> None:
        curve = self.inputs["curve"]
        self.assertEqual(curve.timed_base(7), 1200)
        self.assertEqual(curve.timed_base(203), 29200)
        self.assertEqual(curve.timed_base(209), 29200)
        self.assertEqual(curve.timed_base(210), 30000)
        self.assertEqual(curve.timed_base(217), 30000)
        self.assertEqual(curve.boundary_schedule()[-1], (210, 211, 30000, 800))
        pe = self.inputs["timed"].PE32(self.combined)
        cave = pe.read_va(self.report["timed_cave_va"], self.inputs["config"]["expected_layout"]["timed_cave_size"])
        self.assertIn(b"\x69\xC0" + struct.pack("<I", 1000), cave)
        self.assertIn(b"\xB8" + struct.pack("<I", 30000), cave)
        self.assertIn(bytes.fromhex("83f81d"), cave)

    def test_wrong_source_is_rejected(self) -> None:
        changed = bytearray(self.source)
        changed[0x1000] ^= 1
        with self.assertRaisesRegex(combined_builder.CombinedError, "Source EXE hash mismatch"):
            combined_builder.build_combined(bytes(changed), self.inputs)

    def test_component_output_pin_is_enforced(self) -> None:
        inputs = dict(self.inputs)
        inputs["config"] = copy.deepcopy(self.inputs["config"])
        inputs["config"]["artifact_exe_sha256"] = "00" * 32
        with self.assertRaisesRegex(combined_builder.CombinedError, "Artifact intermediate EXE hash mismatch"):
            combined_builder.build_combined(self.source, inputs)

    def test_input_hash_mismatch_is_rejected_before_build(self) -> None:
        config = copy.deepcopy(self.inputs["config"])
        first = combined_builder.REQUIRED_INPUTS[0]
        config["inputs"][first] = "00" * 32
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "target.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(combined_builder.CombinedError, "Component hash mismatch"):
                combined_builder.load_inputs(path)

    def test_atomic_write_verifier_and_overwrite_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "combined.exe"
            report_path = root / "report.json"
            report = combined_builder.write_combined(self.source_path, output, report_path, self.inputs)
            self.assertEqual(output.read_bytes(), self.combined)
            self.assertEqual(combined_builder.sha256(output.read_bytes()), report["output_sha256"])
            self.assertTrue(json.loads(report_path.read_text(encoding="utf-8"))["ready"] is False)
            verified = combined_builder.verify_candidate(self.source_path, output, self.inputs)
            self.assertTrue(verified["byte_for_byte_match"])
            with self.assertRaisesRegex(combined_builder.CombinedError, "refusing to overwrite"):
                combined_builder.write_combined(self.source_path, output, report_path, self.inputs)
            changed = bytearray(output.read_bytes())
            changed[0x1000] ^= 1
            output.write_bytes(changed)
            with self.assertRaisesRegex(combined_builder.CombinedError, "differs from deterministic rebuild"):
                combined_builder.verify_candidate(self.source_path, output, self.inputs)


if __name__ == "__main__":
    unittest.main()
