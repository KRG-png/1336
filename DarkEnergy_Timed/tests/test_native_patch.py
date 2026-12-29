import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from native_patch import (  # noqa: E402
    CaveBuilder,
    PE32,
    PatchError,
    build_patched_exe,
    load_layout,
    sha256,
    write_patched_copy,
)


IMAGE_BASE = 0x400000
BASE_LOAD = IMAGE_BASE + 0x1100
PLAYER_GETTER = IMAGE_BASE + 0x1200
WORLD_GETTER = IMAGE_BASE + 0x1210
PLAYER_VTABLE = IMAGE_BASE + 0x1300
WORLD_VTABLE = IMAGE_BASE + 0x1340
ORIGINAL = bytes.fromhex("8b6d1c0fafc8")
PLAYER_GETTER_BYTES = bytes.fromhex("8b8128020000c3")
WORLD_GETTER_BYTES = bytes.fromhex("8d4148c3")


def make_pe() -> bytes:
    """Make a tiny PE32 with one executable section and verified getters."""
    data = bytearray(0x1400)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    coff = 0x84
    struct.pack_into("<H", data, coff, 0x14C)
    struct.pack_into("<H", data, coff + 2, 1)
    struct.pack_into("<H", data, coff + 16, 0xE0)
    optional = coff + 20
    struct.pack_into("<H", data, optional, 0x10B)
    struct.pack_into("<I", data, optional + 4, 0x1000)  # SizeOfCode
    struct.pack_into("<I", data, optional + 28, IMAGE_BASE)
    struct.pack_into("<I", data, optional + 32, 0x1000)  # SectionAlignment
    struct.pack_into("<I", data, optional + 36, 0x200)   # FileAlignment
    struct.pack_into("<I", data, optional + 56, 0x2000)  # SizeOfImage
    struct.pack_into("<I", data, optional + 60, 0x400)   # SizeOfHeaders
    struct.pack_into("<H", data, optional + 70, 0)       # DllCharacteristics
    section = optional + 0xE0
    data[section:section + 8] = b".text\0\0\0"
    struct.pack_into("<IIII", data, section + 8, 0x1000, 0x1000, 0x1000, 0x400)
    struct.pack_into("<I", data, section + 36, 0x60000020)
    # Code and data all live in the synthetic executable section.
    data[0x400 + 0x1100 - 0x1000:0x400 + 0x1100 - 0x1000 + 6] = ORIGINAL
    data[0x400 + 0x1200 - 0x1000:0x400 + 0x1200 - 0x1000 + 7] = PLAYER_GETTER_BYTES
    data[0x400 + 0x1210 - 0x1000:0x400 + 0x1210 - 0x1000 + 4] = WORLD_GETTER_BYTES
    struct.pack_into("<I", data, 0x400 + 0x1300 - 0x1000, PLAYER_GETTER)
    struct.pack_into("<I", data, 0x400 + 0x1340 - 0x1000 + 0xA8, WORLD_GETTER)
    return bytes(data)


def make_layout(source: bytes) -> dict:
    return {
        "format": 2,
        "target": "synthetic test only",
        "exe_sha256": sha256(source),
        "image_base": IMAGE_BASE,
        "base_load_va": BASE_LOAD,
        "resume_va": BASE_LOAD + 6,
        "base_load_original_hex": ORIGINAL.hex(),
        "player_vtable_va": PLAYER_VTABLE,
        "player_world_slot": 0,
        "player_subobject_offset": 0x1C,
        "player_world_offset": 0x228,
        "player_world_complete_offset": 0x244,
        "player_world_getter_va": PLAYER_GETTER,
        "player_world_getter_hex": PLAYER_GETTER_BYTES.hex(),
        "world_vtable_va": WORLD_VTABLE,
        "world_day_slot": 0xA8,
        "world_day_offset": 0x48,
        "world_day_value_offset": 0,
        "world_day_getter_va": WORLD_GETTER,
        "world_day_getter_hex": WORLD_GETTER_BYTES.hex(),
    }


class NativePatchTests(unittest.TestCase):
    def setUp(self):
        self.source = make_pe()
        self.layout = make_layout(self.source)

    def test_cave_has_fixed_curve_and_address_fixups(self):
        layout = dict(self.layout)
        layout["resume_va"] = BASE_LOAD + 6
        code = CaveBuilder(IMAGE_BASE + 0x2000, layout).build()
        self.assertGreater(len(code), 80)
        self.assertIn(b"\xB9" + struct.pack("<I", 7), code)  # mov ecx, 7
        self.assertIn(bytes.fromhex("83f81d"), code)  # cmp eax, 29
        self.assertIn(b"\x69\xC0" + struct.pack("<I", 1000), code)  # imul eax, eax, 1000
        self.assertIn(b"\x05" + struct.pack("<I", 200), code)  # add eax, 200
        self.assertIn(b"\xB8" + struct.pack("<I", 30000), code)  # mov eax, 30000
        self.assertNotIn(b"\xB9" + struct.pack("<I", 14), code)
        self.assertNotIn(b"\x69\xC0" + struct.pack("<I", 500), code)
        self.assertNotIn(b"\xB8" + struct.pack("<I", 10000), code)
        self.assertIn(struct.pack("<I", PLAYER_VTABLE), code)
        self.assertIn(struct.pack("<I", WORLD_VTABLE), code)
        self.assertIn(struct.pack("<I", PLAYER_GETTER), code)
        self.assertIn(struct.pack("<I", WORLD_GETTER), code)
        self.assertIn(struct.pack("<I", 0xA8), code)
        self.assertIn(bytes.fromhex("8b9000000000"), code)  # mov edx, [date+0]
        self.assertNotIn(bytes.fromhex("8b9048000000"), code)  # not [date+0x48]

    def test_build_adds_section_and_preserves_source(self):
        output, report = build_patched_exe(self.source, self.layout)
        self.assertEqual(self.source, make_pe())
        self.assertNotEqual(sha256(output), sha256(self.source))
        self.assertEqual(report["patched_bytes"], 6)
        pe = PE32(output)
        self.assertEqual(pe.section_count, 2)
        self.assertEqual(pe.sections[-1].name, ".h5timed")
        self.assertEqual(pe.read_va(BASE_LOAD, 1), b"\xE9")
        self.assertEqual(pe.read_va(report["cave_va"], report["cave_size"])[:3], bytes.fromhex("8b6d1c"))

    def test_hash_pin_refuses_unknown_exe(self):
        layout = dict(self.layout)
        layout["exe_sha256"] = "00" * 32
        with self.assertRaisesRegex(PatchError, "hash does not match"):
            build_patched_exe(self.source, layout)

    def test_obsolete_format_and_mixed_pointer_domains_refuse(self):
        old_format = dict(self.layout)
        old_format["format"] = 1
        with self.assertRaisesRegex(PatchError, "format must be 2"):
            build_patched_exe(self.source, old_format)

        mixed = dict(self.layout)
        mixed["player_world_complete_offset"] = 0x228
        with self.assertRaisesRegex(PatchError, "must equal"):
            build_patched_exe(self.source, mixed)

    def test_report_preserves_explicit_pointer_domains(self):
        _, report = build_patched_exe(self.source, self.layout)
        self.assertEqual(report["layout_format"], 2)
        self.assertEqual(report["player_subobject_offset"], 0x1C)
        self.assertEqual(report["player_world_offset"], 0x228)
        self.assertEqual(report["player_world_complete_offset"], 0x244)
        self.assertEqual(report["world_day_value_offset"], 0)

    def test_ambiguous_patch_pattern_refuses(self):
        changed = bytearray(self.source)
        # A second copy in the same executable section.
        changed[0x400 + 0x500:0x400 + 0x506] = ORIGINAL
        layout = make_layout(bytes(changed))
        with self.assertRaisesRegex(PatchError, "not unique"):
            build_patched_exe(bytes(changed), layout)

    def test_getter_mismatch_refuses(self):
        layout = dict(self.layout)
        layout["world_day_getter_hex"] = "8d4149c3"
        with self.assertRaisesRegex(PatchError, "do not match|does not implement"):
            build_patched_exe(self.source, layout)

    def test_overlay_refuses(self):
        changed = self.source + b"trailing"
        layout = make_layout(changed)
        with self.assertRaisesRegex(PatchError, "overlay"):
            build_patched_exe(changed, layout)

    def test_dynamic_base_refuses(self):
        changed = bytearray(self.source)
        optional = 0x84 + 20
        struct.pack_into("<H", changed, optional + 70, 0x40)
        layout = make_layout(bytes(changed))
        with self.assertRaisesRegex(PatchError, "Dynamic-base"):
            build_patched_exe(bytes(changed), layout)

    def test_write_copy_is_atomic_and_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "game.exe"
            output_path = root / "out" / "game-timed.exe"
            source_path.write_bytes(self.source)
            layout_path = root / "layout.json"
            layout_path.write_text(json.dumps(self.layout), encoding="utf-8")
            report = write_patched_copy(source_path, output_path, load_layout(layout_path))
            self.assertEqual(source_path.read_bytes(), self.source)
            self.assertEqual(sha256(output_path.read_bytes()), report["output_sha256"])
            with self.assertRaisesRegex(PatchError, "already exists"):
                write_patched_copy(source_path, output_path, self.layout)


if __name__ == "__main__":
    unittest.main()
