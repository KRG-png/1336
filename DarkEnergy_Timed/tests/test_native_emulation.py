"""Optional x86 execution tests for the generated native cave.

The normal stdlib test suite skips this module when Unicorn is not installed.
To run it in a development environment:

    PYTHONPATH=/path/to/unicorn python -m unittest discover -s DarkEnergy_Timed/tests -v

These tests execute the emitted instructions with synthetic IPlayer/CWorld
objects.  They complement, but do not replace, a test in the actual game.
"""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from curve import timed_base  # noqa: E402
from native_patch import CaveBuilder  # noqa: E402
from verify_target import verify_target  # noqa: E402
from test_native_patch import (  # noqa: E402
    BASE_LOAD,
    IMAGE_BASE,
    ORIGINAL,
    PLAYER_GETTER,
    PLAYER_GETTER_BYTES,
    PLAYER_VTABLE,
    WORLD_GETTER,
    WORLD_GETTER_BYTES,
    WORLD_VTABLE,
    make_layout,
    make_pe,
)

try:
    import unicorn
    from unicorn import x86_const as x86
except ImportError:  # Optional development-only dependency.
    unicorn = None
    x86 = None


CAVE_ORIGIN = IMAGE_BASE + 0x100000
RESUME = BASE_LOAD + len(ORIGINAL)
MEMORY_BASE = IMAGE_BASE
MEMORY_SIZE = 0x400000
STACK_TOP = IMAGE_BASE + 0x380000
PLAYER = IMAGE_BASE + 0x300000
WORLD = IMAGE_BASE + 0x301000
STATS = IMAGE_BASE + 0x302000
INITIAL_EFLAGS = 0x202
ARITHMETIC_FLAGS = 0x8D5  # CF, PF, AF, ZF, SF, TF, DF, OF


@unittest.skipIf(unicorn is None, "optional Unicorn dependency is not installed")
class NativeCaveEmulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = make_layout(make_pe())
        cls.cave = CaveBuilder(CAVE_ORIGIN, cls.layout).build()

    def execute(self, start, day=0, mutate=None):
        uc = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_32)
        uc.mem_map(MEMORY_BASE, MEMORY_SIZE, unicorn.UC_PROT_ALL)
        uc.mem_write(BASE_LOAD, ORIGINAL)
        uc.mem_write(CAVE_ORIGIN, self.cave)
        uc.mem_write(PLAYER_GETTER, PLAYER_GETTER_BYTES)
        uc.mem_write(WORLD_GETTER, WORLD_GETTER_BYTES)
        uc.mem_write(PLAYER_VTABLE, struct.pack("<I", PLAYER_GETTER))
        uc.mem_write(WORLD_VTABLE + self.layout["world_day_slot"], struct.pack("<I", WORLD_GETTER))

        # Synthetic objects use the same pointer domains as the real target:
        # IPlayer+0x228 -> CWorld; CWorld slot 0xa8 -> date at CWorld+0x48;
        # the absolute zero-based day is date+0.  The decoy at CWorld+0x90
        # catches an incorrect [date+0x48] read after calling the getter.
        uc.mem_write(PLAYER, struct.pack("<I", PLAYER_VTABLE))
        uc.mem_write(PLAYER + self.layout["player_world_offset"], struct.pack("<I", WORLD))
        uc.mem_write(WORLD, struct.pack("<I", WORLD_VTABLE))
        uc.mem_write(WORLD + self.layout["world_day_offset"], struct.pack("<i", day))
        uc.mem_write(WORLD + self.layout["world_day_offset"] + 0x48, struct.pack("<i", 1))
        uc.mem_write(STATS + 0x1C, struct.pack("<I", 250))
        if mutate is not None:
            mutate(uc)

        uc.reg_write(x86.UC_X86_REG_ESP, STACK_TOP)
        uc.reg_write(x86.UC_X86_REG_EBP, STATS)
        uc.reg_write(x86.UC_X86_REG_ESI, PLAYER)
        uc.reg_write(x86.UC_X86_REG_EAX, 5)
        uc.reg_write(x86.UC_X86_REG_ECX, 9)
        uc.reg_write(x86.UC_X86_REG_EDX, 0x12345678)
        uc.reg_write(x86.UC_X86_REG_EBX, 0x11223344)
        uc.reg_write(x86.UC_X86_REG_EDI, 0x55667788)
        uc.reg_write(x86.UC_X86_REG_EFLAGS, INITIAL_EFLAGS)
        uc.emu_start(start, RESUME)
        return uc

    def assert_original_registers_and_flags(self, reference, actual):
        for name in (
            "UC_X86_REG_EAX",
            "UC_X86_REG_ECX",
            "UC_X86_REG_EDX",
            "UC_X86_REG_EBX",
            "UC_X86_REG_EDI",
            "UC_X86_REG_ESI",
            "UC_X86_REG_ESP",
        ):
            register = getattr(x86, name)
            self.assertEqual(actual.reg_read(register), reference.reg_read(register), name)
        self.assertEqual(
            actual.reg_read(x86.UC_X86_REG_EFLAGS) & ARITHMETIC_FLAGS,
            reference.reg_read(x86.UC_X86_REG_EFLAGS) & ARITHMETIC_FLAGS,
        )

    def test_curve_boundaries_execute_and_preserve_original_state(self):
        reference = self.execute(BASE_LOAD)
        expected_by_day = {
            0: 200,
            6: 200,
            7: 1200,
            13: 1200,
            14: 2200,
            196: 28200,
            202: 28200,
            203: 29200,
            209: 29200,
            210: 30000,
            211: 30000,
            217: 30000,
            1000: 30000,
        }
        for day, expected in expected_by_day.items():
            with self.subTest(day=day):
                actual = self.execute(CAVE_ORIGIN, day=day)
                self.assert_original_registers_and_flags(reference, actual)
                self.assertEqual(actual.reg_read(x86.UC_X86_REG_EBP), expected)
                self.assertEqual(actual.reg_read(x86.UC_X86_REG_EBP), timed_base(day))
                self.assertNotEqual(actual.reg_read(x86.UC_X86_REG_EBP), 250)

    def test_unexpected_objects_and_getters_keep_original_energy_base(self):
        reference = self.execute(BASE_LOAD)

        def wrong_player_vtable(uc):
            uc.mem_write(PLAYER, struct.pack("<I", WORLD_VTABLE))

        def null_world(uc):
            uc.mem_write(PLAYER + self.layout["player_world_offset"], struct.pack("<I", 0))

        def wrong_world_vtable(uc):
            uc.mem_write(WORLD, struct.pack("<I", PLAYER_VTABLE))

        def wrong_player_getter(uc):
            uc.mem_write(PLAYER_VTABLE, struct.pack("<I", WORLD_GETTER))

        def wrong_world_getter(uc):
            uc.mem_write(
                WORLD_VTABLE + self.layout["world_day_slot"],
                struct.pack("<I", PLAYER_GETTER),
            )

        for name, mutate in (
            ("wrong player vtable", wrong_player_vtable),
            ("null world", null_world),
            ("wrong world vtable", wrong_world_vtable),
            ("wrong player getter", wrong_player_getter),
            ("wrong world getter", wrong_world_getter),
        ):
            with self.subTest(case=name):
                actual = self.execute(CAVE_ORIGIN, day=210, mutate=mutate)
                self.assert_original_registers_and_flags(reference, actual)
                self.assertEqual(
                    actual.reg_read(x86.UC_X86_REG_EBP),
                    reference.reg_read(x86.UC_X86_REG_EBP),
                )
                self.assertEqual(actual.reg_read(x86.UC_X86_REG_EBP), 250)

    def test_negative_day_uses_fallback(self):
        reference = self.execute(BASE_LOAD)
        actual = self.execute(CAVE_ORIGIN, day=-1)
        self.assert_original_registers_and_flags(reference, actual)
        self.assertEqual(actual.reg_read(x86.UC_X86_REG_EBP), 250)

    def test_verify_target_api_builds_in_memory_and_emulates(self):
        source = make_pe()
        report = verify_target(source, make_layout(source))
        self.assertEqual(report["status"], "static-layout-and-synthetic-x86-cave-emulation-passed")
        schedule = {row["elapsed_day"]: row["energy_base"] for row in report["schedule"]}
        self.assertEqual(schedule[7], 1200)
        self.assertEqual(schedule[203], 29200)
        self.assertEqual(schedule[210], 30000)
        self.assertEqual(report["schedule"][-1]["energy_base"], 30000)
        self.assertIn("wrong_world_getter", report["fallbacks"])
        self.assertFalse(report["runtime_tested"])


if __name__ == "__main__":
    unittest.main()
