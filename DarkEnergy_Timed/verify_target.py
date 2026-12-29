#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify a hash-pinned layout and execute its cave with synthetic objects.

This performs static PE/layout checks and optional Unicorn x86 emulation using
the target's real addresses and getter bytes.  It does NOT run the game, create
real CPlayer/CWorld objects, test refill/save/load/multiplayer, or write an EXE.

Example:
    python verify_target.py --exe /path/H5_Game.exe --layout arena-ref-layout.json

Unicorn is optional for the rest of the project but required by this command.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
from typing import Any, Callable

from curve import timed_base
from native_patch import PE32, PatchError, build_patched_exe, load_layout, sha256


class VerificationError(Exception):
    pass


def _align_up(value: int, alignment: int = 0x1000) -> int:
    return (value + alignment - 1) // alignment * alignment


def verify_target(source: bytes, layout: dict[str, Any]) -> dict[str, Any]:
    """Build in memory and emulate the emitted cave; never write the EXE."""
    output, build_report = build_patched_exe(source, layout)
    try:
        import unicorn
        from unicorn import x86_const as x86
    except ImportError as exc:
        raise VerificationError(
            "Unicorn is required for cave emulation; install it in a development environment or use build_timed.py for static checks only"
        ) from exc

    pe = PE32(output)
    cave_va = build_report["cave_va"]
    cave = pe.read_va(cave_va, build_report["cave_size"])
    image_base = pe.image_base
    if image_base % 0x1000:
        raise VerificationError("Unicorn verification requires a page-aligned image base")

    # Place synthetic objects beyond the newly appended section and keep the
    # whole mapping bounded so a malformed layout cannot request huge memory.
    complete = _align_up(cave_va + len(cave)) + 0x1000
    player = complete + layout["player_subobject_offset"]
    world = complete + 0x1000
    stats = complete + 0x2000
    stack = complete + 0x300000
    map_end = stack + 0x10000
    map_size = map_end - image_base
    if map_size <= 0 or map_size > 64 * 1024 * 1024:
        raise VerificationError(f"Unsafe or unsupported verification mapping size: {map_size}")

    original = bytes.fromhex(layout["base_load_original_hex"])
    resume = layout["resume_va"]
    player_getter = layout["player_world_getter_va"]
    world_getter = layout["world_day_getter_va"]
    player_vtable = layout["player_vtable_va"]
    world_vtable = layout["world_vtable_va"]
    player_slot = layout["player_world_slot"]
    world_slot = layout["world_day_slot"]
    arithmetic_flags = 0x8D5

    def execute(start: int, day: int = 0, mutate: Callable[[Any], None] | None = None) -> Any:
        uc = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_32)
        uc.mem_map(image_base, map_size, unicorn.UC_PROT_ALL)
        uc.mem_write(layout["base_load_va"], original)
        uc.mem_write(cave_va, cave)
        uc.mem_write(player_getter, bytes.fromhex(layout["player_world_getter_hex"]))
        uc.mem_write(world_getter, bytes.fromhex(layout["world_day_getter_hex"]))
        uc.mem_write(player_vtable + player_slot, struct.pack("<I", player_getter))
        uc.mem_write(world_vtable + world_slot, struct.pack("<I", world_getter))
        uc.mem_write(player, struct.pack("<I", player_vtable))
        uc.mem_write(complete + layout["player_world_complete_offset"], struct.pack("<I", world))
        uc.mem_write(world, struct.pack("<I", world_vtable))
        uc.mem_write(world + layout["world_day_offset"], struct.pack("<i", day))
        # Decoy for an incorrect [date+0x48] read after the getter call.
        uc.mem_write(world + layout["world_day_offset"] + 0x48, struct.pack("<i", 1))
        uc.mem_write(stats + 0x1C, struct.pack("<I", 250))
        if mutate is not None:
            mutate(uc)
        initial = (
            (x86.UC_X86_REG_ESP, stack),
            (x86.UC_X86_REG_EBP, stats),
            (x86.UC_X86_REG_ESI, player),
            (x86.UC_X86_REG_EAX, 5),
            (x86.UC_X86_REG_ECX, 9),
            (x86.UC_X86_REG_EDX, 0x12345678),
            (x86.UC_X86_REG_EBX, 0x11223344),
            (x86.UC_X86_REG_EDI, 0x55667788),
            (x86.UC_X86_REG_EFLAGS, 0x202),
        )
        for register, value in initial:
            uc.reg_write(register, value)
        uc.emu_start(start, resume)
        return uc

    def assert_preserved(reference: Any, actual: Any) -> None:
        for register in (
            x86.UC_X86_REG_EAX,
            x86.UC_X86_REG_ECX,
            x86.UC_X86_REG_EDX,
            x86.UC_X86_REG_EBX,
            x86.UC_X86_REG_EDI,
            x86.UC_X86_REG_ESI,
            x86.UC_X86_REG_ESP,
        ):
            if actual.reg_read(register) != reference.reg_read(register):
                raise VerificationError(f"Cave changed preserved register {register}")
        if (actual.reg_read(x86.UC_X86_REG_EFLAGS) & arithmetic_flags) != (
            reference.reg_read(x86.UC_X86_REG_EFLAGS) & arithmetic_flags
        ):
            raise VerificationError("Cave changed the original arithmetic flags")

    reference = execute(layout["base_load_va"])
    schedule = []
    for day in (0, 6, 7, 13, 14, 196, 202, 203, 209, 210, 211, 217, 1000):
        actual = execute(cave_va, day)
        assert_preserved(reference, actual)
        value = actual.reg_read(x86.UC_X86_REG_EBP)
        if value != timed_base(day):
            raise VerificationError(f"Day {day}: emitted {value}, expected {timed_base(day)}")
        schedule.append({"elapsed_day": day, "lua_day": day + 1, "energy_base": value})

    def wrong_player_vtable(uc: Any) -> None:
        uc.mem_write(player, struct.pack("<I", world_vtable))

    def null_world(uc: Any) -> None:
        uc.mem_write(complete + layout["player_world_complete_offset"], struct.pack("<I", 0))

    def wrong_world_vtable(uc: Any) -> None:
        uc.mem_write(world, struct.pack("<I", player_vtable))

    def wrong_player_getter(uc: Any) -> None:
        uc.mem_write(player_vtable + player_slot, struct.pack("<I", world_getter))

    def wrong_world_getter(uc: Any) -> None:
        uc.mem_write(world_vtable + world_slot, struct.pack("<I", player_getter))

    fallbacks = []
    for name, mutate in (
        ("wrong_player_vtable", wrong_player_vtable),
        ("null_world", null_world),
        ("wrong_world_vtable", wrong_world_vtable),
        ("wrong_player_getter", wrong_player_getter),
        ("wrong_world_getter", wrong_world_getter),
        ("negative_day", None),
    ):
        actual = execute(cave_va, -1 if mutate is None else 210, mutate)
        assert_preserved(reference, actual)
        value = actual.reg_read(x86.UC_X86_REG_EBP)
        if value != 250:
            raise VerificationError(f"Fallback {name}: emitted {value}, expected sentinel 250")
        fallbacks.append(name)

    return {
        "status": "static-layout-and-synthetic-x86-cave-emulation-passed",
        "source_sha256": sha256(source),
        "output_sha256": sha256(output),
        "cave_va": cave_va,
        "cave_size": len(cave),
        "schedule": schedule,
        "fallbacks": fallbacks,
        "register_and_flag_preservation": "passed",
        "runtime_tested": False,
        "note": "Synthetic objects only; no game process, real objects, refill, save/load, multiplayer, or launcher was tested",
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--layout", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        source = args.exe.read_bytes()
        report = verify_target(source, load_layout(args.layout))
        if sha256(args.exe.read_bytes()) != report["source_sha256"]:
            raise VerificationError("Source EXE changed during verification")
    except (OSError, PatchError, VerificationError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
