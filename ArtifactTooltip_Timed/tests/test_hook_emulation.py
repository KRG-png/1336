# -*- coding: utf-8 -*-
"""X86 execution tests for the artifact hook (not a Windows gameplay test)."""

from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

try:
    import pefile
    from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE, UcError
    from unicorn.x86_const import (
        UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDX,
        UC_X86_REG_ESI, UC_X86_REG_EDI, UC_X86_REG_EBP, UC_X86_REG_ESP,
        UC_X86_REG_EIP,
    )
except ImportError:
    pefile = None

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parents[1]
TARGET = json.loads((HERE / "target.json").read_text(encoding="utf-8"))
CAVE = json.loads((HERE / "cave.json").read_text(encoding="utf-8"))
IMAGE_BASE = 0x400000
IMAGE_MAP_SIZE = 0x1200000
PERIPH_BASE = 0x2000000
PERIPH_SIZE = 0x2000000
ORIGINAL_BUILDER = 0xCA6F70
STATS_ACCESSOR = 0xCA63B0
LOCALIZE_ID = 0x7C3F50
ALLOC = 0x8791F0
FREE = 0x879240
ITOW_STUB = 0x2100000
WCSLEN_STUB = 0x2100010
RETURN_VA = 0x4ED7D9
WRAPPER = 0x2300000
TOOLTIP = 0x2301000
STATS = 0x2302000  # Represents record+0x40 returned by 0xca63b0.
ORIGINAL_ARG = 0x2303000
STACK_TOP = 0x2400000
STAT_NAME_ARRAY = 0xFD9990
IDS = [
    "TOOLTIP_ATTIRBUTE_ATTACK",
    "TOOLTIP_ATTIRBUTE_DEFENCE",
    "TOOLTIP_ATTIRBUTE_SPELLPOWER",
    "TOOLTIP_ATTIRBUTE_KNOWLEDGE",
    "TOOLTIP_ATTIRBUTE_MORALE",
    "TOOLTIP_ATTIRBUTE_LUCK",
]
LOCALIZED = ["Атака", "Защита", "Сила магии", "Знания", "Мораль", "Удача"]


@unittest.skipIf(pefile is None, "pefile/unicorn are optional emulation dependencies")
class HookEmulationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.source = (ROOT / "H5_Game.exe").read_bytes()
        self.pe = pefile.PE(data=self.source)
        self.uc = Uc(UC_ARCH_X86, UC_MODE_32)
        self.uc.mem_map(IMAGE_BASE, IMAGE_MAP_SIZE)
        for section in self.pe.sections:
            raw = self.source[section.PointerToRawData:section.PointerToRawData + section.SizeOfRawData]
            self.uc.mem_write(IMAGE_BASE + section.VirtualAddress, raw)
        self.uc.mem_map(PERIPH_BASE, PERIPH_SIZE)
        self.cave_va = int(CAVE["cave_va"], 0)
        self.uc.mem_write(self.cave_va, bytes.fromhex(CAVE["hex"]))
        self.uc.mem_write(int(TARGET["itoa_import_va"], 0), struct.pack("<I", ITOW_STUB))
        self.uc.mem_write(int(TARGET["wcslen_import_va"], 0), struct.pack("<I", WCSLEN_STUB))
        self.bump = 0x2200000
        self.allocations: list[int] = []
        self.frees: list[int] = []
        self.builder_calls = 0
        self.accessor_calls = 0
        self.localized_calls: list[int] = []
        self.tooltip_result = TOOLTIP
        self.initial_esp = 0
        self._make_id_strings()
        self._make_localized_strings()
        self.uc.hook_add(UC_HOOK_CODE, self._code)

    def tearDown(self) -> None:
        self.uc.emu_stop()
        self.pe.close()

    def alloc(self, size: int) -> int:
        result = (self.bump + 15) & ~15
        self.bump = result + ((size + 15) & ~15)
        if self.bump >= PERIPH_BASE + PERIPH_SIZE:
            raise AssertionError("Emulation peripheral allocator exhausted")
        self.uc.mem_write(result, b"\0" * size)
        return result

    def _make_id_strings(self) -> None:
        for index, identifier in enumerate(IDS):
            raw = identifier.encode("ascii") + b"\0"
            buffer = self.alloc(len(raw))
            self.uc.mem_write(buffer, raw)
            self.uc.mem_write(STAT_NAME_ARRAY + index * 12, struct.pack("<III", buffer, buffer + len(identifier), buffer + len(raw)))

    def _make_localized_strings(self) -> None:
        self.localized_objects: list[int] = []
        for text in LOCALIZED:
            raw = text.encode("utf-16le") + b"\0\0"
            buffer = self.alloc(len(raw))
            self.uc.mem_write(buffer, raw)
            obj = self.alloc(12)
            self.uc.mem_write(obj, struct.pack("<III", buffer, buffer + len(raw) - 2, buffer + len(raw)))
            self.localized_objects.append(obj)

    def _ret(self, clean: int = 0) -> None:
        esp = self.uc.reg_read(UC_X86_REG_ESP)
        target = struct.unpack("<I", self.uc.mem_read(esp, 4))[0]
        self.uc.reg_write(UC_X86_REG_EIP, target)
        self.uc.reg_write(UC_X86_REG_ESP, esp + 4 + clean)

    def _code(self, uc: Uc, address: int, size: int, _: object) -> None:
        if address == RETURN_VA:
            uc.emu_stop()
            return
        esp = uc.reg_read(UC_X86_REG_ESP)
        if address == ORIGINAL_BUILDER:
            self.builder_calls += 1
            self.assertEqual(uc.reg_read(UC_X86_REG_ECX), WRAPPER)
            self.assertEqual(struct.unpack("<I", uc.mem_read(esp + 4, 4))[0], ORIGINAL_ARG)
            uc.reg_write(UC_X86_REG_EAX, self.tooltip_result)
            self._ret(4)  # Original thiscall has one stack argument.
        elif address == STATS_ACCESSOR:
            self.accessor_calls += 1
            self.assertEqual(uc.reg_read(UC_X86_REG_ECX), WRAPPER)
            uc.reg_write(UC_X86_REG_EAX, STATS)
            self._ret()
        elif address == LOCALIZE_ID:
            ecx = uc.reg_read(UC_X86_REG_ECX)
            begin, end = struct.unpack("<II", uc.mem_read(ecx, 8))
            identifier = bytes(uc.mem_read(begin, end - begin)).decode("ascii")
            index = IDS.index(identifier)
            self.localized_calls.append(index)
            uc.reg_write(UC_X86_REG_EAX, self.localized_objects[index])
            self._ret()
        elif address == ALLOC:
            size = struct.unpack("<I", uc.mem_read(esp + 4, 4))[0]
            pointer = self.alloc(size)
            self.allocations.append(pointer)
            uc.reg_write(UC_X86_REG_EAX, pointer)
            self._ret()  # cdecl: caller removes the size argument.
        elif address == FREE:
            self.frees.append(struct.unpack("<I", uc.mem_read(esp + 4, 4))[0])
            self._ret()
        elif address == WCSLEN_STUB:
            buffer = struct.unpack("<I", uc.mem_read(esp + 4, 4))[0]
            length = 0
            while struct.unpack("<H", uc.mem_read(buffer + length * 2, 2))[0]:
                length += 1
                if length > 4096:
                    raise AssertionError("Unterminated wide string in wcslen stub")
            uc.reg_write(UC_X86_REG_EAX, length)
            self._ret()
        elif address == ITOW_STUB:
            value = struct.unpack("<i", uc.mem_read(esp + 4, 4))[0]
            buffer = struct.unpack("<I", uc.mem_read(esp + 8, 4))[0]
            radix = struct.unpack("<I", uc.mem_read(esp + 12, 4))[0]
            self.assertEqual(radix, 10)
            raw = str(value).encode("utf-16le") + b"\0\0"
            uc.mem_write(buffer, raw)
            uc.reg_write(UC_X86_REG_EAX, buffer)
            self._ret()

    def run_hook(self, description: str, record_stats: list[int], tooltip_result: int | None = None, exact_capacity: bool = False) -> dict[str, object]:
        self.assertEqual(len(record_stats), 6)
        if tooltip_result is not None:
            self.tooltip_result = tooltip_result
        self.uc.mem_write(WRAPPER + 0x28, struct.pack("<I", 1))
        # Sentinels throughout the struct make an absolute-vs-relative offset
        # mistake visible instead of letting it read plausible zeroes.
        self.uc.mem_write(STATS, struct.pack("<I", 0x7FFFFFFF) * 64)
        for index, value in enumerate(record_stats):
            self.uc.mem_write(STATS + 4 + index * 4, struct.pack("<i", value))
        for index in range(6):
            self.uc.mem_write(STATS + 0x44 + index * 4, struct.pack("<i", 100 + index))

        self.uc.mem_write(TOOLTIP, b"\0" * 0x48)
        self.uc.mem_write(TOOLTIP + 0x0C, struct.pack("<I", 0x11111111))
        self.uc.mem_write(TOOLTIP + 0x24, struct.pack("<I", 0x22222222))
        self.uc.mem_write(TOOLTIP + 0x30, struct.pack("<I", 0x33333333))
        raw = description.encode("utf-16le") + b"\0\0"
        capacity = len(description) + 1 if exact_capacity else max(4096, len(description) + 1)
        buffer = self.alloc(capacity * 2)
        self.uc.mem_write(buffer, raw)
        self.uc.mem_write(TOOLTIP + 0x18, struct.pack("<III", buffer, buffer + len(description) * 2, buffer + capacity * 2))

        esp = STACK_TOP - 0x1000
        self.initial_esp = esp
        self.uc.mem_write(esp, struct.pack("<II", RETURN_VA, ORIGINAL_ARG))
        self.uc.reg_write(UC_X86_REG_ESP, esp)
        self.uc.reg_write(UC_X86_REG_ECX, WRAPPER)
        self.uc.reg_write(UC_X86_REG_EAX, 0x55555555)
        self.uc.reg_write(UC_X86_REG_EBX, 0x22222222)
        self.uc.reg_write(UC_X86_REG_EDX, 0x66666666)
        self.uc.reg_write(UC_X86_REG_ESI, 0x33333333)
        self.uc.reg_write(UC_X86_REG_EDI, 0x44444444)
        self.uc.reg_write(UC_X86_REG_EBP, 0x11111111)
        try:
            self.uc.emu_start(self.cave_va, RETURN_VA, count=200000)
        except UcError as exc:
            self.fail(f"Emulation failed at EIP=0x{self.uc.reg_read(UC_X86_REG_EIP):x}, ESP=0x{self.uc.reg_read(UC_X86_REG_ESP):x}: {exc}")

        begin, end, _ = struct.unpack("<III", self.uc.mem_read(TOOLTIP + 0x18, 12))
        text = bytes(self.uc.mem_read(begin, end - begin)).decode("utf-16le")
        return {
            "text": text,
            "eax": self.uc.reg_read(UC_X86_REG_EAX),
            "esp": self.uc.reg_read(UC_X86_REG_ESP),
            "ebx": self.uc.reg_read(UC_X86_REG_EBX),
            "esi": self.uc.reg_read(UC_X86_REG_ESI),
            "edi": self.uc.reg_read(UC_X86_REG_EDI),
            "ebp": self.uc.reg_read(UC_X86_REG_EBP),
            "builder_calls": self.builder_calls,
            "accessor_calls": self.accessor_calls,
            "localized_calls": list(self.localized_calls),
            "allocations": len(self.allocations),
            "frees": len(self.frees),
            "sentinels": struct.unpack("<III", self.uc.mem_read(TOOLTIP + 0x0C, 4) + self.uc.mem_read(TOOLTIP + 0x24, 4) + self.uc.mem_read(TOOLTIP + 0x30, 4)),
        }

    def assert_contract(self, result: dict[str, object], expected_eax: int = TOOLTIP) -> None:
        self.assertEqual(result["eax"], expected_eax)
        self.assertEqual(result["esp"], self.initial_esp + 8)  # ret 4 plus return address
        self.assertEqual(result["ebx"], 0x22222222)
        self.assertEqual(result["esi"], 0x33333333)
        self.assertEqual(result["edi"], 0x44444444)
        self.assertEqual(result["ebp"], 0x11111111)
        self.assertEqual(result["builder_calls"], 1)
        self.assertEqual(result["sentinels"], (0x11111111, 0x22222222, 0x33333333))

    def test_sword_of_ruins_attack_2_preserves_description(self) -> None:
        original = "Full existing short description"
        result = self.run_hook(original, [2, 0, 0, 0, 0, 0])
        self.assert_contract(result)
        self.assertEqual(result["text"], original + "\nАтака: +2")
        self.assertTrue(str(result["text"]).startswith(original))
        self.assertEqual(result["accessor_calls"], 1)
        self.assertEqual(result["localized_calls"], [0])

    def test_all_six_stats_use_display_order_and_relative_offsets(self) -> None:
        original = "Description"
        result = self.run_hook(original, [1, 2, 3, 4, 5, 6])
        self.assert_contract(result)
        expected = original + "\nАтака: +1\nЗащита: +2\nСила магии: +4\nЗнания: +3\nМораль: +5\nУдача: +6"
        self.assertEqual(result["text"], expected)
        self.assertEqual(result["localized_calls"], [0, 1, 2, 3, 4, 5])

    def test_negative_bonus_has_minus_and_no_plus(self) -> None:
        result = self.run_hook("Description", [-2, 0, 0, 0, 0, 0])
        self.assert_contract(result)
        self.assertEqual(result["text"], "Description\nАтака: -2")

    def test_zero_stats_leave_description_byte_for_byte(self) -> None:
        original = "Unchanged description"
        result = self.run_hook(original, [0, 0, 0, 0, 0, 0])
        self.assert_contract(result)
        self.assertEqual(result["text"], original)
        self.assertEqual(result["localized_calls"], [])

    def test_empty_description_has_no_leading_newline(self) -> None:
        result = self.run_hook("", [2, 0, 0, 0, 0, 0])
        self.assert_contract(result)
        self.assertEqual(result["text"], "Атака: +2")

    def test_real_append_growth_preserves_prefix_and_ownership(self) -> None:
        original = "A moderately long original description"
        result = self.run_hook(original, [1, 2, 3, 4, 5, 6], exact_capacity=True)
        self.assert_contract(result)
        self.assertTrue(str(result["text"]).startswith(original))
        self.assertGreater(result["allocations"], 0)
        self.assertGreater(result["frees"], 0)

    def test_null_original_result_is_returned_without_append(self) -> None:
        result = self.run_hook("Description", [2, 0, 0, 0, 0, 0], tooltip_result=0)
        self.assert_contract(result, expected_eax=0)
        self.assertEqual(result["text"], "Description")
        self.assertEqual(result["accessor_calls"], 0)
        self.assertEqual(result["localized_calls"], [])


if __name__ == "__main__":
    unittest.main()
