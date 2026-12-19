# -*- coding: utf-8 -*-
"""Тесты сборки мода DarkEnergy_10000. Запуск: python -m unittest discover -s tests -v"""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_mod  # noqa: E402

# Синтетический DefaultStats.xdb: только блок тёмной энергии + обёртка.
# Полный игровой файл сюда не кладём — он берётся из a2p1-data.pak пользователя.
SAMPLE_XDB = b"""<?xml version="1.0" encoding="utf-8"?>
<DefaultStats>
<Necromancer>
<EnergyBase>250</EnergyBase>
<EnergyPerNecromancerLevel>2</EnergyPerNecromancerLevel>
<EnergyPerNecromancyAmplifier>20</EnergyPerNecromancyAmplifier>
<EnergyForGrailBuilding>150</EnergyForGrailBuilding>
<CreaturePowerPointsForOneEnergy>25</CreaturePowerPointsForOneEnergy>
<NecroPendant_CreatureCostDisountPercents>10</NecroPendant_CreatureCostDisountPercents>
</Necromancer>
</DefaultStats>
"""


def make_fake_pak(tmp: Path, xdb: bytes = SAMPLE_XDB) -> Path:
    pak = tmp / "a2p1-data.pak"
    with zipfile.ZipFile(pak, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(build_mod.TARGET_IN_PAK, xdb)
    return pak


class TestPatch(unittest.TestCase):
    def test_patch_energy_base(self):
        patched = build_mod.patch_energy_base(SAMPLE_XDB, 10000)
        self.assertIn(b"<EnergyBase>10000</EnergyBase>", patched)
        self.assertNotIn(b"<EnergyBase>250</EnergyBase>", patched)
        # Остальное не тронуто
        self.assertIn(b"<CreaturePowerPointsForOneEnergy>25</CreaturePowerPointsForOneEnergy>", patched)

    def test_patch_missing_tag_raises(self):
        with self.assertRaises(build_mod.ModBuildError):
            build_mod.patch_energy_base(b"<DefaultStats></DefaultStats>", 10000)

    def test_patch_duplicate_tag_raises(self):
        dup = SAMPLE_XDB + b"<EnergyBase>250</EnergyBase>"
        with self.assertRaises(build_mod.ModBuildError):
            build_mod.patch_energy_base(dup, 10000)

    def test_strict_cap_zeroes_bonuses(self):
        patched = build_mod.patch_strict_cap(SAMPLE_XDB)
        self.assertIn(b"<EnergyPerNecromancerLevel>0</EnergyPerNecromancerLevel>", patched)
        self.assertIn(b"<EnergyPerNecromancyAmplifier>0</EnergyPerNecromancyAmplifier>", patched)
        self.assertIn(b"<EnergyForGrailBuilding>0</EnergyForGrailBuilding>", patched)

    def test_get_energy_base(self):
        self.assertEqual(build_mod.get_energy_base(SAMPLE_XDB), 250)
        self.assertEqual(build_mod.get_energy_base(b"<EnergyBase>10000</EnergyBase>"), 10000)
        self.assertIsNone(build_mod.get_energy_base(b"nothing"))


class TestBuild(unittest.TestCase):
    def test_build_creates_h5u_and_pak(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pak = make_fake_pak(tmp)
            out_dir = tmp / "dist"
            outputs = build_mod.build_mod(pak, out_dir, 10000, strict_cap=False)
            self.assertEqual(len(outputs), 2)
            for out in outputs:
                self.assertTrue(out.is_file())
                with zipfile.ZipFile(out) as zf:
                    self.assertEqual(zf.namelist(), [build_mod.TARGET_IN_PAK])
                    data = zf.read(build_mod.TARGET_IN_PAK)
                    self.assertIn(b"<EnergyBase>10000</EnergyBase>", data)
                    # Дата новее оригиналов 2007 года
                    info = zf.getinfo(build_mod.TARGET_IN_PAK)
                    self.assertGreater(info.date_time[0], 2007)

    def test_build_strict(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pak = make_fake_pak(tmp)
            outputs = build_mod.build_mod(pak, tmp / "dist", 10000, strict_cap=True)
            self.assertTrue(outputs[0].name.endswith("_strict.h5u"))
            with zipfile.ZipFile(outputs[0]) as zf:
                data = zf.read(build_mod.TARGET_IN_PAK)
                self.assertIn(b"<EnergyBase>10000</EnergyBase>", data)
                self.assertIn(b"<EnergyPerNecromancerLevel>0</EnergyPerNecromancerLevel>", data)

    def test_find_pak_prefers_a2p1(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "data").mkdir()
            make_fake_pak(tmp / "data")
            # data.pak с тем же файлом — a2p1 должен выиграть
            with zipfile.ZipFile(tmp / "data" / "data.pak", "w") as zf:
                zf.writestr(build_mod.TARGET_IN_PAK, SAMPLE_XDB)
            found = build_mod.find_pak(tmp)
            self.assertEqual(found.name, "a2p1-data.pak")

    def test_read_missing_entry_raises(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pak = tmp / "a2p1-data.pak"
            with zipfile.ZipFile(pak, "w") as zf:
                zf.writestr("Other/file.txt", b"x")
            with self.assertRaises(build_mod.ModBuildError):
                build_mod.read_default_stats(pak)


if __name__ == "__main__":
    unittest.main()
