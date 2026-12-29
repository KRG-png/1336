#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Safety-checked PE32 patcher for the timed Dark Energy mod.

This module deliberately contains no game-build addresses.  A caller must
supply a format-2 layout that was derived from, and hash-pinned to, the user's
own executable.  The layout describes the single EnergyBase load to replace,
the player-to-world getter, and the world getter returning a pointer to the
absolute-day field.

The generated cave re-executes the two overwritten instructions, calls both
verified getters, reads the zero-based absolute day through the returned date
pointer, and replaces only EBP (the EnergyBase term).  All other cap terms and
the engine's refill/clamp logic are left untouched.  If a runtime object,
vtable, or getter slot does not have the expected value, the original
EnergyBase value is retained.

Pointer domains are explicit in format 2: ``player_world_offset`` is relative
to the IPlayer subobject, ``player_subobject_offset`` locates that subobject in
the complete CPlayer object, and their sum must equal
``player_world_complete_offset``.  ``world_day_offset`` is relative to CWorld
and is checked in the getter's machine code; ``world_day_value_offset`` is
relative to the date pointer returned by that getter.  They are not
interchangeable.

Only Python's standard library is required.  The code generator emits the
small fixed x86 instruction sequence directly; no compiler or assembler is
needed on the user's Windows machine.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from curve import BASE, INTERVAL_DAYS, STEP, TIMED_LIMIT


class PatchError(Exception):
    """An input, compatibility, or verification error safe to show to users."""


def _u16(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _p16(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<H", data, offset, value)


def _p32(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<I", data, offset, value & 0xFFFFFFFF)


def _align_up(value: int, alignment: int) -> int:
    if alignment <= 0 or alignment & (alignment - 1):
        raise PatchError(f"Invalid PE alignment: {alignment}")
    return (value + alignment - 1) // alignment * alignment


def _hex_bytes(value: Any, field: str, expected_length: int | None = None) -> bytes:
    if not isinstance(value, str):
        raise PatchError(f"Layout field {field} must be a hex string")
    try:
        result = bytes.fromhex(value)
    except ValueError as exc:
        raise PatchError(f"Layout field {field} is not valid hex") from exc
    if expected_length is not None and len(result) != expected_length:
        raise PatchError(f"Layout field {field} must contain {expected_length} bytes")
    if not result:
        raise PatchError(f"Layout field {field} cannot be empty")
    return result


def _int(layout: dict[str, Any], field: str, minimum: int = 0, maximum: int = 0xFFFFFFFF) -> int:
    value = layout.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise PatchError(f"Layout field {field} must be an integer in {minimum}..{maximum}")
    return value


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Section:
    name: str
    virtual_size: int
    virtual_address: int
    raw_size: int
    raw_pointer: int
    characteristics: int

    @property
    def mapped_size(self) -> int:
        return max(self.virtual_size, self.raw_size)

    @property
    def executable(self) -> bool:
        return bool(self.characteristics & 0x20000000)


class PE32:
    """Minimal PE32 reader/writer for the operations needed by this mod."""

    def __init__(self, data: bytes | bytearray):
        self.data = bytearray(data)
        if len(self.data) < 0x40 or self.data[:2] != b"MZ":
            raise PatchError("Not a DOS/PE file (MZ header is missing)")
        self.pe_offset = _u32(self.data, 0x3C)
        if self.pe_offset + 24 > len(self.data) or self.data[self.pe_offset:self.pe_offset + 4] != b"PE\0\0":
            raise PatchError("Not a PE file (PE signature is missing)")
        self.coff = self.pe_offset + 4
        self.machine = _u16(self.data, self.coff)
        if self.machine != 0x14C:
            raise PatchError(f"Expected 32-bit x86 PE (machine 0x14c), got 0x{self.machine:x}")
        self.section_count = _u16(self.data, self.coff + 2)
        self.optional_size = _u16(self.data, self.coff + 16)
        self.optional = self.coff + 20
        if self.optional_size < 96 or self.optional + self.optional_size > len(self.data):
            raise PatchError("PE optional header is truncated or not PE32")
        if _u16(self.data, self.optional) != 0x10B:
            raise PatchError("Expected PE32 optional header (0x10b)")
        self.section_table = self.optional + self.optional_size
        self.image_base = _u32(self.data, self.optional + 28)
        self.section_alignment = _u32(self.data, self.optional + 32)
        self.file_alignment = _u32(self.data, self.optional + 36)
        self.size_of_image = _u32(self.data, self.optional + 56)
        self.size_of_headers = _u32(self.data, self.optional + 60)
        self.dll_characteristics = _u16(self.data, self.optional + 70)
        _align_up(0, self.section_alignment)
        _align_up(0, self.file_alignment)
        if self.section_table + self.section_count * 40 > len(self.data):
            raise PatchError("PE section table is truncated")
        if self.section_table + self.section_count * 40 > self.size_of_headers:
            raise PatchError("PE section table overlaps the section data")
        self.sections: list[Section] = []
        for index in range(self.section_count):
            offset = self.section_table + index * 40
            raw_name = bytes(self.data[offset:offset + 8]).rstrip(b"\0")
            try:
                name = raw_name.decode("ascii")
            except UnicodeDecodeError as exc:
                raise PatchError("Non-ASCII PE section name") from exc
            section = Section(
                name=name,
                virtual_size=_u32(self.data, offset + 8),
                virtual_address=_u32(self.data, offset + 12),
                raw_size=_u32(self.data, offset + 16),
                raw_pointer=_u32(self.data, offset + 20),
                characteristics=_u32(self.data, offset + 36),
            )
            if section.raw_pointer + section.raw_size > len(self.data):
                raise PatchError(f"Section {section.name} extends beyond the file")
            self.sections.append(section)
        if not self.sections:
            raise PatchError("PE has no sections")
        self.original_file_end = max(s.raw_pointer + s.raw_size for s in self.sections)

    def rva_to_offset(self, rva: int, sections: Iterable[Section] | None = None) -> int:
        for section in self.sections if sections is None else sections:
            delta = rva - section.virtual_address
            if 0 <= delta < section.mapped_size:
                if delta >= section.raw_size:
                    raise PatchError(f"RVA 0x{rva:x} is in zero-fill data, not file bytes")
                return section.raw_pointer + delta
        raise PatchError(f"RVA 0x{rva:x} is outside all PE sections")

    def va_to_offset(self, va: int, sections: Iterable[Section] | None = None) -> int:
        if va < self.image_base:
            raise PatchError(f"VA 0x{va:x} is below the image base")
        return self.rva_to_offset(va - self.image_base, sections)

    def read_va(self, va: int, size: int) -> bytes:
        offset = self.va_to_offset(va)
        return bytes(self.data[offset:offset + size])

    def find_executable_pattern(self, pattern: bytes) -> list[int]:
        """Return VAs of all matches in executable section raw bytes."""
        hits: list[int] = []
        for section in self.sections:
            if not section.executable:
                continue
            raw = bytes(self.data[section.raw_pointer:section.raw_pointer + section.raw_size])
            start = 0
            while True:
                position = raw.find(pattern, start)
                if position < 0:
                    break
                hits.append(self.image_base + section.virtual_address + position)
                start = position + 1
        return hits


class CaveBuilder:
    """Emit the fixed x86 cave with label and address fixups."""

    def __init__(self, origin: int, layout: dict[str, Any]):
        self.origin = origin
        self.layout = layout
        self.code = bytearray()
        self.labels: dict[str, int] = {}
        self.fixups: list[tuple[int, str, int, int]] = []

    @property
    def position(self) -> int:
        return len(self.code)

    def emit(self, *values: int | bytes) -> None:
        for value in values:
            if isinstance(value, bytes):
                self.code.extend(value)
            else:
                self.code.append(value & 0xFF)

    def imm32(self, value: int) -> bytes:
        return struct.pack("<I", value & 0xFFFFFFFF)

    def label(self, name: str) -> None:
        if name in self.labels:
            raise PatchError(f"Duplicate cave label: {name}")
        self.labels[name] = self.position

    def relative(self, opcode: int, label: str, size: int = 1) -> None:
        self.emit(opcode)
        offset = self.position
        self.emit(b"\0" * size)
        self.fixups.append((offset, label, size, size))

    def absolute_jump(self, target_va: int) -> None:
        self.emit(0xE9)
        offset = self.position
        self.emit(b"\0" * 4)
        # A negative label denotes an absolute VA rather than a local label.
        self.fixups.append((offset, f"@{target_va}", 4, 4))

    def finish(self) -> bytes:
        for offset, label, size, instruction_size in self.fixups:
            if label.startswith("@"):
                target = int(label[1:])
            else:
                if label not in self.labels:
                    raise PatchError(f"Unknown cave label: {label}")
                target = self.origin + self.labels[label]
            next_instruction = self.origin + offset + size
            delta = target - next_instruction
            if size == 1:
                if not -128 <= delta <= 127:
                    raise PatchError("Cave conditional jump is too far")
                self.code[offset] = delta & 0xFF
            elif size == 4:
                if not -0x80000000 <= delta <= 0x7FFFFFFF:
                    raise PatchError("Cave jump is outside rel32 range")
                struct.pack_into("<i", self.code, offset, delta)
            else:
                raise PatchError("Unsupported cave fixup size")
        return bytes(self.code)

    def build(self) -> bytes:
        player_vtable = _int(self.layout, "player_vtable_va", 1)
        world_vtable = _int(self.layout, "world_vtable_va", 1)
        player_world_slot = _int(self.layout, "player_world_slot", 0, 0x7FFFFFFF)
        world_day_slot = _int(self.layout, "world_day_slot", 0, 0x7FFFFFFF)
        player_world_getter = _int(self.layout, "player_world_getter_va", 1)
        world_day_getter = _int(self.layout, "world_day_getter_va", 1)
        # This offset is in the pointer domain of the date struct returned by
        # world_day_getter, not in the CWorld pointer domain.
        world_day_value_offset = _int(self.layout, "world_day_value_offset", 0, 0x7FFFFFFF)
        resume_va = _int(self.layout, "resume_va", 1)
        full_steps = (TIMED_LIMIT - BASE) // STEP
        if not 0 <= full_steps <= 0x7F:
            raise PatchError("The timed curve's full-step count does not fit the cmp imm8 encoding")
        if player_world_slot % 4:
            raise PatchError("player_world_slot must be a four-byte vtable offset")
        if world_day_slot % 4:
            raise PatchError("world_day_slot must be a four-byte vtable offset")

        def branch_near(opcode: int, label: str) -> None:
            # Near conditional branches keep every fallback path in range even
            # if a verified layout needs a longer getter sequence.
            self.emit(0x0F)
            self.relative(opcode, label, size=4)

        # The two original instructions overwritten at the patch site.  ESI is
        # the IPlayer subobject at this site in the verified EnergyBase calc.
        self.emit(bytes.fromhex("8b6d1c"))       # mov ebp, [ebp+0x1c]
        self.emit(bytes.fromhex("0fafc8"))       # imul ecx, eax
        self.emit(0x9C, 0x50, 0x51, 0x52)       # pushfd; push eax/ecx/edx

        # IPlayer slot -> CWorld *.  Check both the subobject vtable and the
        # exact function pointer before calling the verified two-instruction
        # getter; a hook or an unexpected object safely retains EnergyBase.
        self.emit(bytes.fromhex("8b06"))         # mov eax, [esi]
        self.emit(0x3D, self.imm32(player_vtable))  # cmp eax, player vtable
        branch_near(0x85, "done")                  # jne done
        self.emit(0x8B, 0x80, self.imm32(player_world_slot))  # mov eax, [eax+slot]
        self.emit(0x3D, self.imm32(player_world_getter))      # cmp eax, getter
        branch_near(0x85, "done")                  # jne done
        self.emit(bytes.fromhex("89f1"))         # mov ecx, esi (IPlayer this)
        self.emit(bytes.fromhex("31d2"))         # xor edx, edx
        self.emit(bytes.fromhex("ffd0"))         # call eax -> CWorld *
        self.emit(bytes.fromhex("85c0"))         # test eax, eax
        branch_near(0x84, "done")                  # je done

        # CWorld slot -> pointer to its date/absolute-day field.  Preserve the
        # world pointer in ECX while EAX is reused for the vtable and getter.
        self.emit(0x81, 0x38, self.imm32(world_vtable))  # cmp [eax], world vtable
        branch_near(0x85, "done")                  # jne done
        self.emit(bytes.fromhex("89c1"))         # mov ecx, eax (CWorld this)
        self.emit(bytes.fromhex("8b00"))         # mov eax, [eax] (world vtable)
        self.emit(0x8B, 0x80, self.imm32(world_day_slot))  # mov eax, [eax+slot]
        self.emit(0x3D, self.imm32(world_day_getter))      # cmp eax, getter
        branch_near(0x85, "done")                  # jne done
        self.emit(bytes.fromhex("ffd0"))         # call eax -> date *
        self.emit(bytes.fromhex("85c0"))         # test eax, eax
        branch_near(0x84, "done")                  # je done

        # Read the zero-based absolute day from the returned date pointer.
        # For the verified target this is [date+0], while the getter itself
        # returns world+0x48.  These two offsets must never be conflated.
        self.emit(0x8B, 0x90, self.imm32(world_day_value_offset))  # mov edx, [eax+offset]
        self.emit(bytes.fromhex("85d2"))         # test edx, edx
        branch_near(0x88, "done")                  # js done (negative day)
        self.emit(bytes.fromhex("89d0"))         # mov eax, edx
        self.emit(bytes.fromhex("31d2"))         # xor edx, edx
        self.emit(0xB9, self.imm32(INTERVAL_DAYS))  # mov ecx, 7
        self.emit(bytes.fromhex("f7f1"))           # div ecx
        self.emit(0x83, 0xF8, full_steps)           # cmp eax, 29
        self.relative(0x77, "capped")               # ja capped
        self.emit(0x69, 0xC0, self.imm32(STEP))     # imul eax, eax, 1000
        self.emit(0x05, self.imm32(BASE))           # add eax, 200
        self.relative(0xEB, "store")                # jmp store
        self.label("capped")
        self.emit(0xB8, self.imm32(TIMED_LIMIT))    # mov eax, 30000
        self.label("store")
        self.emit(bytes.fromhex("89c5"))         # mov ebp, eax
        self.label("done")
        self.emit(0x5A, 0x59, 0x58, 0x9D)       # pop edx/ecx/eax; popfd
        self.absolute_jump(resume_va)
        return self.finish()


def _expected_getter(offset: int, kind: str) -> tuple[bytes, ...]:
    """Accepted machine-code forms for the two verified getter functions."""
    if kind == "player":
        # mov eax, [ecx + offset]; ret
        forms = [b"\x8b\x81" + struct.pack("<I", offset) + b"\xc3"]
        if 0 <= offset <= 0x7F:
            forms.append(b"\x8b\x41" + bytes([offset]) + b"\xc3")
        return tuple(forms)
    if kind == "world":
        # lea eax, [ecx + offset]; ret (the game returns a pointer to day).
        forms = [b"\x8d\x81" + struct.pack("<I", offset) + b"\xc3"]
        if 0 <= offset <= 0x7F:
            forms.append(b"\x8d\x41" + bytes([offset]) + b"\xc3")
        return tuple(forms)
    raise PatchError(f"Unknown getter kind: {kind}")


def _verify_getter(pe: PE32, layout: dict[str, Any], prefix: str, kind: str) -> None:
    if kind == "player":
        table_field = "player_vtable_va"
        slot_field = "player_world_slot"
        offset_field = "player_world_offset"
        getter_field = "player_world_getter_va"
        bytes_field = "player_world_getter_hex"
    else:
        table_field = "world_vtable_va"
        slot_field = "world_day_slot"
        offset_field = "world_day_offset"
        getter_field = "world_day_getter_va"
        bytes_field = "world_day_getter_hex"
    table = _int(layout, table_field, 1)
    slot = _int(layout, slot_field, 0, 0x7FFFFFFF)
    offset = _int(layout, offset_field, 0, 0x7FFFFFFF)
    getter = _int(layout, getter_field, 1)
    expected_hex = _hex_bytes(layout[bytes_field], bytes_field)
    if slot % 4:
        raise PatchError(f"{slot_field} must be a four-byte vtable offset")
    actual_pointer = _u32(pe.data, pe.va_to_offset(table + slot))
    if actual_pointer != getter:
        raise PatchError(
            f"{table_field}+0x{slot:x} points to 0x{actual_pointer:x}, "
            f"not the layout getter 0x{getter:x}"
        )
    actual = pe.read_va(getter, len(expected_hex))
    if actual != expected_hex:
        raise PatchError(f"Getter bytes at 0x{getter:x} do not match the verified layout")
    if expected_hex not in _expected_getter(offset, kind):
        raise PatchError(f"{bytes_field} does not implement the declared {offset_field}")


def _validate_layout(pe: PE32, layout: dict[str, Any], source: bytes) -> dict[str, Any]:
    if not isinstance(layout, dict) or layout.get("format") != 2:
        raise PatchError("Unsupported or missing native patch layout (format must be 2)")
    expected_hash = layout.get("exe_sha256")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise PatchError("Layout must pin exe_sha256 to the exact source executable")
    try:
        bytes.fromhex(expected_hash)
    except ValueError as exc:
        raise PatchError("Layout exe_sha256 is not valid hex") from exc
    actual_hash = sha256(source)
    if actual_hash.lower() != expected_hash.lower():
        raise PatchError(
            "EXE hash does not match the verified layout.\n"
            f"Expected: {expected_hash.lower()}\nActual:   {actual_hash}\n"
            "No files were changed. Use the layout made from this exact EXE."
        )
    image_base = _int(layout, "image_base", 1)
    if image_base != pe.image_base:
        raise PatchError(f"Layout image base 0x{image_base:x} != PE image base 0x{pe.image_base:x}")
    if pe.dll_characteristics & 0x40:
        raise PatchError("Dynamic-base/ASLR executables are not supported by this absolute-address patch")
    if len(pe.data) != pe.original_file_end:
        raise PatchError("EXE has an overlay, certificate, or trailing data; refusing to repackage it blindly")
    if any(section.name.lower() == ".h5timed" for section in pe.sections):
        raise PatchError("EXE already contains a .h5timed section")

    base_load = _int(layout, "base_load_va", 1)
    resume = _int(layout, "resume_va", 1)
    original = _hex_bytes(layout["base_load_original_hex"], "base_load_original_hex", 6)
    if original != bytes.fromhex("8b6d1c0fafc8"):
        raise PatchError("This patcher supports only the verified 6-byte EnergyBase load sequence")
    if resume != base_load + len(original):
        raise PatchError("resume_va must immediately follow the six overwritten bytes")
    hits = pe.find_executable_pattern(original)
    if hits != [base_load]:
        raise PatchError(
            "EnergyBase patch pattern is not unique at the layout address: "
            + ", ".join(hex(v) for v in hits)
        )
    patch_offset = pe.va_to_offset(base_load)
    if bytes(pe.data[patch_offset:patch_offset + 6]) != original:
        raise PatchError("Original patch bytes changed before writing")

    _verify_getter(pe, layout, "player", "player")
    _verify_getter(pe, layout, "world", "world")

    # Keep complete-CPlayer and IPlayer-subobject offsets in separate domains.
    # This catches the old draft's accidental mixing of the two layouts before
    # any output bytes are produced.
    player_subobject = _int(layout, "player_subobject_offset", 0, 0x7FFFFFFF)
    player_world = _int(layout, "player_world_offset", 0, 0x7FFFFFFF)
    player_world_complete = _int(layout, "player_world_complete_offset", 0, 0x7FFFFFFF)
    if player_subobject + player_world != player_world_complete:
        raise PatchError(
            "player_subobject_offset + player_world_offset must equal "
            "player_world_complete_offset"
        )
    world_day_value = _int(layout, "world_day_value_offset", 0, 0x7FFFFFFF)
    return {
        "base_load_va": base_load,
        "resume_va": resume,
        "original": original,
        "patch_offset": patch_offset,
        "source_sha256": actual_hash,
        "player_subobject_offset": player_subobject,
        "player_world_offset": player_world,
        "player_world_complete_offset": player_world_complete,
        "world_day_value_offset": world_day_value,
    }


def build_patched_exe(source: bytes, layout: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    """Return a patched copy and a report; never modify the source bytes."""
    pe = PE32(source)
    verified = _validate_layout(pe, layout, source)
    # Determine the new section location before emitting address-dependent code.
    last_end = max(s.virtual_address + s.mapped_size for s in pe.sections)
    new_rva = _align_up(max(last_end, pe.size_of_image), pe.section_alignment)
    cave_va = pe.image_base + new_rva
    cave = CaveBuilder(cave_va, layout).build()
    raw_size = _align_up(len(cave), pe.file_alignment)
    new_raw = _align_up(len(pe.data), pe.file_alignment)
    new_header = pe.section_table + pe.section_count * 40
    if new_header + 40 > pe.size_of_headers or new_header + 40 > len(pe.data):
        raise PatchError("No room for one more PE section header")
    if any(pe.data[new_header:new_header + 40]):
        raise PatchError("PE section-header padding is not empty; refusing to overwrite it")

    result = bytearray(pe.data)
    # Add the executable section header.
    name = b".h5timed"
    result[new_header:new_header + 40] = b"\0" * 40
    result[new_header:new_header + 8] = name
    _p32(result, new_header + 8, len(cave))
    _p32(result, new_header + 12, new_rva)
    _p32(result, new_header + 16, raw_size)
    _p32(result, new_header + 20, new_raw)
    _p32(result, new_header + 36, 0x60000020)  # code | execute | read
    _p16(result, pe.coff + 2, pe.section_count + 1)
    _p32(result, pe.optional + 56, _align_up(new_rva + len(cave), pe.section_alignment))
    _p32(result, pe.optional + 4, _u32(result, pe.optional + 4) + raw_size)
    # Keep the checksum field deterministic; Windows does not require it for
    # this old-style game EXE.  Preserve a nonzero original only after computing
    # a fresh checksum in a later target-specific validation pass.
    if _u32(result, pe.optional + 64) != 0:
        raise PatchError("Nonzero PE checksum needs target-specific recalculation; no file was written")

    if len(result) < new_raw:
        result.extend(b"\0" * (new_raw - len(result)))
    result.extend(cave)
    result.extend(b"\0" * (raw_size - len(cave)))

    # Replace exactly six bytes at the verified original site.
    patch_offset = verified["patch_offset"]
    jump_relative = cave_va - (verified["base_load_va"] + 5)
    if not -0x80000000 <= jump_relative <= 0x7FFFFFFF:
        raise PatchError("Patch site is outside rel32 range of the new cave")
    result[patch_offset:patch_offset + 6] = b"\xE9" + struct.pack("<i", jump_relative) + b"\x90"

    # Re-parse and verify the actual output, not just the in-memory plan.
    output = bytes(result)
    check = PE32(output)
    if check.section_count != pe.section_count + 1:
        raise PatchError("Output section count verification failed")
    if check.read_va(verified["base_load_va"], 6) != result[patch_offset:patch_offset + 6]:
        raise PatchError("Output patch-site verification failed")
    if check.read_va(cave_va, len(cave)) != cave:
        raise PatchError("Output cave verification failed")
    report = {
        "source_sha256": verified["source_sha256"],
        "output_sha256": sha256(output),
        "base_load_va": verified["base_load_va"],
        "cave_va": cave_va,
        "cave_size": len(cave),
        "new_section_rva": new_rva,
        "new_section_raw": new_raw,
        "patched_bytes": 6,
        "layout_format": 2,
        "player_subobject_offset": verified["player_subobject_offset"],
        "player_world_offset": verified["player_world_offset"],
        "player_world_complete_offset": verified["player_world_complete_offset"],
        "world_day_value_offset": verified["world_day_value_offset"],
    }
    return output, report


def write_patched_copy(source_path: Path, output_path: Path, layout: dict[str, Any]) -> dict[str, Any]:
    """Build and atomically write a separate patched copy, leaving source intact."""
    source = source_path.read_bytes()
    output, report = build_patched_exe(source, layout)
    if sha256(source_path.read_bytes()) != report["source_sha256"]:
        raise PatchError("Source EXE changed while the patch was being built")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        raise PatchError(f"Output already exists: {output_path}; refusing to overwrite it")
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=output_path.parent, prefix=output_path.name + ".", delete=False) as handle:
            temporary_name = handle.name
            handle.write(output)
            handle.flush()
            os.fsync(handle.fileno())
        if sha256(Path(temporary_name).read_bytes()) != report["output_sha256"]:
            raise PatchError("Written EXE hash verification failed")
        os.replace(temporary_name, output_path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
    if sha256(source_path.read_bytes()) != report["source_sha256"]:
        raise PatchError("Source EXE changed during output writing")
    report["output_path"] = str(output_path)
    return report


def load_layout(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PatchError(f"Cannot read native patch layout {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PatchError("Native patch layout must be a JSON object")
    return value
