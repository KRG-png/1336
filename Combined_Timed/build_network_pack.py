#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a deterministic private-LAN test ZIP; never claims network readiness."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
NETWORK = HERE / "network"
CANDIDATE = ROOT / "H5_Game_Combined_EXPERIMENTAL_NOT_READY.exe"
FIXED_ZIP_TIME = (2026, 12, 19, 0, 0, 0)


class PackError(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise PackError(f"Expected a JSON object: {path.name}")
    return value


def _load_preflight() -> Any:
    path = NETWORK / "network_preflight.py"
    spec = importlib.util.spec_from_file_location("_lan_pack_preflight", path)
    if spec is None or spec.loader is None:
        raise PackError("Cannot load network preflight")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entries() -> tuple[list[tuple[str, bytes]], dict[str, Any]]:
    manifest = _json(NETWORK / "network-manifest.json")
    target = _json(HERE / "target.json")
    candidate = manifest["candidate"]
    if candidate["sha256"] != target["combined_exe_sha256"] or candidate["size"] != target["combined_size"]:
        raise PackError("Network manifest and combined target disagree")
    if candidate["original_exe_sha256"] != target["source_exe_sha256"]:
        raise PackError("Network manifest pins a different original EXE")
    if manifest["network_validation"]["ready"] is not False or manifest["network_validation"]["lan_tested"] is not False:
        raise PackError("Network pack must remain explicitly unvalidated")

    preflight = _load_preflight()
    if preflight.EXPECTED_GAME_SHA256 != candidate["sha256"] or preflight.EXPECTED_GAME_SIZE != candidate["size"]:
        raise PackError("Preflight and manifest disagree about the combined EXE")
    if preflight.EXPECTED_ORIGINAL_SHA256 != candidate["original_exe_sha256"]:
        raise PackError("Preflight and manifest disagree about the original EXE")
    if preflight.EXPECTED_SECTIONS != candidate["sections"]:
        raise PackError("Preflight and manifest disagree about PE sections")
    template = _json(NETWORK / "network-test-report.template.json")
    if template["combined_exe_sha256"] != candidate["sha256"]:
        raise PackError("Report template and manifest disagree")
    if template["network_validated"] is not False or template["ready_for_public_server"] is not False:
        raise PackError("Report template must not claim network readiness")

    sources = [
        (candidate["file"], CANDIDATE),
        ("network-manifest.json", NETWORK / "network-manifest.json"),
        ("network_preflight.py", NETWORK / "network_preflight.py"),
        ("README_LAN_TEST.md", NETWORK / "README_LAN_TEST.md"),
        ("network-test-report.template.json", NETWORK / "network-test-report.template.json"),
    ]
    entries: list[tuple[str, bytes]] = []
    for name, path in sources:
        data = path.read_bytes()
        entries.append((name, data))
    actual_hash = sha256(entries[0][1])
    if actual_hash != candidate["sha256"] or len(entries[0][1]) != candidate["size"]:
        raise PackError("Combined candidate file does not match network manifest")
    return entries, manifest


def build_pack(output: Path, sha256_output: Path | None = None) -> dict[str, Any]:
    if output.exists():
        raise PackError(f"Output already exists: {output}; refusing to overwrite it")
    if sha256_output is not None and sha256_output.exists():
        raise PackError(f"SHA-256 sidecar already exists: {sha256_output}")
    if sha256_output is not None and output.resolve() == sha256_output.resolve():
        raise PackError("ZIP and sidecar paths must differ")
    entries, manifest = _entries()
    input_paths = {CANDIDATE.resolve(), (HERE / "target.json").resolve(), Path(__file__).resolve()}
    input_paths.update((NETWORK / name).resolve() for name in (
        "network-manifest.json", "network_preflight.py", "README_LAN_TEST.md", "network-test-report.template.json"
    ))
    if output.resolve() in input_paths or (sha256_output is not None and sha256_output.resolve() in input_paths):
        raise PackError("Output must not overwrite a package input")

    contents = {
        "format": 1,
        "package": manifest["package"],
        "status": manifest["status"],
        "network_validated": False,
        "files": [
            {"name": name, "size": len(data), "sha256": sha256(data)}
            for name, data in entries
        ],
    }
    entries.append(("PACK_CONTENTS.json", (json.dumps(contents, ensure_ascii=False, indent=2) + "\n").encode("utf-8")))
    output.parent.mkdir(parents=True, exist_ok=True)
    if sha256_output is not None:
        sha256_output.parent.mkdir(parents=True, exist_ok=True)
    temporary_zip: str | None = None
    temporary_sidecar: str | None = None
    moved: list[Path] = []
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix=output.name + ".", delete=False) as handle:
            temporary_zip = handle.name
        with zipfile.ZipFile(temporary_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name, data in entries:
                info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        os.chmod(temporary_zip, 0o644)
        with zipfile.ZipFile(temporary_zip) as archive:
            if archive.testzip() is not None:
                raise PackError("ZIP CRC verification failed")
            if archive.namelist() != [name for name, _ in entries]:
                raise PackError("ZIP file order mismatch")
            for name, data in entries:
                if archive.read(name) != data:
                    raise PackError(f"ZIP content mismatch: {name}")
        zip_bytes = Path(temporary_zip).read_bytes()
        zip_hash = sha256(zip_bytes)
        if sha256_output is not None:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=sha256_output.parent, prefix=sha256_output.name + ".", delete=False
            ) as handle:
                temporary_sidecar = handle.name
                handle.write(f"{zip_hash}  {output.name}\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary_sidecar, 0o644)
        os.replace(temporary_zip, output)
        temporary_zip = None
        moved.append(output)
        if sha256_output is not None and temporary_sidecar is not None:
            os.replace(temporary_sidecar, sha256_output)
            temporary_sidecar = None
            moved.append(sha256_output)
        return {
            "format": 1,
            "output_sha256": zip_hash,
            "output_size": len(zip_bytes),
            "files": [name for name, _ in entries],
            "status": "LAN_TEST_ONLY_NOT_NETWORK_VALIDATED",
            "network_tested": False,
            "ready_for_network": False,
        }
    except Exception:
        for path in reversed(moved):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        raise
    finally:
        for temporary in (temporary_zip, temporary_sidecar):
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New deterministic LAN test ZIP")
    parser.add_argument("--sha256-output", type=Path, help="Optional new external SHA-256 sidecar")
    args = parser.parse_args(argv)
    try:
        report = build_pack(args.output, args.sha256_output)
    except (OSError, ValueError, KeyError, PackError, zipfile.BadZipFile) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
