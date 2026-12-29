#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hash-pinned PE32 patcher for the experimental map artifact tooltip hook.

The source EXE is never modified.  This module uses only the Python standard
library; the reviewed x86 cave is supplied as deterministic hex in cave.json.
No output is represented as runtime-ready: genuine Windows/Pioneer gameplay
validation remains a separate mandatory step.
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


def _int(value: Any, field: str, minimum: int = 0, maximum: int = 0xFFFFFFFF) -> int:
    if isinstance(value, bool):
        raise PatchError(f"{field} must be an integer, not a boolean")
    if isinstance(value, str):
        try:
            result = int(value, 0)
        except ValueError as exc:
            raise PatchError(f"{field} is not a valid integer") from exc
    elif isinstance(value, int):
        result = value
    else:
        raise PatchError(f"{field} must be an integer or integer string")
    if not minimum <= result <= maximum:
        raise PatchError(f"{field} is outside {minimum}..{maximum}")
    return result


def _hex(value: Any, field: str, expected_length: int | None = None) -> bytes:
    if not isinstance(value, str):
        raise PatchError(f"{field} must be a hex string")
    try:
        result = bytes.fromhex(value)
    except ValueError as exc:
        raise PatchError(f"{field} is not valid hex") from exc
    if expected_length is not None and len(result) != expected_length:
        raise PatchError(f"{field} must contain {expected_length} bytes")
    if not result:
        raise PatchError(f"{field} cannot be empty")
    return result


def _align_up(value: int, alignment: int) -> int:
    if alignment <= 0 or alignment & (alignment - 1):
        raise PatchError(f"Invalid PE alignment: {alignment}")
    return (value + alignment - 1) // alignment * alignment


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
    def __init__(self, data: bytes | bytearray):
        self.data = bytearray(data)
        if len(self.data) < 0x40 or self.data[:2] != b"MZ":
            raise PatchError("Not a DOS/PE file (MZ header is missing)")
        self.pe_offset = _u32(self.data, 0x3C)
        if self.pe_offset + 24 > len(self.data) or self.data[self.pe_offset:self.pe_offset + 4] != b"PE\0\0":
            raise PatchError("Not a PE file (PE signature is missing)")
        self.coff = self.pe_offset + 4
        if _u16(self.data, self.coff) != 0x14C:
            raise PatchError("Expected 32-bit x86 PE (machine 0x14c)")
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
            raise PatchError("PE section table overlaps section data")
        self.sections: list[Section] = []
        for index in range(self.section_count):
            offset = self.section_table + index * 40
            try:
                name = bytes(self.data[offset:offset + 8]).rstrip(b"\0").decode("ascii")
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
        self._imports: dict[int, tuple[str, str]] | None = None

    def rva_to_offset(self, rva: int, sections: Iterable[Section] | None = None) -> int:
        for section in self.sections if sections is None else sections:
            delta = rva - section.virtual_address
            if 0 <= delta < section.mapped_size:
                if delta >= section.raw_size:
                    raise PatchError(f"RVA 0x{rva:x} is in zero-fill data, not file bytes")
                return section.raw_pointer + delta
        raise PatchError(f"RVA 0x{rva:x} is outside all PE sections")

    def va_to_offset(self, va: int) -> int:
        if va < self.image_base:
            raise PatchError(f"VA 0x{va:x} is below the image base")
        return self.rva_to_offset(va - self.image_base)

    def read_va(self, va: int, size: int) -> bytes:
        offset = self.va_to_offset(va)
        result = bytes(self.data[offset:offset + size])
        if len(result) != size:
            raise PatchError(f"Read at 0x{va:x} is truncated")
        return result

    def cstring_va(self, va: int, limit: int = 4096) -> bytes:
        offset = self.va_to_offset(va)
        end = self.data.find(b"\0", offset, offset + limit)
        if end < 0:
            raise PatchError(f"Unterminated string at 0x{va:x}")
        return bytes(self.data[offset:end])

    def imports(self) -> dict[int, tuple[str, str]]:
        """Return IAT VA -> (DLL, function), including hint/name imports."""
        if self._imports is not None:
            return self._imports
        import_rva = _u32(self.data, self.optional + 104)
        result: dict[int, tuple[str, str]] = {}
        if import_rva:
            descriptor = self.rva_to_offset(import_rva)
            for index in range(4096):
                current = descriptor + index * 20
                if current + 20 > len(self.data):
                    raise PatchError("Import descriptor table is truncated")
                lookup_rva = _u32(self.data, current)
                name_rva = _u32(self.data, current + 12)
                first_thunk = _u32(self.data, current + 16)
                if not any((lookup_rva, name_rva, first_thunk)):
                    break
                if not name_rva or not first_thunk:
                    raise PatchError("Malformed import descriptor")
                dll = self.cstring_va(self.image_base + name_rva).decode("latin1")
                if not lookup_rva:
                    lookup_rva = first_thunk
                lookup = self.rva_to_offset(lookup_rva)
                for item in range(65536):
                    entry_offset = lookup + item * 4
                    if entry_offset + 4 > len(self.data):
                        raise PatchError("Import lookup table is truncated")
                    entry = _u32(self.data, entry_offset)
                    if entry == 0:
                        break
                    iat_va = self.image_base + first_thunk + item * 4
                    if entry & 0x80000000:
                        result[iat_va] = (dll, f"#{entry & 0xFFFF}")
                    else:
                        hint_name = self.rva_to_offset(entry)
                        function = self.cstring_va(self.image_base + entry + 2).decode("latin1")
                        result[iat_va] = (dll, function)
        self._imports = result
        return result


def load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PatchError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PatchError(f"{path} must contain a JSON object")
    return value


def _validate_source(pe: PE32, target: dict[str, Any], cave: dict[str, Any], source: bytes) -> dict[str, Any]:
    if target.get("format") != 1 or cave.get("format") != 1:
        raise PatchError("Unsupported target/cave format")
    expected_hash = target.get("exe_sha256")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise PatchError("target.exe_sha256 must be a SHA-256 string")
    actual_hash = sha256(source)
    if actual_hash.lower() != expected_hash.lower():
        raise PatchError(
            "EXE hash does not match the confirmed Pioneer target.\n"
            f"Expected: {expected_hash.lower()}\nActual:   {actual_hash}\n"
            "No files were changed."
        )
    image_base = _int(target.get("image_base"), "image_base", 1)
    if image_base != pe.image_base:
        raise PatchError("target.image_base does not match the PE header")
    if pe.dll_characteristics & 0x40:
        raise PatchError("Dynamic-base/ASLR EXE is not supported by this absolute-address hook")
    if len(pe.data) != pe.original_file_end:
        raise PatchError("EXE has an overlay, certificate, or trailing data; refusing to repackage it")
    section_name = target.get("section_name")
    if not isinstance(section_name, str) or not section_name or len(section_name.encode("ascii")) > 8:
        raise PatchError("section_name must contain 1..8 ASCII bytes")
    if any(s.name.lower() == section_name.lower() for s in pe.sections):
        raise PatchError(f"EXE already contains section {section_name}")

    call_site = _int(target.get("call_site_va"), "call_site_va", 1)
    original = _hex(target.get("call_site_original_hex"), "call_site_original_hex", 5)
    if original[0] != 0xE8:
        raise PatchError("The map patch site must be one five-byte direct call")
    if pe.read_va(call_site, 5) != original:
        raise PatchError("Map call-site bytes do not match target.json")
    builder = _int(target.get("original_builder_va"), "original_builder_va", 1)
    displacement = struct.unpack("<i", original[1:])[0]
    if call_site + 5 + displacement != builder:
        raise PatchError("Map call site does not call the declared original builder")

    expected_code = target.get("expected_code")
    if not isinstance(expected_code, dict) or not expected_code:
        raise PatchError("target.expected_code must be a nonempty object")
    for va_text, hex_text in expected_code.items():
        va = _int(va_text, "expected_code address", 1)
        expected = _hex(hex_text, f"expected_code[{va_text}]")
        if pe.read_va(va, len(expected)) != expected:
            raise PatchError(f"Verified code bytes at 0x{va:x} do not match target.json")

    imports = pe.imports()
    for address_field, name_field in (("itoa_import_va", "itoa_import_name"), ("wcslen_import_va", "wcslen_import_name")):
        va = _int(target.get(address_field), address_field, 1)
        expected_name = target.get(name_field)
        actual = imports.get(va)
        if actual is None or actual[1] != expected_name or actual[0].lower() != "msvcr71.dll":
            raise PatchError(f"Import 0x{va:x} is not MSVCR71!{expected_name}: {actual}")

    stats = target.get("stats")
    if not isinstance(stats, list) or len(stats) != 6:
        raise PatchError("Exactly six display-order stat definitions are required")
    offsets: list[int] = []
    for index, stat in enumerate(stats):
        if not isinstance(stat, dict) or _int(stat.get("display_index"), "display_index") != index:
            raise PatchError("Stat display_index values must be consecutive from zero")
        name = stat.get("name")
        identifier = stat.get("id")
        if not isinstance(name, str) or not isinstance(identifier, str) or not identifier:
            raise PatchError("Each stat needs name and UIGameRoot ID strings")
        id_va = _int(stat.get("id_va"), "id_va", 1)
        id_end = _int(stat.get("id_end_va"), "id_end_va", 1)
        raw_id = pe.cstring_va(id_va)
        if raw_id.decode("ascii") != identifier or id_end != id_va + len(raw_id):
            raise PatchError(f"Stat ID bytes/end pointer mismatch for {name}")
        record_offset = _int(stat.get("record_offset"), "record_offset")
        accessor_offset = _int(stat.get("accessor_offset"), "accessor_offset")
        if record_offset != 0x40 + accessor_offset:
            raise PatchError(f"Stat {name} mixes record and accessor offset domains")
        offsets.append(accessor_offset)

    last_end = max(s.virtual_address + s.mapped_size for s in pe.sections)
    new_rva = _align_up(max(last_end, pe.size_of_image), pe.section_alignment)
    cave_va = pe.image_base + new_rva
    if _int(cave.get("cave_va"), "cave.cave_va", 1) != cave_va or _int(cave.get("entry_va"), "cave.entry_va", 1) != cave_va:
        raise PatchError(f"cave.json addresses must equal computed cave VA 0x{cave_va:x}")
    if _int(target.get("cave_va"), "target.cave_va", 1) != cave_va:
        raise PatchError("target.cave_va does not match the computed PE layout")
    cave_bytes = _hex(cave.get("hex"), "cave.hex")
    if len(cave_bytes) != _int(cave.get("size"), "cave.size", 1) or sha256(cave_bytes) != cave.get("sha256"):
        raise PatchError("cave.json size/hash mismatch")
    if cave_bytes[-24:] != struct.pack("<6I", *offsets):
        raise PatchError("Cave stat-offset table does not match target.json display order")
    ret_offset = _int(cave.get("ret_offset"), "cave.ret_offset")
    if cave_bytes[ret_offset:ret_offset + 3] != b"\xC2\x04\x00":
        raise PatchError("Cave no longer has the expected original ret 4 at cave.ret_offset")

    new_header = pe.section_table + pe.section_count * 40
    if new_header + 40 > pe.size_of_headers or new_header + 40 > len(pe.data):
        raise PatchError("No room for one more PE section header")
    if any(pe.data[new_header:new_header + 40]):
        raise PatchError("PE section-header padding is not empty")
    if _u32(pe.data, pe.optional + 64) != 0:
        raise PatchError("Nonzero PE checksum requires target-specific recalculation")
    return {
        "source_sha256": actual_hash,
        "call_site": call_site,
        "builder": builder,
        "cave_va": cave_va,
        "cave": cave_bytes,
        "new_rva": new_rva,
        "new_header": new_header,
        "section_name": section_name,
        "offsets": offsets,
    }


def build_patched_exe(source: bytes, target: dict[str, Any], cave: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    pe = PE32(source)
    verified = _validate_source(pe, target, cave, source)
    cave_bytes = verified["cave"]
    cave_va = verified["cave_va"]
    new_rva = verified["new_rva"]
    raw_size = _align_up(len(cave_bytes), pe.file_alignment)
    new_raw = _align_up(len(pe.data), pe.file_alignment)
    result = bytearray(pe.data)
    header = verified["new_header"]
    name = verified["section_name"].encode("ascii")
    result[header:header + 40] = b"\0" * 40
    result[header:header + 8] = name.ljust(8, b"\0")
    _p32(result, header + 8, len(cave_bytes))
    _p32(result, header + 12, new_rva)
    _p32(result, header + 16, raw_size)
    _p32(result, header + 20, new_raw)
    _p32(result, header + 36, 0x60000020)  # code | execute | read
    _p16(result, pe.coff + 2, pe.section_count + 1)
    _p32(result, pe.optional + 56, _align_up(new_rva + len(cave_bytes), pe.section_alignment))
    _p32(result, pe.optional + 4, _u32(result, pe.optional + 4) + raw_size)
    if len(result) < new_raw:
        result.extend(b"\0" * (new_raw - len(result)))
    result.extend(cave_bytes)
    result.extend(b"\0" * (raw_size - len(cave_bytes)))

    call_site = verified["call_site"]
    displacement = cave_va - (call_site + 5)
    if not -0x80000000 <= displacement <= 0x7FFFFFFF:
        raise PatchError("Map call site is outside rel32 range of the cave")
    patch_offset = pe.va_to_offset(call_site)
    result[patch_offset:patch_offset + 5] = b"\xE8" + struct.pack("<i", displacement)

    output = bytes(result)
    check = PE32(output)
    if check.section_count != pe.section_count + 1:
        raise PatchError("Output section-count verification failed")
    if check.read_va(call_site, 5) != result[patch_offset:patch_offset + 5]:
        raise PatchError("Output call-site verification failed")
    if check.read_va(cave_va, len(cave_bytes)) != cave_bytes:
        raise PatchError("Output cave verification failed")
    if check.read_va(verified["builder"], 32) != pe.read_va(verified["builder"], 32):
        raise PatchError("Shared original builder was modified")
    report = {
        "source_sha256": verified["source_sha256"],
        "output_sha256": sha256(output),
        "call_site_va": call_site,
        "original_builder_va": verified["builder"],
        "cave_va": cave_va,
        "cave_size": len(cave_bytes),
        "new_section_rva": new_rva,
        "new_section_raw": new_raw,
        "patched_bytes": 5,
        "stat_accessor_offsets": verified["offsets"],
        "stat_record_offsets": [0x40 + value for value in verified["offsets"]],
        "right_click_enabled_changed": False,
        "shared_builder_changed": False,
        "runtime_tested": False,
        "windows_pioneer_gameplay_tested": False,
        "ready": False,
    }
    return output, report


def write_patched_copy(source_path: Path, output_path: Path, target: dict[str, Any], cave: dict[str, Any]) -> dict[str, Any]:
    source = source_path.read_bytes()
    output, report = build_patched_exe(source, target, cave)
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
