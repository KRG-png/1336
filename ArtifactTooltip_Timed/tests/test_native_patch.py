# -*- coding: utf-8 -*-
"""Static, reproducibility, and reference-data tests for the artifact patch."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from native_patch import PE32, PatchError, build_patched_exe, load_json, sha256, write_patched_copy

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parents[1]
SOURCE_PATH = ROOT / "H5_Game.exe"
EXPECTED_OUTPUT_SHA256 = "fd1ded46ec607e0a9be6f905fc2864f1dcc1d83f2b0112695c6888e51024f5cc"


class NativePatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = SOURCE_PATH.read_bytes()
        cls.target = load_json(HERE / "target.json")
        cls.cave = load_json(HERE / "cave.json")

    def build(self) -> tuple[bytes, dict]:
        return build_patched_exe(self.source, self.target, self.cave)

    def test_confirmed_source_and_deterministic_output(self) -> None:
        self.assertEqual(sha256(self.source), self.target["exe_sha256"])
        first, report = self.build()
        second, _ = self.build()
        self.assertEqual(first, second)
        self.assertEqual(sha256(first), EXPECTED_OUTPUT_SHA256)
        self.assertEqual(report["output_sha256"], EXPECTED_OUTPUT_SHA256)
        self.assertEqual(report["source_sha256"], self.target["exe_sha256"])
        self.assertFalse(report["ready"])
        self.assertFalse(report["runtime_tested"])
        self.assertFalse(report["windows_pioneer_gameplay_tested"])
        self.assertFalse(report["right_click_enabled_changed"])
        self.assertFalse(report["shared_builder_changed"])

    def test_only_header_call_site_and_new_section_differ(self) -> None:
        output, report = self.build()
        pe = PE32(self.source)
        out = PE32(output)
        call_offset = pe.va_to_offset(int(self.target["call_site_va"], 0))
        new_header = pe.section_table + pe.section_count * 40
        allowed = set(range(call_offset, call_offset + 5))
        allowed.update(range(new_header, new_header + 40))
        allowed.update(range(pe.coff + 2, pe.coff + 4))
        allowed.update(range(pe.optional + 4, pe.optional + 8))
        allowed.update(range(pe.optional + 56, pe.optional + 60))
        allowed.update(range(report["new_section_raw"], len(output)))
        differences = {index for index, (a, b) in enumerate(zip(self.source, output)) if a != b}
        differences.update(range(len(self.source), len(output)))
        self.assertTrue(differences <= allowed, sorted(differences - allowed)[:20])
        self.assertEqual(out.read_va(0xF39CA0, 1), pe.read_va(0xF39CA0, 1))
        self.assertEqual(out.read_va(0xCA6F70, 0xD00), pe.read_va(0xCA6F70, 0xD00))
        self.assertEqual(out.read_va(0x5F87C0, 0x400), pe.read_va(0x5F87C0, 0x400))

    def test_call_site_targets_cave_and_original_builder_is_untouched(self) -> None:
        output, report = self.build()
        pe = PE32(output)
        call_site = int(self.target["call_site_va"], 0)
        instruction = pe.read_va(call_site, 5)
        self.assertEqual(instruction[0], 0xE8)
        target = call_site + 5 + struct.unpack("<i", instruction[1:])[0]
        self.assertEqual(target, int(self.cave["entry_va"], 0))
        self.assertEqual(pe.read_va(int(self.target["original_builder_va"], 0), 32), PE32(self.source).read_va(int(self.target["original_builder_va"], 0), 32))
        self.assertEqual(report["patched_bytes"], 5)

    def test_offset_domains_are_not_mixed(self) -> None:
        stats = self.target["stats"]
        accessor = [stat["accessor_offset"] for stat in stats]
        absolute = [stat["record_offset"] for stat in stats]
        self.assertEqual(accessor, [4, 8, 16, 12, 20, 24])
        self.assertEqual(absolute, [0x44, 0x48, 0x50, 0x4C, 0x54, 0x58])
        self.assertEqual(absolute, [0x40 + value for value in accessor])
        cave = bytes.fromhex(self.cave["hex"])
        self.assertEqual(cave[-24:], struct.pack("<6I", *accessor))
        self.assertNotEqual(cave[-24:], struct.pack("<6I", *absolute))

    def test_original_builder_stack_alignment_is_preserved(self) -> None:
        cave = bytes.fromhex(self.cave["hex"])
        self.assertEqual(cave[6:9], b"\x83\xEC\x38")  # sub esp, 0x38
        prologue_stack = 4 + 3 * 4 + 0x38  # push ebp; push ebx/esi/edi; sub
        # The hook entry ESP is the normal original-builder entry ESP. Before
        # calling that builder we additionally push one argument and a return.
        self.assertEqual((prologue_stack + 8) % 16, 0)
        self.assertIn(b"\x83\xC4\x38", cave)  # matching add esp, 0x38

    def test_wrong_exe_hash_is_rejected(self) -> None:
        changed = bytearray(self.source)
        changed[0x1000] ^= 1
        with self.assertRaisesRegex(PatchError, "hash does not match"):
            build_patched_exe(bytes(changed), self.target, self.cave)

    def test_overlay_is_rejected_even_with_updated_hash(self) -> None:
        changed = self.source + b"overlay"
        target = copy.deepcopy(self.target)
        target["exe_sha256"] = sha256(changed)
        with self.assertRaisesRegex(PatchError, "overlay"):
            build_patched_exe(changed, target, self.cave)

    def test_changed_verified_code_is_rejected_even_with_updated_hash(self) -> None:
        changed = bytearray(self.source)
        pe = PE32(changed)
        offset = pe.va_to_offset(int(self.target["stats_accessor_va"], 0))
        changed[offset] ^= 1
        target = copy.deepcopy(self.target)
        target["exe_sha256"] = sha256(changed)
        with self.assertRaisesRegex(PatchError, "Verified code bytes"):
            build_patched_exe(bytes(changed), target, self.cave)

    def test_atomic_write_and_overwrite_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "candidate.exe"
            report = write_patched_copy(SOURCE_PATH, output, self.target, self.cave)
            self.assertEqual(sha256(output.read_bytes()), report["output_sha256"])
            self.assertEqual(sha256(SOURCE_PATH.read_bytes()), self.target["exe_sha256"])
            with self.assertRaisesRegex(PatchError, "refusing to overwrite"):
                write_patched_copy(SOURCE_PATH, output, self.target, self.cave)

    def test_cave_source_reassembles_byte_for_byte(self) -> None:
        try:
            from keystone import Ks, KS_ARCH_X86, KS_MODE_32
        except ImportError:
            self.skipTest("Keystone is an optional verification dependency")
        source = (HERE / "cave.asm").read_text(encoding="utf-8")
        assembly = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith(";"))
        encoded, _ = Ks(KS_ARCH_X86, KS_MODE_32).asm(assembly, int(self.cave["cave_va"], 0))
        self.assertEqual(bytes(encoded), bytes.fromhex(self.cave["hex"]))

    def test_cave_disasm_has_expected_calls_and_return_contract(self) -> None:
        try:
            from capstone import Cs, CS_ARCH_X86, CS_MODE_32
            from capstone.x86 import X86_OP_IMM, X86_OP_MEM
        except ImportError:
            self.skipTest("Capstone is an optional verification dependency")
        cave = bytes.fromhex(self.cave["hex"])
        origin = int(self.cave["cave_va"], 0)
        md = Cs(CS_ARCH_X86, CS_MODE_32)
        md.detail = True
        instructions = list(md.disasm(cave[:self.cave["ret_offset"] + 3], origin))
        direct_calls: list[int] = []
        indirect_imports: list[int] = []
        for instruction in instructions:
            if instruction.mnemonic != "call":
                continue
            operand = instruction.operands[0]
            if operand.type == X86_OP_IMM:
                direct_calls.append(operand.imm)
            elif operand.type == X86_OP_MEM and operand.mem.base == 0 and operand.mem.index == 0:
                indirect_imports.append(operand.mem.disp)
        self.assertEqual(direct_calls[:2], [0xCA6F70, 0xCA63B0])
        for expected in (0x7C3F50, 0x4ED7F0, 0x4ED810):
            self.assertIn(expected, direct_calls)
        self.assertIn(int(self.target["itoa_import_va"], 0), indirect_imports)
        self.assertEqual(cave[self.cave["ret_offset"]:self.cave["ret_offset"] + 3], b"\xC2\x04\x00")
        self.assertEqual([i.mnemonic for i in instructions[-5:-1]], ["pop", "pop", "pop", "pop"])

    def test_reference_pak_sword_and_ui_oracles(self) -> None:
        pak_value = os.environ.get("PIONEER_DATA_PAK")
        if not pak_value:
            self.skipTest("Set PIONEER_DATA_PAK to the confirmed reference data archive")
        pak = Path(pak_value)
        if not pak.exists():
            self.skipTest("PIONEER_DATA_PAK does not exist")
        raw = pak.read_bytes()
        self.assertEqual(sha256(raw), self.target["pak_sha256"])
        with zipfile.ZipFile(pak) as archive:
            artifacts = ElementTree.fromstring(archive.read("GameMechanics/RefTables/Artifacts.xdb"))
            ui = ElementTree.fromstring(archive.read("UI/UIGameRoot.(UIGameRoot).xdb"))
        items = artifacts.findall(".//Item")
        self.assertEqual(len(items), 97)
        sword = next(item for item in items if item.findtext("ID") == "SWORD_OF_RUINS")
        modifier = sword.find("./obj/HeroStatsModif")
        self.assertIsNotNone(modifier)
        names = ["Attack", "Defence", "Knowledge", "SpellPower", "Morale", "Luck"]
        values = [int(modifier.findtext(name)) for name in names]
        self.assertEqual(values, [2, 0, 0, 0, 0, 0])
        expected_paths = {
            "TOOLTIP_ATTIRBUTE_ATTACK": "HeroScreen2/HeroArmy/Attack.txt",
            "TOOLTIP_ATTIRBUTE_DEFENCE": "HeroScreen2/HeroArmy/Defence.txt",
            "TOOLTIP_ATTIRBUTE_SPELLPOWER": "HeroScreen2/HeroArmy/SpellPower.txt",
            "TOOLTIP_ATTIRBUTE_KNOWLEDGE": "HeroScreen2/HeroArmy/Knowledge.txt",
            "TOOLTIP_ATTIRBUTE_MORALE": "HeroScreen2/HeroArmy/Morale.txt",
            "TOOLTIP_ATTIRBUTE_LUCK": "HeroScreen2/HeroArmy/Luck.txt",
        }
        for identifier, path in expected_paths.items():
            item = next(item for item in ui.findall(".//texts/Item") if item.findtext("ID") == identifier)
            self.assertEqual(item.find("TextFileRef").attrib["href"], path)

    def test_output_imports_are_unchanged(self) -> None:
        try:
            import pefile
        except ImportError:
            self.skipTest("pefile is an optional verification dependency")
        output, _ = self.build()
        before = pefile.PE(data=self.source)
        after = pefile.PE(data=output)
        def imports(pe: pefile.PE) -> list[tuple[str, str, int]]:
            return sorted((dll.dll.decode("latin1"), item.name.decode("latin1") if item.name else f"#{item.ordinal}", item.address) for dll in pe.DIRECTORY_ENTRY_IMPORT for item in dll.imports)
        self.assertEqual(imports(before), imports(after))
        before.close()
        after.close()


if __name__ == "__main__":
    unittest.main()
