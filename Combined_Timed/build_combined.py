#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build original -> artifact tooltip -> timed Dark Energy as one EXE.

The component patchers are hash-pinned and run in that order.  The second
patch must preserve the first patch's cave and call site.  Only Python's
standard library is required.  The result remains EXPERIMENTAL_NOT_READY until
genuine Windows/Pioneer gameplay validation is performed.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import struct
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
REQUIRED_INPUTS = (
    "ArtifactTooltip_Timed/native_patch.py",
    "ArtifactTooltip_Timed/target.json",
    "ArtifactTooltip_Timed/cave.json",
    "DarkEnergy_Timed/native_patch.py",
    "DarkEnergy_Timed/curve.py",
    "DarkEnergy_Timed/arena-ref-layout.json",
)


class CombinedError(Exception):
    """A compatibility, integrity, or verification error safe to show users."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise CombinedError(f"Expected a JSON object: {path}")
    return value


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise CombinedError(f"Cannot load component module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_inputs(config_path: Path) -> dict[str, Any]:
    """Verify every component hash before importing or executing any patcher."""
    config = load_json(config_path)
    if config.get("format") != 1:
        raise CombinedError("Combined target format must be 1")
    pinned = config.get("inputs")
    if not isinstance(pinned, dict) or set(pinned) != set(REQUIRED_INPUTS):
        raise CombinedError("Combined target must pin exactly all required component inputs")
    for relative in REQUIRED_INPUTS:
        path = (ROOT / relative).resolve()
        if ROOT.resolve() not in path.parents:
            raise CombinedError(f"Component path escapes repository: {relative}")
        expected = pinned[relative]
        if not isinstance(expected, str):
            raise CombinedError(f"Invalid pinned hash for {relative}")
        actual = sha256(path.read_bytes())
        if actual != expected.lower():
            raise CombinedError(f"Component hash mismatch for {relative}: expected {expected}, got {actual}")

    artifact = _load_module("_combined_artifact_native_patch", ROOT / REQUIRED_INPUTS[0])
    curve = _load_module("_combined_dark_energy_curve", ROOT / REQUIRED_INPUTS[4])
    missing = object()
    previous_curve = sys.modules.get("curve", missing)
    sys.modules["curve"] = curve
    try:
        timed = _load_module("_combined_dark_energy_native_patch", ROOT / REQUIRED_INPUTS[3])
    finally:
        if previous_curve is missing:
            sys.modules.pop("curve", None)
        else:
            sys.modules["curve"] = previous_curve
    return {
        "config": config,
        "artifact": artifact,
        "timed": timed,
        "curve": curve,
        "artifact_target": load_json(ROOT / REQUIRED_INPUTS[1]),
        "artifact_cave": load_json(ROOT / REQUIRED_INPUTS[2]),
        "timed_layout": load_json(ROOT / REQUIRED_INPUTS[5]),
    }


def _require_hash(actual: str, expected: Any, label: str) -> None:
    if not isinstance(expected, str) or actual.lower() != expected.lower():
        raise CombinedError(f"{label} hash mismatch: expected {expected}, got {actual}")


def _run_component(stage: str, errors: tuple[type[Exception], ...], call: Callable[[], Any]) -> Any:
    try:
        return call()
    except errors as exc:
        raise CombinedError(f"{stage}: {exc}") from exc


def _check_patch_target(pe: Any, va: int, opcode: int, expected_target: int, label: str) -> None:
    code = pe.read_va(va, 6)
    if code[0] != opcode or (opcode == 0xE9 and code[5] != 0x90):
        raise CombinedError(f"{label} patch instruction changed unexpectedly: {code.hex()}")
    target = va + 5 + struct.unpack_from("<i", code, 1)[0]
    if target != expected_target:
        raise CombinedError(f"{label} targets 0x{target:x}, expected 0x{expected_target:x}")


def _verify_combined(
    combined: bytes,
    artifact_bytes: bytes,
    inputs: dict[str, Any],
    artifact_report: dict[str, Any],
    timed_report: dict[str, Any],
) -> dict[str, Any]:
    config = inputs["config"]
    artifact = inputs["artifact"]
    timed = inputs["timed"]
    curve = inputs["curve"]
    pe = timed.PE32(combined)
    artifact_pe = artifact.PE32(artifact_bytes)
    if len(pe.data) != pe.original_file_end:
        raise CombinedError("Combined EXE has an overlay or trailing data")
    if len(pe.sections) != len(artifact_pe.sections) + 1:
        raise CombinedError("Combined EXE must add exactly one section to the artifact EXE")
    if [section.name for section in pe.sections[-2:]] != [".h5art", ".h5timed"]:
        raise CombinedError("Combined EXE must end with .h5art and .h5timed sections")

    expected = config["expected_layout"]
    artifact_va = artifact_report["cave_va"]
    timed_va = timed_report["cave_va"]
    if artifact_va != expected["artifact_cave_va"] or timed_va != expected["timed_combined_cave_va"]:
        raise CombinedError("Combined cave addresses do not match the pinned layout")
    sections = {section.name: section for section in pe.sections}
    if pe.image_base + sections[".h5art"].virtual_address != artifact_va:
        raise CombinedError(".h5art section address mismatch")
    if pe.image_base + sections[".h5timed"].virtual_address != timed_va:
        raise CombinedError(".h5timed section address mismatch")
    if sections[".h5art"].virtual_size != expected["artifact_cave_size"]:
        raise CombinedError(".h5art size mismatch")
    if sections[".h5timed"].virtual_size != expected["timed_cave_size"]:
        raise CombinedError(".h5timed size mismatch")

    # The complete working artifact cave and its call must survive the second patch.
    if pe.read_va(artifact_va, artifact_report["cave_size"]) != artifact_pe.read_va(artifact_va, artifact_report["cave_size"]):
        raise CombinedError("Timed patch changed the artifact cave")
    artifact_call = artifact_report["call_site_va"]
    if pe.read_va(artifact_call, 5) != artifact_pe.read_va(artifact_call, 5):
        raise CombinedError("Timed patch changed the artifact call site")
    _check_patch_target(pe, artifact_call, 0xE8, artifact_va, "Artifact call")
    timed_site = timed_report["base_load_va"]
    _check_patch_target(pe, timed_site, 0xE9, timed_va, "Timed patch")

    # Check the actual combined timed cave, not only the Python curve module.
    timed_cave = pe.read_va(timed_va, timed_report["cave_size"])
    expected_curve = config["curve"]
    actual_constants = (curve.BASE, curve.STEP, curve.INTERVAL_DAYS, curve.TIMED_LIMIT, curve.FINAL_STEP)
    required_constants = tuple(expected_curve[key] for key in ("base", "step", "interval_days", "timed_limit", "final_increment"))
    if actual_constants != required_constants:
        raise CombinedError(f"Curve constants mismatch: {actual_constants} != {required_constants}")
    last = curve.boundary_schedule()[-1]
    required_last = (
        expected_curve["last_elapsed_day"],
        expected_curve["last_lua_day"],
        expected_curve["last_timed_base"],
        expected_curve["final_increment"],
    )
    if last != required_last:
        raise CombinedError(f"Final curve boundary mismatch: {last} != {required_last}")
    full_steps = (curve.TIMED_LIMIT - curve.BASE) // curve.STEP
    for pattern, label in (
        (bytes((0x83, 0xF8, full_steps)), "week threshold"),
        (b"\x69\xC0" + struct.pack("<I", curve.STEP), "weekly multiplier"),
        (b"\x05" + struct.pack("<I", curve.BASE), "base immediate"),
        (b"\xB8" + struct.pack("<I", curve.TIMED_LIMIT), "timed cap"),
    ):
        if pattern not in timed_cave:
            raise CombinedError(f"Combined timed cave is missing {label}")

    # Relative to the working artifact EXE, only timed PE headers, its six-byte
    # hook, and the appended .h5timed section may differ.
    patch_offset = artifact_pe.va_to_offset(timed_site)
    allowed = set(range(patch_offset, patch_offset + 6))
    new_header = artifact_pe.section_table + artifact_pe.section_count * 40
    allowed.update(range(new_header, new_header + 40))
    allowed.update(range(artifact_pe.coff + 2, artifact_pe.coff + 4))
    allowed.update(range(artifact_pe.optional + 4, artifact_pe.optional + 8))
    allowed.update(range(artifact_pe.optional + 56, artifact_pe.optional + 60))
    allowed.update(range(timed_report["new_section_raw"], len(combined)))
    differences = {index for index, (before, after) in enumerate(zip(artifact_bytes, combined)) if before != after}
    differences.update(range(len(artifact_bytes), len(combined)))
    unexpected = sorted(differences - allowed)
    if unexpected:
        raise CombinedError(f"Unexpected differences from artifact EXE: {unexpected[:20]}")

    output_hash = sha256(combined)
    _require_hash(output_hash, config["combined_exe_sha256"], "Combined EXE")
    if len(combined) != config["combined_size"]:
        raise CombinedError("Combined EXE size mismatch")
    return {
        "format": 1,
        "source_sha256": config["source_exe_sha256"],
        "artifact_input_sha256": sha256(artifact_bytes),
        "timed_only_sha256": config["timed_only_exe_sha256"],
        "output_sha256": output_hash,
        "output_size": len(combined),
        "sections": [
            {"name": section.name, "va": pe.image_base + section.virtual_address, "size": section.virtual_size}
            for section in pe.sections[-2:]
        ],
        "artifact_call_site_va": artifact_call,
        "artifact_cave_va": artifact_va,
        "artifact_cave_preserved": True,
        "timed_patch_site_va": timed_site,
        "timed_cave_va": timed_va,
        "timed_curve": {
            "base": curve.BASE,
            "step": curve.STEP,
            "interval_days": curve.INTERVAL_DAYS,
            "timed_limit": curve.TIMED_LIMIT,
            "final_increment": curve.FINAL_STEP,
            "last_boundary": last,
        },
        "double_patch_diff_scope": "passed: timed PE headers + 6 hook bytes + new .h5timed only",
        "runtime_tested": False,
        "windows_pioneer_gameplay_tested": False,
        "ready": False,
    }


def build_combined(source: bytes, inputs: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    config = inputs["config"]
    expected_source = config["source_exe_sha256"]
    _require_hash(sha256(source), expected_source, "Source EXE")
    if inputs["artifact_target"].get("exe_sha256", "").lower() != expected_source.lower():
        raise CombinedError("Artifact target pins a different source EXE")
    if inputs["timed_layout"].get("exe_sha256", "").lower() != expected_source.lower():
        raise CombinedError("Timed layout pins a different source EXE")
    artifact = inputs["artifact"]
    timed = inputs["timed"]
    errors = (artifact.PatchError, timed.PatchError)

    artifact_bytes, artifact_report = _run_component(
        "Artifact stage",
        errors,
        lambda: artifact.build_patched_exe(source, inputs["artifact_target"], inputs["artifact_cave"]),
    )
    _require_hash(sha256(artifact_bytes), config["artifact_exe_sha256"], "Artifact intermediate EXE")

    # Pin the standalone timed result too, so an accidental curve/code change
    # cannot silently produce a different combined candidate.
    timed_only, timed_only_report = _run_component(
        "Standalone timed verification",
        errors,
        lambda: timed.build_patched_exe(source, inputs["timed_layout"]),
    )
    _require_hash(sha256(timed_only), config["timed_only_exe_sha256"], "Standalone timed EXE")

    combined_layout = copy.deepcopy(inputs["timed_layout"])
    combined_layout["exe_sha256"] = sha256(artifact_bytes)
    combined_layout["target"] = "combined artifact tooltip + timed Dark Energy; runtime not validated"
    combined, timed_report = _run_component(
        "Combined timed stage",
        errors,
        lambda: timed.build_patched_exe(artifact_bytes, combined_layout),
    )
    _require_hash(sha256(combined), timed_report["output_sha256"], "Timed report")
    report = _verify_combined(combined, artifact_bytes, inputs, artifact_report, timed_report)
    report["components"] = {
        "artifact": artifact_report,
        "timed_only": timed_only_report,
        "timed_combined": timed_report,
    }
    return combined, report


def verify_candidate(source_path: Path, candidate_path: Path, inputs: dict[str, Any]) -> dict[str, Any]:
    expected, report = build_combined(source_path.read_bytes(), inputs)
    actual = candidate_path.read_bytes()
    if actual != expected:
        raise CombinedError(f"Candidate differs from deterministic rebuild: expected {sha256(expected)}, got {sha256(actual)}")
    if sha256(source_path.read_bytes()) != report["source_sha256"]:
        raise CombinedError("Source EXE changed during verification")
    report["candidate_path"] = str(candidate_path)
    report["byte_for_byte_match"] = True
    return report


def write_combined(source_path: Path, output_path: Path, report_path: Path | None, inputs: dict[str, Any]) -> dict[str, Any]:
    if output_path.exists():
        raise CombinedError(f"Output already exists: {output_path}; refusing to overwrite it")
    if report_path is not None and report_path.exists():
        raise CombinedError(f"Report already exists: {report_path}; refusing to overwrite it")
    if report_path is not None and output_path.resolve() == report_path.resolve():
        raise CombinedError("Output and report paths must differ")
    output, report = build_combined(source_path.read_bytes(), inputs)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report["output_path"] = str(output_path)
    temporary_output: str | None = None
    temporary_report: str | None = None
    moved: list[Path] = []
    try:
        with tempfile.NamedTemporaryFile(dir=output_path.parent, prefix=output_path.name + ".", delete=False) as handle:
            temporary_output = handle.name
            handle.write(output)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_output, 0o644)
        if sha256(Path(temporary_output).read_bytes()) != report["output_sha256"]:
            raise CombinedError("Written combined EXE hash verification failed")
        if report_path is not None:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=report_path.parent, prefix=report_path.name + ".", delete=False
            ) as handle:
                temporary_report = handle.name
                json.dump(report, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(temporary_output, output_path)
        temporary_output = None
        moved.append(output_path)
        if report_path is not None and temporary_report is not None:
            os.replace(temporary_report, report_path)
            temporary_report = None
            moved.append(report_path)
        if sha256(source_path.read_bytes()) != report["source_sha256"]:
            raise CombinedError("Source EXE changed during output writing")
        return report
    except Exception:
        for path in reversed(moved):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        raise
    finally:
        for temporary in (temporary_output, temporary_report):
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Confirmed original H5_Game.exe")
    parser.add_argument("--output", type=Path, required=True, help="New combined EXE path; never overwritten")
    parser.add_argument("--report", type=Path, help="Optional new JSON report path")
    parser.add_argument("--target", type=Path, default=HERE / "target.json")
    args = parser.parse_args(argv)
    try:
        inputs = load_inputs(args.target)
        report = write_combined(args.source, args.output, args.report, inputs)
    except (OSError, ValueError, CombinedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("\nEXPERIMENTAL_NOT_READY: combined Windows/Pioneer gameplay remains unvalidated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
