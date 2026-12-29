import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data_mod import (  # noqa: E402
    BONUS_TAGS,
    TARGET_IN_PAK,
    DataModError,
    build_data_mod,
    patch_energy_base,
)


SAMPLE = b"""<?xml version=\"1.0\" encoding=\"utf-8\"?>
<DefaultStats><Necromancy>
<EnergyBase>250</EnergyBase>
<EnergyPerNecromancerLevel>1</EnergyPerNecromancerLevel>
<EnergyPerNecromancyAmplifier>150</EnergyPerNecromancyAmplifier>
<EnergyForGrailBuilding>150</EnergyForGrailBuilding>
<CreaturePowerPointsForOneEnergy>25</CreaturePowerPointsForOneEnergy>
</Necromancy></DefaultStats>
"""


class DataModTests(unittest.TestCase):
    def make_pak(self, root: Path, data: bytes = SAMPLE) -> Path:
        path = root / "a2p1-data.pak"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(TARGET_IN_PAK, data)
            archive.writestr("other/file.txt", b"leave me alone")
        return path

    def test_only_energy_base_changes(self):
        patched, old = patch_energy_base(SAMPLE)
        self.assertEqual(old, 250)
        self.assertIn(b"<EnergyBase>200</EnergyBase>", patched)
        for tag in BONUS_TAGS:
            self.assertIn(f"<{tag}>".encode(), patched)
        self.assertIn(b"<EnergyPerNecromancerLevel>1</EnergyPerNecromancerLevel>", patched)
        self.assertIn(b"<EnergyPerNecromancyAmplifier>150</EnergyPerNecromancyAmplifier>", patched)
        self.assertIn(b"<EnergyForGrailBuilding>150</EnergyForGrailBuilding>", patched)
        self.assertIn(b"<CreaturePowerPointsForOneEnergy>25</CreaturePowerPointsForOneEnergy>", patched)

    def test_duplicate_or_missing_base_is_rejected(self):
        for data in (b"<DefaultStats />", SAMPLE + b"<EnergyBase>200</EnergyBase>"):
            with self.assertRaises(DataModError):
                patch_energy_base(data)

    def test_build_uses_user_pak_and_preserves_other_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pak = self.make_pak(root)
            output = root / "out" / "DarkEnergy_Timed.h5u"
            report = build_data_mod(pak, output, hashlib.sha256(pak.read_bytes()).hexdigest())
            self.assertEqual(report["energy_base_before"], 250)
            self.assertEqual(report["energy_base_after"], 200)
            self.assertEqual(report["bonus_terms_unchanged"]["EnergyPerNecromancyAmplifier"], 150)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(archive.namelist(), [TARGET_IN_PAK])
                self.assertIn(b"<EnergyBase>200</EnergyBase>", archive.read(TARGET_IN_PAK))
            with zipfile.ZipFile(pak) as archive:
                self.assertIn(b"<EnergyBase>250</EnergyBase>", archive.read(TARGET_IN_PAK))
                self.assertEqual(archive.read("other/file.txt"), b"leave me alone")

    def test_pak_hash_pin_refuses_unknown_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pak = self.make_pak(root)
            with self.assertRaisesRegex(DataModError, "PAK hash"):
                build_data_mod(pak, root / "out.h5u", "00" * 32)
            self.assertFalse((root / "out.h5u").exists())


if __name__ == "__main__":
    unittest.main()
