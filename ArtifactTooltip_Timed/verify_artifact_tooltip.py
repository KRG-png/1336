#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild in memory and verify a candidate byte-for-byte; never mark it runtime-ready."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from native_patch import PatchError, build_patched_exe, load_json, sha256


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--target", type=Path, default=here / "target.json")
    parser.add_argument("--cave", type=Path, default=here / "cave.json")
    args = parser.parse_args()
    try:
        source = args.source.read_bytes()
        candidate = args.candidate.read_bytes()
        expected, report = build_patched_exe(source, load_json(args.target), load_json(args.cave))
        if candidate != expected:
            raise PatchError(
                "Candidate differs from the deterministic verified build\n"
                f"Expected SHA-256: {sha256(expected)}\n"
                f"Actual SHA-256:   {sha256(candidate)}"
            )
    except (OSError, PatchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    report["candidate_path"] = str(args.candidate)
    report["byte_for_byte_match"] = True
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("\nStatic verification passed. Windows/Pioneer gameplay remains UNVALIDATED; candidate is NOT READY.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
