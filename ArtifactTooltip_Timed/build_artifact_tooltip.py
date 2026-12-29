#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a separate, explicitly NOT READY artifact-tooltip candidate EXE."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from native_patch import PatchError, load_json, write_patched_copy


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Confirmed original Pioneer H5_Game.exe")
    parser.add_argument("--output", type=Path, required=True, help="New candidate path; existing files are never overwritten")
    parser.add_argument("--target", type=Path, default=here / "target.json")
    parser.add_argument("--cave", type=Path, default=here / "cave.json")
    parser.add_argument("--report", type=Path, help="Optional JSON report path (must not already exist)")
    args = parser.parse_args()
    try:
        target = load_json(args.target)
        cave = load_json(args.cave)
        report = write_patched_copy(args.source, args.output, target, cave)
        if args.report:
            if args.report.exists():
                raise PatchError(f"Report already exists: {args.report}; refusing to overwrite it")
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, PatchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("\nEXPERIMENTAL_NOT_READY: static checks only; genuine Windows/Pioneer gameplay validation is still required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
